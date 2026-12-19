"""Shared conversion of records from files and database cursors."""

from __future__ import annotations

import base64
import io
import json
import math
from datetime import date, datetime
from decimal import Decimal

import ijson
import pandas as pd
from bson import decode_iter, json_util
from bson.decimal128 import Decimal128

from .files import validate_names
from .resources import check_table_size, require_room


def as_text(v):
    if v is None:
        return ""
    if isinstance(v, (bytes, memoryview, bytearray)):
        return "base64:" + base64.b64encode(v).decode("ascii")
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, Decimal128):
        return str(v.to_decimal())
    if isinstance(v, (list, dict, tuple)):
        return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    if isinstance(v, float) and math.isnan(v):
        return ""
    return str(v)


def record(v):
    value = as_text(v)
    if "\x00" in value:
        raise ValueError("A cell contains a null byte.")
    return value


def rows_frame(names, rows):
    names = list(names)
    validate_names(names)
    out = []
    for i, row in enumerate(rows, 1):
        vals = [record(v) for v in row]
        if len(vals) != len(names):
            raise ValueError(f"Incorrect number of fields at record {i}.")
        check_table_size(i, len(names))
        out.append(vals)
    if not out:
        raise ValueError("This selection has no data rows.")
    return pd.DataFrame(out, columns=names, dtype=object, index=pd.RangeIndex(1, len(out) + 1))


def flatten(doc):
    """Use escaped path segments to distinguish 'a.b' from a nested b under a."""
    if not isinstance(doc, dict):
        raise ValueError("Expected an object per document.")  # noqa: TRY004
    result = {}
    stack = [(iter(doc.items()), "")]
    while stack:
        fields, prefix = stack[-1]
        field = next(fields, None)
        if field is None:
            stack.pop()
            continue
        raw, value = field
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("Document keys must be nonblank strings.")
        key = prefix + raw.replace("\\", "\\\\").replace(".", "\\.")
        if isinstance(value, dict) and value:
            stack.append((iter(value.items()), key + "."))
        else:
            result[key] = record(value)
    return result


def document_frame(docs):
    cols = {}
    rows = []
    for i, doc in enumerate(docs, 1):
        row = flatten(doc)
        cols.update(dict.fromkeys(row))
        check_table_size(i, len(cols))
        rows.append(row)
    if not rows or not cols:
        raise ValueError("No documents with fields were found.")
    validate_names(list(cols))
    require_room(len(cols) * len(rows) * 16)
    return pd.DataFrame(
        rows, columns=list(cols), index=pd.RangeIndex(1, len(rows) + 1), dtype=object
    ).fillna("")


class UniqueKeys(dict):
    def __setitem__(self, key, value):
        if key in self:
            self.duplicate = True
        super().__setitem__(key, value)


def _pairs(items):
    result = UniqueKeys()
    for k, v in items:
        result[k] = v
    return result


def _normalize_extended(obj):
    if isinstance(obj, UniqueKeys) and getattr(obj, "duplicate", False):
        raise ValueError("Repeated JSON key. Export distinct field names.")
    if isinstance(obj, list):
        return [_normalize_extended(v) for v in obj]
    if not isinstance(obj, dict):
        return obj
    if len(obj) == 1:
        key = next(iter(obj))
        if key in (
            "$oid",
            "$date",
            "$numberLong",
            "$numberInt",
            "$numberDecimal",
            "$numberDouble",
            "$binary",
        ):
            return json_util.loads(json.dumps(obj, default=str))
    return {k: _normalize_extended(v) for k, v in obj.items()}


def documents(data, ext, encoding):
    if ext == ".bson":
        return document_frame(decode_iter(data))
    text = data.decode(encoding).lstrip()
    if not text:
        raise ValueError("Document file is empty.")
    if ext in (".jsonl", ".ndjson"):
        docs = (
            json.loads(line, parse_float=Decimal, object_pairs_hook=_pairs)
            for line in io.StringIO(text)
            if line.strip()
        )
    else:
        if not text.startswith(("[", "{")):
            raise ValueError("Use a JSON array of objects, one object or JSON Lines.")
        # Mongoexport often writes newline-separated objects to a .json file.
        prefix = "item" if text.startswith("[") else ""
        docs = ijson.items(
            io.BytesIO(text.encode()), prefix, multiple_values=not prefix, map_type=UniqueKeys
        )
    return document_frame(_normalize_extended(d) for d in docs)
