"""Local UI assets and small, reusable, non-interactive interface elements."""

from base64 import b64encode
from functools import lru_cache

import streamlit as st

from .view import BASE, BRAND, wrap

# Static paths only. User-provided values are never interpolated into SVG.
_PATHS = {
    "sheet": "M4 3.5h16q1.5 0 1.5 1.5v14q0 1.5-1.5 1.5H4q-1.5 0-1.5-1.5V5q0-1.5 1.5-1.5ZM3 9h18M3 15h18M10 9v11",
    "database": "M3.5 6a8.5 3.5 0 1 0 17 0 8.5 3.5 0 1 0-17 0v12c0 4.66 17 4.66 17 0V6M3.5 12c0 4.66 17 4.66 17 0",
    "braces": "M9 3H7a2 2 0 0 0-2 2v4q0 3-3 3 3 0 3 3v4a2 2 0 0 0 2 2h2M15 3h2a2 2 0 0 1 2 2v4q0 3 3 3-3 0-3 3v4a2 2 0 0 1-2 2h-2",
    "layers": "m12 2 10 5-10 5L2 7ZM2 12l10 5 10-5M2 17l10 5 10-5",
    "archive": "M4 8v11q0 2 2 2h12q2 0 2-2V8M2.5 8h19V4h-19ZM10 12h4",
    "shield": "M12 2c-3 2-6 2.8-9 3.3v6.5c0 4.3 3.4 7.7 9 10.2 5.6-2.5 9-5.9 9-10.2V5.3C18 4.8 15 4 12 2ZM8 12l2.7 2.7L16 9.4",
    "lock": "M7 10V7a5 5 0 0 1 10 0v3M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2ZM12 14v3",
    "upload": "M6.5 18H6a5 5 0 0 1-.5-10 7 7 0 0 1 13.4 1A4.5 4.5 0 0 1 18 18h-.5M12 21V11m-3.5 3.5L12 11l3.5 3.5",
    "folder": "M3 18V5q0-1 1-1h5l2 3h8q2 0 2 2v2M3 19l2-8h17l-2 8q-.2 1-1.5 1H4q-1 0-1-1Z",
    "book": "M12 6C9 3 5 3 2 4.3v15c3-1.3 7-1.3 10 1.7 3-3 7-3 10-1.7v-15C19 3 15 3 12 6v15",
    "flask": "M8.5 3h7M10 3v6l-7 10q-1 2 1.5 2h15q2.5 0 1.5-2L14 9V3M7 14h10",
    "alert": "M12 3 1.8 21h20.4ZM12 9v5m0 3v.2",
}


def glyph(name):
    # Streamlit sanitizes inline SVG in st.html. Use local CSS masks.
    return f'<i class="glyph g-{name}" aria-hidden="true"></i>'


def _svg(name):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" aria-hidden="true" viewBox="0 0 24 24" '
        'width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.85" '
        f'stroke-linecap="round" stroke-linejoin="round"><path d="{_PATHS[name]}"/></svg>'
    )


def _url(mime, data):
    return f'url("data:{mime};base64,{b64encode(data).decode()}")'


@lru_cache(maxsize=1)
def styles():
    assets = BASE / "assets"
    font = _url("font/woff2", (assets / "inter.woff2").read_bytes())
    serif = _url("font/woff2", (assets / "serif.woff2").read_bytes())
    art = _url("image/svg+xml", (assets / "horizon.svg").read_bytes())
    folder = _url("image/svg+xml", (assets / "folder.svg").read_bytes())
    masks = "".join(f"--icon-{name}:{_url('image/svg+xml', _svg(name).encode())};" for name in _PATHS)
    icons = "".join(f".g-{name}{{--icon:var(--icon-{name})}}" for name in _PATHS)
    return (
        "<style>"
        + icons
        + f"@font-face{{font-family:DGInter;font-weight:100 900;font-display:swap;src:{font}}}"
        + f"@font-face{{font-family:Display;font-weight:400;font-display:swap;src:{serif}}}"
        + f":root{{--horizon:{art};--folder-art:{folder};{masks}}}"
        + (BASE / "theme.css").read_text(encoding="utf8")
        + (BASE / "web.css").read_text(encoding="utf8")
        + "</style>"
    )


@st.dialog("Quick guide", icon=":material/menu_book:")
def quick_guide():
    st.markdown(
        "**1. Choose a source**  \n"
        "Upload a downloaded file or ZIP, or connect with a read-only database account. "
        "Pick a sheet, table or collection if prompted.\n\n"
        "**2. Check import options**  \n"
        "Set a reference schema, local date order, encoding or SQL dialect. "
        "SQL files need literal INSERT rows or PostgreSQL text COPY. "
        "Restore .bak and custom binary dumps separately first.\n\n"
        "**3. Review and export**  \n"
        "Run the inspection and check flagged records in Findings. Use Clean & compare to preview "
        "corrections. Click a record to expand it, or use Last to reach the end. Export a full table or report before refreshing."
    )
    st.info(
        "There is no fixed file, record or column quota. Scans need enough free RAM and disk space. "
        "Use trusted files. Plain TXT reads one record per line."
    )


def topbar(reset, starting):
    with st.container(key="top", horizontal=True, vertical_alignment="center", wrap=False):
        st.html(
            wrap(
                f'<div class="row">{BRAND}<span class="session"><i class="dot"></i>Local session</span></div>'
            ),
            width="stretch",
        )
        if st.button("Quick guide", type="tertiary", key="guide", wrap=False):
            quick_guide()
        if reset is not None:
            with st.container(key="report_actions", width="content", horizontal=True, wrap=False):
                if not starting and st.button("Import data", icon=":material/upload_file:", wrap=False):
                    st.session_state.importing = True
                    st.rerun()
                st.button(
                    "Clear data",
                    icon=":material/delete_outline:",
                    on_click=reset,
                    wrap=False,
                    help="Remove this session’s results and preview. Source files stay unchanged.",
                )


def info(is_live):
    if is_live:
        title = "Connection guide"
        items = [
            (
                "database",
                "Read-only account",
                "For local SQL Server, choose This PC and enter the instance and database. Other connections use a host and port.",
            ),
            (
                "sheet",
                "Select a table",
                "List available tables or MongoDB collections, then select one.",
            ),
            ("layers", "Inspect a snapshot", "Each scan reads one snapshot and closes the connection."),
        ]
        foot = "SQL Server on Windows needs Microsoft ODBC Driver 18 or 17."

    else:
        title = "Supported files"
        items = [
            ("sheet", "Excel &amp; CSV", "XLSX, XLSM, XLS, CSV, TSV, plain or delimited TXT"),
            ("database", "MySQL &amp; SQL Server", "SQL, MYSQL, MSSQL with INSERT rows"),
            ("layers", "PostgreSQL", "SQL, PSQL, PGSQL, DUMP · plain INSERT or COPY"),
            ("braces", "MongoDB", "BSON, JSON, JSONL, NDJSON"),
            ("database", "SQLite &amp; DuckDB", "DB, DB3, SQLITE, SQLITE3, DUCKDB"),
            ("sheet", "Columnar files", "Parquet, Feather, Arrow, IPC"),
        ]
        foot = "ZIP and Gzip exports supported"
    rows = "".join(
        f'<div class="source-row"><span class="tile {icon}">{glyph(icon)}</span>'
        f"<div><h3>{name}</h3><p>{desc}</p></div></div>"
        for icon, name, desc in items
    )
    st.html(
        wrap(
            f'<section class="panel formats"><h2>{title}</h2>{rows}'
            f'<div class="format-note">{glyph("archive")}<span>{foot}</span></div></section>'
        )
    )
