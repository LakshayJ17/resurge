"""Investor view (resurge.tools.markets and resurge.outputs.investors), against a fake network: matching companies
to listings, SEC filings and yearly results, the optional share price, hostile data, and every report format."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from resurge.schemas import Filing, Financial, InvestorProfile, InvestorView, Listing, PriceSnapshot
from resurge.tools import markets as M
from tests.test_hosted import make_client  # noqa: F401 - fixture
from tests.test_pipeline import company  # noqa: F401 - fixture

TODAY = date.today()


def claim(value, **quals):
    snak = {"datavalue": {"value": value}}
    return {"mainsnak": snak, "rank": "normal",
            "qualifiers": {k: [{"datavalue": {"value": v}} for v in vs] for k, vs in quals.items()}}


def item(qid):
    return {"id": qid}


ENTITIES = {
    # Infosys: NSE, BSE and NYSE today; Nasdaq in the past (an end date)
    "Q1": {"labels": {"en": {"value": "Infosys"}}, "claims": {
        "P856": [claim("https://www.infosys.com/")],
        "P414": [claim(item("Q638740"), P249=["INFY"]), claim(item("Q638398"), P249=["500209"]),
                 claim(item("Q13677"), P249=["INFY"]), claim(item("Q82059"), P249=["INFY"], P582=["+2012-12-11"])]}},
    "Q2": {"labels": {"en": {"value": "Infosys Prize"}}, "claims": {"P856": [claim("https://www.infosysprize.org/")]}},
    # a product whose developer is listed
    "Q3": {"labels": {"en": {"value": "Jira"}}, "claims": {
        "P856": [claim("https://www.atlassian.com/software/jira")], "P178": [claim(item("Q4"))]}},
    "Q4": {"labels": {"en": {"value": "Atlassian"}}, "claims": {
        "P856": [claim("https://www.atlassian.com/")], "P414": [claim(item("Q82059"), P249=["TEAM"])],
        "P5531": [claim("0001650372")]}},
    # a private company
    "Q5": {"labels": {"en": {"value": "Notion"}}, "claims": {"P856": [claim("https://www.notion.so")]}},
    # hostile data: a ticker that is markup, an exchange label that is markup
    "Q6": {"labels": {"en": {"value": "Evil Corp"}}, "claims": {
        "P856": [claim("https://evil.example")],
        "P414": [claim(item("Q999"), P249=["<script>alert(1)</script>"]), claim(item("Q998"), P249=["EVL"])]}},
    "Q998": {"labels": {"en": {"value": '<img src=x onerror=alert(1)> Exchange'}}},
    # known to Wikidata (by its website) but without its listing
    "Q7": {"labels": {"en": {"value": "monday.com"}}, "claims": {"P856": [claim("https://monday.com")]}},
}
SEARCH = {"infosys": ["Q2", "Q1"], "jira": ["Q3"], "notion": ["Q5"], "evil corp": ["Q6"], "atlassian": ["Q4"],
          "monday.com": ["Q7"]}


def sec_rows(form, filed, start, end, val):
    return {"form": form, "fp": "FY", "filed": filed, "start": start, "end": end, "val": val}


def submissions():
    recent = TODAY - timedelta(days=10)
    old = TODAY - timedelta(days=200)
    rows = [
        ("4", recent, "0001-00-000001", "x.xml"),
        ("4", old, "0001-00-000002", "x.xml"),
        ("10-Q", recent, "0001650372-26-000054", "team-20260930.htm"),
        ("8-K", recent, "0001650372-26-000049", "../../../etc/passwd"),  # never copied into a link
        ("10-K/A", old, "0001650372-26-000001", "team-10ka.htm"),
        ("424B2", old, "0001650372-26-000002", "p.htm"),  # not a form we list
    ]
    return {"name": "Atlassian Corp", "filings": {"recent": {
        "form": [r[0] for r in rows], "filingDate": [r[1].isoformat() for r in rows],
        "accessionNumber": [r[2] for r in rows], "primaryDocument": [r[3] for r in rows]}}}


COMPANYFACTS = {"facts": {"us-gaap": {
    "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
        sec_rows("10-K", "2025-08-01", "2024-07-01", "2025-06-30", 5_000_000_000),
        sec_rows("10-K", "2026-08-01", "2024-07-01", "2025-06-30", 5_215_304_000),  # restated in the later filing
        sec_rows("10-K", "2026-08-01", "2025-07-01", "2026-06-30", 6_572_308_000),
        sec_rows("10-Q", "2026-11-01", "2026-07-01", "2026-09-30", 1_800_000_000),  # a quarter: ignored
    ]}},
    "Revenues": {"units": {"USD": [sec_rows("10-K", "2019-08-01", "2018-07-01", "2019-06-30", 1)]}},  # older tag
    "NetIncomeLoss": {"units": {"USD": [
        sec_rows("10-K", "2026-08-01", "2024-07-01", "2025-06-30", -256_687_000),
        sec_rows("10-K", "2026-08-01", "2025-07-01", "2026-06-30", -53_828_000)]}},
}}}
TICKERS = {"fields": ["cik", "name", "ticker", "exchange"], "data": [
    [1650372, "Atlassian Corp", "TEAM", "Nasdaq"], [1845338, "monday.com Ltd.", "MNDY", "Nasdaq"],
    [1067491, "Infosys Ltd", "INFY", "NYSE"], [111, "Some OTC Co", "SOTC", "OTC"]]}


class FakeNet:
    def __init__(self, quote=None):
        self.calls: list[str] = []
        self.quote = quote or {"Global Quote": {"05. price": "1580.20", "07. latest trading day": "2026-11-27",
                                                "10. change percent": "-0.4120%"}}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append(url)
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        host = req.url.host
        if host == "www.wikidata.org":
            if q["action"] == "wbsearchentities":
                return httpx.Response(200, json={"search": [{"id": i} for i in SEARCH.get(q["search"].lower(), [])]})
            ids = q["ids"].split("|")
            return httpx.Response(200, json={"entities": {i: ENTITIES[i] for i in ids if i in ENTITIES}})
        if host == "www.sec.gov" and req.url.path.endswith("company_tickers_exchange.json"):
            return httpx.Response(200, json=TICKERS)
        if host == "data.sec.gov" and "/submissions/" in req.url.path:
            return httpx.Response(200, json=submissions()) if "1650372" in req.url.path else httpx.Response(404)
        if host == "data.sec.gov" and "/companyfacts/" in req.url.path:
            return httpx.Response(200, json=COMPANYFACTS) if "1650372" in req.url.path else httpx.Response(404)
        if host == "www.alphavantage.co":
            return httpx.Response(200, json=self.quote)
        return httpx.Response(404)


def run(subjects, net=None, **kw):
    net = net or FakeNet()
    view = asyncio.run(M.investor_view(subjects, transport=httpx.MockTransport(net), **kw))
    return view, net


# --------------------------------------------------------------------------- matching
def test_a_company_is_matched_by_its_website_and_old_listings_are_dropped():
    view, _ = run([("Infosys", "https://infosys.com", True)], show_prices=False)
    c = view.companies[0]
    assert [(x.exchange, x.ticker, x.currency) for x in c.listings] == [
        ("NSE", "INFY", "INR"), ("BSE", "500209", "INR"), ("NYSE", "INFY", "USD")]  # not the delisted Nasdaq line
    assert c.listings[0].quote_url == "https://www.google.com/finance/quote/INFY:NSE"
    assert c.listings[1].quote_url == "https://www.google.com/finance/quote/500209:BOM"


def test_a_product_is_followed_to_its_listed_developer():
    view, _ = run([("Jira", "https://www.atlassian.com/software/jira", False)], show_prices=False)
    c = view.companies[0]
    assert c.parent == "Atlassian" and [x.ticker for x in c.listings] == ["TEAM"] and c.cik == "0001650372"


def test_a_private_company_has_no_listing_and_no_sec_guess():
    view, net = run([("Notion", "https://www.notion.so", False)], show_prices=False)
    assert not view.companies[0].listed and view.listed == []
    assert not any("submissions" in u for u in net.calls)


def test_a_website_that_matches_nothing_gives_no_listing():
    view, _ = run([("Infosys", "https://some-other-infosys.example", False)], show_prices=False)
    assert not view.companies[0].listed  # never falls back to the name when the website disagrees


def test_an_exact_name_among_us_listings_is_the_fallback():
    view, _ = run([("monday.com", "https://monday.com", False)], show_prices=False)
    c = view.companies[0]
    assert [(x.exchange, x.ticker) for x in c.listings] == [("Nasdaq", "MNDY")] and c.cik == "0001845338"


def test_hostile_tickers_and_labels_are_dropped_or_escaped():
    view, _ = run([("Evil Corp", "https://evil.example", False)], show_prices=False)
    c = view.companies[0]
    assert [x.ticker for x in c.listings] == ["EVL"]  # the markup "ticker" is not a ticker
    assert c.listings[0].quote_url is None  # an exchange we don't know gets no link


# --------------------------------------------------------------------------- SEC filings and results
def test_sec_filings_and_yearly_results():
    view, _ = run([("Atlassian", "https://www.atlassian.com", False)], show_prices=False)
    c = view.companies[0]
    assert c.filer_url == "https://www.sec.gov/edgar/browse/?CIK=1650372"
    assert c.insider_filings_90d == 1  # one Form 4 in the last 90 days, the older one not counted
    assert [f.form for f in c.filings] == ["10-Q", "8-K", "10-K/A"]  # the prospectus supplement is left out
    assert c.filings[2].title == "Annual report (amended)"
    assert c.filings[0].url == ("https://www.sec.gov/Archives/edgar/data/1650372/000165037226000054/"
                                "team-20260930.htm")
    assert c.filings[1].url.endswith("/000165037226000049/0001650372-26-000049-index.htm")  # bad path -> index page
    rev, inc = c.figure("Revenue"), c.figure("Net income")
    assert (rev.value, rev.prior, rev.period_end) == (6_572_308_000, 5_215_304_000, "2026-06-30")  # restated prior
    assert round(rev.growth, 3) == 0.260
    assert inc.value == -53_828_000 and inc.growth is None  # growth from a loss is not a percentage


def test_growth_is_only_shown_between_positive_years():
    assert Financial(label="x", value=110, prior=100, period_end="2026-01-01").growth == pytest.approx(0.1)
    assert Financial(label="x", value=-5, prior=100, period_end="2026-01-01").growth is None
    assert Financial(label="x", value=5, prior=None, period_end="2026-01-01").growth is None


# --------------------------------------------------------------------------- the share price
def test_no_price_feed_on_a_public_site_unless_allowed():
    view, net = run([("Infosys", "https://infosys.com", True)], alphavantage_key="k", show_prices=False)
    assert view.prices_note == M.PRICES_OFF_NOTE and view.companies[0].price is None
    assert not any("alphavantage" in u for u in net.calls)


def test_without_a_key_the_report_says_how_to_add_one():
    view, net = run([("Infosys", "https://infosys.com", True)], show_prices=True)
    assert view.prices_note == M.PRICES_NO_KEY_NOTE and not any("alphavantage" in u for u in net.calls)


def test_price_at_report_time_for_an_indian_listing():
    view, net = run([("Infosys", "https://infosys.com", True)], alphavantage_key="k", show_prices=True)
    p = view.companies[0].price
    assert (p.symbol, p.exchange, p.price, p.currency, p.trading_day) == ("INFY.BSE", "BSE", 1580.20, "INR", "2026-11-27")
    assert p.change_pct == pytest.approx(-0.412) and view.prices_note == M.PRICES_ON_NOTE
    assert "Alpha Vantage" in view.sources


def test_a_rate_limited_price_feed_is_reported_not_guessed():
    net = FakeNet(quote={"Information": "We have detected your API key ... 25 requests per day."})
    view, _ = run([("Infosys", "https://infosys.com", True)], net=net, alphavantage_key="k", show_prices=True)
    assert view.companies[0].price is None and view.prices_note == M.PRICES_FAILED_NOTE


def test_a_broken_service_degrades_to_no_data():
    def down(req):
        return httpx.Response(503)
    view = asyncio.run(M.investor_view([("Infosys", "https://infosys.com", True)], transport=httpx.MockTransport(down)))
    assert view.listed == []


# --------------------------------------------------------------------------- report formats
def sample_with_investors():
    from resurge.sample_report import make_sample_report

    report = make_sample_report()
    comp = next(p.name for p in report.profiles if p.category != "target")
    report.investors = InvestorView(companies=[
        InvestorProfile(company=comp, listings=[Listing(exchange="Nasdaq", ticker="TEAM", currency="USD",
                                                        quote_url="https://www.google.com/finance/quote/TEAM:NASDAQ")],
                        parent='Atlassian <b>"Corp"</b>', cik="0001650372",
                        filer_url="https://www.sec.gov/edgar/browse/?CIK=1650372",
                        price=PriceSnapshot(symbol="TEAM", exchange="Nasdaq", price=181.5, currency="USD",
                                            change_pct=1.2, trading_day="2026-11-27", source="Alpha Vantage"),
                        financials=[Financial(label="Revenue", value=6_572_308_000, prior=5_215_304_000,
                                              period_end="2026-06-30", form="10-K")],
                        filings=[Filing(date="2026-11-06", form="10-Q", title="Quarterly report",
                                        url="https://www.sec.gov/Archives/edgar/data/1650372/1/q.htm")],
                        insider_filings_90d=3),
        InvestorProfile(company=report.brief.target, is_target=True)],
        prices_note=M.PRICES_ON_NOTE, sources=["Wikidata", "SEC EDGAR", "Alpha Vantage"])
    return report, comp


def test_every_format_has_the_investor_section(tmp_path):
    from resurge.outputs import build_html, build_markdown, build_pdf, build_site

    report, comp = sample_with_investors()
    index = build_site(report, tmp_path / "site")
    page = (tmp_path / "site" / "investors.html").read_text()
    assert 'href="investors.html"' in index.read_text()
    assert "https://www.google.com/finance/quote/TEAM:NASDAQ" in page and "$181.50 (+1.2%) on 2026-11-27" in page
    assert "$6.57 bn" in page and "+26%" in page and "3 insider trading reports" in page
    assert "not investment advice" in page
    assert "<b>" not in page.split("through its parent")[1][:60]  # a Wikidata label is text, never markup
    md = build_markdown(report, tmp_path / "r.md").read_text()
    assert "## For investors" in md and "[Nasdaq: TEAM](https://www.google.com/finance/quote/TEAM:NASDAQ)" in md
    assert "not investment advice" in md
    html = build_html(report, tmp_path / "r.html").read_text()
    assert 'id="investors"' in html and "not investment advice" in html
    assert build_pdf(report, tmp_path / "r.pdf").stat().st_size > 10_000
    from pptx import Presentation

    from resurge.outputs import build_pptx

    deck = Presentation(str(build_pptx(report, tmp_path / "r.pptx")))
    texts = [sh.text_frame.text for sl in deck.slides for sh in sl.shapes if sh.has_text_frame]
    assert any(t.startswith("For investors: 1 listed company") for t in texts)
    assert any("not investment advice" in t for t in texts)


def test_no_investor_page_when_nothing_is_listed(tmp_path):
    from resurge.outputs import build_site
    from resurge.sample_report import make_sample_report

    report = make_sample_report()
    report.investors = InvestorView(companies=[InvestorProfile(company=report.brief.target, is_target=True)])
    build_site(report, tmp_path / "site")
    assert not (tmp_path / "site" / "investors.html").exists()


def test_the_chat_can_answer_from_the_investor_data_and_refuses_advice():
    from resurge.rag.answer import build_prompt
    from resurge.rag.chunks import build_chunks

    report, comp = sample_with_investors()
    chunk = next(c for c in build_chunks(report) if c.kind == "investor")
    assert "Nasdaq: TEAM" in chunk.text and "$6.57 bn" in chunk.text and "+26% on the year before" in chunk.text
    system, _ = build_prompt("Should I buy TEAM?", [], target=report.brief.target, competitors=[comp], nonce="n0nce")
    assert "Never give investment advice" in system


def test_the_hosted_site_leaves_prices_off_by_default(make_client, monkeypatch):
    import tests.test_hosted as th

    made = []

    class Recorded(th.Settings):
        def __post_init__(self):
            super().__post_init__()
            made.append(self)

    monkeypatch.setattr(th, "Settings", Recorded)
    monkeypatch.delenv("RESURGE_SHOW_PRICES", raising=False)
    make_client(public_url="https://resurge.example.com")  # a public site: free price data is personal-use only
    assert made[-1].show_prices is False
    make_client()  # the app on your own computer (no public address): personal use, prices on
    assert made[-1].show_prices is True
    monkeypatch.setenv("RESURGE_SHOW_PRICES", "1")  # the operator's data plan allows showing prices
    make_client(public_url="https://resurge.example.com")
    assert made[-1].show_prices is True
    monkeypatch.setenv("RESURGE_SHOW_PRICES", "0")
    make_client()
    assert made[-1].show_prices is False


async def test_the_pipeline_adds_the_investor_view(company, monkeypatch):
    """The stage passes the client first, then the competitors, with their websites, and keeps the result."""
    from resurge.schemas import Depth, ResearchBrief

    seen = {}

    async def fake_view(subjects, **kw):
        seen["subjects"], seen["kw"] = subjects, kw
        listed = [Listing(exchange="NSE", ticker="ATLAS", currency="INR")]
        return InvestorView(companies=[InvestorProfile(company=n, is_target=t, listings=listed if n == "Atlas Docs" else [])
                                       for n, _, t in subjects])

    monkeypatch.setattr(M, "investor_view", fake_view)
    company.settings.market_data = True
    company.settings.show_prices, company.settings.alphavantage_key = False, "secret-key"
    res = await company.run(ResearchBrief(target="Nimbus Notes", depth=Depth.quick, max_competitors=2),
                            formats={"json"})
    assert [(n, t) for n, _, t in seen["subjects"]] == [("Nimbus Notes", True), ("Atlas Docs", False),
                                                         ("Quill Workspace", False)]
    assert seen["kw"]["show_prices"] is False and seen["kw"]["alphavantage_key"] == "secret-key"
    assert [c.company for c in res.report.investors.companies][0] == "Nimbus Notes"
    # a listed company without SEC figures gets a research question about its latest annual results
    asked = [q for q in res.report.plan.questions if "annual results" in q.question]
    assert [(q.competitor, q.dimension) for q in asked] == [("Atlas Docs", "funding_financials")]
    assert "secret-key" not in (res.out_dir / "report.json").read_text()


async def test_the_pipeline_survives_the_investor_stage_failing(company, monkeypatch):
    async def broken(subjects, **kw):
        raise TimeoutError

    monkeypatch.setattr(M, "investor_view", broken)
    company.settings.market_data = True
    from resurge.schemas import Depth, ResearchBrief

    res = await company.run(ResearchBrief(target="Nimbus Notes", depth=Depth.quick, max_competitors=2),
                            formats={"json"})
    assert res.report.investors is None and res.report.executive_summary.headline
