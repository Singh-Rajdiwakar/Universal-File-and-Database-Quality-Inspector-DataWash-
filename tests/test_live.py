"""Offline connector safeguards. Deployment-specific live checks use the CLI."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from datawash import live
from datawash.__main__ import from_env
from datawash.live import Connection, SourceError, _odbc_value, _query, access


def test_start_empty():
    app = AppTest.from_file(
        str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=25
    ).run()
    assert not app.exception and "source" not in app.session_state
    (run,) = [button for button in app.button if button.label == "Run inspection"]
    assert run.disabled
    assert app.button(key="guide")
    assert not any("sample" in b.label.lower() for b in app.button)


def test_configuration_hides_credentials(monkeypatch):
    monkeypatch.setenv("DG_PASSWORD", "test-only-value")
    monkeypatch.setenv("DG_ENGINE", "SQL Server")
    c = from_env()
    assert c.port == 1433 and c.tls and "test-only-value" not in repr(c)


@pytest.mark.parametrize("engine", list(live.PORTS))
def test_transport_guard(engine):
    with pytest.raises(SourceError, match="TLS"):
        Connection(engine, "db.company.test", live.PORTS[engine], "db", "reader", tls=False).check()


@pytest.mark.parametrize(
    "engine,expected",
    [("SQL Server", "[a]]b]"), ("PostgreSQL", '"a]b"'), ("MySQL", chr(96) + "a]b" + chr(96))],
)
def test_identifiers(engine, expected):
    q = _query(engine, ("schema", "a]b"))
    assert expected in q and " LIMIT " not in q and " TOP " not in q and q.startswith("SELECT ")


def test_odbc_escaping():
    assert _odbc_value("x};abc") == "{x}};abc}"


def test_invalid_host():
    with pytest.raises(SourceError):
        Connection("MySQL", "bad;host", 3306, "db", "user").check()


def test_redacts_driver_exception(monkeypatch):
    def fail(*args):
        raise RuntimeError("sensitive-detail")

    monkeypatch.setattr(live, "_session", fail)
    with pytest.raises(SourceError) as err:
        access(Connection("PostgreSQL", "localhost", 5432, "db", "user"))
    assert "sensitive-detail" not in str(err.value)
