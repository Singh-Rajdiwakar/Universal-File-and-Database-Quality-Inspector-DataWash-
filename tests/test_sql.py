import gzip
import sqlite3

import pytest

from datawash.engine import inspect
from datawash.sources import choices, read_source


def test_mysql_quoted_multirow_column_order():
    sql = r"""-- MySQL dump
    /*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
    CREATE TABLE ~c~ (~key~ int NOT NULL, ~text~ varchar(100) DEFAULT NULL,
        ~price~ DECIMAL(10,2), PRIMARY KEY (~key~)) ENGINE=InnoDB;
    LOCK TABLES ~c~ WRITE;
    INSERT INTO ~c~ VALUES (1,'a; b, c (test)',1.00),(2,'O\'Brien',NULL);
    INSERT INTO ~c~ (~text~, ~key~, ~price~) VALUES ('abc',3,3.77);
    UNLOCK TABLES;
    """.replace("~", chr(96)).encode()
    d = read_source(sql, "t.sql")
    assert d["text"].tolist() == ["a; b, c (test)", "O'Brien", "abc"]
    assert d["price"].tolist() == ["1.00", "", "3.77"]


def test_real_sqlite_export():
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE records (k TEXT, v TEXT)")
        db.execute("INSERT INTO records VALUES (?,?)", ("001", "n'a, b; c"))
        data = "\n".join(db.iterdump()).encode()
    assert read_source(data, "x.sql").iloc[0].tolist() == ["001", "n'a, b; c"]


def test_pg_copy_nested_escapes_and_schema():
    sql = r"""\restrict test
SET client_encoding = 'UTF8';
SELECT pg_catalog.set_config('search_path', '', false);
CREATE TABLE public."order lines" (id TEXT, city TEXT);
COPY public."order lines" (id, city) FROM stdin;
001	હેલો
002	\N
003	a\tb\nc
\.
SELECT pg_catalog.setval('public.row_id_seq', 3, true);
\unrestrict test
""".encode()
    assert choices(sql, "a.psql") == ["public.order lines"]
    d = read_source(gzip.compress(sql), "a.sql.gz")
    assert d.city.tolist() == ["હેલો", "", "a\tb\nc"]
    assert inspect(d).counts["Missing values"] == 1


def test_sql_server_unicode_dates_and_go():
    text = """SET ANSI_NULLS ON
GO
INSERT [dbo].[order] ([code], [name], [day]) VALUES (N'001', N'नमस्ते', CAST(N'2026-05-02' AS Date))
INSERT [dbo].[order] ([code], [name], [day]) VALUES (N'002', N'O''Brien', NULL)
GO
"""
    d = read_source(text.encode("utf-16"), "d.sql", dialect="SQL Server")
    assert d.iloc[0].tolist() == ["001", "नमस्ते", "2026-05-02"]
    assert d.iloc[1].tolist() == ["002", "O'Brien", ""]


def test_treat_sql_as_text_only():
    text = b"DROP TABLE ignored; INSERT INTO t1(a) VALUES ('X'); INSERT INTO t2(a) VALUES ('Y');"
    assert choices(text, "x.sql") == ["t1", "t2"]
    assert read_source(text, "x.sql", "t2").at[1, "a"] == "Y"
    with pytest.raises(ValueError):
        read_source(text, "x.sql")


@pytest.mark.parametrize(
    "txt",
    [
        "INSERT INTO t(a) SELECT 1;",
        "INSERT INTO t(a) VALUES (NOW());",
        "INSERT INTO t(a) VALUES ('incomplete);",
        "INSERT INTO t VALUES (1,2), (3);",
        "INSERT INTO t(x,y) VALUES (1);",
        "COPY t(a) FROM '/path/to/file';",
        "COPY t(a) FROM stdin;\na\n",
        "INSERT INTO t(a) VALUES(1); DELETE FROM t;",
        "EXEC load_data;",
        "DROP TABLE t;",
    ],
)
def test_unsupported_queries_are_not_run(txt):
    with pytest.raises(ValueError):
        read_source(txt.encode(), "x.sql")


def test_database_backup_message():
    with pytest.raises(ValueError, match="Restore"):
        read_source(b"binary", "test.bak")


@pytest.mark.parametrize(
    "note", ["-- optional reason, (nullable)\n", "/* returns, including refunds */"]
)
def test_schema_comments_and_trailing_comma(note):
    sql = f"""CREATE TABLE returns (
        /* primary field */ id int, {note} "reason--code" text,
        -- table metadata
        PRIMARY KEY (id),
        );
        INSERT INTO returns VALUES (1, '/*same*/ -- text'), (2, NULL);""".encode()
    assert choices(sql, "returns_inserts.sql") == ["returns"]
    frame = read_source(sql, "returns_inserts.sql", "returns")
    assert list(frame.columns) == ["id", "reason--code"]
    assert frame.iloc[0].tolist() == ["1", "/*same*/ -- text"]
    assert frame.iloc[1].tolist() == ["2", ""]


def test_empty_middle_field_is_still_rejected():
    with pytest.raises(ValueError, match="Unsupported column definition"):
        choices(b"CREATE TABLE t(x int, /*oops*/, z text); INSERT INTO t VALUES(1,'ok');", "t.sql")
