"""Code checks (plain code, not a role): checks at every hand-off. Each quote really appears in its source, each citation
points to a real fact, price claims about the same plan and period don't conflict, and each stage gets a score:
the competitor set, the research and the summary. No model calls.
"""

from __future__ import annotations

import re

from .schemas import Fact, StageReview
from .text import GROUNDING_THRESHOLD, normalize_for_match, tokenize, truncate

_NUM = re.compile(r"[$€£]\s?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?(?:%|million|billion|m\b|bn\b|k\b)", re.I)
_PERIOD = re.compile(r"\b(month|monthly|mo|year|yearly|annual|annually|week|weekly|day|daily|quarter|quarterly)\b", re.I)


def ground_quote(quote: str, eid: str, provided, gindex) -> tuple[str, float]:
    """The evidence chunk a quote is really on, and how much of the quote is there (0 to 1). The cited chunk first,
    then every other chunk the extractor was given, since models often cite the wrong one. Code, no model."""
    support = gindex[eid].support(quote) if eid in provided and eid in gindex else 0.0
    if support < GROUNDING_THRESHOLD and quote:
        for cand in provided:
            s = gindex[cand].support(quote)
            if s > support:
                eid, support = cand, s
    return eid, support



def same_fact(a: Fact, b: Fact) -> bool:
    """Two wordings of one fact about the same company and topic: the same quote and half the words, the same
    numbers and most of the words, or nearly the same words. Different numbers are never the same fact."""
    if a.competitor != b.competitor or a.dimension != b.dimension:
        return False
    if a.field and b.field and a.field != b.field:
        return False
    if a.tier_name and b.tier_name and a.tier_name.strip().casefold() != b.tier_name.strip().casefold():
        return False
    na = {x.replace(" ", "").lower() for x in _NUM.findall(a.claim)}
    nb = {x.replace(" ", "").lower() for x in _NUM.findall(b.claim)}
    if na != nb:
        return False
    ta, tb = set(tokenize(a.claim)), set(tokenize(b.claim))
    overlap = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
    same_quote = bool(a.quote) and normalize_for_match(a.quote) == normalize_for_match(b.quote or "")
    # one sentence can hold two facts (where a company is based, where it operates): a shared quote is not enough
    return overlap >= (0.5 if same_quote else 0.6 if na else 0.8)


def _qualifiers(claim: str, competitor: str) -> set[str]:
    """What makes a number refer to a *specific* thing: capitalised names (plan/tier/product) and billing periods.
    'Team plan is $20' and 'Business plan is $45' differ by qualifier, so they are not a conflict."""
    comp = set(tokenize(competitor))
    words = re.findall(r"[A-Za-z][\w+-]*", claim)
    names = {w.lower() for i, w in enumerate(words) if i > 0 and w[0].isupper() and w.lower() not in comp}
    periods = {m.group(1).lower().rstrip("ly")[:4] for m in _PERIOD.finditer(claim)}
    return names | {"@" + x for x in periods}


def detect_conflicts(groups: dict[tuple[str, str], list[Fact]]) -> list[str]:
    """Flag same-topic claims with different numbers (e.g. two prices for one plan)."""
    notes = []
    for (comp, dim), fs in groups.items():
        if dim not in ("pricing", "funding_financials", "team_hiring"):
            continue
        for i, a in enumerate(fs):
            na = set(x.replace(" ", "").lower() for x in _NUM.findall(a.claim))
            ta = set(tokenize(re.sub(_NUM, " ", a.claim)))
            for b in fs[i + 1:]:
                nb = set(x.replace(" ", "").lower() for x in _NUM.findall(b.claim))
                tb = set(tokenize(re.sub(_NUM, " ", b.claim)))
                if (na and nb and not (na & nb) and ta and tb and len(ta & tb) / len(ta | tb) >= 0.6
                        and _qualifiers(a.claim, comp) == _qualifiers(b.claim, comp)):
                    lo, hi = sorted((a, b), key=lambda f: f.confidence)
                    lo.confidence = round(lo.confidence * 0.8, 3)
                    notes.append(f"Conflict ({comp}, {dim}): '{truncate(a.claim, 90)}' vs '{truncate(b.claim, 90)}'")
    return notes[:12]


def citation_checks(items: list[tuple[str, list[str]]], allowed: set[str], label: str) -> list[str]:
    """Deterministic citation-integrity summary for QA."""
    total = len(items)
    if not total:
        return [f"{label}: no items"]
    uncited = sum(1 for _, ids in items if not ids)
    bad = sum(1 for _, ids in items for i in ids if i not in allowed)
    out = [f"{label}: {total - uncited}/{total} items cite verified facts"]
    if bad:
        out.append(f"{label}: {bad} citations referenced unknown/unverified facts and were removed")
    return out


NAME = "Code checks"  # the reviewer name on its stage scores; learning leaves these out of the review score


def check_competitor_set(found: int, wanted: int, no_site: list[str]) -> StageReview:
    """Enough competitors, each with an official website."""
    score = round(10 * min(1.0, found / max(1, wanted)) - 1.5 * len(no_site), 1)
    return StageReview(stage="competitive_set", reviewer=NAME, score=max(0.0, score),
                       verdict="pass" if score >= 7 else "revise",
                       issues=[f"{found}/{wanted} competitors qualified (each grounded in search results)"]
                       + [f"no official website resolved for {n}" for n in no_site])


def check_no_competitors() -> StageReview:
    """A first-of-its-kind business: covering the company alone is the right result, not a failure."""
    return StageReview(stage="competitive_set", reviewer=NAME, score=7.0, verdict="pass",
                       issues=["no competitors or substitutes found in the search results; the company is covered alone"])


def check_research(ctx, stage: str) -> StageReview:
    """Grounded quotes, verified facts and filled company-topic cells, with the empty cells listed."""
    facts = list(ctx.facts.values())
    if not facts:
        return StageReview(stage=stage, reviewer=NAME, score=0, verdict="fail", issues=["no facts extracted"])
    grounded = sum(f.grounded for f in facts) / len(facts)
    usable = sum(f.is_usable for f in facts) / len(facts)
    cov = ctx.coverage()
    cells = [n for row in cov.values() for n in row.values()]
    coverage = sum(1 for n in cells if n) / max(1, len(cells))
    score = round(10 * (0.35 * grounded + 0.35 * usable + 0.3 * coverage), 1)
    issues = [f"grounding {grounded:.0%}, verified-usable {usable:.0%}, coverage {coverage:.0%}"]
    issues += [f"empty: {s}/{d}" for s, row in cov.items() for d, n in row.items() if n == 0][:8]
    return StageReview(stage=stage, reviewer=NAME, score=score, verdict="pass" if score >= 6 else "revise",
                       issues=issues)


def check_summary(findings: list[tuple[str, list[str]]], allowed: set[str]) -> StageReview:
    """At least half the key findings cite a real fact."""
    cited = sum(1 for _, ids in findings if ids)
    return StageReview(stage="executive_summary", reviewer=NAME, score=round(10 * cited / max(1, len(findings)), 1),
                       verdict="pass" if cited >= max(1, len(findings) // 2) else "revise",
                       issues=citation_checks(findings, allowed, "key findings"))
