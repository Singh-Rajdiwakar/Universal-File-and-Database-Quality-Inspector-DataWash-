"""Portable exports. Never evaluate cell text as an Excel formula or URL."""

import io
import json
import re
from dataclasses import asdict
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd
import xlsxwriter

from .repair import comparison
from .view import html_report


def as_json(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2).encode("utf8")


def csv_bytes(df, protect=True):
    if protect:
        formula = re.compile(r"^[\s\x00-\x1f]*[=@+\-]")
        number = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")

        def safe(v):
            if isinstance(v, str) and formula.match(v) and not number.fullmatch(v.strip()):
                return "'" + v
            return v

        df = df.map(safe).rename(columns=safe)
    return df.to_csv(index=False, lineterminator="\r\n").encode("utf-8-sig")


def xlsx_bytes(df):
    if len(df) > 1048575 or len(df.columns) > 16384 or any(len(c) > 32767 for c in df):
        raise ValueError("Excel worksheet capacity exceeded. Export CSV or Parquet instead.")
    buf = io.BytesIO()
    with xlsxwriter.Workbook(
        buf, {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    ) as book:
        sheet = book.add_worksheet("DataWash")
        style = book.add_format(
            {"bg_color": "#1E2640", "font_color": "white", "bold": True, "valign": "vcenter"}
        )
        sheet.freeze_panes(1, 0)
        sheet.set_row(0, 25)
        sheet.write_row(0, 0, list(df.columns), style)
        for j, col in enumerate(df):
            width = max(len(str(col)), int(df[col].str.len().max()))
            sheet.set_column(j, j, min(max(width + 3, 13), 45))
        for i, values in enumerate(df.itertuples(index=False, name=None), 1):
            for j, v in enumerate(values):
                if len(v) > 32767:
                    raise ValueError(
                        "A cell exceeds Excel's 32,767 character limit. Export CSV instead."
                    )
                sheet.write_string(i, j, v)
        sheet.autofilter(0, 0, len(df), len(df.columns) - 1)
    return buf.getvalue()


def summary(r):
    return {
        "metrics": r.metrics(),
        "settings": asdict(r.settings),
        "reference_provided": r.reference,
        "rules": r.rules,
        "iqr_bounds": r.bounds,
        "schema_changes": r.drift.to_dict("records"),
    }


def bundle(name, before, preview=None):
    dest = io.BytesIO()
    with ZipFile(dest, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("report.html", html_report(name, before, preview))
        z.writestr("schema.json", as_json(before.rules))

        def reports(path, r):
            z.writestr(path + "/summary.json", as_json(summary(r)))
            z.writestr(path + "/findings.csv", csv_bytes(r.issues))
            z.writestr(path + "/column_health.csv", csv_bytes(r.profile))
            z.writestr(path + "/schema_changes.csv", csv_bytes(r.drift))

        reports("before", before)
        if preview is not None:
            reports("after", preview.report)
            z.writestr("cleaned.csv", csv_bytes(preview.frame))
            z.writestr("changes.csv", csv_bytes(preview.log))
            z.writestr("comparison.csv", csv_bytes(comparison(before, preview.report)))
            z.writestr(
                "record_map.csv",
                csv_bytes(
                    pd.DataFrame(
                        {
                            "Clean record": range(1, len(preview.frame) + 1),
                            "Source record": preview.frame.index,
                        }
                    )
                ),
            )
    return dest.getvalue()
