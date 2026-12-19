"""Tests create inputs in memory or an isolated pytest directory."""

import gzip
import io
import json
import sqlite3
from decimal import Decimal
from zipfile import ZipFile

import bson
import duckdb
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import xlwt
from pyarrow import feather

from datawash.__main__ import main
from datawash.engine import inspect
from datawash.export import bundle, csv_bytes, xlsx_bytes
from datawash.files import read_schema
from datawash.repair import Plan, repair
from datawash.sources import choices, read_source
from datawash.view import html_report


def check(df):
    r = inspect(df)
    assert df.index[0] == 1 and len(df) == 2
    assert df.iloc[0, 0] == "001" and df.iloc[0, 1] == "સુરત"
    assert r.counts["Missing values"] == 1
    p = repair(df, r, Plan(defaults={"city": "Unknown"}))
    assert p.report.counts["Missing values"] == 0
    with ZipFile(io.BytesIO(bundle("inspection", r, p))) as z:
        assert not z.testzip()
        assert json.loads(z.read("after/summary.json"))["metrics"]["Missing values"] == 0
        assert read_source(z.read("cleaned.csv"), "clean.csv").at[2, "city"] == "Unknown"


@pytest.mark.parametrize("ext,sep", [("csv", ","), ("tsv", "\t"), ("txt", "|"), ("csv", ";")])
def test_delimiters(ext, sep):
    raw = f"id{sep}city\n001{sep}સુરત\n002{sep}\n".encode("utf-16")
    check(read_source(raw, "tmp." + ext))


@pytest.mark.parametrize("ext", ["xlsx", "xlsm", "xls"])
def test_excel(ext):
    buf = io.BytesIO()
    if ext == "xls":
        wb = xlwt.Workbook()
        wb.add_sheet("Other")
        ws = wb.add_sheet("Data")
        for i, row in enumerate([["id", "city"], ["001", "સુરત"], ["002", ""]]):
            for j, v in enumerate(row):
                ws.write(i, j, v)
        wb.save(buf)
    else:
        wb = openpyxl.Workbook()
        wb.active.title = "Other"
        ws = wb.create_sheet("Data")
        ws.append(["id", "city"])
        ws.append(["001", "સુરત"])
        ws.append(["002", None])
        wb.save(buf)
    name = "input." + ext
    assert choices(buf.getvalue(), name) == ["Other", "Data"]
    check(read_source(buf.getvalue(), name, "Data"))


@pytest.mark.parametrize("ext", ["json", "jsonl", "ndjson", "json.gz", "bson", "bson.gz"])
def test_documents(ext):
    docs = [
        {"id": "001", "city": "સુરત", "dept": {"code": "xx"}, "tags": [1, 2]},
        {"id": "002", "city": None, "dept": {"code": "yy"}, "tags": []},
    ]
    if ext.startswith("bson"):
        data = b"".join(bson.encode(v) for v in docs)
    elif ext in ("jsonl", "ndjson"):
        data = "\n".join(map(json.dumps, docs)).encode()
    else:
        data = json.dumps(docs).encode()
    if ext.endswith(".gz"):
        data = gzip.compress(data)
    df = read_source(data, "x." + ext)
    assert df.at[1, "dept.code"] == "xx" and df.at[1, "tags"] == "[1,2]"
    check(df)


def test_mongo_extended_and_decimal():
    d = read_source(
        b'{"id":{"$oid":"507f191e810c19729de860ea"},"x":{"$numberDecimal":"1.2300"},"posted":{"$date":"2026-12-01T00:00:00Z"}}',
        "m.json",
    )
    assert d.at[1, "id"] == "507f191e810c19729de860ea"
    assert d.at[1, "x"] == "1.2300" and "2026-12-01" in d.at[1, "posted"]


def test_json_duplicate_keys_rejected():
    with pytest.raises(ValueError):
        read_source(b'[{"a":1,"a":2}]', "d.json")


def test_flatten_without_collision():
    d = read_source(b'[{"a.b":12,"a":{"b":34}},{"c":56}]', "d.json")
    assert d.at[1, r"a\.b"] == "12" and d.at[1, "a.b"] == "34"
    assert d.at[2, "a.b"] == ""


@pytest.mark.parametrize("ext", ["parquet", "feather", "ipc", "arrow"])
def test_columnar(ext):
    t = pa.table({"id": ["001", "002"], "city": ["સુરત", None], "n": [Decimal("1.20"), Decimal("2.40")]})
    buf = io.BytesIO()
    if ext == "parquet":
        pq.write_table(t, buf)
    elif ext == "feather":
        feather.write_feather(t, buf)
    else:
        with pa.ipc.new_stream(buf, t.schema) as writer:
            writer.write_table(t)
    d = read_source(buf.getvalue(), "t." + ext)
    assert d.at[1, "n"] == "1.20"
    check(d)


@pytest.mark.parametrize("ext", ["db", "db3", "sqlite", "sqlite3", "duckdb"])
def test_local_db(tmp_path, ext):
    path = tmp_path / ("input." + ext)
    conn = duckdb.connect(str(path)) if ext == "duckdb" else sqlite3.connect(path)
    conn.execute('CREATE TABLE "order detail" (id TEXT,city TEXT)')
    conn.execute("INSERT INTO \"order detail\" VALUES ('001','સુરત'),('002',NULL)")
    conn.execute("CREATE TABLE extra (n INT)")
    conn.execute("CREATE VIEW v AS SELECT * FROM extra")
    conn.commit()
    conn.close()
    data = path.read_bytes()
    catalog = choices(data, path.name)
    assert len(catalog) == 2
    check(read_source(data, path.name, next(x for x in catalog if "order detail" in x)))
    assert path.read_bytes() == data
    with pytest.raises(ValueError):
        read_source(data, path.name, "v")


@pytest.mark.parametrize("bad", [b"", b"id,ID\n1,2\n", b"a,b\n1,2,3\n", b",x\n1,2\n", b"k\n", b"\x00"])
def test_bad_csv(bad):
    with pytest.raises(ValueError):
        read_source(bad, "d.csv")


@pytest.mark.parametrize("bad", [b'{"a":"text","a":"number"}', b"{}", b'{"a":"invalid"}', b"[]"])
def test_bad_schema(bad):
    with pytest.raises(ValueError):
        read_schema(bad)


def test_formula_preservation_and_html():
    df = read_source(b"<script>,price\n=1+1,-20\n@name,+1e3\n007,-1234", "test.csv")
    text = csv_bytes(df).decode("utf-8-sig")
    assert "'=1+1,-20" in text and "'@name,+1e3" in text
    book = openpyxl.load_workbook(io.BytesIO(xlsx_bytes(df)))
    assert book.active["A2"].data_type == "s" and book.active["A4"].value == "007"
    book.close()
    report = html_report("<script>bad</script>", inspect(df))
    assert "<script>" not in report and "&lt;script&gt;" in report


def test_cli(tmp_path):
    path = tmp_path / "input.csv"
    path.write_bytes(b"id,qty\n001,2\n001,2\n")
    out = tmp_path / "report.zip"
    assert main([str(path), "--basic-clean", "--min-score", "90", "--out", str(out)]) == 2
    assert main([str(path), "--out", str(out)]) == 1
    assert main([str(path), "--out", str(tmp_path / "ok.zip")]) == 0


def test_timezone():
    d = read_source(b"created\n2026-11-10T12:11:10.123456+05:30\n2026-10-02T10:01:00Z", "t.csv")
    assert inspect(d).counts["Invalid dates"] == 0
