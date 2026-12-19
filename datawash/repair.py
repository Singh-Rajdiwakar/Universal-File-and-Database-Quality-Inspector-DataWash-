"""Explicit repair plans. The source frame is never modified."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from statistics import median, median_low

import pandas as pd

from .engine import Report, blanks, duplicates, inspect, parse_date, valid
from .files import validate_names


@dataclass
class Plan:
    trim: bool = False
    dates: bool = False
    deduplicate: bool = False
    renames: dict[str, str] = field(default_factory=dict)
    medians: list[str] = field(default_factory=list)
    defaults: dict[str, str] = field(default_factory=dict)
    edits: list[tuple[int, str, str]] = field(default_factory=list)


@dataclass
class Preview:
    frame: pd.DataFrame
    report: Report
    log: pd.DataFrame
    plan: Plan


def repair(source: pd.DataFrame, baseline: Report, plan: Plan) -> Preview:
    data = source.copy(deep=True)
    cfg = baseline.settings
    types = dict(zip(baseline.profile["Column"], baseline.profile["Rule"]))
    cols = set(data)
    if not (set(plan.medians) | set(plan.defaults) | set(plan.renames)) <= cols:
        raise ValueError("A selected column no longer exists.")
    if set(plan.medians) & set(plan.defaults):
        raise ValueError("Choose only one filling method per column.")
    if any(
        old in baseline.rules or new not in baseline.rules or new in cols
        for old, new in plan.renames.items()
    ):
        raise ValueError("Map an unexpected column to a missing one.")
    validate_names([plan.renames.get(c, c) for c in data])
    for old, new in plan.renames.items():
        types[old] = baseline.rules[new]
    chunks = []

    def change(col, proposed, action):
        idx = proposed.index[proposed.ne(data.loc[proposed.index, col])]
        if not len(idx):
            return
        chunks.append(
            pd.DataFrame(
                {
                    "Record": idx,
                    "Column": col,
                    "Action": action,
                    "Before": data.loc[idx, col].to_numpy(),
                    "After": proposed.loc[idx].to_numpy(),
                }
            )
        )
        data.loc[idx, col] = proposed.loc[idx]

    for rec, col, value in plan.edits:
        if rec not in data.index or col not in data or not isinstance(value, str):
            raise ValueError("Invalid manual correction.")
        change(col, pd.Series([value], index=[rec]), "Manual edit")
    for col in data:
        if plan.trim:
            change(col, data[col].str.strip(), "Trim whitespace")
        if plan.dates and types[col] == "date":
            parsed = parse_date(data[col].str.strip(), cfg.day_first).dropna()
            change(col, parsed.dt.strftime("%Y-%m-%d"), "ISO date")
    if plan.deduplicate:
        ids, _ = duplicates(data, cfg)
        if len(ids):
            chunks.append(
                pd.DataFrame(
                    {
                        "Record": ids,
                        "Column": "—",
                        "Action": "Remove duplicate",
                        "Before": "Exact copy",
                        "After": "Removed",
                    }
                )
            )
            data = data.drop(index=ids)
    for col in [*plan.medians, *plan.defaults]:
        s = data[col].str.strip()
        missing = blanks(s, cfg)
        if not missing.any():
            continue
        kind = types[col]
        if col in plan.medians:
            if kind not in ("integer", "number"):
                raise ValueError(f"{col} is not numeric.")
            good = s[~missing & valid(s, kind, cfg)]
            if good.empty:
                raise ValueError(f"No valid values for the median of {col}.")
            try:
                nums = [Decimal(v) for v in good]
                value = str(median_low(nums) if kind == "integer" else median(nums))
            except InvalidOperation as exc:
                raise ValueError(f"Unable to calculate median for {col}.") from exc
            action = "Fill median"
        else:
            value = plan.defaults[col]
            action = "Fill default"
        test = pd.Series([value]).str.strip()
        if blanks(test, cfg).any() or not valid(test, kind, cfg).all():
            raise ValueError(f"Choose a non-missing {kind} value for {col}.")
        change(col, pd.Series(value, index=s.index[missing]), action)
    for old, new in plan.renames.items():
        chunks.append(
            pd.DataFrame(
                {"Record": [0], "Column": old, "Action": "Rename column", "Before": old, "After": new}
            )
        )
    data = data.rename(columns=plan.renames)
    cfg = replace(
        cfg,
        keys=tuple(plan.renames.get(c, c) for c in cfg.keys),
        skip_outliers=tuple(plan.renames.get(c, c) for c in cfg.skip_outliers),
    )
    after = inspect(data, baseline.rules, cfg, compare_schema=baseline.reference)
    log = (
        pd.concat(chunks, ignore_index=True)
        if chunks
        else pd.DataFrame(columns=["Record", "Column", "Action", "Before", "After"])
    )
    return Preview(data, after, log, plan)


def comparison(before, after):
    rows = []
    for k, v in before.metrics().items():
        a = after.metrics()[k]
        if v is not None:
            rows.append([k, v, a, round(a - v, 2)])
    return pd.DataFrame(rows, columns=["Metric", "Before", "After", "Change"])
