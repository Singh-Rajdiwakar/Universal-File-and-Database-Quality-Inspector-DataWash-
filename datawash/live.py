"""Short-lived connections exposing catalog listing and base-table reads only."""

from __future__ import annotations

import ipaddress
import re
import ssl
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field

from .records import document_frame, rows_frame

PORTS = {"PostgreSQL": 5432, "MySQL": 3306, "MariaDB": 3306, "SQL Server": 1433, "MongoDB": 27017}


class SourceError(ValueError):
    """A message suitable for display without driver details."""


@dataclass(frozen=True)
class Connection:
    engine: str
    host: str
    port: int | None
    database: str
    user: str
    password: str = field(default="", repr=False)
    tls: bool = True
    auth_source: str = "admin"
    integrated: bool = False
    srv: bool = False
    local_instance: str | None = None

    def check(self):
        if self.local_instance is not None:
            if (
                self.engine != "SQL Server"
                or self.host != "localhost"
                or self.port is not None
                or self.srv
                or not self.integrated
                or self.user
                or self.password
            ):
                raise SourceError("This PC requires a local SQL Server and Windows authentication.")
            if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_$]{0,15}", self.local_instance):
                raise SourceError(
                    "Enter only the instance name after the backslash, such as SQLEXPRESS. Use MSSQLSERVER for the default instance."
                )
            if not self.database.strip():
                raise SourceError("Enter the database name from SSMS.")
        elif (
            self.engine not in PORTS
            or not self.database.strip()
            or self.port is None
            or not 1 <= int(self.port) <= 65535
        ):
            raise SourceError("Select an engine and enter a database name and valid TCP port.")
        if not self.host or not re.fullmatch(r"[a-zA-Z0-9_.:-]+", self.host):
            raise SourceError("Use a database hostname or IP, without a connection string.")
        try:
            local = ipaddress.ip_address(self.host).is_loopback
        except ValueError:
            local = self.host.lower() == "localhost"
            if ":" in self.host:
                raise SourceError("Provide the TCP port in its own field.")
        if not self.tls and (not local or self.srv):
            raise SourceError("Verified TLS is required outside loopback.")
        if self.srv and self.engine != "MongoDB":
            raise SourceError("SRV applies only to MongoDB.")
        if self.integrated and self.engine != "SQL Server":
            raise SourceError("Integrated authentication is available only for SQL Server.")
        if not self.user and not self.integrated and (self.engine != "MongoDB" or self.password):
            raise SourceError("Enter a read-only username.")
        if any("\x00" in v for v in (self.user, self.password, self.database, self.auth_source)):
            raise SourceError("Unexpected null character in connection parameters.")


def _odbc_value(v):
    return "{" + v.replace("}", "}}") + "}"


def _mssql(c):
    import pyodbc

    c.check()
    if c.local_instance is not None and sys.platform != "win32":
        raise SourceError("Run DataWash on the Windows PC hosting SQL Server, or choose TCP/IP.")
    drivers = set(pyodbc.drivers())
    driver = next(
        (
            d
            for d in ["ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server", "FreeTDS"]
            if d in drivers
        ),
        None,
    )
    if not driver:
        raise SourceError("Install Microsoft ODBC Driver 18 for SQL Server, then reopen DataWash.")
    pairs = {"DRIVER": _odbc_value(driver)}
    if driver == "FreeTDS":
        if c.tls or c.integrated:
            raise SourceError("Use Microsoft ODBC Driver 18 for verified TLS or Windows authentication.")
        pairs.update(
            SERVER=c.host,
            PORT=str(c.port),
            TDS_Version="7.4",
            ClientCharset="UTF-8",
            Encryption="require",
        )
    else:
        host = f"[{c.host}]" if ":" in c.host else c.host
        if c.local_instance is not None:
            server = "lpc:localhost"
            if c.local_instance.upper() != "MSSQLSERVER":
                server += "\\" + c.local_instance
        else:
            server = "tcp:" + host + "," + str(c.port)
        pairs.update(
            SERVER=server,
            Encrypt="yes",
            TrustServerCertificate="no" if c.tls else "yes",
            ApplicationIntent="ReadOnly",
        )
    pairs["DATABASE"] = _odbc_value(c.database)
    if c.integrated:
        pairs["Trusted_Connection"] = "yes"
    else:
        pairs.update(UID=_odbc_value(c.user), PWD=_odbc_value(c.password))
    if driver == "FreeTDS":
        # Some FreeTDS versions treat braces as part of the password.
        for k, v in (("UID", c.user), ("PWD", c.password), ("DATABASE", c.database)):
            if any(x in v for x in ";{}\r\n") or v != v.strip():
                raise SourceError("Use Microsoft ODBC Driver 18 for these connection values.")
            pairs[k] = v
    try:
        conn = pyodbc.connect(
            ";".join(f"{k}={v}" for k, v in pairs.items()), timeout=10, autocommit=False
        )
    except pyodbc.Error as exc:
        if c.local_instance is None:
            raise
        state = exc.args[0] if exc.args else ""
        if state in ("28000", "42000"):
            raise SourceError(
                "Check the database name and your Windows account’s access in SSMS."
            ) from None
        raise SourceError(
            "Could not open the local instance. Check its name, database access, running service and Shared Memory protocol in SQL Server Configuration Manager."
        ) from None
    conn.timeout = 45
    return conn


@contextmanager
def _session(c):
    c.check()
    db = None
    try:
        if c.engine == "MongoDB":
            from pymongo import MongoClient

            opts = {
                "serverSelectionTimeoutMS": 10000,
                "connectTimeoutMS": 10000,
                "socketTimeoutMS": 45000,
                "tls": c.tls,
                "appname": "DataWash",
                "retryWrites": False,
                "maxPoolSize": 2,
            }
            if c.user:
                opts.update(username=c.user, password=c.password, authSource=c.auth_source or c.database)
            if c.srv:
                db = MongoClient("mongodb+srv://" + c.host + "/", **opts)
            else:
                db = MongoClient(host=c.host, port=c.port, directConnection=True, **opts)
        elif c.engine == "PostgreSQL":
            import psycopg

            db = psycopg.connect(
                host=c.host,
                port=c.port,
                user=c.user,
                password=c.password,
                dbname=c.database,
                sslmode="verify-full" if c.tls else "disable",
                connect_timeout=10,
                application_name="DataWash",
                options="-c default_transaction_read_only=on -c statement_timeout=45000 -c lock_timeout=5000",
            )
            db.read_only = True
        elif c.engine in ("MySQL", "MariaDB"):
            import pymysql

            db = pymysql.connect(
                host=c.host,
                port=c.port,
                user=c.user,
                password=c.password,
                database=c.database,
                connect_timeout=10,
                read_timeout=45,
                write_timeout=10,
                charset="utf8mb4",
                ssl=ssl.create_default_context() if c.tls else None,
                ssl_disabled=not c.tls,
                local_infile=False,
                cursorclass=pymysql.cursors.SSCursor,
                autocommit=False,
            )
            with db.cursor() as cur:
                cur.execute("START TRANSACTION READ ONLY")
        else:
            db = _mssql(c)
        yield db
    finally:
        if db is not None:
            db.close()


def _catalog(db, c):
    if c.engine == "MongoDB":
        return sorted(
            ("", n)
            for n in db[c.database].list_collection_names(filter={"type": "collection"})
            if not n.startswith("system.")
        )
    sql = {
        "PostgreSQL": """SELECT table_schema,table_name FROM information_schema.tables
            WHERE table_type='BASE TABLE' AND table_schema NOT IN ('pg_catalog','information_schema')
            AND table_schema NOT LIKE 'pg_toast%' ORDER BY 1,2""",
        "SQL Server": """SELECT s.name,t.name FROM sys.tables t JOIN sys.schemas s
            ON t.schema_id=s.schema_id WHERE t.is_ms_shipped=0 ORDER BY 1,2""",
    }.get(
        c.engine,
        """SELECT table_schema,table_name FROM information_schema.tables
            WHERE table_schema=DATABASE() AND table_type='BASE TABLE' ORDER BY 1,2""",
    )
    cur = db.cursor()
    try:
        cur.execute(sql)
        return [(str(row[0]), str(row[1])) for row in cur]
    finally:
        cur.close()


def _quoted(s, engine):
    left, right = (
        ("[", "]")
        if engine == "SQL Server"
        else (chr(96), chr(96))
        if engine in ("MySQL", "MariaDB")
        else ('"', '"')
    )
    return left + s.replace(right, right * 2) + right


def _query(engine, pair):
    ref = ".".join(_quoted(v, engine) for v in pair)
    return f"SELECT * FROM {ref}"


def _fetch(db, c, pair):
    if c.engine == "MongoDB":
        with db[c.database][pair[1]].find({}).batch_size(256).max_time_ms(45000) as cursor:
            return document_frame(cursor)
    cur = db.cursor(name="dg_scan") if c.engine == "PostgreSQL" else db.cursor()
    try:
        cur.execute(_query(c.engine, pair))
        if not cur.description:
            raise SourceError("The selected table has no readable columns.")
        fields = [x[0] for x in cur.description]

        def read():
            while batch := cur.fetchmany(512):
                yield from batch

        return rows_frame(fields, read())
    finally:
        cur.close()


def access(c: Connection, pair=None):
    """No raw SQL input. Recheck the catalog on every read."""
    try:
        with _session(c) as db:
            catalog = _catalog(db, c)
            if not catalog:
                raise SourceError(
                    "No tables or collections are visible. Check database and permissions."
                )
            if pair is None:
                return catalog
            if pair not in catalog:
                raise SourceError("Table or collection is unavailable. Refresh the catalog.")
            return _fetch(db, c, pair)
    except SourceError:
        raise
    except ValueError as exc:
        import traceback

        last = traceback.extract_tb(exc.__traceback__)[-1]
        if last.filename.replace("\\", "/").endswith(("/datawash/files.py", "/datawash/records.py")):
            raise SourceError(str(exc)) from None
        raise SourceError("Invalid connection settings or unsupported database value.") from None
    except Exception:  # noqa: BLE001 - driver errors can contain credentials
        raise SourceError(
            f"{c.engine} read failed. Check driver, address, certificate, permissions and timeout."
        ) from None
