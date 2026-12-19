"""DataWash importer. Text dumps are only parsed. No uploaded SQL is executed."""

from __future__ import annotations

import gzip
import io
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import duckdb
import pyarrow as arrow
import xlrd
from pyarrow import parquet

from .files import read_table, sheet_names, validate_names
from .records import documents, rows_frame
from .resources import expand, require_room
from .sqlfile import dump_tables, read_dump

BOOKS = {".xlsx", ".xlsm", ".xls"}
SQLITE = {".db", ".sqlite", ".sqlite3", ".db3"}
COLUMNAR = {".parquet", ".feather", ".arrow", ".ipc"}
DOCS = {".json", ".jsonl", ".ndjson", ".bson"}
SQL = {".sql", ".psql", ".mysql", ".pgsql", ".mssql", ".dump"}
SUPPORTED = sorted(
    v[1:]
    for v in BOOKS | SQLITE | COLUMNAR | DOCS | SQL | {".duckdb", ".csv", ".tsv", ".txt", ".gz", ".zip"}
)
DIALECTS = ("Auto", "PostgreSQL", "MySQL", "SQL Server", "SQLite")


def archive_members(data):
    """List eligible entries without extracting anything onto the local filesystem."""
    try:
        with ZipFile(io.BytesIO(data)) as z:
            names = {}
            for item in z.infolist():
                name = item.filename
                path = Path(name.replace(chr(92), "/"))
                if item.is_dir() or path.is_absolute() or ".." in path.parts or ":" in name:
                    continue
                if "__MACOSX" in path.parts or path.name.startswith((".", "~$")):
                    continue
                ext = Path(name[:-3] if name.lower().endswith(".gz") else name).suffix.lower()
                if ext[1:] not in SUPPORTED or ext in {".zip", ".gz"}:
                    continue
                if name in names:
                    raise ValueError("ZIP has duplicate filenames. Upload a single unambiguous file.")
                names[name] = None
            if not names:
                raise ValueError("No supported data files inside this ZIP.")
            return list(names)
    except BadZipFile as exc:
        raise ValueError("Invalid ZIP archive. Download a fresh copy.") from exc


def archive_file(data, member=None):
    names = archive_members(data)
    if member is None and len(names) == 1:
        member = names[0]
    if member not in names:
        raise ValueError("Choose one file inside the ZIP.")
    with ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo(member)
        if info.flag_bits & 1:
            raise ValueError("Choose an unencrypted ZIP member.")
        with z.open(info) as f:
            return expand(f, info.file_size), member


def unpack(data, name, member=None):
    if name.lower().endswith(".zip"):
        data, name = archive_file(data, member)
    if name.lower().endswith(".gz"):
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as z:
            data = expand(z)
        name = name[:-3]
    if not data:
        raise ValueError("Expected a nonempty data file.")
    ext = Path(name).suffix.lower()
    if ext[1:] not in SUPPORTED or ext in {".gz", ".zip"}:
        raise ValueError(
            "Unsupported file. Restore native backups in the original database and connect read-only."
        )
    return data, ext


def _book(data):
    return xlrd.open_workbook(file_contents=data, on_demand=True)


def _legacy(data, sheet):
    with _book(data) as book:
        ws = book.sheet_by_name(sheet)
        if ws.nrows < 2 or not ws.ncols:
            raise ValueError("Choose a sheet with headers and at least one record.")

        def convert(c):
            if c.ctype == xlrd.XL_CELL_DATE:
                dt = xlrd.xldate_as_datetime(c.value, book.datemode)
                return dt if dt.time().isoformat() != "00:00:00" else dt.date()
            if c.ctype == xlrd.XL_CELL_BOOLEAN:
                return bool(c.value)
            if c.ctype == xlrd.XL_CELL_ERROR:
                return xlrd.error_text_from_code.get(c.value, "#ERROR")
            if c.ctype == xlrd.XL_CELL_NUMBER and c.value.is_integer():
                return int(c.value)
            return c.value

        return rows_frame(
            [str(convert(c)) for c in ws.row(0)],
            ([convert(c) for c in ws.row(i)] for i in range(1, ws.nrows)),
        )


def _arrow(data, ext):
    src = arrow.BufferReader(data)
    if ext == ".parquet":
        reader = parquet.ParquetFile(src)
        names = reader.schema_arrow.names
        batches = reader.iter_batches(batch_size=2048, use_threads=False)
    else:
        try:
            reader = arrow.ipc.open_file(src)
            batches = (reader.get_batch(i) for i in range(reader.num_record_batches))
        except arrow.ArrowInvalid:
            src.seek(0)
            reader = arrow.ipc.open_stream(src)
            batches = iter(reader)
        names = reader.schema.names
    validate_names(names)

    def records():
        for batch in batches:
            require_room(batch.nbytes)
            for i in range(0, batch.num_rows, 2048):
                yield from zip(*(col.to_pylist() for col in batch.slice(i, 2048).columns), strict=True)

    return rows_frame(names, records())


def quote(s):
    return '"' + s.replace('"', '""') + '"'


@contextmanager
def _db(data, ext):
    # Only ordinary base tables are exposed. Always use an isolated copy.
    with TemporaryDirectory(prefix="dg-") as tmp:
        path = Path(tmp) / ("snapshot" + ext)
        path.write_bytes(data)
        if ext in SQLITE:
            if not data.startswith(b"SQLite format 3\x00"):
                raise ValueError("This file is not an unencrypted SQLite database.")
            if data[18:20] == b"\x02\x02":
                raise ValueError(
                    "SQLite WAL snapshot detected. Export a standalone copy with VACUUM INTO first."
                )
            conn = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
        else:
            conn = duckdb.connect(
                str(path),
                read_only=True,
                config={
                    "enable_external_access": "false",
                    "allow_unsigned_extensions": "false",
                    "autoinstall_known_extensions": "false",
                    "autoload_known_extensions": "false",
                    "threads": "2",
                },
            )
        try:
            if ext in SQLITE:
                conn.execute("PRAGMA trusted_schema=OFF")
                conn.execute("PRAGMA query_only=ON")
                names = {
                    r[0]: quote(r[0])
                    for r in conn.execute(
                        "SELECT name FROM pragma_table_list WHERE schema='main' AND type='table' "
                        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                    )
                }
            else:
                pairs = conn.execute(
                    "SELECT table_schema,table_name FROM information_schema.tables "
                    "WHERE table_type='BASE TABLE' ORDER BY 1,2"
                ).fetchall()
                names = {quote(a) + "." + quote(b): quote(a) + "." + quote(b) for a, b in pairs}
            if not names:
                raise ValueError("No readable base tables in this snapshot.")
            yield conn, names
        finally:
            conn.close()


def _names(data, ext, dialect, encoding):
    if ext in SQLITE | {".duckdb"}:
        with _db(data, ext) as (_, names):
            return list(names)
    if ext in SQL:
        return dump_tables(data, dialect, encoding)
    if ext in (".xlsx", ".xlsm"):
        return sheet_names(data)
    if ext == ".xls":
        with _book(data) as book:
            return book.sheet_names()
    return []


def _encoding(raw, encoding):
    if encoding != "auto":
        return encoding
    return "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"


def choices(data, name, dialect="Auto", encoding="auto", member=None):
    raw, ext = unpack(data, name, member)
    if ext == ".dump" and raw.startswith(b"PGDMP"):
        raise ValueError("PostgreSQL custom backup. Restore separately or export plain SQL text.")
    if ext == ".mysql" and dialect == "Auto":
        dialect = "MySQL"
    return _names(raw, ext, dialect, _encoding(raw, encoding))


def read_source(
    data, name, selection=None, sep=None, encoding="auto", dialect="Auto", member=None, text_mode="Auto"
):
    raw, ext = unpack(data, name, member)
    if ext == ".dump" and raw.startswith(b"PGDMP"):
        raise ValueError("PostgreSQL custom backup. Restore separately or export plain SQL text.")
    if ext == ".mysql" and dialect == "Auto":
        dialect = "MySQL"
    encoding = _encoding(raw, encoding)
    if ext in SQL:
        return read_dump(raw, selection, dialect, encoding)
    if ext in SQLITE | {".duckdb"}:
        with _db(raw, ext) as (conn, names):
            if selection is None and len(names) == 1:
                selection = next(iter(names))
            if selection not in names:
                raise ValueError("Choose a table from the file catalog.")
            cur = conn.execute(f"SELECT * FROM {names[selection]}")

            def iter_rows():
                while batch := cur.fetchmany(512):
                    yield from batch

            return rows_frame([c[0] for c in cur.description], iter_rows())
    if ext in BOOKS:
        if selection is None:
            names = _names(raw, ext, dialect, encoding)
            if not names:
                raise ValueError("This workbook contains no sheets.")
            selection = names[0]
        if ext == ".xls":
            return _legacy(raw, selection)
        return read_table(raw, "book.xlsx", selection)
    if ext in COLUMNAR:
        return _arrow(raw, ext)
    if ext in DOCS:
        return documents(raw, ext, encoding)
    return read_table(raw, "input" + ext, sep=sep, encoding=encoding, text_mode=text_mode)


def read_path(path, **kwargs):
    path = Path(path)
    if path.suffix.lower() in (".txt", ".csv", ".tsv"):
        from .files import read_text_stream

        with path.open("rb") as f:
            enc = _encoding(f.read(4), kwargs.get("encoding", "auto"))
        with path.open("r", encoding=enc, newline=None if path.suffix.lower() == ".txt" else "") as src:
            return read_text_stream(
                src, path.suffix.lower(), kwargs.get("sep"), kwargs.get("text_mode", "Auto")
            )
    require_room(path.stat().st_size)
    return read_source(path.read_bytes(), path.name, **kwargs)
