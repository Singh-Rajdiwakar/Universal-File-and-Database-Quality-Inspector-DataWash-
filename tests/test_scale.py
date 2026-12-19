"""Regression cases for resource-based imports and TXT layout selection."""

import base64
import gzip
import io
import json
from zipfile import ZipFile

import pytest

from datawash.engine import inspect
from datawash.files import plain_bytes, read_schema
from datawash.grid import matching_rows
from datawash.repair import Plan, repair
from datawash.resources import CHUNK
from datawash.sources import archive_members, read_path, read_source
from datawash.transfer import Upload, read_upload


@pytest.mark.parametrize("fmt", ["txt", "txt.gz", "zip"])
def test_long_document_and_blank_line(fmt):
    original = ("A sentence, with punctuation. " * 6000 + "\n\nThis is the last line.").encode()
    if fmt == "zip":
        file = io.BytesIO()
        with ZipFile(file, "w") as archive:
            archive.writestr("docs/file.txt", original)
        data = file.getvalue()
    elif fmt.endswith(".gz"):
        data = gzip.compress(original)
    else:
        data = original
    frame = read_source(data, "doc." + fmt)
    assert frame.shape == (3, 1) and frame.at[2, "Text"] == ""
    assert plain_bytes(frame) == original
    report = inspect(frame)
    assert report.issues.Record.tolist() == [2]
    clean = repair(frame, report, Plan(trim=True))
    assert plain_bytes(clean.frame).decode().splitlines()[0] == frame.at[1, "Text"].rstrip()


@pytest.mark.parametrize(
    "text",
    ["one", "a,b,c", "\n\n", "\tTitle  \n\nMore text\n", "રાજ\nदिल्ली\n", "A, B. Here, more.\n\nB."],
)
def test_txt_first_line_round_trip(text):
    d = read_source(text.encode(), "free.txt")
    assert plain_bytes(d) == text.encode()


def test_explicit_txt_and_delimiters():
    raw = b"id|city\n01|Surat\n02|Delhi\n"
    assert read_source(raw, "file.txt").at[2, "city"] == "Delhi"
    assert read_source(raw, "file.txt", text_mode="Plain text").at[1, "Text"] == "id|city"
    assert read_source(b"name\nAda\n", "file.txt", text_mode="Delimited table").at[1, "name"] == "Ada"
    assert read_source(b'a,b\n1,"x,y"\n', "quoted.txt").at[1, "b"] == "x,y"


@pytest.mark.parametrize("fmt", ["txt", "csv", "json", "sql"])
def test_very_wide_inputs(fmt):
    columns = [f"header_{n}" for n in range(2001)]
    vals = [str(n) for n in range(2001)]
    if fmt == "sql":
        raw = f"INSERT INTO report ({','.join(columns)}) VALUES ({','.join(vals)});"
    elif fmt == "json":
        raw = json.dumps([dict(zip(columns, vals, strict=True))])
    else:
        raw = ",".join(columns) + "\n" + ",".join(vals)
    df = read_source(raw.encode(), "wide." + fmt)
    assert df.shape == (1, 2001)
    assert df.at[1, "header_2000"] == "2000"


def test_large_csv_field_and_text_schema():
    name = "heading" * 60
    big = "ü" * 1_100_000
    raw = (name + "\n" + big).encode()
    assert read_source(raw, "doc.csv").at[1, name] == big
    assert (
        read_source(json.dumps([{"x": big}], ensure_ascii=False).encode(), "blob.json").at[1, "x"] == big
    )
    schema = {str(i) + "_" + "d" * 270: "text" for i in range(1100)}
    assert read_schema(json.dumps(schema).encode()) == schema


def test_many_zip_items():
    with io.BytesIO() as f:
        with ZipFile(f, "w") as z:
            for i in range(1010):
                z.writestr(str(i) + ".csv", b"id\n01")
        assert len(archive_members(f.getvalue())) == 1010


def test_upload_order_and_cleanup():
    content = b"a," + b"b" * 10 + b"\n1," + b"z" * (CHUNK + 17)
    f = Upload("foo.csv", len(content), "nonce")
    try:
        first = base64.b64encode(content[:CHUNK]).decode()
        f.append(0, first)
        with pytest.raises(ValueError):
            f.append(0, first)
        assert not f.ready
        with pytest.raises(ValueError):
            f.getvalue()
        f.append(CHUNK, base64.b64encode(content[CHUNK:]).decode())
        assert f.ready
        assert read_upload(f, None, {"encoding": "auto", "sep": None}).iloc[0, 1] == "z" * (CHUNK + 17)
        assert f.getvalue() == content
    finally:
        f.close()
    assert f.fp.closed


def test_large_view_global_filters(tmp_path):
    p = tmp_path / "records.csv"
    p.write_text("id,city\n" + "".join(f"{i},city{i}\n" for i in range(2400)))
    f = read_path(p)
    assert matching_rows(f, {2, 5}, "Flagged", "", None, False).tolist() == [2, 5]
    assert matching_rows(f, {2, 5}, "Clean", "CITY2399", None, False).tolist() == [2400]
    assert matching_rows(f, {}, "All", "", None, True)[0] == 2400


@pytest.mark.parametrize("ext", ["json", "jsonl", "ndjson", "bson"])
def test_deep_document_preserves_field_order(ext):
    from bson import BSON

    obj = {"code": "007"}
    for _ in range(64):
        obj = {"group": obj}
    doc = {"first": "α", **obj, "last": "β"}
    raw = BSON.encode(doc) if ext == "bson" else json.dumps(doc).encode()
    actual = read_source(raw, "deep." + ext)
    assert list(actual) == ["first", "group." * 64 + "code", "last"]
    assert actual.iloc[0].tolist() == ["α", "007", "β"]


def test_transfer_checks_current_disk_space(monkeypatch):
    from types import SimpleNamespace

    from datawash import transfer

    monkeypatch.setattr(transfer.shutil, "disk_usage", lambda _: SimpleNamespace(free=12))
    with pytest.raises(ValueError, match="temporary drive"):
        Upload("valid.csv", 13, "file")


def test_expansion_checks_available_memory(monkeypatch):
    from datawash import resources

    monkeypatch.setattr(resources, "available", lambda: 20)
    with pytest.raises(ValueError, match="free RAM"):
        resources.expand(io.BytesIO(b"x" * 30))
