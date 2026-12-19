"""The same visual summaries work in Streamlit and in the portable HTML report."""

from base64 import b64encode
from html import escape as h
from pathlib import Path

from .repair import comparison

BASE = Path(__file__).parent
MARK = "data:image/svg+xml;base64," + b64encode((BASE / "assets" / "mark.svg").read_bytes()).decode()
BRAND = f'<div class="brand"><img src="{MARK}" alt="" width="36" height="36">DataWash<span class="product">Data quality inspector</span></div>'
CREDITS = """<footer class="credits"><div>Built by <strong>Singh Rajdiwakar</strong></div>
<nav aria-label="Creator links">
<a href="https://www.rajdiwakar.tech/" target="_blank" rel="noopener noreferrer">Portfolio</a>
<a href="https://www.linkedin.com/in/rajdiwakar-singh-b46a762b4/" target="_blank" rel="noopener noreferrer">LinkedIn</a>
<a href="https://github.com/Singh-Rajdiwakar" target="_blank" rel="noopener noreferrer">GitHub</a>
<a href="mailto:rajdiwakar5982@gmail.com" title="rajdiwakar5982@gmail.com">Email</a>
</nav></footer>"""
FILE = """<i class="docicon"></i>"""
COLORS = ["#dc9750", "#8172ab", "#bd6556", "#425076", "#508981", "#af754b"]


def wrap(body):
    return '<div class="dg">' + body + "</div>"


def heading(title, name, report):
    return wrap(f"""<h1>{h(title)}</h1><div class="meta">{FILE}<b>{h(name)}</b><i class="sep"></i>
      {report.rows:,} records<i class="sep"></i>{report.columns:,} columns</div>""")


def track(n, color):
    return f'<div class="track"><i style="background:{color};width:{float(n):.3f}%"></i></div>'


def overview(r, limit=None, *, part="all"):
    counts = r.counts
    total = sum(counts.values())
    high = max(1, max(counts.values()))
    rows = "".join(
        f'<div class="barline"><span>{k}</span>{track(100 * v / high, COLORS[i])}<b>{v:,}</b></div>'
        for i, (k, v) in enumerate(counts.items())
        if i != 5 or r.settings.keys
    )
    status = (
        '<span class="pill warn">Review needed</span>'
        if total or len(r.drift)
        else '<span class="pill">Checks passed</span>'
    )
    score = f"{r.score:g}"
    top = f"""<div class="pair">
    <section class="panel">
     <div class="row"><h2>Quality score</h2>{status}</div>
     <div class="gauge-box"><div class="gauge">
     <div class="arc" style="background:conic-gradient(#dc9750 {r.score}%,#edeef1 {r.score}%)"></div>
     <div class="score">{score}<small>out of 100</small></div></div>
     <div class="legend">
     <div class="item"><i class="dot" style="color:#0a907d"></i>Clean records</div><strong>{r.rows - r.flagged:,}</strong>
     <hr><div class="item"><i class="dot" style="color:#e5a039"></i>Flagged records</div><strong>{r.flagged:,}</strong>
     </div></div>
    </section>
    <section class="panel"><div class="row"><h2>Issue breakdown</h2><span class="count">{total:,} findings</span></div>
    <div class="bars">{rows}</div></section></div>"""
    if part == "summary":
        return wrap(top)
    if part == "profile":
        top = ""
    profile = r.profile.sort_values("Flags", ascending=False, kind="stable")
    if limit:
        profile = profile.head(limit)
    caption = (
        f"{len(profile)} of {r.columns} columns" if len(profile) < r.columns else f"{r.columns} columns"
    )
    trs = ""
    for col, rule, obs, miss, inv, out, distinct, flags, health in profile.itertuples(
        index=False, name=None
    ):
        color = "#15a28e" if health >= 95 else "#e4a23a" if health >= 80 else "#e17560"
        trs += f"""<tr><td title="{h(col)}">{h(col)}</td><td class="type"><span>{h(rule)}</span></td>
        <td>{miss:,}</td><td>{inv:,}</td><td>{out:,}</td><td>{distinct:,}</td>
        <td><div class="meter">{track(health, color)}<b style="color:{"#057769" if health >= 95 else "#996120"}">{health:g}%</b></div></td></tr>"""
    schema = (
        f"{len(r.drift)} schema change{'s' if len(r.drift) != 1 else ''}"
        if r.reference
        else "No reference schema"
    )
    return wrap(
        top
        + f"""<section class="panel"><div class="row"><div class="inline"><h2>Column health</h2>
    <span class="muted hide-small">{caption}</span></div><span class="pill {"warn" if len(r.drift) else "gray"}">{schema}</span></div>
    <div class="scroll"><table><thead><tr><th>Column name</th><th class="type">Data type</th><th>Missing</th>
    <th>Invalid</th><th>Outliers</th><th>Distinct</th><th>Health</th></tr></thead><tbody>{trs}</tbody></table></div></section>"""
    )


def compare_panel(before, after):
    delta = round(after.score - before.score, 2)
    return wrap(f"""<div class="panel"><div class="row"><h2>Quality after corrections</h2>
     <span class="pill {"warn" if delta < 0 else ""}">{delta:+.2f} points</span></div>
     <div class="compare"><span class="big">{before.score:g}</span><span class="muted">→</span>
     <span class="big gain">{after.score:g}</span><span class="muted">out of 100</span></div>
     <div class="copy">{before.flagged:,} → {after.flagged:,} flagged records · {before.rows - after.rows:,} rows removed · {after.rows:,} records retained</div></div>""")


SCORE_INFO = (
    "The score starts with the percentage of records with no findings. With a reference, "
    "multiply by (1 − 0.20 × changed fields ÷ all distinct field names across both schemas). "
    "Repeated problems on one record count once toward the score. Exact duplicates count only after their first copy. "
    "Column health excludes row-level duplicate and key checks. Outliers need review and may be valid."
)


def html_report(name, before, preview=None):
    def table(title, df):
        if df.empty:
            return ""
        return (
            '<section class="panel section"><h2>'
            + h(title)
            + '</h2><div class="scroll">'
            + df.to_html(
                index=False,
                escape=True,
                border=0,
                classes="output",
                float_format=lambda n: f"{n:,.2f}".rstrip("0").rstrip("."),
            )
            + "</div></section>"
        )

    body = f'<div class="row">{BRAND}<span class="pill gray">Inspection report</span></div>'
    body += (
        '<div class="section">'
        + heading("Quality overview", name, before)
        + "</div>"
        + overview(before, None)
    )
    body += table("Schema changes", before.drift)
    if preview is not None:
        body += '<div class="section">' + compare_panel(before, preview.report) + "</div>"
        body += table("Before and after", comparison(before, preview.report))
        actions = preview.log.Action.value_counts().rename_axis("Action").reset_index(name="Count")
        body += table("Correction log summary", actions)
        body += table("Remaining schema changes", preview.report.drift)
    body += f'<div class="note"><b>Scoring</b> · {SCORE_INFO}</div>'
    body += f'<div class="note">Anomaly check · {h(before.settings.method)} &nbsp; / &nbsp; Date convention · {"Day first" if before.settings.day_first else "Month first"} &nbsp; / &nbsp; DataWash 4.0</div>'
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>DataWash · {h(name)}</title><style>{(BASE / "theme.css").read_text(encoding="utf8")}
    body{{margin:0;background:#f6f8fa}}main{{max-width:1080px;margin:auto;padding:30px 24px}}
    .dg .output td,.dg .output th{{text-align:left;white-space:normal;overflow-wrap:anywhere}}
    @media print{{main{{padding:0}}.dg .pair{{grid-template-columns:1fr 1fr}}.panel,tr{{break-inside:avoid}}.dg .scroll{{overflow:visible}}*{{print-color-adjust:exact}}}}
    </style><main class="dg">{body}{CREDITS}</main></html>"""
