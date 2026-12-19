"""Tabular and plain-text readers. Preserve strings, leading zeros and source lines."""

from __future__ import annotations

import csv
import io
import json
import sys
from datetime import date, datetime
from itertools import islice
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import openpyxl
import pandas as pd

from .resources import check_table_size, require_room

TYPES = ("text", "integer", "number", "date", "datetime", "boolean", "email")
TEXT_MODES = ("Auto", "Plain text", "Delimited table")

# Use the largest field the native csv reader supports on this interpreter.
native = sys.maxsize
while True:
    try:
        csv.field_size_limit(native)
        break
    except OverflowError:
        native //= 2


def validate_names(names):
    if not len(names):
        raise ValueError("Expected at least one column name.")
    seen = set()
    for name in names:
        if not isinstance(name, str) or not name.strip() or "\x00" in name:
            raise ValueError("Use nonblank column names without null bytes.")
        key = name.strip().casefold()
        if key in seen:
            raise ValueError(f"Duplicate header {name[:100]!r}. Rename it before inspecting.")
        seen.add(key)


def read_schema(data: bytes):
    def pairs(items):
        if len(dict(items)) != len(items):
            raise ValueError("Duplicate name in schema.")
        return dict(items)

    obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=pairs)
    if not isinstance(obj, dict) or any(v not in TYPES for v in obj.values()):
        raise ValueError("Use a JSON object mapping column names to DataWash types.")
    validate_names(list(obj))
    return obj


def _sheet_book(data):
    try:
        with ZipFile(io.BytesIO(data)) as z:
            # openpyxl streams worksheets, but builds a shared string pool in RAM.
            if any(item.flag_bits & 1 for item in z.infolist()):
                raise ValueError("Save a copy without workbook encryption.")
            require_room(
                sum(
                    item.file_size
                    for item in z.infolist()
                    if not item.filename.startswith("xl/worksheets/")
                )
            )
        return openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except (BadZipFile, OSError, KeyError) as e:
        raise ValueError(
            "This workbook could not be opened. Save it as an unencrypted .xlsx file."
        ) from e


def sheet_names(data):
    book = _sheet_book(data)
    try:
        return book.sheetnames
    finally:
        book.close()


def _string(value):
    if value is None:
        return ""
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        return value.date().isoformat()
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _table(rows, *, excel=False):
    header = next(rows, None)
    if not header:
        raise ValueError("Missing header. Put the column names in the first row.")
    names = [_string(v) for v in header]
    validate_names(names)
    width = len(names)
    records = []
    for i, record in enumerate(rows, 1):
        check_table_size(i, width)
        if not record:
            record = [""] * width
        if len(record) != width:
            raise ValueError(
                f"Record {i} has {len(record)} fields, expected {width}. Check the delimiter."
            )
        if any(isinstance(v, str) and "\x00" in v for v in record):
            raise ValueError("Unexpected null bytes. Check the input encoding.")
        records.append([_string(v) for v in record] if excel else record)
    if not records:
        raise ValueError("The file has column names but no data rows.")
    return pd.DataFrame(records, columns=names, dtype=object, index=pd.RangeIndex(1, len(records) + 1))


def _infer_separator(stream, plain_allowed):
    """Only recognize a TXT table when there is consistent positive evidence of a header."""
    first = stream.readline()
    candidates = [d for d in ("\t", "|", ";", ",") if d in first]
    ranked = []
    try:
        for d in candidates:
            stream.seek(0)
            try:
                rows = list(islice(csv.reader(stream, delimiter=d, strict=True), 32))
            except csv.Error:
                continue
            if not rows or len(rows[0]) < 2:
                continue
            width = len(rows[0])
            good = sum(len(r) == width for r in rows[1:] if r)
            rest = sum(bool(r) for r in rows[1:])
            if plain_allowed:
                if not good or good != rest:
                    continue
                try:
                    validate_names(rows[0])
                except ValueError:
                    continue
                # Avoid interpreting punctuation in a sentence as a field separator.
                if d in (",", ";") and any(
                    len(v.split()) > 6 or v.rstrip().endswith((".", "?", "!")) for v in rows[0]
                ):
                    continue
            ranked.append((good - (rest - good), width, -candidates.index(d), d))
    finally:
        stream.seek(0)
    return max(ranked)[-1] if ranked else None


def _plain(stream):
    lines = []
    last_ending = False
    for n, line in enumerate(stream, 1):
        check_table_size(n, 1)
        if "\x00" in line:
            raise ValueError("A null byte was found in the text. Check your encoding.")
        last_ending = line.endswith("\n")
        lines.append(line.removesuffix("\n"))
    if not lines:
        raise ValueError("The text file is empty.")
    df = pd.DataFrame({"Text": lines}, dtype=object, index=pd.RangeIndex(1, len(lines) + 1))
    df.attrs["plain_text"] = True
    df.attrs["trailing_newline"] = last_ending
    return df


def plain_bytes(frame):
    if not frame.attrs.get("plain_text") or frame.shape[1] != 1:
        raise ValueError("Select a plain text document.")
    values = frame.iloc[:, 0].tolist()
    if any("\n" in v or "\r" in v for v in values):
        raise ValueError("A value has embedded line breaks. Use CSV or JSON.")
    tail = "\n" if frame.attrs.get("trailing_newline") or (values and values[-1] == "") else ""
    return ("\n".join(values) + tail).encode("utf-8")


def read_text_stream(stream, ext, sep=None, text_mode="Auto"):
    if text_mode not in TEXT_MODES:
        raise ValueError("Choose a TXT layout.")
    if ext == ".txt" and text_mode == "Plain text":
        return _plain(stream)
    if not sep:
        if ext == ".tsv":
            sep = "\t"
        else:
            auto_text = ext == ".txt" and text_mode == "Auto"
            sep = _infer_separator(stream, auto_text)
            if not sep and auto_text:
                return _plain(stream)
    try:
        return _table(csv.reader(stream, delimiter=sep or ",", strict=True))
    except csv.Error as exc:
        raise ValueError(f"CSV parse error. {exc}") from exc


def read_table(data: bytes, name: str, sheet=None, sep=None, encoding="utf-8-sig", text_mode="Auto"):
    ext = Path(name).suffix.lower()
    if ext == ".xlsx":
        book = _sheet_book(data)
        try:
            if not book.sheetnames or sheet is not None and sheet not in book.sheetnames:
                raise ValueError("Select an existing worksheet.")
            ws = book[sheet or book.sheetnames[0]]
            return _table(ws.iter_rows(values_only=True), excel=True)
        finally:
            book.close()
    if ext not in (".csv", ".tsv", ".txt"):
        raise ValueError("Choose a CSV, TSV, TXT or XLSX file.")
    try:
        with io.TextIOWrapper(
            io.BytesIO(data), encoding=encoding, newline=None if ext == ".txt" else ""
        ) as f:
            return read_text_stream(f, ext, sep, text_mode)
    except UnicodeDecodeError as e:
        raise ValueError(
            "Cannot decode file. Choose a different text encoding in Import options."
        ) from e
