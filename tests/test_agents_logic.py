"""Unit tests for the deterministic decision logic inside the roles (no LLM, no network)."""

from __future__ import annotations

from collections import defaultdict

from resurge.agents.base import InsightOut, plausible_official, valid_ids
from resurge.agents.company_profiler import _fill_tagged_fields, to_insights
from resurge.agents.fact_checker import _excerpt
from resurge.agents.fact_extractor import _norm_eid
from resurge.agents.org import DIMENSIONS, ORG, match_dimension
from resurge.agents.research_agent import _skip_fetch
from resurge.checks import detect_conflicts
from resurge.budget import Budget
from resurge.pricing import grounded_monthly_usd
from resurge.schemas import CompetitorProfile, Fact


def _fact(fid: str, claim: str, comp: str = "Acme", dim: str = "pricing", conf: float = 0.8, status="supported") -> Fact:
    return Fact(id=fid, competitor=comp, dimension=dim, claim=claim, status=status, confidence=conf, grounded=True)


def test_valid_ids_sanitises_llm_citations():
    allowed = {"F-1a2b3c4d", "F-deadbeef"}
    assert valid_ids(["[F-1A2B3C4D]", "deadbeef", "F-00000000", "", None], allowed) == ["F-1a2b3c4d", "F-deadbeef"]


def test_match_dimension_maps_free_text():
    assert match_dimension("Pricing & plans") == "pricing"
    assert match_dimension("AI features") in ("technology", "products_features")
    assert match_dimension("customer reviews") == "customer_sentiment"
    assert match_dimension("funding") == "funding_financials"
    assert match_dimension("zzz") is None
    assert set(DIMENSIONS) >= {"pricing", "overview", "recent_news"}


def test_org_chart_is_complete():
    depts = {p.stage for p in ORG.values()}
    assert len(ORG) == 13 and len(depts) == 6
    assert all(p.role for p in ORG.values())  # every role is backed by a model; plain code is not a role
    assert len({p.title for p in ORG.values()}) == len(ORG)  # every title is unique


def test_plausible_official_site_detection():
    assert plausible_official("ClickUp", "https://clickup.com/pricing")
    assert plausible_official("Coda", "https://coda.io")
    assert not plausible_official("Coda", "https://www.g2.com/products/coda")
    assert plausible_official("Atlas Docs", "https://atlasdocs.io/")


def test_intake_keeps_only_results_about_the_stated_site():
    # fix-it.ai was once described from fixit.ru, a logistics namesake, and got DHL, UPS and FedEx as competitors
    from resurge.agents.brief_writer import BriefWriter
    from resurge.schemas import SearchResult

    def r(url: str, title: str = "", snippet: str = "") -> SearchResult:
        return SearchResult(url=url, title=title, snippet=snippet)

    about = BriefWriter._about_site
    assert about(r("https://fix-it.ai/pricing"), "fix-it.ai")
    assert about(r("https://www.fix-it.ai/"), "fix-it.ai")
    assert about(r("https://news.example.com/a", "Fix-it.ai raises a seed round"), "fix-it.ai")
    assert not about(r("https://fixit.ru/", "Fix-it: distribution and logistics"), "fix-it.ai")
    assert not about(r("https://notfix-it.ai/"), "fix-it.ai")


def test_a_website_target_gets_the_sites_own_name_and_self_description():
    from resurge.agents.brief_writer import BriefWriter
    from resurge.input_guard import website_input
    from resurge.tools.fetch import extract_html, site_about

    assert website_input("https://www.fix-it.ai") == ("Fix-it", "https://fix-it.ai")
    assert website_input("Notion") is None
    # only a name guessed from the address may be replaced by the one the site uses
    assert BriefWriter._named_from_domain("Fix-it", "fix-it.ai")
    assert BriefWriter._named_from_domain("Linear", "linear.app")
    assert not BriefWriter._named_from_domain("Fixit AI", "fix-it.ai")

    # what the site says it is, outside its visible text, leads the page text
    html = ('<html><head><title>Fixit AI</title><meta name="description" content="An AI revenue platform.">'
            '<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"SoftwareApplication",'
            '"applicationSubCategory":"Real Estate CRM"},{"@type":"Organization","industry":"Real Estate Technology"},'
            '{"@type":"BreadcrumbList","description":"ignored"}]}</script><script type="application/ld+json">{bad</script>'
            '</head><body><main><h1>Create demand</h1><p>' + "Fixit connects campaigns to qualified buyers. " * 12
            + "</p></main></body></html>")
    about = site_about(html, "An AI revenue platform.")
    assert about == "An AI revenue platform. | Real Estate CRM | Real Estate Technology"
    text, title, _ = extract_html(html, "https://fix-it.ai/")
    assert text.startswith("About this site: An AI revenue platform.") and "Fixit connects campaigns" in text
    assert site_about("<p>plain page</p>") == ""


def test_quote_grounded_monthly_prices():
    assert grounded_monthly_usd(10, "Pro costs $120 per user per year") == 10
    assert grounded_monthly_usd(8.33, "Pro costs $100 per year") == 8.33
    assert grounded_monthly_usd(10, "Pro costs $120 per month") is None
    assert grounded_monthly_usd(12, "Pro costs $12 per seat monthly, billed annually") == 12
    assert grounded_monthly_usd(10.01, "Pro costs $10 per user per month") is None
    assert grounded_monthly_usd(120, "Pro is $12/month or $120/year") is None
    assert grounded_monthly_usd(10, "Pro is $12/month or $120/year") is None
    assert grounded_monthly_usd(20, "Enterprise offers custom pricing for 20 seats") is None
    assert grounded_monthly_usd(0, "Pro offers a free trial") is None
    assert grounded_monthly_usd(0, "Free costs $0 per month") == 0
    assert grounded_monthly_usd(12, "Pro costs A$12 per month") is None
    assert grounded_monthly_usd(12, "Pro costs €12 ($13 USD) per month") is None


def test_tagged_facts_fill_profile_by_confidence_and_tier_name():
    def fact(fid, **fields):
        return Fact(id=fid, competitor="Linear", dimension="overview", status="supported", **fields)

    hq = fact("hq", claim="Linear is based in San Francisco.", field="headquarters", value="San Francisco",
              confidence=0.9)
    tier = fact("tier", claim="The Team plan costs $77 per seat.", field="pricing_tier", tier_name="Team",
                price_monthly_usd=77, value="$77 per seat", quote="The Team plan costs $12 per seat monthly.",
                billing="monthly", per_seat=True, confidence=0.9)
    profile = CompetitorProfile(name="Linear")
    _fill_tagged_fields(profile, [
        fact("other-hq", claim="Linear is based in Oakland.", field="headquarters", value="Oakland", confidence=0.5),
        fact("untagged", claim="Linear was founded in 2019.", value="2019"),
        fact("duplicate", claim="Team costs $77.", field="pricing_tier", tier_name=" team ", price_monthly_usd=77,
             quote="Team costs $77.", confidence=0.5),
        hq, tier,
    ])
    assert profile.headquarters == "San Francisco"
    assert profile.founded is None
    assert tier.price_monthly_usd is None
    assert len(profile.pricing) == 1
    plan = profile.pricing[0]
    assert plan.price == tier.quote
    assert (plan.name, plan.price_monthly_usd, plan.billing, plan.per_seat, plan.fact_ids) == (
        "Team", None, "monthly", True, ["tier"],
    )


def test_insight_labelling():
    facts = [_fact("F-00000001", "Acme Pro costs $120 per year per user")]
    by_id = {f.id: f for f in facts}
    ins = to_insights([InsightOut(text="Cheap", fact_ids=["F-00000001"]), InsightOut(text="Loved", fact_ids=["F-9"])],
                      set(by_id), by_id)
    assert not ins[0].inferred and ins[0].confidence == 0.8
    assert ins[1].inferred and ins[1].fact_ids == []


def test_conflict_detection_downweights_weaker_variant():
    a = _fact("F-0000000a", "Acme Pro plan costs $10 per user per month", conf=0.9)
    b = _fact("F-0000000b", "Acme Pro plan costs $15 per user per month", conf=0.6)
    groups = defaultdict(list)
    groups[("acme", "pricing")] += [a, b]
    notes = detect_conflicts(groups)
    assert notes and "Conflict" in notes[0]
    assert b.confidence < 0.6 and a.confidence == 0.9


def test_evidence_id_normalisation_and_fetch_skips():
    assert _norm_eid("[E-1A2B3C4D]") == "E-1a2b3c4d"
    assert _norm_eid("1a2b3c4d") == "E-1a2b3c4d"
    assert _skip_fetch("https://apps.apple.com/us/app/notion/id1232780281")
    assert _skip_fetch("https://www.youtube.com/watch?v=x")
    assert not _skip_fetch("https://www.notion.com/pricing")


def test_excerpt_centres_on_quote():
    text = "intro " * 200 + "Acme Pro costs $12 per user per month." + " outro" * 200
    ex = _excerpt(text, "Acme Pro costs $12 per user")
    assert "$12" in ex and len(ex) < 1000


def test_budget_reserve_protects_analysis():
    b = Budget()
    b.reserved_llm_calls = 10
    b.used["llm_calls"] = b.limits.llm_calls - 10
    assert not b.can("llm_calls")  # research is blocked...
    b.reserved_llm_calls = 0
    assert b.can("llm_calls")  # ...but analysis can still run
    assert b.limits.research_agent_steps >= 1


# --------------------------------------------------------------------------- regressions from the live run
def test_forgiving_parser_handles_small_model_quirks():
    from typing import Literal

    from resurge.llm import LLMModel

    class Tier(LLMModel):
        name: str
        price: str = ""
        price_monthly_usd: float | None = None
        status: Literal["yes", "no", "partial", "unknown"] = "unknown"
        rating: int = 3

    t = Tier.model_validate({"name": "Pro", "price": None, "price_monthly_usd": "$10.50 / user / month",
                             "status": "Yes", "rating": "4/5"})
    assert (t.price, t.price_monthly_usd, t.status, t.rating) == ("", 10.5, "yes", 4)
    t2 = Tier.model_validate({"name": "Ent", "price_monthly_usd": "Contact sales", "status": "maybe"})
    assert t2.price_monthly_usd is None and t2.status == "unknown"


def test_claim_dimension_fallback():
    from resurge.agents.fact_extractor import claim_dimension

    assert claim_dimension("Acme Pro costs $12 per user per month", {"pricing", "overview"}) == "pricing"
    assert claim_dimension("Acme raised a $40M Series B", {"funding_financials", "recent_news"}) == "funding_financials"
    assert claim_dimension("Acme is used by 50K+ organizations", {"target_customers"}) == "target_customers"
    assert claim_dimension("Something vague", {"pricing"}) is None


def test_namesake_domains_are_flagged():
    from types import SimpleNamespace

    from resurge.agents.fact_checker import _namesake

    ctx = SimpleNamespace(official_set=lambda s: {"coda.io"} if s == "Coda" else {"notion.com", "notion.so"})
    assert _namesake(ctx, "Coda", "coda.co", "other")          # Coda Payments != Coda docs
    assert not _namesake(ctx, "Coda", "coda.io", "official")
    assert not _namesake(ctx, "Coda", "g2.com", "review")
    assert not _namesake(ctx, "Notion", "notion.so", "other")  # learned official redirect


async def test_single_model_never_dead_ends(monkeypatch):
    import httpx

    from resurge.config import Settings
    from resurge.llm import LLMGateway, LLMModel
    from resurge.llm.registry import ModelSpec, ProviderSpec, Registry, RoleSpec
    from resurge.storage import Storage

    class Out(LLMModel):
        n: int

    monkeypatch.setenv("ONLY_KEY", "k")
    reg = Registry({"solo": ProviderSpec(name="solo", base_url="https://solo.test/v1", api_key_env=["ONLY_KEY"])},
                   {"solo/m": ModelSpec(provider="solo", name="m", family="x", tags={"analysis"})},
                   {"r": RoleSpec(name="r", tags=["analysis"])}, {})
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        content = '{"n": "oops"}' if calls["n"] < 3 else '{"n": 7}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}], "usage": {}})

    gw = LLMGateway(reg, Storage(":memory:"), Settings(), budget=Budget())
    gw.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    obj, _ = await gw.complete_json(role="r", system="s", user="u", schema=Out, max_attempts=3)
    assert obj.n == 7 and calls["n"] == 3  # third attempt reused the only model instead of failing
    await gw.aclose()


def test_watch_diff_ignores_rephrasing_and_detects_changes():
    from resurge.pipeline.orchestrator import diff_facts

    old = [{"competitor": "Coda", "dimension": "pricing", "claim": "Coda Pro plan costs $10 per user per month"},
           {"competitor": "Coda", "dimension": "target_customers", "claim": "Coda targets teams and enterprises"}]
    new = [_fact("F-00000011", "Coda's Pro plan costs $12 per user per month", comp="Coda"),
           _fact("F-00000012", "Coda targets Team and Enterprise customers", comp="Coda", dim="target_customers"),
           _fact("F-00000013", "Coda launched an MCP server for AI agents", comp="Coda", dim="recent_news")]
    out = diff_facts(old, new)
    assert out[0].startswith("Changed (Coda, pricing)") and "$10" in out[0] and "$12" in out[0]
    assert any(x.startswith("New (Coda, recent_news)") for x in out)
    assert not any("target_customers" in x for x in out)  # rephrasing is not news


def test_other_entity_notes_override_verdict():
    from resurge.agents.fact_checker import OTHER_ENTITY

    assert OTHER_ENTITY.search("The news article is about ClickHouse, not ClickUp.")
    assert OTHER_ENTITY.search("Different company in source.")
    assert not OTHER_ENTITY.search("The quote does not mention the percentage.")


def test_curator_gates_retirement_on_evidence():
    from types import SimpleNamespace

    from resurge.agents.run_reviewer import LessonOut, RunReviewer
    from resurge.storage import Storage

    st = Storage(":memory:")
    st.upsert_lesson("L-good01", "fact_checker", "Check the subject identity against the official domain.", "r0")
    st.lesson_feedback(["L-good01"], helpful=2, used=True)
    st.upsert_lesson("L-bad001", "fact_checker", "Always mark news sources as unsupported.", "r0")
    st.lesson_feedback(["L-bad001"], harmful=2, used=True)
    reviewer = RunReviewer.__new__(RunReviewer)
    reviewer.ctx = SimpleNamespace(storage=st)
    reviewer.curate([LessonOut(role="fact_checker", op="retire", target_id="L-good01"),
                 LessonOut(role="fact_checker", op="retire", target_id="L-bad001")], "r1")
    active = {x["id"] for x in st.all_lessons()}
    assert "L-good01" in active and "L-bad001" not in active


def test_feature_absence_requires_evidence():
    from resurge.agents.strategy_analyst import _mentions_feature

    plans = _fact("F-0000a123", "ClickUp offers plans for different team sizes, from free to enterprise.")
    ai = _fact("F-0000a124", "ClickUp Brain is an AI assistant built into every workspace.")
    assert not _mentions_feature("AI assistant", [plans])  # a 'No' citing this would be downgraded to unknown
    assert _mentions_feature("AI assistant", [ai])
    assert _mentions_feature("Real-time collaboration", [_fact("F-0000a125", "Coda offers collaborative docs")])


def test_a_reviewer_sees_every_fact_the_text_cites():
    # with more than 60 facts, a cited one outside the most confident 60 looked unverified to the QA reviewer
    from resurge.agents.reviewer import facts_for_review

    facts = [_fact(f"F-{i:08x}", f"Claim {i}") for i in range(80)]
    for i, f in enumerate(facts):
        f.confidence = 1 - i / 100
    listed = facts_for_review(facts, "Profile ... [F-0000004f]", limit=60)
    assert "[F-0000004f] Claim 79" in listed and listed.count("\n") == 59
    assert "[F-00000000]" in listed and "[F-0000003c]" not in listed


def test_the_first_research_round_leaves_room_for_the_focus_stage():
    from resurge.agents.research_agent import share_for
    from resurge.budget import Budget

    b = Budget()
    full = share_for(b, 4)
    held = share_for(b, 4, hold=(8, 8))
    assert full.pages == 10 and held.pages == 10  # 48 pages: 4 companies still get 10 each
    assert 4 * held.pages + 8 <= b.limits.pages and 4 * held.searches + 8 <= b.limits.searches


def test_a_malformed_review_is_sent_back():
    from resurge.agents.reviewer import ReviewOutput, _review_problems

    assert _review_problems(ReviewOutput(score=8, issues=["Market: the trend claim cites no fact"])) == []
    assert _review_problems(ReviewOutput(issues=["Market: weak"]))  # no score given
    assert _review_problems(ReviewOutput(score=5, issues=["['F-b795c4d2', 'F-3f44120e']"]))  # only fact IDs
    assert _review_problems(ReviewOutput(score=5))  # a low score with no reasons


async def test_with_no_pages_left_a_read_uses_the_search_snippets():
    # agents spent their pages on the first topics; recent news then came back empty for every company
    from types import SimpleNamespace

    from resurge.agents.research_agent import ResearchAgent, Seen, Share
    from resurge.budget import Budget
    from resurge.schemas import ResearchQuestion, SearchResult

    got = {}

    async def read(subject, urls, snippets):
        got.update(urls=urls, snippets=snippets)
        return []
    a = object.__new__(ResearchAgent)
    a.ctx = SimpleNamespace(budget=Budget(), fetched_urls=set())
    a.tools, a.subject = SimpleNamespace(read=read), SimpleNamespace(name="Jira")
    a.share = Share(steps=6, searches=8, pages=10, used_pages=10)
    a.read_urls, a.unextracted, a.say = set(), set(), lambda *x: None
    a.questions = {"recent_news": ResearchQuestion(id="Q-1", competitor="Jira", dimension="recent_news", question="?")}
    news = SearchResult(title="Atlassian launches Rovo", url="https://news.example/a", snippet="Mar 2026: Atlassian launched")
    a.seen, a.by_url = {"R1": Seen("R1", "recent_news", news.url, news)}, {news.url: "R1"}
    out = await a._read("recent_news", ["R1"])
    assert got == {"urls": [], "snippets": [news]} and "1 snippets" in out


def test_the_same_fact_in_other_words_is_saved_once():
    # a Linear run saved Jira's $9.70 Standard price three times, worded differently
    from resurge.checks import same_fact

    def f(fid, claim, quote):
        x = _fact(fid, claim, comp="Jira")
        x.quote = quote
        return x
    a = f("F-1", "Atlassian Jira lists the Standard plan at $9.70 per user per month billed monthly.",
          "Standard $9.70/mo per user · billed monthly")
    b = f("F-2", "Jira standard plan starts at $9.70 per user per month billed monthly.",
          "Atlassian Jira starts at $9.70 per user a month (Standard).")
    c = f("F-3", "Jira free plan covers up to 10 users.", "The Free plan covers up to 10 users")
    d = f("F-4", "Atlassian Jira offers a Free plan that covers up to 10 users.", "The Free plan covers up to 10 users")
    yearly = f("F-5", "Jira Standard costs $8.60 per user per month billed annually.", "Standard $8.60/mo billed annually")
    assert same_fact(a, b) and same_fact(c, d)
    assert not same_fact(a, yearly) and not same_fact(a, c)  # another price, another fact
    hq = f("F-7", "ClickUp is headquartered in San Diego, United States.", "ClickUp is based in San Diego with offices in Canada")
    offices = f("F-8", "ClickUp has a presence in Canada.", hq.quote)
    assert not same_fact(hq, offices)  # one sentence, two facts
    other = f("F-6", a.claim, a.quote)
    other.competitor = "Linear"
    assert not same_fact(a, other)


def test_research_merge_preserves_grounded_tags_and_distinct_plans():
    from types import SimpleNamespace

    from resurge.agents.research_agent import ResearchTools

    tools = object.__new__(ResearchTools)
    tools.ctx = SimpleNamespace(facts={})

    def plan(name, tagged):
        claim = f"Acme's {name} plan costs $12 per user per month."
        return Fact(id=name, competitor="Acme", dimension="pricing", claim=claim, quote=claim, grounded=True,
                    field="pricing_tier" if tagged else None, tier_name=name if tagged else None,
                    price_monthly_usd=12 if tagged else None)

    plain = plan("Business", tagged=False)
    tagged = plan("Business", tagged=True)
    pro = plan("Pro", tagged=True)
    pending = tools._merge([plain, tagged, pro])
    assert [(f.tier_name, f.price_monthly_usd) for f in pending] == [("Business", 12), ("Pro", 12)]
    assert tools.ctx.facts["Business"] is pending[0]


async def test_a_claim_judged_on_a_cut_off_excerpt_is_checked_again_with_more_of_the_page(monkeypatch):
    from types import SimpleNamespace

    from resurge.agents.fact_checker import FactChecker, VerificationOutput
    from resurge.schemas import Evidence

    page = ("Pricing. " + "Filler about the product. " * 40 + "Business costs $16 per user per month. "
            + "More filler text here. " * 40 + "Annual billing only.")
    ev = Evidence(id="E-00000001", url="https://acme.com/pricing", domain="acme.com", text=page)
    a = _fact("F-0000000a", "Acme Business costs $16 per user per month, billed annually.", status="pending")
    b = _fact("F-0000000b", "Acme Business costs $16 per user per month.", status="pending")
    c = _fact("F-0000000c", "Acme Business costs $16 per user per month.", status="pending")
    for f in (a, b, c):
        f.evidence_ids, f.quote = [ev.id], "Business costs $16 per user per month."
    widths = []

    async def ask(schema, user, **kw):
        wide = "annual billing only" in user.lower()
        widths.append(wide)
        v = [{"fact_id": a.id, "verdict": "supported" if wide else "partial", "note": "billing period not in excerpt"},
             {"fact_id": b.id, "verdict": "supported"},
             {"fact_id": c.id, "verdict": "partial", "note": "this page is about a different company"}]
        return VerificationOutput.model_validate({"verdicts": v}), SimpleNamespace(model_id="m", signature="m")
    fc = object.__new__(FactChecker)
    fc.ctx = SimpleNamespace(budget=Budget(), evidence={ev.id: ev}, fact_producers={}, errors=[],
                             identity_line=lambda n: n, subjects=lambda: [])
    fc.ask, fc.emit = ask, lambda *x, **k: None
    monkeypatch.setattr(FactChecker, "title", "Fact Checker")
    await fc.verify([a, b, c])
    assert widths == [False, True]  # one more call, with the wider excerpt
    assert a.status == "supported" and "re-checked with more of the page" in a.verification_notes
    assert b.status == "supported" and c.status == "unsupported"  # another company's page: more text can't fix it



async def test_product_fact_stays_unusable_when_verification_is_skipped():
    from types import SimpleNamespace

    from resurge.agents.fact_checker import FactChecker
    from resurge.schemas import Competitor

    fact = _fact("F-0000000a", "Ownly delivers restaurant orders.", status="pending")
    fact.competitor = "Ownly by Rapido"
    fact.evidence_ids = ["E-00000001"]
    company_fact = fact.model_copy(update={"competitor": "Acme"})
    checker = object.__new__(FactChecker)
    checker.ctx = SimpleNamespace(budget=SimpleNamespace(llm_pressure=lambda: 0.95),
                                  subjects=lambda: [Competitor(name=fact.competitor, product_name="Ownly")])
    checker.emit = lambda *args, **kw: None
    await checker.verify([fact, company_fact])
    assert not fact.is_usable and "skipped" in fact.verification_notes
    assert company_fact.status == "partial"
