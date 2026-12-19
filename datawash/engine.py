"""Pure inspection engine shared by Streamlit and the CLI."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import duckdb
import numpy as np
import pandas as pd
import pandera.pandas as pa
from sklearn.ensemble import IsolationForest

from .files import TYPES, validate_names

CATEGORIES = (
    "Missing values",
    "Duplicate rows",
    "Invalid dates",
    "Type errors",
    "Outliers",
    "Key conflicts",
)
ISSUE_COLS = ["Record", "Column", "Check", "Value", "Suggestion"]
DRIFT_COLS = ["Column", "Change", "Expected", "Observed", "Suggestion"]
METHODS = ("IQR", "IQR + Isolation Forest", "Off")


@dataclass(frozen=True)
class Settings:
    day_first: bool = True
    method: str = "IQR"
    fence: float = 1.5
    keys: tuple[str, ...] = ()
    nulls: tuple[str, ...] = ()
    skip_outliers: tuple[str, ...] = ()


@dataclass
class Report:
    rows: int
    columns: int
    rules: dict
    reference: bool
    settings: Settings
    profile: pd.DataFrame
    issues: pd.DataFrame
    drift: pd.DataFrame
    flagged: int
    score: float
    bounds: dict = field(default_factory=dict)

    @property
    def counts(self):
        return {
            k: int(v)
            for k, v in self.issues["Check"].value_counts().reindex(CATEGORIES, fill_value=0).items()
        }

    def metrics(self):
        return {
            "Quality score": self.score,
            "Total records": self.rows,
            "Flagged records": self.flagged,
            **self.counts,
            "Schema changes": len(self.drift) if self.reference else None,
        }


def blanks(s, cfg):
    return (
        s.eq("") | s.str.casefold().isin([v.strip().casefold() for v in cfg.nulls])
        if cfg.nulls
        else s.eq("")
    )


def parse_date(s: pd.Series, day_first=True, timestamp=False):
    """Accept unambiguous ISO first, then the user's chosen local convention."""
    formats = ["%Y-%m-%d", "%Y/%m/%d"]
    formats += ["%d/%m/%Y", "%d-%m-%Y"] if day_first else ["%m/%d/%Y", "%m-%d-%Y"]
    if timestamp:
        formats = [
            fmt + suffix for fmt in formats for suffix in (" %H:%M:%S", "T%H:%M:%S", " %H:%M", "T%H:%M")
        ]
    result = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    if timestamp:
        mask = s.str.fullmatch(
            r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:?\d{2})?"
        )
        if mask.any():
            result.loc[mask] = pd.to_datetime(
                s[mask], format="ISO8601", errors="coerce", utc=True
            ).dt.tz_localize(None)
    for fmt in formats:
        left = result.isna()
        if not left.any():
            break
        result.loc[left] = pd.to_datetime(s[left], format=fmt, errors="coerce")
    return result


def valid(s, kind, cfg):
    if kind == "integer":
        return s.str.fullmatch(r"[+-]?[0-9]+")
    if kind == "number":
        values = pd.to_numeric(s, errors="coerce")
        return values.notna() & np.isfinite(values)
    if kind in ("date", "datetime"):
        return parse_date(s, cfg.day_first, kind == "datetime").notna()
    if kind == "boolean":
        return s.str.casefold().isin(["true", "false", "yes", "no", "0", "1"])
    if kind == "email":
        return s.str.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+")
    return pd.Series(True, index=s.index)


def failures(s, kind, cfg):
    """Pandera returns source indices, including non-contiguous indices after a repair."""
    mask = pd.Series(False, index=s.index)
    if kind == "text" or s.empty:
        return mask
    schema = pa.SeriesSchema(checks=pa.Check(lambda x: valid(x, kind, cfg), name=f"valid_{kind}"))
    for start in range(0, len(s), 20000):
        try:
            schema.validate(s.iloc[start : start + 20000], lazy=True)
        except pa.errors.SchemaErrors as exc:
            bad = exc.failure_cases["index"]
            if bad.isna().any():
                raise
            mask.loc[bad.astype(int).tolist()] = True
    return mask


def identifier(name):
    return bool(
        re.search(
            r"(^|[^a-z0-9])(id|key|sku|pin|zip|zipcode|pincode|phone|mobile|code|account|postcode)($|[^a-z0-9])",
            name.casefold(),
        )
    )


def infer_type(name, values, cfg):
    """Sample evenly across a file. Conservative defaults keep identifiers intact."""
    if values.empty or identifier(name):
        return "text"
    s = values.iloc[np.linspace(0, len(values) - 1, min(len(values), 3000), dtype=int)]
    if "email" in name.casefold() or s.str.contains("@", regex=False).mean() >= 0.80:
        return "email"
    if s.str.match(r"^\d{1,4}[-/]\d{1,2}[-/]\d{1,4}").mean() >= 0.65:
        if s.str.contains(r"[ T]\d+:\d+").mean() >= 0.65:
            return "datetime"
        return "date"
    if re.search(r"(^|[\W_])date($|[\W_])", name.casefold()):
        return "date"
    if s.str.match(r"^0[0-9]+$").any():
        return "text"
    if (
        valid(s, "integer", cfg).mean() >= 0.90
        and not (valid(s, "number", cfg) & s.str.contains(r"[.eE]")).any()
    ):
        return "integer"
    if valid(s, "number", cfg).mean() >= 0.80:
        return "number"
    if valid(s, "boolean", cfg).mean() >= 0.9:
        return "boolean"
    return "text"


def infer_schema(df, cfg=Settings()):
    result = {}
    for col in df:
        s = df[col].str.strip()
        result[col] = infer_type(col, s[~blanks(s, cfg)], cfg)
    return result


def duplicates(df, cfg):
    """No uploaded identifiers are interpolated into SQL."""
    renamed = df.copy(deep=False)
    renamed.columns = [f"v{i}" for i in range(len(df.columns))]
    renamed = renamed.assign(record_no=df.index)
    params = {"threads": "2", "enable_external_access": "false"}
    with duckdb.connect(":memory:", config=params) as db:
        db.register("incoming", renamed)
        cols = ", ".join(renamed.columns[:-1])
        duplicate_ids = db.execute(f"""
            SELECT record_no FROM incoming
            QUALIFY row_number() OVER (PARTITION BY {cols} ORDER BY record_no) > 1
            ORDER BY record_no
        """).fetchnumpy()["record_no"]
    conflict_ids = []
    if cfg.keys:
        unique = df.drop(index=duplicate_ids)
        keys = unique[list(cfg.keys)].apply(lambda x: x.str.strip())
        complete = ~keys.apply(lambda x: blanks(x, cfg)).any(axis=1)
        conflict_ids = keys.index[complete & keys.duplicated(keep=False)].tolist()
    return duplicate_ids, conflict_ids


def outliers(s, cfg):
    if len(s) < 8 or cfg.method == "Off":
        return [], None
    nums = pd.to_numeric(s, errors="coerce").astype(float)
    nums = nums[np.isfinite(nums)]
    if len(nums) < 8 or nums.nunique() < 2:
        return [], None
    q1, q3 = np.percentile(nums, [25, 75])
    iqr = q3 - q1
    if not np.isfinite(iqr) or iqr == 0:
        return [], None
    lo, hi = q1 - cfg.fence * iqr, q3 + cfg.fence * iqr
    if not np.isfinite([lo, hi]).all():
        return [], None
    outside = (nums < lo) | (nums > hi)
    if cfg.method == METHODS[1] and outside.any():
        model = IsolationForest(n_estimators=80, random_state=42, contamination="auto", n_jobs=1)
        matrix = nums.to_numpy().reshape(-1, 1)
        scale = max(1.0, float(np.max(np.abs(matrix))))
        model.fit(matrix / scale)
        outside.loc[outside] = model.predict(matrix[outside] / scale) == -1
    return nums.index[outside].tolist(), (float(lo), float(hi))


def rename_hint(expected, extras):
    """Hints require user confirmation. Names are never changed during inspection."""

    def normalize(name):
        return re.sub(r"[\W_]+", "", name.casefold())

    name = normalize(expected)
    choices = [(SequenceMatcher(None, name, normalize(c)).ratio(), c) for c in extras]
    ratio, candidate = max(choices, default=(0, ""))
    if ratio >= 0.60 and name:
        return f"Possible rename from {candidate}. Confirm in Clean & compare."
    return "Restore the field or map a renamed column."


def inspect(df: pd.DataFrame, schema=None, cfg=Settings(), *, compare_schema=True) -> Report:
    if df.empty or not df.index.is_unique:
        raise ValueError("Inspections need records with distinct source IDs.")
    validate_names(list(df.columns))
    if schema is not None:
        validate_names(list(schema))
        if any(t not in TYPES for t in schema.values()):
            raise ValueError("Invalid schema type.")
    if (
        cfg.method not in METHODS
        or not (0.1 <= cfg.fence <= 10)
        or not set(cfg.keys).issubset(df.columns)
    ):
        raise ValueError("Invalid outlier settings or duplicate key columns.")
    rules = dict(schema) if schema is not None else infer_schema(df, cfg)
    profile, drift, bounds, chunks = [], [], {}, []

    def add(ids, col, category, suggestion):
        if not len(ids):
            return
        val = df.loc[ids, col].to_numpy() if col is not None else "—"
        chunks.append(
            pd.DataFrame(
                {
                    "Record": ids,
                    "Column": col if col is not None else "—",
                    "Check": category,
                    "Value": val,
                    "Suggestion": suggestion,
                }
            )
        )

    dup, conflicts = duplicates(df, cfg)
    add(dup, None, CATEGORIES[1], "Keep the first exact copy.")
    add(conflicts, None, CATEGORIES[5], "Check shared keys against the source. Values differ.")
    extras = [c for c in df if c not in rules]
    for col in rules:
        if col not in df:
            drift.append([col, "Missing", rules[col], "—", rename_hint(col, extras)])
    for col in df:
        raw = df[col]
        s = raw.str.strip()
        missing = blanks(s, cfg)
        present = s[~missing]
        observed = infer_type(col, present, cfg)
        expected = rules.get(col, observed)
        bad = failures(present, expected, cfg)
        if len(present) and bad.mean() >= 0.2:
            # A header such as order_date can hide a wholesale switch to a number.
            observed = infer_type("", present, cfg)
        if col not in rules:
            drift.append([col, "Unexpected", "—", observed, "Check for a rename or update the schema."])
        elif len(present) and bad.mean() >= 0.2 and observed != expected:
            drift.append(
                [col, "Type shift", expected, observed, "Check the source format or change the rule."]
            )
        invalid = bad[bad].index
        out = []
        if expected in ("integer", "number") and col not in cfg.skip_outliers and not identifier(col):
            out, fence = outliers(present[~bad], cfg)
            if fence:
                bounds[col] = fence
        add(
            missing[missing].index,
            col,
            CATEGORIES[0],
            "Confirm the value or review median filling."
            if expected in ("integer", "number")
            else "Restore from the source or apply an approved default.",
        )
        add(
            invalid,
            col,
            CATEGORIES[2] if expected in ("date", "datetime") else CATEGORIES[3],
            f"Check against the source. Expected {expected}.",
        )
        if out:
            lo, hi = bounds[col]
            add(out, col, CATEGORIES[4], f"Verify against the source. IQR range {lo:,.4g} to {hi:,.4g}.")
        errors = int(missing.sum()) + len(invalid) + len(out)
        profile.append(
            [
                col,
                expected,
                observed if len(present) else "unknown",
                int(missing.sum()),
                len(invalid),
                len(out),
                int(present.nunique()),
                errors,
                round(100 * (1 - errors / len(df)), 2),
            ]
        )
    profile = pd.DataFrame(
        profile,
        columns=[
            "Column",
            "Rule",
            "Observed",
            "Missing",
            "Invalid",
            "Outliers",
            "Distinct",
            "Flags",
            "Health %",
        ],
    )
    issues = pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame(columns=ISSUE_COLS)
    has_reference = schema is not None and compare_schema
    drift = pd.DataFrame(drift if has_reference else [], columns=DRIFT_COLS)
    flagged = int(issues.Record.nunique())
    denominator = len(set(df.columns) | set(rules))
    score = round(100 * (1 - flagged / len(df)) * (1 - 0.20 * len(drift) / denominator), 2)
    return Report(
        len(df),
        len(df.columns),
        rules,
        has_reference,
        cfg,
        profile,
        issues,
        drift,
        flagged,
        score,
        bounds,
    )
