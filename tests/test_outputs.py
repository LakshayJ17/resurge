"""Tests for the report build (``resurge.outputs``): every format built from a report."""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

import pytest
from pptx import Presentation

import resurge.outputs as outputs
from resurge.outputs import tables as T
from resurge.outputs.charts import (
    CHARTS,
    COMPETITOR_PALETTE,
    TARGET_COLOR,
    build_charts,
    entity_colors,
)
from resurge.outputs.html_report import (
    CONTENT_SECURITY_POLICY,
    SCRIPT_HASH,
    render_html,
)
from resurge.outputs.pptx_builder import fit_paras, para
from resurge.sample_report import (
    HOSTILE_URLS,
    INJECTION_PAYLOADS,
    make_adversarial_report,
)
from resurge.schemas import Insight, ResearchReport, Source

try:
    from tests.fixtures.sample_report import make_minimal_report, make_sample_report
except ImportError:  # ``tests`` is not a package when collected by plain ``pytest``
    from fixtures.sample_report import make_minimal_report, make_sample_report

SECTION_IDS = [
    "summary", "landscape", "features", "pricing", "positioning", "profiles", "headtohead", "market",
    "recommendations", "risks", "battlecards", "changes", "quality", "sources", "facts",
]
DEFAULT_KEYS = {"charts", "html", "ask", "pdf", "pptx", "json"}


@pytest.fixture(scope="module")
def full(tmp_path_factory: pytest.TempPathFactory) -> tuple[ResearchReport, Path, dict]:
    out = tmp_path_factory.mktemp("full")
    report = make_sample_report()
    return report, out, outputs.publish_all(report, out)


@pytest.fixture(scope="module")
def minimal(tmp_path_factory: pytest.TempPathFactory) -> tuple[ResearchReport, Path, dict]:
    out = tmp_path_factory.mktemp("minimal")
    report = make_minimal_report()
    return report, out, outputs.publish_all(report, out)


def hostile_report() -> ResearchReport:
    """Sample report with absurdly long, control-character and markup-laden text."""
    report = make_sample_report().model_copy(deep=True)
    long = "Extremely verbose analyst prose that never ends " * 120
    es = report.executive_summary
    es.headline = "HEADLINE " + long
    es.summary = long + "\x00\x07 bell"
    es.key_findings = [Insight(text=f"Finding {i}: {long}", confidence=0.7) for i in range(14)]
    es.top_threats = [long] * 8
    report.title = "Title " + long
    report.profiles[0].summary = long
    report.profiles[0].strengths = [Insight(text=long)] * 10
    report.risks[0].title = long
    report.risks[0].mitigation = long
    report.facts[0].claim = "<script>alert('x')</script> " + long
    report.facts[0].source_urls = ["javascript:alert(1)", "https://ok.example.com/a"]
    report.sources.append(Source(url="javascript:alert(2)", domain="evil.example", title="<b>bold</b>"))
    report.head_to_head[0].verdict = long
    report.battlecards[0].why_we_win = [long] * 9
    report.changes_since_last_run = [f"Change {i}: {long}" for i in range(40)]
    return report


# --------------------------------------------------------------------------- #
# publish_all
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("which", ["full", "minimal"])
def test_publish_all_builds_every_default_format(which: str, request: pytest.FixtureRequest) -> None:
    _, out, results = request.getfixturevalue(which)
    assert DEFAULT_KEYS <= set(results)
    assert not [k for k in results if k.endswith("_error")], results
    for key in DEFAULT_KEYS - {"charts"}:
        path = Path(results[key])
        assert path.is_file() and path.stat().st_size > 0, key
        assert path.parent == out
    assert Path(results["charts"]).is_dir()


def test_publish_all_isolates_a_failing_builder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> Path:
        raise ValueError("deck exploded")

    monkeypatch.setattr(outputs, "build_pptx", boom)
    results = outputs.publish_all(make_minimal_report(), tmp_path, {"pptx", "html", "json", "nonsense"})
    assert results["pptx_error"] == "ValueError: deck exploded"
    assert "unknown format" in str(results["nonsense_error"])
    assert Path(results["html"]).is_file() and Path(results["json"]).is_file()
    assert "pptx" not in results


def test_workbook_and_csv_are_no_longer_made(full: tuple, tmp_path: Path) -> None:
    _, out, _ = full  # every default format
    assert not list(out.glob("*.xlsx")) and not list(out.glob("*.csv"))
    results = outputs.publish_all(make_minimal_report(), tmp_path, {"xlsx", "csv", "json"})
    assert "unknown format" in str(results["xlsx_error"]) and "unknown format" in str(results["csv_error"])
    assert [p.name for p in tmp_path.iterdir()] == ["report.json"]


# --------------------------------------------------------------------------- #
# Charts
# --------------------------------------------------------------------------- #
def test_full_report_produces_every_chart(full: tuple) -> None:
    _, out, _ = full
    for name in CHARTS:
        path = out / "charts" / f"{name}.png"
        assert path.is_file(), name
        assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert path.stat().st_size > 10_000


def test_minimal_report_skips_charts_without_data(tmp_path: Path) -> None:
    assert build_charts(make_minimal_report(), tmp_path) == {}


def test_hostile_report_charts_do_not_crash(tmp_path: Path) -> None:
    assert set(build_charts(hostile_report(), tmp_path)) == set(CHARTS)


def test_company_colours_are_stable_and_target_is_highlighted() -> None:
    report = make_sample_report()
    colors = entity_colors(report)
    assert colors["nimbus notes"] == TARGET_COLOR
    assert [colors["atlas docs"], colors["quill workspace"], colors["sprout wiki"]] == list(COMPETITOR_PALETTE[:3])
    assert entity_colors(report) == colors


# --------------------------------------------------------------------------- #
# PowerPoint
# --------------------------------------------------------------------------- #
def _slide_texts(slide) -> list[str]:
    return [s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text.strip()]


def _assert_shapes_inside(prs: Presentation) -> None:
    for number, slide in enumerate(prs.slides, start=1):
        for shape in slide.shapes:
            assert shape.left >= 0 and shape.top >= 0, (number, shape.name)
            assert shape.left + shape.width <= prs.slide_width + 9144, (number, shape.name)
            assert shape.top + shape.height <= prs.slide_height + 9144, (number, shape.name)


def test_pptx_full_deck(full: tuple) -> None:
    report, _, results = full
    prs = Presentation(str(results["pptx"]))
    assert (prs.slide_width, prs.slide_height) == (12192000, 6858000)
    assert len(prs.slides) > 10
    all_text = "\n".join(t for slide in prs.slides for t in _slide_texts(slide)).lower()
    for title in ("Executive summary", "Competitive landscape", "Feature comparison", "Pricing",
                  "Competitive positioning", "Atlas Docs vs Nimbus Notes", "Market dynamics", "Risk register",
                  "Battlecard: Atlas Docs", "Changes since last run", "Methodology & quality",
                  "Research roles", "Sources"):
        assert title.lower() in all_text, title  # a slide title or its section label
    assert any("Generated by Resurge" in t for t in _slide_texts(prs.slides[0]))  # the cover
    for number, slide in enumerate(prs.slides, start=1):
        if number > 1:
            assert f"Resurge {number}" in _slide_texts(slide), number  # footer with the page number
    noted = [s for s in prs.slides if s.has_notes_slide and "F-" in s.notes_slide.notes_text_frame.text]
    assert len(noted) >= 8
    assert "https://" in noted[0].notes_slide.notes_text_frame.text
    assert sum(1 for s in prs.slides for sh in s.shapes if sh.shape_type == 13) >= 5  # pictures
    _assert_shapes_inside(prs)


def test_pptx_structure_titles_and_fonts(full: tuple) -> None:
    """Cover, contents, section dividers; titles that state findings; no citation codes on slides; portable fonts."""
    _, _, results = full
    prs = Presentation(str(results["pptx"]))
    slides = list(prs.slides)
    texts = [_slide_texts(s) for s in slides]
    assert "Nimbus Notes" in texts[0] and "What's inside" in texts[1]
    for section in ("The landscape", "The competitors", "The market", "What to do", "Appendix"):
        divider = next(i for i, t in enumerate(texts) if section in t and len(t) <= 5)
        assert str(divider + 1) in texts[1], section  # the contents slide points at the divider
    flat = "\n".join(t for ts in texts for t in ts)
    assert "Atlas Docs is the biggest threat to Nimbus Notes" in flat
    assert "Sprout Wiki Cloud is the cheapest paid plan, at $5 a month" in flat
    assert not re.search(r"\bF-[0-9a-f]{6,8}\b", flat)  # citations stay in the speaker notes
    fonts = {r.font.name for s in slides for sh in s.shapes if sh.has_text_frame
             for p in sh.text_frame.paragraphs for r in p.runs}
    assert fonts <= {"Arial", "Georgia"}, fonts


def test_pptx_illustrated_cover_and_editable_tables(full: tuple) -> None:
    _, _, results = full
    prs = Presentation(str(results["pptx"]))
    cover = prs.slides[0]
    art = next(shape for shape in cover.shapes if shape.shape_type == 13)
    assert art.height == prs.slide_height
    assert all(shape.left + shape.width <= art.left for shape in cover.shapes if shape.has_text_frame)
    assert any(shape.has_table for slide in prs.slides for shape in slide.shapes)


def test_pptx_summary_continues_without_losing_sentences(tmp_path: Path) -> None:
    report = make_sample_report()
    es = report.executive_summary
    es.summary = " ".join(f"Interview {i} covered onboarding and adoption in a distributed team." for i in range(40))
    es.key_findings = [Insight(text=f"Finding number {i}.") for i in range(7)]
    prs = Presentation(str(outputs.build_pptx(report, tmp_path / "extended.pptx")))
    slides = [_slide_texts(slide) for slide in prs.slides]
    assert any("Executive summary (cont.)" in texts for texts in slides)
    assert es.summary in " ".join(" ".join(t.split()) for texts in slides for t in texts
                                   if "Interview " in t)
    counts = [sum(t.startswith("Finding number") for t in texts) for texts in slides]
    assert sum(counts) == 7 and 1 not in counts
    _assert_shapes_inside(prs)


def test_pptx_opens_in_keynote(full: tuple) -> None:
    """Keynote refuses decks whose notes master is linked but not declared (python-pptx 1.0 leaves it out)."""
    import re
    import zipfile

    _, _, results = full
    with zipfile.ZipFile(results["pptx"]) as z:
        pres = z.read("ppt/presentation.xml").decode()
        rels = z.read("ppt/_rels/presentation.xml.rels").decode()
    master_rid = re.search(r'Id="(rId\d+)"[^>]*relationships/notesMaster"', rels).group(1)
    assert f'<p:notesMasterIdLst><p:notesMasterId r:id="{master_rid}"/></p:notesMasterIdLst>' in pres
    assert pres.index("<p:sldMasterIdLst>") < pres.index("<p:notesMasterIdLst>") < pres.index("<p:sldIdLst>")
    assert 'type="screen4x3"' not in pres  # the deck is 16:9


def test_pptx_minimal_deck(minimal: tuple) -> None:
    _, _, results = minimal
    prs = Presentation(str(results["pptx"]))
    assert len(prs.slides) >= 3
    _assert_shapes_inside(prs)


def test_pptx_truncates_long_text(tmp_path: Path) -> None:
    report = hostile_report()
    charts = build_charts(report, tmp_path / "charts")
    prs = Presentation(str(outputs.build_pptx(report, tmp_path / "deck.pptx", charts)))
    longest_paragraph = 0
    ellipses = 0
    for slide in prs.slides:
        frames = [s.text_frame for s in slide.shapes if s.has_text_frame]
        frames += [c.text_frame for s in slide.shapes if s.has_table for row in s.table.rows for c in row.cells]
        for frame in frames:
            assert len(frame.text) < 3500
            for p in frame.paragraphs:
                text = "".join(r.text for r in p.runs)
                longest_paragraph = max(longest_paragraph, len(text))
                ellipses += text.endswith("...")
                assert "\x00" not in text and "\x07" not in text
    assert longest_paragraph < 700
    assert ellipses > 10
    titles = [t for slide in prs.slides for t in _slide_texts(slide)]
    assert any("(cont.)" in t for t in titles)  # long lists continue on new slides
    _assert_shapes_inside(prs)


def test_fit_paras_clips_and_reports_overflow() -> None:
    paras = [para("word " * 200, size=12, max_lines=2, bullet="\u2022") for _ in range(30)]
    fitted, overflow = fit_paras(paras, 5.0, 3.0)
    assert fitted and overflow
    assert len(fitted) + len(overflow) == 30
    assert all(p.text.endswith("...") and len(p.text) < 200 for p in fitted)


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #
def test_html_full_report(full: tuple) -> None:
    report, _, results = full
    html = Path(results["html"]).read_text(encoding="utf-8")
    for section in SECTION_IDS:
        assert f'id="{section}"' in html, section
    assert not re.search(r"<script[^>]+src=", html)
    assert not re.search(r"<link[^>]+href=", html)
    assert not re.search(r'<img[^>]+src="(?:https?:)?//', html)
    assert html.count("data:image/png;base64,") >= 6
    ids = set(re.findall(r'id="([^"]+)"', html))
    internal = re.findall(r'href="#([^"]+)"', html)
    assert internal and all(target in ids for target in internal)
    assert all(f'id="{f.id}"' in html for f in report.facts)
    assert '<sup class="cites">' in html and "tag-inferred" in html and "<details" in html
    for anchor in re.findall(r'<a [^>]*href="https?://[^"]+"[^>]*>', html):
        assert 'rel="noopener' in anchor
    assert "prefers-color-scheme: dark" in html and "@media print" in html


def test_html_minimal_report(minimal: tuple) -> None:
    _, _, results = minimal
    html = Path(results["html"]).read_text(encoding="utf-8")
    for section in ("summary", "quality", "facts"):
        assert f'id="{section}"' in html
    assert "No facts were recorded" in html


def test_html_escapes_untrusted_text() -> None:
    html = render_html(hostile_report())
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html
    assert 'href="javascript:' not in html and "<b>bold</b>" not in html


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("which", ["full", "minimal"])
def test_json_round_trip(which: str, request: pytest.FixtureRequest) -> None:
    report, _, results = request.getfixturevalue(which)
    restored = ResearchReport.model_validate_json(Path(results["json"]).read_text(encoding="utf-8"))
    assert restored == report


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #
def test_formatting_helpers() -> None:
    assert T.clip("hello wonderful world", 18) == "hello wonderful..."
    assert T.clip("hello wonderful world", 12) == "hello won..."  # boundary too far back: hard cut
    assert T.clip("short", 12) == "short"
    assert len(T.clip("x" * 500, 40)) == 40
    lines = T.wrap_lines("alpha beta gamma delta epsilon zeta eta theta", 12, max_lines=2)
    assert len(lines) == 2 and lines[-1].endswith("...")
    assert T.compact_number(1_284_000) == "1.3M" and T.compact_number(950) == "950"
    assert T.pct(0.8235) == "82%" and T.pct(None) == "-"
    assert T.fmt_usd(12) == "$12" and T.fmt_usd(7.5) == "$7.50"
    assert T.safe_url("javascript:alert(1)") is None and T.safe_url("https://a.example/x")
    assert T.clean("a\x00b\x0bc") == "abc"
    assert T.pretty_dimension("products_features") == "Products & features"


# --------------------------------------------------------------------------- #
# Content-injection hardening (adversarial fixture)
# --------------------------------------------------------------------------- #
FORMULA, CMD, AT_SUM, SCRIPT, JS_URL, MD_LINK, EVERYONE = INJECTION_PAYLOADS
UNSAFE_SCHEMES = ("javascript:", "data:", "vbscript:", "file:")


@pytest.fixture(scope="module")
def adversarial(tmp_path_factory: pytest.TempPathFactory) -> tuple[ResearchReport, Path, dict]:
    out = tmp_path_factory.mktemp("adversarial")
    report = make_adversarial_report()
    results = outputs.publish_all(report, out)
    assert not [k for k in results if k.endswith("_error")], results
    return report, out, results


def test_safe_url_allows_only_http() -> None:
    for url in HOSTILE_URLS + ("JaVaScRiPt:alert(1)", "//evil.example/x", "https:evil.example", "ftp://x.example/"):
        assert T.safe_url(url) is None, url
    assert T.safe_url("https://ok.example/a b") == "https://ok.example/a%20b"
    assert T.site_label("https://user:pw@www.evil.example:8443/x") == "evil.example"


def test_html_neutralises_injection(adversarial: tuple) -> None:
    _, _, results = adversarial
    html = Path(results["html"]).read_text(encoding="utf-8")
    assert "<script>alert" not in html and "<img src=x" not in html
    assert not re.search(r"<[a-z][^>]*\son[a-z]+=", html)  # no event-handler attribute on any tag
    assert f'<meta http-equiv="Content-Security-Policy" content="{CONTENT_SECURITY_POLICY}">' in html
    for directive in ("default-src 'none'", "img-src data:", "base-uri 'none'", "form-action 'none'"):
        assert directive in CONTENT_SECURITY_POLICY
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    digest = "sha256-" + base64.b64encode(hashlib.sha256(scripts[0].encode("utf-8")).digest()).decode()
    assert digest == SCRIPT_HASH and f"'{SCRIPT_HASH}'" in CONTENT_SECURITY_POLICY
    for href in re.findall(r'href="([^"]*)"', html):
        assert href.startswith(("#", "https://", "http://")), href
        assert not href.lower().startswith(UNSAFE_SCHEMES)
    assert 'href="https://bank.example@' not in html
    outbound = re.findall(r'<a [^>]*href="https?://[^"]*"[^>]*>', html)
    assert outbound
    for anchor in outbound:
        assert 'rel="noopener noreferrer nofollow"' in anchor and 'referrerpolicy="no-referrer"' in anchor
    assert re.findall(r'<img [^>]*src="([^"]*)"', html) and all(
        src.startswith("data:image/png;base64,") for src in re.findall(r'<img [^>]*src="([^"]*)"', html))
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_pptx_hyperlinks_are_http_only(adversarial: tuple) -> None:
    _, _, results = adversarial
    prs = Presentation(str(results["pptx"]))
    links = []
    for slide in prs.slides:
        frames = [s.text_frame for s in slide.shapes if s.has_text_frame]
        frames += [c.text_frame for s in slide.shapes if s.has_table for row in s.table.rows for c in row.cells]
        links += [r.hyperlink.address for f in frames for p in f.paragraphs for r in p.runs if r.hyperlink.address]
        if slide.has_notes_slide:
            for line in slide.notes_slide.notes_text_frame.text.splitlines():
                if line.startswith("    "):  # cited URL lines
                    assert line.strip().startswith(("http://", "https://")), line
    assert links and all(link.startswith(("http://", "https://")) for link in links)
