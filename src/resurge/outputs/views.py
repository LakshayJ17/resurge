"""Derived, deterministic views of a report (no model involved): pricing per plan and per team size, dated competitor
moves, and where the client leads or trails on features.

Shared by every output (the report site, the single-page HTML, the PDF's charts, the slide deck and the headline
numbers). They depend only on the report schema, so any output module can import them at the top without a cycle.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from resurge.schemas import CompetitorProfile, Fact, PricingTier, ResearchReport

SEATS = (10, 50, 200)  # team sizes the yearly cost is shown for


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_WHEN = re.compile(r"\b(?:(\d{4})-(\d{1,2})(?:-\d{1,2})?|(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2},\s*)?(\d{4})|(\d{4}))\b", re.I)


def parse_when(*texts: str | None) -> tuple[tuple[int, int], str] | None:
    """First date-like token in the texts -> ((year, month), label). 'Sep 2026', '2026-09-14', '2026'."""
    for text in texts:
        m = _WHEN.search(text or "")
        if not m:
            continue
        if m.group(1):
            y, mo = int(m.group(1)), int(m.group(2))
        elif m.group(3):
            y, mo = int(m.group(4)), _MONTHS[m.group(3)[:3].lower()]
        else:
            y, mo = int(m.group(5)), 0
        if not 1990 <= y <= 2100 or not 0 <= mo <= 12:
            continue
        label = f"{['', 'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][mo]} {y}".strip()
        return (y, mo), label
    return None


@dataclass
class TierView:
    competitor: str
    tier: PricingTier
    monthly: float | None  # USD per seat (or flat) per month
    per_seat: bool | None
    annual: dict[int, float] = field(default_factory=dict)  # seats -> USD per year

    @property
    def is_free(self) -> bool:
        return self.monthly == 0 or bool(re.search(r"\bfree\b", f"{self.tier.name} {self.tier.price}", re.I))

    @property
    def is_custom(self) -> bool:
        return self.monthly is None and bool(re.search(r"custom|contact|quote|sales", f"{self.tier.price} {self.tier.name}", re.I))


def tier_views(p: CompetitorProfile) -> list[TierView]:
    out = []
    for t in p.pricing:
        monthly = t.price_monthly_usd
        tv = TierView(competitor=p.name, tier=t, monthly=monthly, per_seat=t.per_seat)
        if monthly is not None and monthly > 0:
            for s in SEATS:
                tv.annual[s] = monthly * 12 * (s if t.per_seat is not False else 1)
        out.append(tv)
    return out


@dataclass
class PriceSummary:
    name: str
    free: TierView | None
    entry: TierView | None
    top: TierView | None
    custom: TierView | None
    tiers: list[TierView]


def price_summary(p: CompetitorProfile) -> PriceSummary:
    tiers = tier_views(p)
    paid = [t for t in tiers if t.monthly and t.monthly > 0]
    return PriceSummary(
        name=p.name, tiers=tiers,
        free=next((t for t in tiers if t.is_free), None),
        entry=min(paid, key=lambda t: t.monthly) if paid else None,
        top=max(paid, key=lambda t: t.monthly) if len(paid) > 1 else None,
        custom=next((t for t in tiers if t.is_custom), None),
    )


@dataclass
class Move:
    sort: tuple[int, int]
    when: str
    competitor: str
    text: str
    fact_ids: list[str]


def timeline(report: ResearchReport, facts: Mapping[str, Fact], only: str | None = None) -> list[Move]:
    moves = []
    for p in report.profiles:
        if only and p.name != only:
            continue
        for i in p.recent_moves:
            cited = [facts[f] for f in i.fact_ids if f in facts]
            when = parse_when(i.text, *[f.as_of for f in cited], *[f.claim for f in cited])
            text = re.sub(r"^\s*[A-Z][a-z]{2,8}\.?\s+\d{4}\s*[:\-\u2013\u2014]\s*", "", i.text)  # 'Sep 2026: ...' -> date column
            moves.append(Move(sort=when[0] if when else (0, 0), when=when[1] if when else "Undated",
                              competitor=p.name, text=text, fact_ids=i.fact_ids))
    return sorted(moves, key=lambda m: m.sort, reverse=True)


@dataclass
class MatrixView:
    features: list[str]
    subjects: list[str]
    cells: dict[tuple[str, str], Any]
    table_stakes: list[str]
    you_lead: list[tuple[str, list[str]]]  # feature, competitors without evidence of it
    you_trail: list[tuple[str, list[str]]]  # feature, competitors that have it


def matrix_view(report: ResearchReport, target: str | None) -> MatrixView:
    fm = report.feature_matrix
    cells = {(c.feature, c.competitor): c for c in fm.cells}
    subjects = sorted(fm.competitors, key=lambda n: (n != target, fm.competitors.index(n)))
    stakes, lead, trail = [], [], []
    for feat in fm.features:
        st = {s: getattr(cells.get((feat, s)), "status", "unknown") for s in subjects}
        if st and all(v == "yes" for v in st.values()):
            stakes.append(feat)
            continue
        if target and target in st:
            others = [s for s in subjects if s != target]
            if st[target] == "yes":
                missing = [s for s in others if st[s] in ("no", "unknown")]
                if missing:
                    lead.append((feat, missing))
            elif st[target] in ("no", "unknown", "partial"):
                have = [s for s in others if st[s] == "yes"]
                if have:
                    trail.append((feat, have))
    return MatrixView(fm.features, subjects, cells, stakes, lead, trail)


__all__ = ["SEATS", "Move", "MatrixView", "PriceSummary", "TierView", "matrix_view", "parse_when",
           "price_summary", "tier_views", "timeline"]
