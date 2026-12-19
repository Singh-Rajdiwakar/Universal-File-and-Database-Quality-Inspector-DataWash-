"""File and database intake for a single local Streamlit session."""

from __future__ import annotations

import sys
from html import escape
from io import BytesIO

import streamlit as st

from .engine import Settings, infer_schema
from .files import TEXT_MODES, read_schema
from .live import PORTS, Connection, access
from .sources import BOOKS, DIALECTS, SQL, SQLITE, archive_file, archive_members, choices
from .transfer import clear_uploads, picker, read_upload
from .ui import glyph, info
from .view import wrap

ss = st.session_state


def reset():
    clear_uploads()
    for key in list(ss):
        del ss[key]


def _parameters(is_live):
    with st.expander("Import options", icon=":material/tune:", key="import_options"):
        st.markdown("Reference schema or previous export (optional)")
        reference = picker("reference")
        reference = _member(reference, "reference_zip")
        is_schema = False
        if reference is not None and reference.name.lower().endswith(".json"):
            is_schema = (
                st.radio("Treat JSON as", ["Column schema", "Reference data"], horizontal=True)
                == "Column schema"
            )
        day = st.radio("Local dates", ["Day first", "Month first"], horizontal=True)
        nulls = st.text_input(
            "Extra missing tokens",
            placeholder="NULL, N/A",
            help="Comma-separated. Blank cells always count.",
        )
        encoding = "utf-8-sig"
        sep = None
        dialect = "Auto"
        if not is_live or reference is not None:
            a, b = st.columns(2)
            enc = a.selectbox("Text encoding", ["Auto", "UTF-8", "Windows-1252", "UTF-16", "Latin-1"])
            encoding = {
                "Auto": "auto",
                "UTF-8": "utf-8-sig",
                "Windows-1252": "cp1252",
                "UTF-16": "utf-16",
                "Latin-1": "latin-1",
            }[enc]
            delim = b.selectbox("Delimiter", ["Auto", "Comma", "Tab", "Semicolon", "Pipe"])
            sep = {"Auto": None, "Comma": ",", "Tab": "\t", "Semicolon": ";", "Pipe": "|"}[delim]
            dialect = st.selectbox("SQL dump dialect", DIALECTS)
        cfg = Settings(
            day_first=day == "Day first", nulls=tuple(v.strip() for v in nulls.split(",") if v.strip())
        )
    return cfg, reference, is_schema, {"encoding": encoding, "sep": sep, "dialect": dialect}


def _selector(upload, title, opts):
    if upload is None:
        return None
    if not upload.name.lower().removesuffix(".gz").endswith(tuple(BOOKS | SQL | SQLITE | {".duckdb"})):
        return None
    names = choices(upload.getvalue(), upload.name, opts["dialect"], opts["encoding"])
    if names:
        return st.selectbox(title, names, key=title + upload.file_id)
    return None


def _db():
    engine = st.selectbox("Database engine", list(PORTS), key="engine")
    mongo = engine == "MongoDB"
    srv = mongo and st.checkbox("MongoDB Atlas / DNS SRV")
    local = (
        engine == "SQL Server"
        and st.radio(
            "Connection type",
            ["This PC", "TCP/IP"],
            index=0 if sys.platform == "win32" else 1,
            key="mssql_mode",
            horizontal=True,
        )
        == "This PC"
    )
    instance = None
    if local:
        instance = st.text_input(
            "Instance name",
            placeholder="SQLEXPRESS",
            key="mssql_instance",
            help="Use the part after the backslash in SSMS. For a default instance enter MSSQLSERVER.",
        ).strip()
        database = st.text_input(
            "Database", key="mssql_local_db", placeholder="Database name from SSMS"
        ).strip()
        st.caption(
            "Uses the current Windows account and local Shared Memory. No TCP port or password needed."
        )
        host, port, user, password, tls, auth, integrated = (
            "localhost",
            None,
            "",
            "",
            False,
            "admin",
            True,
        )
    else:
        a, b = st.columns([3, 1])
        host = a.text_input(
            "Host",
            value="127.0.0.1",
            key="host" + engine,
            help="Hostname or IP only. Use a hostname for SRV.",
        ).strip()
        port = b.number_input("Port", 1, 65535, PORTS[engine], key="port" + engine, disabled=srv)
        database = st.text_input("Database", key="database" + engine).strip()
        integrated = engine == "SQL Server" and st.checkbox("Windows integrated authentication")
        user = password = ""
        if not integrated:
            a, b = st.columns(2)
            user = a.text_input("Username", key="user" + engine)
            password = b.text_input("Password", type="password", key="pw" + engine)
        auth = st.text_input("Authentication database", value="admin") if mongo else "admin"
        tls = True
        if host.lower() in ("127.0.0.1", "localhost", "::1") and not srv:
            tls = st.checkbox(
                "Verify TLS certificate on this local server",
                key="tls" + engine,
                help="Disabled only for local loopback connections. Remote hosts always require verified TLS.",
            )
    config = Connection(
        engine, host, port, database, user, password, tls, auth, integrated, srv, instance
    )
    # Store catalog names only. Credentials live in the active form, never in the catalog or report.
    scope = (engine, host, port, database, user, auth, integrated, tls, srv, instance)
    if ss.get("catalog_scope") != scope:
        ss.pop("objects", None)
    if st.button(
        "List collections" if mongo else "List tables",
        icon=":material/database:",
        disabled=not (database and host) or (local and not instance),
    ):
        ss.pop("objects", None)
        with st.spinner("Checking the database catalog…"):
            ss.objects = access(config)
            ss.catalog_scope = scope
    selection = None
    if ss.get("objects"):
        selection = st.selectbox(
            "Collection" if mongo else "Table",
            ss.objects,
            format_func=lambda pair: " / ".join(v for v in pair if v),
        )
    return config, selection


def _intro():
    returning = "before" in ss
    title = "Import new data" if returning else "Inspect your data"
    detail = (
        "A new inspection replaces the current results and preview."
        if returning
        else "Find issues, review fixes and download a clean copy."
    )
    st.html(wrap(f'<div class="hero"><h1>{title}<span>.</span></h1><p>{detail}</p></div>'))
    if returning and st.button("Back to results", icon=":material/arrow_back:", wrap=False):
        clear_uploads()
        ss.importing = False
        st.rerun()


def _member(upload, key):
    if upload is None or not upload.name.lower().endswith(".zip"):
        return upload
    data = upload.getvalue()
    member = st.selectbox("File inside ZIP", archive_members(data), key=key + upload.file_id)
    raw, name = archive_file(data, member)
    f = BytesIO(raw)
    f.name = name
    f.file_id = upload.file_id + "_" + name
    return f


def _problem(exc, is_live=False):
    """Show a recovery path without rendering exception text as Markdown."""
    title, hint = "Check your input", ""
    if isinstance(exc, MemoryError):
        desc = "Insufficient free memory for this operation. Close other applications and retry."
    elif isinstance(exc, UnicodeError):
        desc = "The text could not be decoded. Choose a different encoding in Import options."
    elif isinstance(exc, ValueError):
        desc = str(exc)[:380]
        if "SQL" in desc or "INSERT" in desc or "COPY" in desc:
            title = "Couldn’t read the SQL export"
            if "column definition" in desc:
                desc = "DataWash couldn’t identify a column in CREATE TABLE."
                hint = "Export INSERT rows with explicit column names, or upload this table as CSV."
            elif "dialect" not in desc.lower():
                hint = "Check the SQL dialect in Import options or export this table as CSV."
        elif is_live:
            title = "Check the database connection"
    else:
        desc = "Couldn’t read this source. Check the format or upload a complete, unencrypted export."
    st.html(
        wrap(
            f'<div class="problem" role="alert">{glyph("alert")}<div><h3>{title}</h3>'
            f"<p>{escape(desc)} {hint}</p></div></div>"
        )
    )


def _action(disabled):
    with st.container(key="runbar", horizontal=True, vertical_alignment="center"):
        st.html(
            wrap(f'<div class="unchanged">{glyph("lock")}Source stays unchanged</div>'), width="stretch"
        )
        return st.button(
            "Run inspection",
            type="primary",
            icon=":material/arrow_forward:",
            icon_position="right",
            disabled=disabled,
            wrap=False,
        )


def _process(load, is_live):
    upload = pair = None
    if is_live:
        cfg_db, pair = _db()
    else:
        upload = picker("incoming")
    cfg, ref, is_schema, opts = _parameters(is_live)
    upload = _member(upload, "source_zip")
    selected = _selector(upload, "Sheet or table", opts)
    refopts = opts.copy()
    if ref and ref.name.lower().removesuffix(".gz").endswith(".txt"):
        refopts["text_mode"] = st.selectbox("Reference TXT layout", TEXT_MODES)
    refsel = None if is_schema else _selector(ref, "Reference sheet or table", opts)
    if upload:
        ext = upload.name.lower().removesuffix(".gz")
        if ext.endswith(".txt"):
            opts["text_mode"] = st.selectbox(
                "TXT layout",
                TEXT_MODES,
                help="Auto detects structured tables. Plain text keeps each line as a record including the first line and blank lines.",
            )
            st.caption(
                "Plain text keeps one record per line. For column data, choose Delimited table and a delimiter in Import options."
            )
        if ext.endswith(tuple(SQL)):
            st.caption("Only literal INSERT or text COPY rows are read. SQL is never executed.")
        elif ext.endswith((".xlsx", ".xlsm", ".xls")):
            st.caption("Excel imports saved values. Recalculate formulas before uploading.")
    if upload or is_live:
        st.caption(
            "All records are inspected. Large scans depend on free memory and temporary disk space."
        )
    status = st.empty()
    source_missing = pair is None if is_live else upload is None
    reference_pending = ref is None and "file_reference" in ss
    if not _action(source_missing or reference_pending or bool(ss.get("error_reference"))):
        return
    try:
        with st.spinner("Reading records and checking quality…"):
            rules = None
            if ref:
                rules = (
                    read_schema(ref.getvalue())
                    if is_schema
                    else infer_schema(read_upload(ref, refsel, refopts), cfg)
                )
            if is_live:
                frame = access(cfg_db, pair)
                name = cfg_db.engine + " · " + " / ".join(v for v in pair if v)
            else:
                frame = read_upload(upload, selected, opts)
                name = upload.name + (" · " + selected if selected else "")
            load(frame, name, rules, cfg)
            clear_uploads()
            ss.pop("importing", None)
            ss.pop("objects", None)
            ss.pop("catalog_scope", None)
    except Exception as exc:  # noqa: BLE001 - sanitize reader errors at the UI boundary
        with status.container():
            _problem(exc, is_live)
        return
    st.rerun()


def intake(load):
    _intro()
    with st.container(key="import_grid"):
        a, b = st.columns([1.52, 1], gap="medium")
        with a, st.container(key="intake"):
            mode = st.segmented_control(
                "Input source",
                ["Upload file", "Connect database"],
                default="Upload file",
                required=True,
                label_visibility="collapsed",
                width="stretch",
                key="source_mode",
                wrap=False,
            )
            is_live = mode == "Connect database"
            try:
                _process(load, is_live)
            except Exception as exc:  # noqa: BLE001 - sanitize source inspection failures
                _problem(exc, is_live)
                _action(True)
        with b:
            info(is_live)
