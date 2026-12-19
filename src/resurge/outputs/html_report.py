"""Single-file, offline HTML report rendered with Jinja2 (autoescaping on).

Charts are inlined as base64 PNG data URIs, CSS and the tiny progressive
enhancement script are inline, and nothing is fetched from the network.
Every insight shows its fact IDs as superscript links into the Facts appendix.

All report text is untrusted (web pages via LLMs), so: autoescaping is on,
every outbound ``href`` is http(s) only (``safe_url``) with
``rel="noopener noreferrer nofollow"`` and ``referrerpolicy="no-referrer"``,
and a strict Content-Security-Policy blocks everything except inline styles,
``data:`` images and the one inline script, which is allowed by its SHA-256 hash.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

from resurge.outputs.ask_page import ASK_HASH, ASK_SCRIPT, PREVIOUS_ASK_HASH
from resurge.outputs.charts import (
    CELL_STATUS,
    CHART_TITLES,
    FACT_STATUS,
    color_for,
    entity_colors,
)
from resurge.outputs.investors import investor_table
from resurge.outputs.stats import (
    SOURCE_TYPE_LABELS,
    by_the_numbers,
    evidence_by_company,
    feature_counts,
    quadrant,
    voice_of_customer,
)
from resurge.outputs.tables import (
    QUALITY_TILE_KEYS,
    RISK_CATEGORY_LABELS,
    USABLE_STATUSES,
    clamp_int,
    clip,
    compact_number,
    competitor_names,
    roles_by_stage,
    display_name,
    fact_index,
    facts_table,
    fmt_date,
    fmt_datetime,
    fmt_int,
    fmt_usd,
    insight_confidence,
    is_target,
    matrix_axes,
    metrics_by_key,
    one_line,
    pct,
    pretty_dimension,
    price_text,
    risk_band,
    risk_labels,
    risk_score,
    safe_url,
    site_label,
    sorted_recommendations,
    sorted_risks,
    sorted_sources,
    strip_codes,
    target_name,
    threat_label,
    verification_stats,
)
from resurge.outputs.views import price_summary, timeline
from resurge.schemas import ResearchReport, best_battlecards
from resurge.text import slugify

TEMPLATE_DIR = Path(__file__).parent / "templates"
TEMPLATE_NAME = "report.html.j2"

EVIDENCE_STYLE = """#evidence-panel { position:fixed; inset:0 0 0 auto; margin:0; width:min(100%,460px); max-width:none;
  height:100%; max-height:none; padding:clamp(20px,4vw,40px); border:0; border-left:1px solid var(--rule-2);
  background:var(--bg); color:var(--ink); overflow-wrap:anywhere; overscroll-behavior:contain; }
#evidence-panel::backdrop { background:rgb(16 46 38 / 32%); }
#evidence-panel button { float:right; color:var(--accent); background:none; font:inherit; cursor:pointer;
  border:0; min-height:44px; text-decoration:underline; }
#evidence-panel h2 { font:600 32px/1.4 Georgia,serif; }
#evidence-panel h3 { padding-top:14px; border-top:1px solid var(--rule-2); margin:26px 0 10px;
  color:var(--muted); text-transform:uppercase; letter-spacing:.12em; font-size:12px; }
#evidence-panel blockquote { margin:20px 0; font:italic 21px/1.45 Georgia,serif; box-shadow:inset 2px 0 var(--accent); }
#evidence-panel a { text-decoration-color:currentColor; }
@media (prefers-reduced-motion:no-preference) {
  #evidence-panel[open] { animation:slide-note .2s ease-out; }
  @keyframes slide-note { from {transform:translateX(10%); opacity:0} }
}
@media print { #evidence-panel {display:none} }
"""
EVIDENCE_DIALOG = """<dialog id="evidence-panel" aria-labelledby="evidence-title">
  <button type="button" autofocus>Close</button>
  <h2 id="evidence-title">Evidence</h2>
  <div class="evidence-body"></div>
</dialog>
"""


PREVIOUS_HASH = b"sha256-aaxda/8jTXq5lA5gc9UQV6YEH2t0rFotPcNM1J4yGg4="


_REPORT_THEME = (TEMPLATE_DIR / "theme.css").read_bytes()


def _needs_theme(head: bytes) -> bool:
    return b"--bg:" in head and b"--accent:" in head and b"/* Resurge report palette */" not in head


def is_previous_report(path: Path) -> bool:
    with path.open("rb") as handle:
        head = handle.read(4096)
    return PREVIOUS_HASH in head[:2048] or PREVIOUS_ASK_HASH in head[:2048] or _needs_theme(head)


def upgrade_report(page: bytes) -> bytes:
    """Update older report and Q&A pages in memory, leaving the archive intact."""
    if _needs_theme(page[:4096]) and _REPORT_THEME not in page:
        # Limit changes to the first stylesheet. Keep source quotes and scripts verbatim.
        page = page.replace(b"</style>", _REPORT_THEME + b"</style>", 1)
    if PREVIOUS_ASK_HASH in page[:2048]:
        before, marker, tail = page.rpartition(b"<script>")
        script, end, after = tail.partition(b"</script>")
        if marker and end and b"sha256-" + base64.b64encode(hashlib.sha256(script).digest()) == PREVIOUS_ASK_HASH:
            return before.replace(PREVIOUS_ASK_HASH, ASK_HASH.encode(), 1) + marker + ASK_SCRIPT.encode() + end + after
    previous = PREVIOUS_HASH
    if previous not in page[:2048] or b'id="fact-table"' not in page:
        return page
    before, marker, tail = page.rpartition(b"<script>")
    script, end, after = tail.partition(b"</script>")
    if not marker or not end or b"sha256-" + base64.b64encode(hashlib.sha256(script).digest()) != previous:
        return page
    before = before.replace(previous, SCRIPT_HASH.encode(), 1)
    before = before.replace(b"</style>", EVIDENCE_STYLE.encode() + b"</style>", 1)
    return before + EVIDENCE_DIALOG.encode() + marker + INLINE_SCRIPT.encode() + end + after


# Progressive enhancement only (fact filter, open <details> for deep links and
# printing); the report is fully readable without it.
INLINE_SCRIPT = """
(function () {
  var input = document.getElementById("fact-filter");
  if (input) {
    var rows = Array.prototype.slice.call(document.querySelectorAll("#fact-table tbody tr"));
    input.addEventListener("input", function () {
      var q = input.value.trim().toLowerCase();
      rows.forEach(function (row) { row.hidden = q !== "" && row.textContent.toLowerCase().indexOf(q) === -1; });
    });
  }
  // Keep the original anchors for deep links, modified clicks and browsers without dialogs.
  var panel = document.getElementById("evidence-panel");
  if (panel && panel.showModal) {
    panel.querySelector("button").onclick = function () { panel.close(); };
    panel.addEventListener("click", function (event) {
      if (event.target === panel &&
          event.clientX < panel.getBoundingClientRect().left) panel.close();
    });
    document.addEventListener("click", function (event) {
      var link = event.target.closest("a.cite");
      if (!link || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      var row = document.getElementById(link.hash.slice(1));
      if (!row || !row.matches("#fact-table .fact-row")) return;
      event.preventDefault();
      panel.querySelector("h2").textContent = "Evidence " + link.textContent;
      var body = panel.querySelector(".evidence-body");
      body.replaceChildren();
      ["Claim", "Verification", "Sources"].forEach(function (title, i) {
        var heading = document.createElement("h3");
        heading.textContent = title;
        body.appendChild(heading);
        var block = document.createElement("div");
        row.cells[i+1].childNodes.forEach(function (node) { block.appendChild(node.cloneNode(true)); });
        body.appendChild(block);
      });
      panel.showModal();
      panel.scrollTop = 0;
    });
  }
  function openTarget() {
    var id = "";
    try { id = decodeURIComponent(location.hash.slice(1)); } catch (e) { return; }
    var el = id && document.getElementById(id);
    var details = el && el.closest ? el.closest("details") : null;
    if (details) { details.open = true; }
  }
  window.addEventListener("hashchange", openTarget);
  openTarget();
  window.addEventListener("beforeprint", function () {
    Array.prototype.forEach.call(document.querySelectorAll("details"), function (d) { d.open = true; });
  });
})();
"""
SCRIPT_HASH = "sha256-" + base64.b64encode(hashlib.sha256(INLINE_SCRIPT.encode("utf-8")).digest()).decode("ascii")
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; "
    f"script-src '{SCRIPT_HASH}'; base-uri 'none'; form-action 'none'"
)

SECTION_LABELS: dict[str, str] = {
    "summary": "Summary",
    "numbers": "By the numbers",
    "landscape": "Landscape",
    "features": "Features",
    "pricing": "Pricing",
    "positioning": "Positioning",
    "profiles": "Competitors",
    "headtohead": "Head to head",
    "market": "Market",
    "recommendations": "Action plan",
    "risks": "Risks",
    "battlecards": "Battlecards",
    "investors": "For investors",
    "changes": "Changes",
    "quality": "How it was made",
    "sources": "Sources",
    "facts": "Evidence",
}


def anchor(fact_id: str) -> Markup:
    """HTML id for a fact (``F-1a2b3c4d`` stays as is; anything odd is slugified). Only letters, digits, - and _,
    so it is safe as markup."""
    text = one_line(fact_id)
    if text and all(ch.isalnum() or ch in "-_" for ch in text):
        return Markup(text)
    return Markup("fact-" + slugify(text, 60, unique=True, fallback="unknown"))


def conf_class(value: float | None) -> str:
    """CSS class for a confidence value."""
    if value is None:
        return "conf-na"
    return "conf-high" if value >= 0.8 else "conf-mid" if value >= 0.6 else "conf-low"


def _data_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


@lru_cache(maxsize=1)
def _environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        # Citation codes the models wrote into their text ("[F-1a2b3c4d]") never reach the page: citations are the
        # numbered links. Markup (ids, anchors, chart data) passes through untouched.
        finalize=lambda value: strip_codes(value) if isinstance(value, str) and not isinstance(value, Markup) else value,
    )
    env.filters.update(
        pct=pct,
        num=fmt_int,
        compact=compact_number,
        usd=fmt_usd,
        dim=pretty_dimension,
        clip=clip,
        url=safe_url,
        domain=site_label,
        anchor=anchor,
        conf_class=conf_class,
        threat_label=threat_label,
        price=price_text,
    )
    return env


def _context(report: ResearchReport, charts: Mapping[str, Path | str] | None) -> dict[str, Any]:
    facts = fact_index(report)
    colors = entity_colors(report)

    def color(name: str) -> str:
        return color_for(colors, name)

    def confidence(insight: Any) -> float | None:
        return insight_confidence(insight, facts)

    chart_uris = {
        name: Markup(_data_uri(Path(path))) for name, path in (charts or {}).items() if path and Path(path).is_file()
    }

    listed = {c.name.casefold(): c for c in report.competitors}
    landscape = []
    for name in competitor_names(report):
        profile = report.profile(name)
        comp = listed.get(name.casefold())
        if profile is None and comp is None:
            continue
        level = profile.threat_level if profile else None
        website = (profile.website if profile and profile.website else None) or (comp.website if comp else None)
        landscape.append({
            "name": name,
            "anchor": "profile-" + slugify(name, 60, unique=True),
            "has_profile": profile is not None,
            "color": color(name),
            "category": one_line((profile.category if profile and profile.category else None)
                                 or (comp.category if comp else "")).title(),
            "summary": (profile.summary if profile and profile.summary else None)
            or (comp.description if comp and comp.description else ""),
            "website": safe_url(website),
            "threat": clamp_int(level, 1, 5) if level is not None else None,
        })

    features, companies, cells = matrix_axes(report)
    matrix_rows = []
    for feature in features:
        row_cells = []
        for company in companies:
            cell = cells.get((feature, company))
            status = cell.status if cell else "unknown"
            style = CELL_STATUS.get(status, CELL_STATUS["unknown"])
            row_cells.append({
                "status": status,
                "glyph": style.glyph,
                "label": style.label,
                "note": one_line(cell.note) if cell and cell.note else "",
                "fact_ids": list(cell.fact_ids) if cell else [],
            })
        matrix_rows.append({"feature": feature, "cells": row_cells})

    labels = risk_labels(report)
    risks = [
        {
            "r": r,
            "label": labels[r.id],
            "score": risk_score(r),
            "band": risk_band(risk_score(r)),
            "category": RISK_CATEGORY_LABELS.get(r.category, r.category),
            "likelihood": clamp_int(r.likelihood, 1, 5),
            "impact": clamp_int(r.impact, 1, 5),
        }
        for r in sorted_risks(report)
    ]

    order = [f[0] for f in facts_table(report).rows]
    fact_rows = [
        {
            "f": facts[str(fid)],
            "anchor": anchor(str(fid)),
            "status": FACT_STATUS.get(facts[str(fid)].status, FACT_STATUS["pending"]),
            "dimension": pretty_dimension(facts[str(fid)].dimension),
            "links": [(u, site_label(u) or u) for u in (safe_url(x) for x in facts[str(fid)].source_urls) if u],
        }
        for fid in order
        if str(fid) in facts
    ]

    cite_no = {row["f"].id: n for n, row in enumerate(fact_rows, start=1)}
    graphics = _graphics(report, facts, color)
    numbers = by_the_numbers(report)
    target = display_name(target_name(report))
    names = [display_name(n) for n in competitor_names(report)]

    es = report.executive_summary
    market = report.market
    inv = investor_table(report)
    sections = {
        "summary": True,
        "numbers": bool(numbers),
        "landscape": bool(landscape),
        "features": bool(features and companies),
        "pricing": any(p.pricing for p in report.profiles),
        "positioning": len(report.positioning.points) >= 1,
        "profiles": bool(report.profiles),
        "headtohead": bool(report.head_to_head),
        "market": bool(market.summary or market.trends),
        "recommendations": bool(report.recommendations or market.white_space),
        "risks": bool(report.risks),
        "battlecards": bool(report.battlecards),
        "investors": inv is not None,
        "changes": bool(report.changes_since_last_run),
        "quality": True,
        "sources": bool(report.sources),
        "facts": True,
    }
    return {
        "csp": Markup(CONTENT_SECURITY_POLICY),
        "inline_script": Markup(INLINE_SCRIPT),
        "evidence_style": Markup(EVIDENCE_STYLE),
        "evidence_dialog": Markup(EVIDENCE_DIALOG),
        "r": report,
        "es": es,
        "title": f"{target}: research report",
        "solo": not report.competitors,
        "target": target,
        "compared": (", ".join(names[:-1]) + f" and {names[-1]}") if len(names) > 1 else "".join(names),
        "numbers": numbers,
        "cite_no": cite_no,
        "display": display_name,
        "date": fmt_date(report.created_at),
        "generated": fmt_datetime(report.created_at),
        "charts": chart_uris,
        "chart_titles": CHART_TITLES,
        "facts": facts,
        "color": color,
        "confidence": confidence,
        "hero_metrics": metrics_by_key(report, ("competitors", "sources", "facts_usable", "verification_rate", "quality_score")),
        "quality_metrics": metrics_by_key(report, (*QUALITY_TILE_KEYS, "searches", "pages_fetched", "duration")),
        "landscape": landscape,
        "matrix": {"companies": companies, "rows": matrix_rows},
        "cell_status": CELL_STATUS,
        "profiles": [{"p": p, "anchor": "profile-" + slugify(p.name, 60, unique=True), "color": color(p.name)}
                     for p in report.profiles],
        "recommendations": sorted_recommendations(report),
        "battlecards": best_battlecards(report.battlecards),
        **graphics,
        "risks": risks,
        "inv": inv,
        "model_usage": sorted(report.metrics.model_usage, key=lambda u: -u.calls),
        "roles_by_stage": roles_by_stage(report),
        "sources": [{"s": s, "url": safe_url(s.url)} for s in sorted_sources(report)],
        "fact_rows": fact_rows,
        "fact_status": FACT_STATUS,
        "toc": [(key, "The company" if key == "profiles" and not report.competitors else SECTION_LABELS[key])
                for key, show in sections.items() if show],
        "show": sections,
    }


SOURCE_ORDER = ("official", "news", "review", "community", "reference", "code", "social", "other")
TIMEFRAMES = (("now", "Now", "next 30 days"), ("next", "Next", "30 to 90 days"), ("later", "Later", "after 90 days"))


def _share(part: float, whole: float) -> float:
    return round(100 * part / whole, 1) if whole else 0.0


def _graphics(report: ResearchReport, facts: Mapping[str, Any], color: Any) -> dict[str, Any]:
    """Numbers for the page's drawn graphics: scorecards, the roadmap, the pipeline and the split bars."""

    caps = {name.casefold(): c for name, c in feature_counts(report)}
    n_caps = len(report.feature_matrix.features)
    evidence = {name.casefold(): c for name, c in evidence_by_company(report)}
    most_facts = max((sum(c.values()) for c in evidence.values()), default=0)
    voice = {name.casefold(): (praise, complaints) for name, praise, complaints, _ in voice_of_customer(report)}
    most_voice = max((max(v) for v in voice.values()), default=0)
    moves = timeline(report, facts)
    usable = [f for f in report.facts if f.status in USABLE_STATUSES]

    ordered = sorted(report.profiles, key=lambda p: (not is_target(p.name, report), -(p.threat_level or 0)))
    scorecard = []
    for p in ordered:
        key = p.name.casefold()
        cap = caps.get(key)
        ps = price_summary(p)
        if ps.entry and ps.entry.monthly:
            cheapest = f"{fmt_usd(ps.entry.monthly)}/mo"
        else:
            cheapest = "Free plan" if ps.free else "Not listed" if p.pricing else ""
        total = sum(evidence.get(key, {}).values())
        praise, complaints = voice.get(key, (0, 0))
        latest = next((m for m in moves if m.competitor == p.name and m.sort[0]), None)
        topics: dict[str, int] = {}
        for f in usable:
            if f.competitor.casefold() == key:
                topics[pretty_dimension(f.dimension)] = topics.get(pretty_dimension(f.dimension), 0) + 1
        top_topic = max(topics.values(), default=0)
        scorecard.append({
            "name": display_name(p.name), "anchor": "profile-" + slugify(p.name, 60, unique=True), "color": color(p.name),
            "is_target": is_target(p.name, report),
            "threat": clamp_int(p.threat_level, 1, 5) if p.threat_level is not None else None,
            "caps": cap["yes"] if cap else None, "caps_partial": cap["partial"] if cap else 0, "caps_total": n_caps,
            "caps_pct": _share(cap["yes"], n_caps) if cap else 0, "caps_partial_pct": _share(cap["partial"], n_caps) if cap else 0,
            "cheapest": cheapest,
            "facts": total, "facts_pct": _share(total, most_facts),
            "praise": praise, "complaints": complaints,
            "praise_pct": _share(praise, most_voice), "complaints_pct": _share(complaints, most_voice),
            "latest": latest.when if latest else "",
            "topics": [(t, n, _share(n, top_topic)) for t, n in sorted(topics.items(), key=lambda kv: -kv[1])[:6]],
        })

    numbered = list(enumerate(sorted_recommendations(report), start=1))
    lanes = [{"key": key, "title": title, "span": span,
              "actions": [{"n": n, "r": r, "kind": quadrant(r)} for n, r in numbered if r.timeframe == key]}
             for key, title, span in TIMEFRAMES]

    head_to_head = []
    for h in report.head_to_head:
        they, we = len(h.they_win), len(h.we_win)
        head_to_head.append({"h": h, "name": display_name(h.competitor), "color": color(h.competitor),
                             "they": they, "we": we, "they_pct": _share(they, they + we)})

    stats = verification_stats(report)
    m = report.metrics
    pipeline = [(label, value) for label, value in (
        ("Searches run", m.searches), ("Pages read", m.pages_fetched), ("Claims extracted", stats.total),
        ("Quote found on the page", stats.grounded), ("Verified by a second model", stats.usable)) if value]

    by_type: dict[str, int] = {}
    for s in report.sources:
        by_type[s.source_type] = by_type.get(s.source_type, 0) + 1
    source_split = [(k, SOURCE_TYPE_LABELS.get(k, k.title()), by_type[k], _share(by_type[k], len(report.sources)))
                    for k in SOURCE_ORDER if by_type.get(k)]
    status_split = [(cls, label, n, _share(n, stats.total)) for cls, label, n in (
        ("supported", "Supported", sum(1 for f in report.facts if f.status == "supported")),
        ("partial", "Partly supported", sum(1 for f in report.facts if f.status == "partial")),
        ("failed", "Failed the check", stats.failed), ("pending", "Not yet checked", stats.pending)) if n]
    return {"scorecard": scorecard, "lanes": lanes, "head_to_head": head_to_head, "pipeline": pipeline,
            "source_split": source_split, "status_split": status_split}


def render_html(report: ResearchReport, charts: Mapping[str, Path | str] | None = None) -> str:
    """Render the report to an HTML string."""
    return _environment().get_template(TEMPLATE_NAME).render(**_context(report, charts))


def build_html(report: ResearchReport, path: Path, charts: Mapping[str, Path | str] | None = None) -> Path:
    """Write the self-contained HTML report to ``path``."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(report, charts), encoding="utf-8")
    return out

