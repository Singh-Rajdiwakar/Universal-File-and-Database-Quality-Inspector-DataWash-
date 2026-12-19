"""Virtual scrolling for compact data. Server-side search and paging for large grids."""

from pathlib import Path

import pandas as pd
import streamlit as st

HERE = Path(__file__).parent
GRID = st.components.v2.component(
    "datawash_records",
    js=(HERE / "records.js").read_text(encoding="utf8"),
    css=(HERE / "records.css").read_text(encoding="utf8"),
)


def record_grid(frame, report, key):
    flagged = report.issues.groupby("Record", sort=False)["Check"].first().to_dict()
    large = (
        len(frame) > 300_000
        or len(frame.columns) > 128
        or frame.size > 1_000_000
        or frame.memory_usage(index=False, deep=True).sum() > 24 * 1024**2
    )
    if large:
        _paged(frame, flagged, f"{key}_{st.session_state.revision}")
        return
    data = {
        "names": list(frame),
        "ids": frame.index.tolist(),
        "flags": [flagged.get(i, "") for i in frame.index],
        "rows": frame.to_numpy(copy=False).tolist(),
    }
    GRID(data=data, key=f"records_{key}_{st.session_state.revision}")


def matching_rows(frame, flagged, mode, query, sort, descending):
    idx = frame.index
    if mode != "All":
        idx = idx[idx.isin(flagged) == (mode == "Flagged")]
    if query:
        matches = pd.Series(False, index=idx)
        for col in frame:
            matches |= frame.loc[idx, col].str.contains(query, case=False, regex=False, na=False)
        idx = idx[matches.to_numpy()]
    if sort is not None:
        idx = frame.loc[idx, sort].sort_values(kind="stable", ascending=not descending).index
    elif descending:
        idx = idx[::-1]
    return idx


def _title(value):
    return value if len(value) < 300 else value[:296] + " …"


def _set_position(key, position):
    st.session_state[key] = position


@st.fragment
def _paged(frame, flagged, key):
    st.subheader(f"Records · {len(frame):,}")
    a, b, c, d = st.columns([1.8, 1, 1.2, 1])
    q = a.text_input("Search all fields", key=key + "q", placeholder="Type a value and press Enter")
    mode = b.selectbox("Status", ["All", "Clean", "Flagged"], key=key + "filter")
    sort = c.selectbox(
        "Sort by",
        [None, *list(frame)],
        key=key + "sort",
        format_func=lambda v: "Source order" if v is None else _title(v),
    )
    descending = d.selectbox("Order", ["Ascending", "Descending"], key=key + "desc") == "Descending"
    ids = matching_rows(frame, flagged, mode, q, sort, descending)
    total = len(ids)
    if total == 0:
        st.info("No matching records.")
        return
    width = 80
    offset = 0
    if len(frame.columns) > width:
        offset = st.selectbox(
            "Columns",
            range(0, len(frame.columns), width),
            key=key + "fields",
            format_func=lambda k: (
                f"{k + 1:,} – {min(k + width, len(frame.columns)):,} of {len(frame.columns):,}"
            ),
        )
    fields = list(frame.columns[offset : offset + width])
    count = 50
    pos_key = key + "pos"
    last = max(1, total - count + 1)
    state = st.session_state
    scope = (q, mode, sort, descending, total)
    if state.get(key + "scope") != scope:
        state[key + "scope"] = scope
        state[pos_key] = 1
    first = state.get(pos_key, 1)
    first = min(total, max(1, first))
    left, prev, jump, nxt, right = st.columns([1, 1, 1.5, 1, 1], vertical_alignment="bottom")
    for col, label, p in (
        (left, "First", 1),
        (prev, "Previous", max(1, first - count)),
        (nxt, "Next", min(last, first + count)),
        (right, "Last", last),
    ):
        col.button(
            label,
            key=key + label,
            width="stretch",
            on_click=_set_position,
            args=(pos_key, p),
            disabled=(first == 1 if label in ("First", "Previous") else first >= last),
        )
    first = jump.number_input("Go to position", min_value=1, max_value=total, step=1, key=pos_key)
    window = ids[first - 1 : first - 1 + count]
    page = frame.loc[window, fields]

    # Limit rendering only. The complete value remains in the source and is accessible below.
    def excerpt(v):
        return v if len(v) <= 1024 else v[:1023] + "…"

    display = page.map(excerpt)
    display.columns = [f"{offset + i + 1} · {_title(v)}" for i, v in enumerate(fields)]
    display.insert(0, "Status", [flagged.get(i, "Clean") for i in window])
    display.insert(0, "Source row", window)
    st.caption(
        f"Positions {first:,} – {first + len(window) - 1:,} of {total:,} · All matching records are accessible. Sorting uses text values."
    )
    chosen = st.dataframe(
        display,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        width="stretch",
        key=f"{key}_{first}_{offset}_{hash(scope)}",
    )
    if chosen.selection.rows:
        record = window[chosen.selection.rows[0]]
        row = frame.loc[record]
        st.markdown(f"**Source row {record:,}**")
        col = st.selectbox(
            "Read full value", fields, key=key + "value" + str(offset), format_func=_title
        )
        value = row[col]
        length = 64000
        start = 0
        if len(value) > length:
            start = st.selectbox(
                "Character range",
                range(0, len(value), length),
                key=key + str(record) + str(offset) + str(fields.index(col)),
                format_func=lambda i: f"{i + 1:,} – {min(i + length, len(value)):,} of {len(value):,}",
            )
        st.code(value[start : start + length], language=None, wrap_lines=True)
    else:
        st.caption("Select a row to read a full cell. Longer values are shortened in the grid only.")
