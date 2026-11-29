"""The investor view, ready to print: one row per listed company plus the private ones' funding, in plain text.

Every format (report site, single-page HTML, PDF, Markdown) prints these same rows, so the wording, the number
format and the disclaimer stay identical everywhere. All values are facts from open data (see resurge.tools.markets)
with their date and source; none is an opinion on a stock.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..schemas import Fact, Financial, InvestorProfile, PriceSnapshot, ResearchReport
from ..tools.markets import DISCLAIMER
from .tables import fmt_datetime

SYMBOLS = {"USD": "$", "INR": "₹", "EUR": "€", "GBP": "£", "JPY": "¥", "CAD": "C$", "AUD": "A$", "HKD": "HK$"}
SOURCES = {
    "Wikidata": "https://www.wikidata.org/",
    "SEC EDGAR": "https://www.sec.gov/edgar/search/",
    "Alpha Vantage": "https://www.alphavantage.co/",
}


def money(value: float | None, currency: str | None) -> str:
    """6_572_308_000 USD -> "$6.57 bn"; -53_828_000 -> "-$53.8 m"."""
    if value is None:
        return "-"
    sign, v = ("-" if value < 0 else ""), abs(value)
    sym = SYMBOLS.get(currency or "", f"{currency} " if currency else "")
    for size, unit in ((1e12, "tn"), (1e9, "bn"), (1e6, "m")):
        if v >= size:
            n = v / size
            return f"{sign}{sym}{n:,.{2 if n < 10 else 1 if n < 100 else 0}f} {unit}"
    return f"{sign}{sym}{v:,.0f}"


def growth_text(fig: Financial | None) -> str:
    if fig is None or fig.growth is None:
        return "-"
    return f"{fig.growth * 100:+.0f}%"


def price_text(p: PriceSnapshot | None) -> str:
    """"₹1,580.20 (-0.4%), 27 Nov trading day" style, without the source (shown once per table)."""
    if p is None:
        return "-"
    if p.currency == "GBX":
        amount = f"{p.price:,.1f}p"
    else:
        amount = f"{SYMBOLS.get(p.currency or '', (p.currency + ' ') if p.currency else '')}{p.price:,.2f}"
    change = f" ({p.change_pct:+.1f}%)" if p.change_pct is not None else ""
    return f"{amount}{change}" + (f" on {p.trading_day}" if p.trading_day else "")


def listing_text(c: InvestorProfile) -> str:
    return ", ".join(f"{x.exchange}: {x.ticker}" for x in c.listings) or "-"


@dataclass
class Row:
    company: str
    is_target: bool
    listings: str
    parent: str | None
    price: str
    revenue: str
    growth: str
    net_income: str
    year_end: str  # last day of the fiscal year the figures are for
    profile: InvestorProfile


@dataclass
class ResearchRow:
    """A company without figures from SEC filings: what the verified research says about its money."""

    company: str
    is_target: bool
    listings: str  # "" when not listed
    funding: str
    fact_ids: list[str] = field(default_factory=list)


@dataclass
class InvestorTable:
    rows: list[Row]
    research: list[ResearchRow]  # every company without SEC figures, listed or not
    retrieved: str
    prices_note: str
    sources: list[tuple[str, str]]  # (name, url)
    disclaimer: str = DISCLAIMER

    @property
    def has_prices(self) -> bool:
        return any(r.profile.price for r in self.rows)

    @property
    def has_figures(self) -> bool:
        return any(r.profile.financials for r in self.rows)


def investor_table(report: ResearchReport) -> InvestorTable | None:
    """``None`` unless at least one company in the report is listed (a page about startups needs no stock table)."""
    view = report.investors
    if view is None or not view.listed:
        return None
    rows = []
    for c in view.listed:
        rev, inc = c.figure("Revenue"), c.figure("Net income")
        rows.append(Row(company=c.company, is_target=c.is_target, listings=listing_text(c), parent=c.parent,
                        price=price_text(c.price), revenue=money(rev.value, rev.currency) if rev else "-",
                        growth=growth_text(rev), net_income=money(inc.value, inc.currency) if inc else "-",
                        year_end=(rev or inc).period_end if (rev or inc) else "-", profile=c))
    rows.sort(key=lambda r: not r.is_target)
    research = []
    for c in view.companies:
        if c.financials:
            continue
        prof = report.profile(c.company)
        funding = [f for f in report.usable_facts(c.company) if f.dimension == "funding_financials"]
        funding.sort(key=lambda f: -f.confidence)
        research.append(ResearchRow(company=c.company, is_target=c.is_target, listings=listing_text(c) if c.listed else "",
                                    funding=(prof.funding if prof and prof.funding else "") or _claim(funding),
                                    fact_ids=[f.id for f in funding[:2]]))
    research.sort(key=lambda r: (not r.is_target, not r.listings))
    return InvestorTable(rows=rows, research=research, retrieved=fmt_datetime(view.retrieved_at),
                         prices_note=view.prices_note,
                         sources=[(s, SOURCES[s]) for s in view.sources if s in SOURCES])


def _claim(facts: list[Fact]) -> str:
    return facts[0].claim if facts else ""


__all__ = ["DISCLAIMER", "InvestorTable", "ResearchRow", "Row", "investor_table", "money", "price_text"]
