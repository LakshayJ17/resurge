"""The investor view, ready to print: one row per listed company plus the private ones' funding, in plain text.

Besides the headline figures, it works out (by arithmetic only, never by a model) each company's margins, free cash
flow and quarterly revenue trend, and a few plain comparisons between the companies ("highlights").

Every format (report site, single-page HTML, PDF, Markdown) prints these same rows, so the wording, the number
format and the disclaimer stay identical everywhere. All values are facts from open data (see resurge.tools.markets)
with their date and source; none is an opinion on a stock.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..schemas import (
    Fact,
    Financial,
    InvestorProfile,
    PriceSnapshot,
    Quarter,
    ResearchReport,
)
from ..tools.markets import DISCLAIMER
from .tables import fmt_datetime

SYMBOLS = {"USD": "$", "INR": "₹", "EUR": "€", "GBP": "£", "JPY": "¥", "CAD": "C$", "AUD": "A$", "HKD": "HK$"}
SOURCES = {
    "Wikidata": "https://www.wikidata.org/",
    "SEC EDGAR": "https://www.sec.gov/edgar/search/",
    "Alpha Vantage": "https://www.alphavantage.co/",
    "filings.xbrl.org": "https://filings.xbrl.org/",
}
FIGURES_NOTE = ("Yearly figures are for the latest full fiscal year in each company's annual report: SEC filings for "
                "companies listed in the US, ESEF reports (marked) for companies listed in the EU and UK. Where neither "
                "exists, e.g. for companies listed only in India, they come from Wikidata (marked): community-edited, "
                "often rounded and a year or two behind, so check the company's own annual report. Growth is against "
                "the year before.")
SHORT_SOURCE = {"ESEF annual report": "ESEF", "Wikidata": "Wikidata"}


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


def pct(x: float | None) -> str:
    return "-" if x is None else f"{x * 100:.0f}%"


def ratio(c: InvestorProfile, label: str, base: str = "Revenue") -> float | None:
    """``label`` as a share of ``base`` (e.g. operating income / revenue), only when both are for the same year and
    currency and the base is positive."""
    a, b = c.figure(label), c.figure(base)
    if not a or not b or b.value <= 0 or (a.period_end, a.currency) != (b.period_end, b.currency):
        return None
    return a.value / b.value


def free_cash_flow(c: InvestorProfile) -> Financial | None:
    """Operating cash flow minus capital spending, for the same fiscal year."""
    ocf, capex = c.figure("Operating cash flow"), c.figure("Capital spending")
    if not ocf or not capex or (ocf.period_end, ocf.currency) != (capex.period_end, capex.currency):
        return None
    prior = ocf.prior - capex.prior if ocf.prior is not None and capex.prior is not None else None
    return Financial(label="Free cash flow", value=ocf.value - abs(capex.value), currency=ocf.currency,
                     period_end=ocf.period_end, prior=prior, form=ocf.form)


def growth_of(q: Quarter | None) -> str:
    return "-" if q is None or q.growth is None else f"{q.growth * 100:+.0f}%"


def quarter_trend(quarters: list[Quarter], n: int = 4) -> str:
    """Growth on the same quarter a year before, for the last ``n`` quarters: "+56% → +62% → +73% → +85%"."""
    seen = [growth_of(q) for q in quarters[-n:] if q.growth is not None]
    return " → ".join(seen) if len(seen) >= 2 else "-"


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


def year_end(c: InvestorProfile, fig: Financial | None) -> str:
    """'2025-12-31', with where it comes from when that is not the SEC: '2025-12-31 (ESEF)', '2023 (Wikidata)'."""
    if fig is None:
        return "-"
    short = SHORT_SOURCE.get(c.figures_from)
    return f"{fig.period_end} ({short})" if short else fig.period_end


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
    margins: dict[str, str] = field(default_factory=dict)  # MARGIN_COLUMNS -> text
    quarter_end: str = "-"  # the latest quarter
    quarter_revenue: str = "-"
    quarter_growth: str = "-"  # on the same quarter a year before
    quarter_trend: str = "-"  # that growth over the last four quarters


# The "profit and cash" table: each a share of revenue, except the last two (amounts).
MARGIN_COLUMNS = ("Gross margin", "Operating margin", "Net margin", "R&D spend", "Free cash flow", "Cash")
MARGINS_NOTE = ("Margins and R&D spend are shares of revenue for the same fiscal year. Free cash flow is operating "
                "cash flow minus capital spending. Cash is cash and cash equivalents at the end of the year.")
QUARTERS_NOTE = ("Revenue for the latest fiscal quarter in the company's SEC filings, and its growth on the same "
                 "quarter a year before. The fourth quarter of a fiscal year has no filing of its own: it is the "
                 "year's total minus the first three quarters.")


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
    highlights: list[str] = field(default_factory=list)  # plain comparisons between the companies, by arithmetic
    disclaimer: str = DISCLAIMER
    margins_note: str = MARGINS_NOTE
    figures_note: str = FIGURES_NOTE
    margin_columns: tuple[str, ...] = MARGIN_COLUMNS
    quarters_note: str = QUARTERS_NOTE

    @property
    def has_prices(self) -> bool:
        return any(r.profile.price for r in self.rows)

    @property
    def has_figures(self) -> bool:
        return any(r.profile.financials for r in self.rows)

    @property
    def has_margins(self) -> bool:
        return any(v != "-" for r in self.rows for v in r.margins.values())

    @property
    def has_quarters(self) -> bool:
        return any(r.profile.quarters for r in self.rows)


def investor_table(report: ResearchReport) -> InvestorTable | None:
    """``None`` unless at least one company in the report is listed (a page about startups needs no stock table)."""
    view = report.investors
    if view is None or not view.listed:
        return None
    rows = []
    for c in view.listed:
        rev, inc = c.figure("Revenue"), c.figure("Net income")
        fcf, cash = free_cash_flow(c), c.figure("Cash")
        margins = {"Gross margin": pct(ratio(c, "Gross profit")), "Operating margin": pct(ratio(c, "Operating income")),
                   "Net margin": pct(ratio(c, "Net income")), "R&D spend": pct(ratio(c, "R&D")),
                   "Free cash flow": money(fcf.value, fcf.currency) if fcf else "-",
                   "Cash": money(cash.value, cash.currency) if cash else "-"}
        last = c.quarters[-1] if c.quarters else None
        rows.append(Row(company=c.company, is_target=c.is_target, listings=listing_text(c), parent=c.parent,
                        price=price_text(c.price), revenue=money(rev.value, rev.currency) if rev else "-",
                        growth=growth_text(rev), net_income=money(inc.value, inc.currency) if inc else "-",
                        year_end=year_end(c, rev or inc), profile=c, margins=margins,
                        quarter_end=last.period_end if last else "-",
                        quarter_revenue=money(last.revenue, last.currency) if last else "-",
                        quarter_growth=growth_of(last), quarter_trend=quarter_trend(c.quarters)))
    rows.sort(key=lambda r: not r.is_target)
    research = []
    for c in view.companies:
        if c.financials and c.figures_from != "Wikidata":  # Wikidata lags: the research may have newer results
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
                         sources=[(s, SOURCES[s]) for s in view.sources if s in SOURCES],
                         highlights=highlights(view.listed))


def highlights(companies: list[InvestorProfile]) -> list[str]:
    """A few plain comparisons between the listed companies' latest figures: who is largest, growing fastest, most
    profitable, and whose growth is speeding up or slowing down. Arithmetic on the filed figures only; no view on any
    stock. Empty unless at least two companies have figures to compare."""
    def name(c: InvestorProfile) -> str:
        return c.company + (" (you)" if c.is_target else "")

    def year(f: Financial) -> str:
        return f"fiscal year ended {f.period_end}"

    out: list[str] = []
    with_rev = [c for c in companies if c.figure("Revenue")]
    if len(with_rev) >= 2:
        revs = {c.company: c.figure("Revenue") for c in with_rev}
        if len({f.currency for f in revs.values()}) == 1:  # sizes are only compared in one currency
            big = max(with_rev, key=lambda c: revs[c.company].value)
            f = revs[big.company]
            out.append(f"Largest by revenue: {name(big)}, {money(f.value, f.currency)} in the {year(f)}.")
        growing = [c for c in with_rev if revs[c.company].growth is not None]
        if len(growing) >= 2:
            fast = max(growing, key=lambda c: revs[c.company].growth or 0)
            f = revs[fast.company]
            out.append(f"Fastest-growing: {name(fast)}, revenue {growth_text(f)} on the year before ({year(f)}).")
    margins = {c.company: (c, m) for c in companies if (m := ratio(c, "Operating income")) is not None}
    if len(margins) >= 2:
        c, m = max(margins.values(), key=lambda t: t[1])
        out.append(f"Highest operating margin: {name(c)}, {pct(m)} of revenue kept as operating profit.")
        target = next((t for t in margins.values() if t[0].is_target), None)
        if target and target[0] is not c:
            out.append(f"{name(target[0])} operating margin: {pct(target[1])}.")
    for c in companies:
        grown = [q.growth for q in c.quarters[-4:] if q.growth is not None]
        if len(grown) >= 3 and abs(grown[-1] - grown[0]) >= 0.05:
            way = "speeding up" if grown[-1] > grown[0] else "slowing down"
            out.append(f"{name(c)}: quarterly revenue growth is {way}, {quarter_trend(c.quarters)} on the same "
                       f"quarter a year before, over the last {len(grown)} quarters.")
    return out


def _claim(facts: list[Fact]) -> str:
    return facts[0].claim if facts else ""


__all__ = ["DISCLAIMER", "MARGIN_COLUMNS", "InvestorTable", "ResearchRow", "Row", "free_cash_flow", "highlights",
           "investor_table", "money", "pct", "price_text", "quarter_trend", "ratio"]
