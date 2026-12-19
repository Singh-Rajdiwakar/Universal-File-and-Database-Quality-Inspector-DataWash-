"""Generate disposable exports and compare every cell against known input values.

Run from the project root with python -m checks.verify_formats [--large].
"""

from __future__ import annotations

import argparse
import base64
import gc
import io
import json
import random
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import duckdb
import pandas as pd
import pyarrow as pa
import xlwt
from pyarrow import feather

from datawash.downloads import table_bytes
from datawash.engine import inspect
from datawash.repair import Plan, repair
from datawash.sources import SUPPORTED, read_path


def make_data(large):
    rand = random.Random(33488)
    notes = [
        base64.b64encode(rand.randbytes(15_000 if large else 12)).decode()
        for _ in range(3700 if large else 20)
    ]
    frame = pd.DataFrame(
        {
            "id": [f"{i:06}" for i in range(1, len(notes) + 1)],
            "city": ["Ahmedabad" if i % 2 else "Surat" for i in range(len(notes))],
            "note": notes,
        },
        dtype=object,
    )
    frame.at[1, "city"] = ""
    frame.loc[len(frame)] = frame.iloc[-1]
    frame.index = pd.RangeIndex(1, len(frame) + 1)
    return frame


def create(path, frame):
    ext = path.suffix[1:]
    direct = {
        "json": "JSON",
        "jsonl": "MongoDB JSON Lines",
        "ndjson": "MongoDB JSON Lines",
        "bson": "MongoDB BSON",
        "xlsx": "Excel",
        "parquet": "Parquet",
        "mssql": "SQL Server",
        "mysql": "MySQL",
        "sql": "PostgreSQL",
        "dump": "PostgreSQL",
        "pgsql": "PostgreSQL",
        "db": "SQLite",
        "db3": "SQLite",
        "sqlite": "SQLite",
        "sqlite3": "SQLite",
    }
    if ext == "csv":
        frame.to_csv(path, index=False, encoding="utf-8-sig")
    elif ext in direct:
        path.write_bytes(table_bytes(frame, direct[ext]))
    elif ext in ("txt", "tsv"):
        frame.to_csv(path, index=False, sep="|" if ext == "txt" else "\t")
    elif ext == "psql":
        with path.open("w", encoding="utf8", newline="") as f:
            f.write("COPY public.orders (id, city, note) FROM stdin;\n")
            frame.to_csv(f, index=False, header=False, sep="\t")
            f.write("\\.\n")
    elif ext == "gz":
        frame.to_csv(path, index=False, compression={"method": "gzip", "compresslevel": 1})
    elif ext == "zip":
        with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=1) as z:
            z.writestr("folder/data.csv", frame.to_csv(index=False).encode("utf-8-sig"))
    elif ext == "xls":
        book = xlwt.Workbook()
        sheet = book.add_sheet("Orders")
        for i, name in enumerate(frame):
            sheet.write(0, i, name)
        for n, row in enumerate(frame.itertuples(index=False, name=None), 1):
            for i, v in enumerate(row):
                sheet.write(n, i, v)
        book.save(str(path))
    elif ext == "xlsm":
        # Real macro-enabled workbook content type, without executable macros.
        with (
            ZipFile(io.BytesIO(table_bytes(frame, "Excel"))) as src,
            ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=1) as out,
        ):
            for name in src.namelist():
                raw = src.read(name)
                if name == "[Content_Types].xml":
                    raw = raw.replace(
                        b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                        b"application/vnd.ms-excel.sheet.macroEnabled.main+xml",
                    )
                    assert b"macroEnabled" in raw
                out.writestr(name, raw)
    elif ext == "duckdb":
        with duckdb.connect(str(path)) as con:
            con.register("records", frame)
            con.execute("CREATE TABLE orders AS SELECT * FROM records")
    elif ext in ("arrow", "ipc", "feather"):
        table = pa.Table.from_pandas(frame, preserve_index=False)
        if ext == "feather":
            feather.write_feather(table, path, version=2)
        else:
            writer = pa.ipc.new_file if ext == "arrow" else pa.ipc.new_stream
            with writer(str(path), table.schema) as w:
                w.write_table(table)
    else:
        raise ValueError(f"Missing producer for {ext}")


def check_one(frame, ext, large):
    with tempfile.TemporaryDirectory(prefix="dw-check-") as tmp:
        path = Path(tmp) / ("records.csv.gz" if ext == "gz" else "records." + ext)
        create(path, frame)
        n = path.stat().st_size
        if large:
            assert n > 50 * 1024**2, (ext, n)
        actual = read_path(path)
        assert frame.equals(actual), (ext, actual.shape)
        r = inspect(actual)
        assert r.rows == len(frame) and r.flagged == 2
        assert r.counts["Missing values"] == 1 and r.counts["Duplicate rows"] == 1
        if not large:
            fixed = repair(actual, r, Plan(deduplicate=True, defaults={"city": "Unknown"}))
            assert len(fixed.frame) == len(frame) - 1 and fixed.report.flagged == 0
            assert actual.equals(frame)
        return {
            "extension": ext,
            "bytes": n,
            "rows": r.rows,
            "columns": r.columns,
            "all_cells_equal": True,
            "missing": 1,
            "duplicates": 1,
        }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--large", action="store_true")
    ap.add_argument("--only", nargs="+", choices=SUPPORTED)
    args = ap.parse_args()
    frame = make_data(args.large)
    failures = []
    for ext in args.only or SUPPORTED:
        try:
            print(json.dumps(check_one(frame, ext, args.large)), flush=True)
        except Exception as exc:  # noqa: BLE001 - collect every format failure before failing the run
            print("FAILED", ext, type(exc).__name__, str(exc)[:120], flush=True)
            failures.append(ext)
        gc.collect()
    if failures:
        raise SystemExit(f"Checks failed for {failures}")


if __name__ == "__main__":
    main()
