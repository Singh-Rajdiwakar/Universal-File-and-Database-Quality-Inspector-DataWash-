"""DataWash · run with python -m streamlit run app.py"""

from dataclasses import replace
from html import escape

import pandas as pd
import streamlit as st

from datawash.downloads import FORMATS, table_bytes, validate_export
from datawash.engine import METHODS, Settings, identifier, inspect
from datawash.export import as_json, bundle, csv_bytes
from datawash.files import TYPES, plain_bytes
from datawash.grid import record_grid
from datawash.intake import intake, reset
from datawash.repair import Plan, comparison, repair
from datawash.ui import styles, topbar
from datawash.view import CREDITS, MARK, SCORE_INFO, compare_panel, heading, html_report, overview, wrap

st.set_page_config(page_title="DataWash · Quality inspector", page_icon=MARK, layout="wide")
st.html(styles())
ss = st.session_state
TABS = ["Overview", "Findings", "Schema & rules", "Clean & compare", "Export"]
TITLES = ["Quality overview", "Inspect findings", "Schema & rules", "Clean & compare", "Export results"]


def navigate(tab):
    ss.nav = TABS[tab]


def load(data, name, rules=None, cfg=None):
    cfg = cfg or Settings()
    baseline = inspect(data, rules, cfg)
    ss.update(
        source=data,
        filename=name,
        before=baseline,
        preview=None,
        initial_rules=rules,
        original_cfg=cfg,
        revision=ss.get("revision", 0) + 1,
        edits=[],
    )
    ss["next_tab"] = TABS[0]


def note(title, desc=""):
    st.html(wrap(f"<h2>{escape(title)}</h2>" + (f'<p class="copy">{escape(desc)}</p>' if desc else "")))


def show(df, **kw):
    # Protect the browser from very large audit logs, with every range selectable.
    if len(df) > 100_000:
        block = st.selectbox(
            "Record range",
            range(0, len(df), 50_000),
            format_func=lambda i: f"{i + 1:,} – {min(i + 50_000, len(df)):,} of {len(df):,}",
            key="range_" + str(tuple(df.columns)),
        )
        df = df.iloc[block : block + 50_000]
    st.dataframe(df, hide_index=True, width="stretch", **kw)


def dl(label, fn, filename, mime="text/csv", primary=False, **kw):
    st.download_button(
        label,
        fn,
        filename,
        mime,
        on_click="ignore",
        type="primary" if primary else "secondary",
        icon=":material/download:",
        **kw,
    )


def overview_tab(r):
    if ss.source.attrs.get("plain_text"):
        st.caption(
            "Plain text · One record per line, including blanks. Click a row to read its full text."
        )
    st.html(overview(r, part="summary"))
    if list(ss.source.columns) == [f"column_{i + 1}" for i in range(r.columns)]:
        st.caption(
            "Numbered columns. An INSERT without headers or a matching CREATE TABLE uses positions."
        )
    record_grid(ss.source, r, "source")
    st.caption(
        "Select a row for all fields. Row numbers follow the original file. Status shows the first finding per record."
    )
    st.html(overview(r, part="profile"))
    if len(r.drift):
        with st.expander(f"Review {len(r.drift)} schema changes"):
            show(r.drift)
            st.button("View schema rules", on_click=navigate, args=(2,))
    elif not r.reference:
        st.caption(
            "Types inferred from this file. Import with a reference or set your own rules to check schema changes."
        )
    with st.expander("How is this score calculated?"):
        st.write(SCORE_INFO)
        st.write(f"Exact score **{r.score:.2f}** / 100. Analysis covers the entire dataset.")


def findings_tab(r):
    view = (
        st.radio("Inspect", ["Original", "Preview"], horizontal=True, label_visibility="collapsed")
        if ss.preview
        else "Original"
    )
    frame = ss.source
    if view == "Preview":
        r = ss.preview.report
        frame = ss.preview.frame
    if len(r.drift):
        with st.expander(f"Schema changes ({len(r.drift)})", expanded=r.issues.empty):
            show(r.drift)
    if r.issues.empty:
        st.success("No row or cell findings for these rules.")
        return
    a, b, c = st.columns([1, 1, 1.5])
    check = a.selectbox("Issue", ["All checks", *[k for k, v in r.counts.items() if v]])
    col = b.selectbox(
        "Column", [None, *frame.columns], format_func=lambda v: "All columns" if v is None else v
    )
    search = c.text_input("Find a value", placeholder="Search flagged values")
    issues = r.issues
    if check != "All checks":
        issues = issues[issues.Check == check]
    if col is not None:
        issues = issues[issues.Column == col]
    if search:
        issues = issues[issues.Value.str.contains(search, case=False, regex=False)]
    st.caption(
        f"{len(issues):,} findings across {issues.Record.nunique():,} records. Numbers refer to the original data, starting at 1 after the header."
    )
    show(issues)
    dl("Export filtered findings", lambda: csv_bytes(issues), "findings.csv")
    if len(issues):
        note("Record details", "Use the original number to make a manual correction in Clean & compare.")
        rec = st.number_input(
            "Source record number", 1, len(ss.source), int(issues.iloc[0]["Record"]), step=1
        )
        if rec in frame.index:
            show(frame.loc[[rec]].T.rename(columns={rec: "Value"}).rename_axis("Column").reset_index())
        else:
            st.info("This row was removed from the preview.")


def reset_rules(rules, cfg):
    ss.before = inspect(ss.source, rules, cfg)
    ss.preview = None
    ss.edits = []
    ss.revision += 1
    ss.message = "Rules applied. The source was rescanned and previous corrections were cleared."


def rules_tab(r):
    if r.reference:
        note("Reference check", f"{len(r.drift)} changes across {len(r.rules)} expected columns.")
        if len(r.drift):
            show(r.drift)
        else:
            st.success("All expected headers are present. No broad type shifts detected.")
    else:
        st.info(
            "These types were inferred from your data. Apply the rules below to set a reference, or import with a separate reference file."
        )
    with st.form("rules_" + str(ss.revision)):
        note(
            "Expected columns",
            "Choose a type for each field. Clear Expected to flag an unexpected field or accept a previously missing one.",
        )
        fields = list(dict.fromkeys([*r.rules, *ss.source.columns]))
        observed = r.profile.set_index("Column")["Rule"].to_dict()
        model = pd.DataFrame(
            [
                {
                    "Column": c,
                    "In file": c in ss.source,
                    "Expected": c in r.rules,
                    "Data type": r.rules.get(c, observed.get(c, "text")),
                }
                for c in fields
            ]
        )
        edited = st.data_editor(
            model,
            disabled=["Column", "In file"],
            hide_index=True,
            width="stretch",
            column_config={"Data type": st.column_config.SelectboxColumn(options=TYPES, required=True)},
            key=f"model{ss.revision}",
        )
        left, right = st.columns(2)
        with left:
            keys = st.multiselect(
                "Business key (optional)",
                list(ss.source),
                default=list(r.settings.keys),
                help="Flag different records that share the same nonblank key. These are never removed as exact copies.",
            )
            mode = st.selectbox("Outlier detection", METHODS, index=METHODS.index(r.settings.method))
            fence = st.slider("IQR multiplier", 1.0, 4.0, float(r.settings.fence), 0.25)
        with right:
            day = st.radio(
                "Local date order",
                ["Day first", "Month first"],
                index=0 if r.settings.day_first else 1,
                horizontal=True,
            )
            nulls = st.text_input(
                "Extra missing tokens", value=", ".join(r.settings.nulls), placeholder="NULL, N/A"
            )
            skip = st.multiselect(
                "Skip outlier checks for", list(ss.source), default=list(r.settings.skip_outliers)
            )
        st.caption(
            "Changing rules clears the correction preview. Identifiers and small or zero-IQR samples are excluded from anomaly checks."
        )
        apply = st.form_submit_button("Apply rules and rescan", type="primary")
    if apply:
        schema = {x["Column"]: x["Data type"] for x in edited.to_dict("records") if x["Expected"]}
        if not schema:
            st.error("Keep at least one expected column.")
        else:
            cfg = replace(
                r.settings,
                keys=tuple(keys),
                method=mode,
                fence=fence,
                day_first=day == "Day first",
                nulls=tuple(v.strip() for v in nulls.split(",") if v.strip()),
                skip_outliers=tuple(skip),
            )
            try:
                reset_rules(schema, cfg)
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    a, b = st.columns(2)
    with a:
        dl("Download schema", lambda: as_json(r.rules), "schema.json", "application/json")
    if b.button("Restore initial rules"):
        reset_rules(ss.initial_rules, ss.original_cfg)
        st.rerun()
    with st.expander("Column statistics and anomaly thresholds"):
        show(r.profile)
        if r.bounds:
            show(
                pd.DataFrame(
                    [[k, *v] for k, v in r.bounds.items()],
                    columns=["Field", "Lower fence", "Upper fence"],
                )
            )
        st.write(
            "A type shift requires a different inferred type and at least 20% failures among nonblank cells. Individual failures always appear in Findings."
        )


def edit_box():
    with st.expander(f"Manual corrections ({len(ss.edits)})"):
        st.caption(
            "Use original record numbers and column names from Findings. Manual corrections run first."
        )
        with st.form("manual" + str(ss.revision), clear_on_submit=True):
            a, b = st.columns(2)
            rec = a.number_input("Record", 1, len(ss.source), 1)
            col = b.selectbox("Field", list(ss.source))
            value = st.text_input("Replacement value", help="Leave empty to clear this cell.")
            if st.form_submit_button("Queue correction"):
                ss.edits = [e for e in ss.edits if e[:2] != (rec, col)] + [(rec, col, value)]
        if ss.edits:
            show(
                pd.DataFrame(
                    [(i, c, ss.source.at[i, c], v) for i, c, v in ss.edits],
                    columns=["Record", "Column", "Original", "Replacement"],
                )
            )
            if st.button("Clear queued corrections"):
                ss.edits = []
                st.rerun()


def clean_tab(r):
    preview = ss.preview
    previous = preview.plan if preview else Plan(trim=True, dates=True, deduplicate=True)
    if preview:
        st.html(compare_panel(r, preview.report))
        st.caption(
            "Latest preview. Run the preview again to include changes to your selections or queued edits."
        )
        show(comparison(r, preview.report))
        with st.expander(f"Change log · {len(preview.log):,} actions"):
            st.caption("Record 0 refers to the header. All other IDs refer to original records.")
            show(preview.log)
        note("Corrected records", "Row numbers trace each record back to the original data.")
        record_grid(preview.frame, preview.report, "corrected")
        a, b = st.columns([1, 1])
        a.button(
            "Export preview", type="primary", icon=":material/download:", on_click=navigate, args=(4,)
        )
        if b.button("Discard preview and reset", icon=":material/restart_alt:"):
            ss.preview = None
            ss.edits = []
            ss.revision += 1
            st.rerun()
        st.divider()
    note(
        "Choose corrections",
        "Preview changes on a copy. Invalid entries and unusual values stay unchanged unless you correct them manually.",
    )
    edit_box()
    with st.form(f"fix{ss.revision}"):
        st.markdown("**Standard cleanup**")
        trim = st.checkbox("Trim leading and trailing spaces", value=previous.trim)
        dates = st.checkbox("Standardize valid dates to YYYY-MM-DD", value=previous.dates)
        dedup = st.checkbox(
            "Remove exact duplicate rows after normalization",
            value=previous.deduplicate,
            help="Keeps the earliest copy. Review changes before exporting.",
        )
        drift = r.drift
        extra = drift.loc[drift.Change == "Unexpected", "Column"].tolist()
        missing = drift.loc[drift.Change == "Missing", "Column"].tolist()
        renames = {}
        if extra and missing:
            st.markdown("**Resolve column changes**")
            for i, col in enumerate(extra):
                choices = [None, *missing]
                name = st.selectbox(
                    f"Map {col} to",
                    choices,
                    index=choices.index(previous.renames.get(col)),
                    format_func=lambda x: "Keep current name" if x is None else x,
                    key=f"rename{ss.revision}_{i}",
                )
                if name is not None:
                    renames[col] = name
        gaps = r.profile[r.profile.Missing > 0]
        numerical = [
            c for c, t in zip(gaps.Column, gaps.Rule) if t in ("number", "integer") and not identifier(c)
        ]
        text = [c for c, t in zip(gaps.Column, gaps.Rule) if t == "text" and not identifier(c)]
        medians = []
        defaults = {}
        if numerical or text:
            st.markdown("**Optional missing-value fixes**")
            st.caption(
                "Use only when justified. Filling values can change the distribution and does not recover original information."
            )
        if numerical:
            medians = st.multiselect(
                "Fill using each column’s median",
                numerical,
                default=previous.medians,
                help="Integer columns use the lower middle value when needed.",
            )
        if text:
            selected = st.multiselect(
                "Fill text fields with a default", text, default=list(previous.defaults)
            )
            value = st.text_input(
                "Default text", value=next(iter(previous.defaults.values()), "Unknown")
            )
            defaults = {c: value for c in selected}
        clicked = st.form_submit_button(
            "Preview corrections", type="primary", icon=":material/auto_fix_high:"
        )
    if clicked:
        try:
            plan = Plan(trim, dates, dedup, renames, medians, defaults, list(ss.edits))
            with st.spinner("Applying selections to a copy and rescanning…"):
                ss.preview = repair(ss.source, r, plan)
            st.rerun()
        except ValueError as e:
            st.error(str(e))


def export_tab(r):
    p = ss.preview
    name = ss.filename
    if p is not None:
        st.html(compare_panel(r, p.report))
    with st.container(key="downloads"):
        note("Download data", "Export every record in the selected table, including any flagged rows.")
        version = st.segmented_control(
            "Data version",
            ["Original", "Corrected"] if p else ["Original"],
            default="Corrected" if p else "Original",
            required=True,
            label_visibility="collapsed",
        )
        frame = p.frame if version == "Corrected" else ss.source
        if frame.attrs.get("plain_text"):
            dl(
                "Download TXT",
                lambda: plain_bytes(frame),
                f"DataWash-{version.lower()}.txt",
                "text/plain",
            )
        a, b = st.columns([1.6, 1], vertical_alignment="bottom")
        fmt = a.selectbox("File format", list(FORMATS), key="format")
        spec = FORMATS[fmt]
        target = f"DataWash-{version.lower()}.{spec.suffix}"
        try:
            validate_export(frame, fmt)
            with b:
                dl(
                    f"Download {fmt}",
                    lambda: table_bytes(frame, fmt),
                    target,
                    spec.mime,
                    True,
                    width="stretch",
                )
        except ValueError as exc:
            st.warning(str(exc))
        st.caption(f"{len(frame):,} rows · {len(frame.columns):,} columns · {target}")
        st.caption(
            spec.hint
            + " Downloads contain the inspected text values. Database types, indexes and constraints are excluded."
        )
        if p is not None:
            dl("Download change log", lambda: csv_bytes(p.log), "changes.csv")
        else:
            st.button("Preview corrections first", on_click=navigate, args=(3,))
    st.divider()
    note(
        "Inspection report",
        "The ZIP includes a standalone HTML report, JSON metrics, schema and CSV findings. A preview adds the corrected data, row map, change log and comparison.",
    )
    dl(
        "Download full report ZIP",
        lambda: bundle(name, r, p),
        "DataWash-report.zip",
        "application/zip",
        True,
    )
    a, b, c = st.columns(3)
    with a:
        dl("HTML summary", lambda: html_report(name, r, p).encode(), "inspection.html", "text/html")
    with b:
        dl("Original findings", lambda: csv_bytes(r.issues), "findings.csv")
    with c:
        dl("JSON schema", lambda: as_json(r.rules), "schema.json", "application/json")
    st.caption(
        "Reports and logs may contain original values. Save your downloads before clearing this session."
    )


if "next_tab" in ss:
    ss.nav = ss.pop("next_tab")
starting = "before" not in ss or ss.get("importing", False)
topbar(reset if "before" in ss else None, starting)
if starting:
    intake(load)
    st.html(wrap(CREDITS))
    st.stop()
active = TABS.index(ss.nav) if ss.get("nav") in TABS else 0
r = ss.before
with st.container(key="heading"):
    a, b = st.columns([4, 1], vertical_alignment="center")
    with a:
        st.html(heading(TITLES[active], ss.filename, r))
    with b:
        target = 3 if active in (0, 1, 2) else 4 if active == 3 else 0
        st.button(
            {0: "Back to overview", 3: "Review fixes", 4: "Export results"}[target],
            type="primary",
            on_click=navigate,
            args=(target,),
            width="stretch",
            icon=":material/arrow_forward:",
            icon_position="right",
        )
if "message" in ss:
    st.success(ss.pop("message"))
tabs = st.tabs(TABS, key="nav", on_change="rerun")
for tab, render in zip(tabs, [overview_tab, findings_tab, rules_tab, clean_tab, export_tab]):
    if tab.open:
        with tab:
            render(r)
st.html(wrap(CREDITS))
