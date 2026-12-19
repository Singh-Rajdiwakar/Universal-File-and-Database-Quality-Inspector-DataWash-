"""Complete local table exports. The inspection model is a rectangular grid of strings."""

import io
import json
import re
import sqlite3
from dataclasses import dataclass

import pyarrow as pa
from bson import BSON
from pyarrow import parquet

from .export import csv_bytes, xlsx_bytes
from .files import validate_names


@dataclass(frozen=True)
class Format:
    suffix: str
    mime: str
    hint: str


SQL_TYPES = {"MySQL": "LONGTEXT", "PostgreSQL": "TEXT", "SQL Server": "NVARCHAR(MAX)"}
BINARY = "application/octet-stream"
FORMATS = {
    "CSV": Format(
        "csv", "text/csv", "UTF-8 with a header. Formula-like text gets a leading apostrophe."
    ),
    "Excel": Format(
        "xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "Text cells preserve leading zeros. Headers stay visible when scrolling.",
    ),
    **{
        k: Format(
            k.lower().replace(" ", "-") + ".sql",
            "application/sql",
            f"A CREATE TABLE script with {v} columns and literal INSERT rows for datawash_export.",
        )
        for k, v in SQL_TYPES.items()
    },
    "MongoDB JSON Lines": Format(
        "jsonl", "application/x-ndjson", "One flat document per line. All values are text."
    ),
    "MongoDB BSON": Format("bson", BINARY, "Individual BSON documents with flat keys and text values."),
    "SQLite": Format("sqlite", BINARY, "A portable database with one table named datawash_export."),
    "JSON": Format("json", "application/json", "An array of objects with text values."),
    "Parquet": Format("parquet", BINARY, "A compressed columnar file with UTF-8 text fields."),
}


def _quote(name, dialect):
    left, right = {"SQL Server": ("[", "]"), "MySQL": (chr(96), chr(96))}.get(dialect, ('"', '"'))
    return left + name.replace(right, right * 2) + right


def validate_export(frame, fmt):
    validate_names(frame.columns)
    if fmt == "Excel" and (
        len(frame) > 1048575 or len(frame.columns) > 16384 or any(len(c) > 32767 for c in frame)
    ):
        raise ValueError(
            "This table exceeds the capacity of a single Excel worksheet. Choose CSV or Parquet."
        )
    if fmt == "Excel" and any(frame[c].str.len().max() > 32767 for c in frame):
        raise ValueError("Excel allows 32,767 characters per cell. Choose another format.")
    for name in frame.columns:
        if fmt == "PostgreSQL" and len(name.encode()) > 63:
            raise ValueError(
                "PostgreSQL column names must fit in 63 UTF-8 bytes. Shorten the header first."
            )
        if fmt == "MySQL" and (
            len(name) > 64 or name.endswith(" ") or any(ord(c) > 65535 for c in name)
        ):
            raise ValueError("MySQL needs headers of up to 64 BMP characters without trailing spaces.")
        if fmt == "SQL Server" and len(name.encode("utf-16-le")) > 256:
            raise ValueError("SQL Server requires shorter identifiers. Shorten the header first.")
        if fmt in SQL_TYPES and re.search(r"[\x00-\x1f]", name):
            raise ValueError("Remove line breaks and control characters from SQL headers first.")
    if fmt == "MongoDB BSON":
        overhead = 5 + sum(7 + len(k.encode()) for k in frame)
        for row in frame.itertuples(index=False, name=None):
            if overhead + sum(len(v.encode()) for v in row) > 16 * 1024**2:
                raise ValueError("A BSON document exceeds 16 MiB. Choose JSON Lines.")
    if fmt in SQL_TYPES:
        for name in frame:
            if (
                frame[name]
                .str.contains(r"(?i)(?:\r|\n)[ \t]*(?:GO\b|:|\\|DELIMITER\b)", regex=True)
                .any()
            ):
                raise ValueError(
                    "A multiline value resembles a database client command. Use a data file instead."
                )


def _ddl(frame, dialect):
    kind = SQL_TYPES.get(dialect, "TEXT")
    fields = ",\n  ".join(_quote(c, dialect) + " " + kind for c in frame)
    return "CREATE TABLE datawash_export (\n  " + fields + "\n);"


def _sql(frame, dialect):
    def literal(value):
        if dialect == "MySQL":
            value = value.replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")
        return ("N" if dialect == "SQL Server" else "") + "'" + value.replace("'", "''") + "'"

    stream = io.BytesIO()
    if dialect == "SQL Server":
        stream.write(b"\xef\xbb\xbf")
    stream.write(("-- DataWash | " + dialect + " | UTF-8\n").encode())
    if dialect == "PostgreSQL":
        stream.write(b"SET standard_conforming_strings = on;\n")
    if dialect == "MySQL":
        stream.write(b"SET NAMES utf8mb4;\nSET SESSION sql_mode = 'STRICT_ALL_TABLES';\n")
    statement = _ddl(frame, dialect)
    if dialect == "MySQL":
        statement = statement[:-1] + " DEFAULT CHARSET=utf8mb4;"
    stream.write((statement + "\n").encode())
    for i, row in enumerate(frame.itertuples(index=False, name=None)):
        if i % 250 == 0:
            if i:
                stream.write(b";\n")
            stream.write(b"INSERT INTO datawash_export VALUES\n")
        else:
            stream.write(b",\n")
        stream.write(("(" + ", ".join(map(literal, row)) + ")").encode())
    stream.write(b";\n")
    return stream.getvalue()


def table_bytes(frame, fmt):
    validate_export(frame, fmt)
    if fmt == "CSV":
        return csv_bytes(frame)
    if fmt == "Excel":
        return xlsx_bytes(frame)
    if fmt in SQL_TYPES:
        return _sql(frame, fmt)
    if fmt == "SQLite":
        db = sqlite3.connect(":memory:")
        try:
            db.execute(_ddl(frame, fmt))
            slots = ",".join("?" for _ in frame)
            db.executemany(
                "INSERT INTO datawash_export VALUES (" + slots + ")",
                frame.itertuples(index=False, name=None),
            )
            db.commit()
            return db.serialize()
        finally:
            db.close()
    buf = io.BytesIO()
    if fmt == "Parquet":
        parquet.write_table(pa.Table.from_pandas(frame, preserve_index=False), buf)
        return buf.getvalue()
    if fmt not in {"MongoDB BSON", "MongoDB JSON Lines", "JSON"}:
        raise ValueError("Unsupported download format.")
    if fmt == "JSON":
        buf.write(b"[")
    for i, row in enumerate(frame.itertuples(index=False, name=None)):
        item = dict(zip(frame, row, strict=True))
        if fmt == "MongoDB BSON":
            doc = BSON.encode(item)
            if len(doc) > 16 * 1024**2:
                raise ValueError("A BSON document exceeds 16 MiB. Choose JSON Lines.")
            buf.write(doc)
        else:
            if i and fmt == "JSON":
                buf.write(b",")
            buf.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
    if fmt == "JSON":
        buf.write(b"]")
    return buf.getvalue()
