"""Exercise the no-port Windows flow with a stubbed ODBC driver."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from datawash import intake, live
from datawash.live import Connection, SourceError

LOCAL = Connection(
    "SQL Server",
    "localhost",
    None,
    "Practice",
    "",
    tls=False,
    integrated=True,
    local_instance="SQLEXPRESS04",
)


@pytest.mark.parametrize(
    "change",
    [
        {"host": "remote.example"},
        {"port": 1433},
        {"local_instance": "X;UID=broken"},
        {"local_instance": r"machine\SQLEXPRESS"},
        {"local_instance": ""},
        {"integrated": False},
        {"password": "placeholder"},
        {"engine": "MySQL"},
    ],
)
def test_local_guard(change):
    with pytest.raises(SourceError):
        replace(LOCAL, **change).check()


@pytest.mark.parametrize(
    "instance,addr",
    [
        ("SQLEXPRESS04", r"lpc:localhost\SQLEXPRESS04"),
        ("MSSQLSERVER", "lpc:localhost"),
        (None, "tcp:localhost,51532"),
    ],
)
def test_microsoft_odbc(monkeypatch, instance, addr):
    import pyodbc

    calls = []

    def open_test(dsn, **kwargs):
        calls.append(dsn)
        return SimpleNamespace(timeout=0)

    monkeypatch.setattr(live, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(pyodbc, "drivers", lambda: ["ODBC Driver 18 for SQL Server"])
    monkeypatch.setattr(pyodbc, "connect", open_test)
    conn = live._mssql(replace(LOCAL, local_instance=instance, port=None if instance else 51532))
    fields = dict(x.split("=", 1) for x in calls[0].split(";"))
    assert fields["SERVER"] == addr and fields["Trusted_Connection"] == "yes"
    assert fields["DATABASE"] == "{Practice}" and fields["ApplicationIntent"] == "ReadOnly"
    assert fields["Encrypt"] == "yes" and fields["TrustServerCertificate"] == "yes"
    assert "PWD" not in fields and "UID" not in fields and conn.timeout == 45


def test_local_form(monkeypatch):
    seen = []

    def catalog(c):
        c.check()
        seen.append(c)
        return [("dbo", "People")]

    monkeypatch.setattr(intake, "access", catalog)
    app = AppTest.from_string("from datawash.intake import _db\n_db()", default_timeout=20).run()
    app.selectbox(key="engine").set_value("SQL Server").run()
    app.radio(key="mssql_mode").set_value("This PC").run()
    assert not app.exception and not app.number_input
    assert [w.label for w in app.text_input] == ["Instance name", "Database"]
    app.text_input(key="mssql_instance").set_value("SQLEXPRESS04")
    app.text_input(key="mssql_local_db").set_value("Practice").run()
    app.button[0].click().run()
    assert not app.exception and seen == [LOCAL]
    assert app.selectbox[-1].label == "Table"
    app.text_input(key="mssql_instance").set_value("SQLEXPRESS05").run()
    assert len(app.selectbox) == 1
    app.radio(key="mssql_mode").set_value("TCP/IP").run()
    assert app.number_input[0].label == "Port"
