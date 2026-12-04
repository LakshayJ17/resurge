"""The "Ask the research" chat page, and the shared view helpers the report builders use."""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

import pytest

from resurge.outputs import publish_all
from resurge.outputs.ask_page import ASK_HASH, ASK_SCRIPT, build_ask
from resurge.outputs.views import matrix_view, parse_when, price_summary
from resurge.sample_report import make_adversarial_report
from resurge.schemas import (
    CompetitorProfile, FeatureCell, FeatureMatrix, HeadToHead, Insight, PricingTier, Recommendation,
)

try:
    from tests.fixtures.sample_report import make_minimal_report, make_sample_report
except ImportError:  # pragma: no cover
    from fixtures.sample_report import make_minimal_report, make_sample_report


def test_ask_page_has_csp_and_only_the_hashed_script(tmp_path: Path) -> None:
    report = make_sample_report()
    html = build_ask(report, tmp_path / "ask.html").read_text()
    digest = "sha256-" + base64.b64encode(hashlib.sha256(ASK_SCRIPT.encode()).digest()).decode()
    assert digest == ASK_HASH
    assert re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S) == [ASK_SCRIPT]
    assert f"'{ASK_HASH}'" in html and "connect-src 'self'" in html and "default-src 'none'" in html
    assert f'data-run="{report.run_id}"' in html and 'href="report.html"' in html
    assert f"resurge chat {report.run_id}" in html and "resurge ui" not in html


def test_ask_page_minimal_and_hostile_reports(tmp_path: Path) -> None:
    build_ask(make_minimal_report(), tmp_path / "min.html")
    html = build_ask(make_adversarial_report(), tmp_path / "evil.html").read_text()
    assert len(re.findall(r"<script\b", html, re.I)) == 1
    assert "<img src=x" not in html and not re.search(r"<[a-z][^>]*\son[a-z]+=", html)


def test_publish_all_builds_the_report_and_ask_page(tmp_path: Path) -> None:
    res = publish_all(make_sample_report(), tmp_path, {"html", "ask"})
    assert Path(res["html"]).name == "report.html" and Path(res["ask"]).name == "ask.html"
    assert not (tmp_path / "site").exists()


def test_seat_costs_and_price_summary() -> None:
    p = CompetitorProfile(name="Acme", pricing=[
        PricingTier(name="Free", price="$0", price_monthly_usd=0),
        PricingTier(name="Pro", price="$12/user/mo", price_monthly_usd=12, per_seat=True),
        PricingTier(name="Studio", price="$99/mo", price_monthly_usd=99, per_seat=False),
        PricingTier(name="Enterprise", price="Contact sales")])
    ps = price_summary(p)
    assert ps.free.tier.name == "Free" and ps.entry.tier.name == "Pro" and ps.top.tier.name == "Studio"
    assert ps.custom.tier.name == "Enterprise"
    pro = next(t for t in ps.tiers if t.tier.name == "Pro")
    studio = next(t for t in ps.tiers if t.tier.name == "Studio")
    assert pro.annual == {10: 1440, 50: 7200, 200: 28800} and studio.annual[200] == 99 * 12


def test_feature_differentiators_never_treat_unknown_as_yes() -> None:
    from resurge.schemas import ResearchBrief, ResearchReport

    fm = FeatureMatrix(features=["SSO", "Offline", "AI"], competitors=["Us", "A", "B"], cells=[
        FeatureCell(feature="SSO", competitor="Us", status="yes"), FeatureCell(feature="SSO", competitor="A", status="unknown"),
        FeatureCell(feature="SSO", competitor="B", status="yes"),
        FeatureCell(feature="Offline", competitor="Us", status="unknown"), FeatureCell(feature="Offline", competitor="A", status="yes"),
        FeatureCell(feature="AI", competitor="Us", status="yes"), FeatureCell(feature="AI", competitor="A", status="yes"),
        FeatureCell(feature="AI", competitor="B", status="yes")])
    mv = matrix_view(ResearchReport(run_id="r", brief=ResearchBrief(target="Us"), feature_matrix=fm), "Us")
    assert mv.table_stakes == ["AI"] and mv.you_lead == [("SSO", ["A"])] and mv.you_trail == [("Offline", ["A"])]
    assert mv.subjects[0] == "Us"


@pytest.mark.parametrize("text,label", [("Sep 2026: acquired", "Sep 2026"), ("on 2026-03-04", "Mar 2026"),
                                        ("September 4, 2026", "Sep 2026"), ("in 2025", "2025"), ("no date", None)])
def test_parse_when(text, label) -> None:
    got = parse_when(text)
    assert (got[1] if got else None) == label


def test_recommendation_defaults_are_backward_compatible() -> None:
    r = Recommendation(title="x")
    assert r.timeframe == "next" and r.first_step == "" and r.competitors == []


def test_deck_shows_head_to_head_and_action_plan(tmp_path: Path) -> None:
    from pptx import Presentation

    report = make_sample_report()
    comp = next(p.name for p in report.profiles if p.category != "target")
    report.head_to_head = [HeadToHead(competitor=comp, they_win=[Insight(text="Cheaper entry plan")],
                                      we_win=[Insight(text="Faster sync")], verdict="Teams on a budget pick them")]
    report.recommendations[0].first_step = "Publish a migration guide"
    res = publish_all(report, tmp_path, {"pptx"})
    def texts(shapes):
        for sh in shapes:
            if sh.shape_type == 6:  # group
                yield from texts(sh.shapes)
            if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                yield sh.text_frame.text
            if getattr(sh, "has_table", False) and sh.has_table:
                yield from (c.text for row in sh.table.rows for c in row.cells)
    text = " ".join(t for slide in Presentation(res["pptx"]).slides for t in texts(slide.shapes))
    assert f"{comp} vs" in text and "Why buyers pick" in text and "First step: Publish a migration guide" in text
