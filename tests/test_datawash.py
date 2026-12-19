"""Only disposable fixtures. No files, services or credentials required."""

import gzip
import io
from zipfile import ZipFile

import pandas as pd
import pytest

from datawash.downloads import FORMATS, table_bytes
from datawash.engine import inspect
from datawash.records import rows_frame
from datawash.sources import archive_members, choices, read_source
from datawash.view import html_report


@pytest.mark.parametrize("fmt", FORMATS)
def test_download_roundtrip(fmt):
    # Longer than a single INSERT batch, with realistic punctuation and text identifiers.
    frame = rows_frame(
        ["Account", 'Name "user"]', "Price", "Notes"],
        (
            [f"{i:06d}", "O'Brien, दिल्ली", "17.90", "hello\nC:\\file\\test" if i % 2 else ""]
            for i in range(505)
        ),
    )
    copy = frame.copy(deep=True)
    raw = table_bytes(frame, fmt)
    restored = read_source(raw, "datawash." + FORMATS[fmt].suffix)
    pd.testing.assert_frame_equal(copy, frame)
    pd.testing.assert_frame_equal(frame, restored)


def test_returns_insert_list_with_comments():
    text = """CREATE TABLE [dbo].[Returns] (
       [Order ID] NVARCHAR(40), /* key, from orders */
       [Returned] NVARCHAR(10), -- optional
       [Reason] VARCHAR(40),
    )
    GO
    INSERT [dbo].[Returns] (
      [Order ID], /* source, flag */ [Returned], [Reason])
    VALUES (N'CA-2022-017', /* note */ N'Yes', N'O''Brien, (customer)')
    GO"""
    data = text.encode("utf-16")
    assert choices(data, "returns_inserts.sql") == ["dbo.Returns"]
    frame = read_source(data, "returns_inserts.sql")
    assert frame.iloc[0].tolist() == ["CA-2022-017", "Yes", "O'Brien, (customer)"]


def test_external_insert_without_create():
    raw = b"INSERT INTO returns VALUES (1, 'Yes'), (2, 'No');"
    frame = read_source(raw, "t.mysql")
    assert frame.columns.tolist() == ["column_1", "column_2"]
    assert frame.at[2, "column_2"] == "No"


def test_quoted_schema_and_date_literal():
    text = b"CREATE TABLE t('account number' text, 'day' date); INSERT INTO t VALUES ('001', DATE '2026-12-01');"
    frame = read_source(text, "backup.dump")
    assert frame.at[1, "account number"] == "001" and frame.at[1, "day"] == "2026-12-01"


def test_native_backup_requires_restore():
    with pytest.raises(ValueError, match="Restore"):
        choices(b"PGDMP\x00\x02", "native.dump")


def archive(pairs):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        for name, value in pairs:
            z.writestr(name, value)
    return buf.getvalue()


def test_zip_table_and_sheet_picker():
    raw = archive(
        [
            ("folder/a.csv", b"k\n01\n02"),
            ("../bad.csv", b"not used"),
            (
                "folder/data.sql.gz",
                gzip.compress(b"INSERT INTO t(k) VALUES ('003'); INSERT INTO y(k) VALUES ('004');"),
            ),
            ("__MACOSX/._a.csv", b"invalid"),
            ("README.md", b"note"),
        ]
    )
    assert archive_members(raw) == ["folder/a.csv", "folder/data.sql.gz"]
    assert choices(raw, "exports.zip", member="folder/data.sql.gz") == ["t", "y"]
    assert read_source(raw, "exports.zip", "y", member="folder/data.sql.gz").at[1, "k"] == "004"
    assert read_source(raw, "exports.zip", member="folder/a.csv").at[2, "k"] == "02"
    with pytest.raises(ValueError, match="Choose one"):
        read_source(raw, "exports.zip", member="../bad.csv")
    with pytest.raises(ValueError, match="Choose one"):
        choices(raw, "exports.zip")


def test_zip_safety(monkeypatch):
    from datawash import resources

    with pytest.raises(ValueError):
        archive_members(b"invalid")
    with pytest.raises(ValueError):
        archive_members(archive([("other.zip", b"ignored")]))
    buf = io.BytesIO()
    with ZipFile(buf, "w", compression=8) as z:
        z.writestr("huge.csv", b"A" * 4000)
    monkeypatch.setattr(resources, "available", lambda: 512)
    with pytest.raises(ValueError, match="free RAM"):
        read_source(buf.getvalue(), "export.zip")


def test_all_records_and_footer():
    frame = rows_frame(
        ["code", "city"], ([str(i), "" if i % 3 == 0 else "Vadodara"] for i in range(1, 9995))
    )
    report = inspect(frame)
    assert len(frame) == 9994 and frame.at[9994, "code"] == "9994"
    assert len(report.issues) == 3331 and report.issues.iloc[-1].Record == 9993
    body = html_report("some <b>file</b>", report)
    assert "some &lt;b&gt;file&lt;/b&gt;" in body
    assert "Singh Rajdiwakar" in body and "mailto:rajdiwakar5982@gmail.com" in body
    for link in [
        "https://rajdiwakar.tech/",
        "https://github.com/Singh-Rajdiwakar",
        "https://www.linkedin.com/in/Singh-Rajdiwakar",
    ]:
        assert link in body


@pytest.mark.parametrize("fmt", ["MySQL", "SQL Server", "PostgreSQL"])
def test_sql_export_limits(fmt):
    with pytest.raises(ValueError):
        table_bytes(rows_frame(["K" * 130], [["test"]]), fmt)
    with pytest.raises(ValueError):
        table_bytes(rows_frame(["notes"], [["memo\nGO\nnext"]]), fmt)


def test_pg_sequence_and_bare_key_column():
    raw = b"""CREATE SEQUENCE public.autoid
      START WITH 1
      INCREMENT BY 1
      CACHE 1;
    CREATE TABLE Orders (key VARCHAR(12), item TEXT);
    INSERT INTO orders VALUES ('001','OK');
    """
    frame = read_source(raw, "download.pgsql")
    assert frame.at[1, "key"] == "001"


def test_cli_zip_selection(tmp_path):
    from datawash.__main__ import main

    path = tmp_path / "incoming.zip"
    path.write_bytes(archive([("t/a.csv", b"id,name\n1,X"), ("t/b.csv", b"k\n1\n2")]))
    assert main([str(path), "--list"]) == 0
    assert main([str(path), "--member", "t/a.csv", "--out", str(tmp_path / "report.zip")]) == 0
