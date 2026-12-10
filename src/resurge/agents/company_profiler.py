"""Company Profiler: one profile per company, built ONLY from verified facts.

Every insight must cite fact IDs; citations are re-validated in code, uncited insights are labelled ``inferred`` and
any price not literally present in a cited fact is dropped from charts.
"""

from __future__ import annotations

import re

from ..llm import LLMModel
from ..schemas import (
    CompetitorProfile,
    Insight,
    PricingTier,
)
from ..text import truncate
from .base import (
    Agent,
    InsightOut,
    fact_line,
    valid_ids,
)


def to_insights(items: list[InsightOut], allowed: set[str], facts_by_id: dict) -> list[Insight]:
    out = []
    for it in items:
        if not it.text.strip():
            continue
        ids = valid_ids(it.fact_ids, allowed)
        conf = round(sum(facts_by_id[i].confidence for i in ids) / len(ids), 2) if ids else None
        out.append(Insight(text=it.text.strip(), fact_ids=ids, confidence=conf, inferred=not ids))
    return out


class TierOut(LLMModel):
    name: str
    price: str = ""
    price_monthly_usd: float | None = None
    billing: str | None = None
    per_seat: bool | None = None
    highlights: list[str] = []
    fact_ids: list[str] = []


class ProfileOut(LLMModel):
    summary: str = ""
    founded: str | None = None
    headquarters: str | None = None
    headcount: str | None = None
    funding: str | None = None
    target_customers: list[str] = []
    products: list[str] = []
    key_features: list[str] = []
    pricing_model: str | None = None
    pricing_tiers: list[TierOut] = []
    strengths: list[InsightOut] = []
    weaknesses: list[InsightOut] = []
    recent_moves: list[InsightOut] = []
    best_for: str | None = None
    customer_praise: list[InsightOut] = []
    customer_complaints: list[InsightOut] = []
    sentiment_summary: str | None = None
    sentiment_score: float | None = None
    threat_level: int | None = None
    threat_rationale: str | None = None


PROFILE_RULES = """Build the profile ONLY from the verified facts listed. Unknown -> null or [].
- summary: 3-5 sentences (60-110 words). For the client (baseline profile) it is the report's introduction to the
  company: what it is, when and where it was founded, how big it is, and its main businesses or products (for a group
  of companies, name the main ones and what each does). For a competitor: what it sells and to whom, how it prices,
  where it is strong and what changed recently.
- founded / headquarters / headcount / funding: fill each one a fact states (e.g. "1868", "Mumbai, India",
  "over 1 million employees", "$1.2B raised; Series D in 2025").
- products: the main products or businesses, up to 10, each "Name: what it is" in <= 12 words
  (e.g. "bigbasket: online grocery delivery").
- pricing_tiers: one entry per plan found in facts. price_monthly_usd = monthly USD per user/seat when a fact states it
  (annual price / 12 if only annual is given); null for free (use 0 for $0 plans), custom or non-USD prices.
  per_seat = true if priced per user/seat/member, false if a flat price, null if unclear.
- strengths / weaknesses: 3-6 concrete items each (a capability, number or customer fact - not adjectives), citing fact IDs.
- recent_moves: launches, pricing changes, funding, acquisitions, leadership changes - start each with the date when known
  (e.g. "Sep 2026: acquired by Bending Spoons for $1.285B"), citing fact IDs.
- customer_praise / customer_complaints: 0-4 items each, ONLY from reviews, community or survey facts (what real users
  say, with numbers when given, e.g. "45% of reviews criticise the mobile app"), citing fact IDs. Empty if no such facts.
- best_for: one sentence naming the buyer this product suits best (team size, use case), from the facts; null if unclear.
- sentiment_score: -1 (very negative) .. 1 (very positive) from customer_sentiment facts; null if none.
- threat_level: 1-5 competitive threat to the client (null for the client itself), with a one-sentence threat_rationale."""


_NON_USD = re.compile(r"[€£¥₹₩₽₺₪₫฿]|(?<![A-Za-z])(A|AU|C|CA|NZ|S|SG|HK|R|MX|NT)\$|\b(EUR|GBP|JPY|INR|CNY|RMB|KRW|RUB|"
                      r"AUD|CAD|CHF|SEK|NOK|DKK|PLN|BRL|MXN|SGD|HKD|NZD|ZAR|TRY|ILS|AED|SAR|IDR|THB|VND|PHP)\b|"
                      r"\b(euros?|pounds? sterling|rupees?|yen|yuan)\b", re.I)
_USD = re.compile(r"(?<![A-Za-z])(US)?\$|\bUSD\b|\bUS dollars?\b", re.I)


def _non_usd(text: str) -> bool:
    """True when the price text is in another currency (and not also given in USD)."""
    if not _NON_USD.search(text or ""):
        return False
    stripped = _NON_USD.sub(" ", text or "")  # 'A$' contains '$' - remove non-USD markers before looking for USD
    return not _USD.search(stripped)


def _num_in_facts(value: float, facts) -> bool:
    text = " ".join(f"{f.claim} {f.value or ''} {f.quote}" for f in facts)
    nums = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text)]
    return any(abs(n - value) <= max(0.51, 0.02 * value) or abs(n / 12 - value) <= max(0.51, 0.02 * value) for n in nums)


# Complaint wording that never describes a strength ("users report call drops", "engine is mediocre").
_COMPLAINT = re.compile(r"\b(complain\w*|criticis\w*|mediocre|lagging|jerky|hit or miss|call drops|outages?|"
                        r"users? report (?:issues|problems|bugs)|report(?:s|ed)? (?:issues|problems) with|steep learning)\b",
                        re.I)


class CompanyProfiler(Agent):
    key = "company_profiler"

    async def build_profile(self, subject, facts, is_target: bool) -> CompetitorProfile:
        allowed = {f.id for f in facts}
        by_id = {f.id: f for f in facts}
        lines = "\n".join(fact_line(f) for f in sorted(facts, key=lambda f: (f.dimension, -f.confidence))[:90])
        user = (f"SUBJECT: {subject.name} ({'the client - baseline profile' if is_target else subject.category + ' competitor'})"
                f" - {subject.website or ''}\nClient: {self.ctx.brief.target}\n\nVERIFIED FACTS:\n{lines or '(none)'}")
        prof = CompetitorProfile(name=subject.name, website=subject.website,
                                 category="target" if is_target else subject.category, fact_ids=sorted(allowed))
        if not facts:
            prof.summary = "Insufficient verified information was found for this company."
            return prof
        def check(o: ProfileOut) -> list[str]:
            wrong = [x.text for x in o.strengths if _COMPLAINT.search(x.text)]
            return [f"these describe problems, so they belong in weaknesses, not strengths: {'; '.join(wrong[:3])}"] \
                if wrong else []

        out, resp = await self.ask(ProfileOut, user, rules=PROFILE_RULES, temperature=0.1, validator=check,
                                   max_attempts=2)
        self.ctx.artifact_producers[f"profile:{subject.name}"] = (self.profile.role or "", resp.model_id)
        tiers = []
        for t in out.pricing_tiers[:8]:
            ids = valid_ids(t.fact_ids, allowed)
            cited = [by_id[i] for i in ids] or [f for f in facts if f.dimension == "pricing"]
            price = t.price_monthly_usd
            if price is not None:
                try:
                    price = float(price)
                except (TypeError, ValueError):
                    price = None
            if price is not None and price > 0 and not _num_in_facts(price, cited):
                price = None  # never chart a number that no source states
            if price is not None and price > 0 and _non_usd(" ".join([t.price or ""] + [f"{f.claim} {f.value or ''} "
                                                                                     f"{f.quote}" for f in cited])):
                price = None  # €/£/₹/A$... prices are shown as text, never charted as US dollars
            tiers.append(PricingTier(name=t.name.strip()[:60], price=t.price.strip()[:80], price_monthly_usd=price,
                                     billing=t.billing, per_seat=t.per_seat, highlights=t.highlights[:5], fact_ids=ids))
        prof.summary = out.summary.strip()
        prof.founded, prof.headquarters, prof.headcount, prof.funding = out.founded, out.headquarters, out.headcount, out.funding
        prof.target_customers, prof.products = out.target_customers[:8], [x.strip()[:120] for x in out.products[:10] if x.strip()]
        prof.key_features, prof.pricing_model, prof.pricing = out.key_features[:12], out.pricing_model, tiers
        prof.strengths = to_insights(out.strengths[:6], allowed, by_id)
        prof.weaknesses = to_insights(out.weaknesses[:6], allowed, by_id)
        prof.recent_moves = to_insights(out.recent_moves[:5], allowed, by_id)
        prof.customer_praise = [i for i in to_insights(out.customer_praise[:4], allowed, by_id) if not i.inferred]
        prof.customer_complaints = [i for i in to_insights(out.customer_complaints[:4], allowed, by_id) if not i.inferred]
        prof.best_for = (out.best_for or "").strip()[:200] or None
        prof.sentiment_summary = out.sentiment_summary
        if out.sentiment_score is not None:
            prof.sentiment_score = max(-1.0, min(1.0, float(out.sentiment_score)))
        if not is_target and out.threat_level is not None:
            prof.threat_level = int(max(1, min(5, round(float(out.threat_level)))))
            prof.threat_rationale = (out.threat_rationale or "").strip()[:300] or None
        self.emit("done", f"Profile ready: {subject.name} ({len(tiers)} pricing tiers, {len(prof.key_features)} features)",
                  model=resp.signature)
        return prof


def profile_digest(p: CompetitorProfile, max_len: int = 1400) -> str:
    tiers = "; ".join(f"{t.name} {t.price}".strip() for t in p.pricing) or "unknown"
    def ins(xs):
        return "; ".join(f"{x.text} {('[' + ','.join(x.fact_ids[:3]) + ']') if x.fact_ids else '(inferred)'}" for x in xs) or "-"
    s = (f"== {p.name} ({p.category}{f', threat {p.threat_level}/5' if p.threat_level else ''})\n"
         f"Summary: {p.summary}\nCustomers: {', '.join(p.target_customers) or '-'}\n"
         f"Features: {', '.join(p.key_features) or '-'}\nPricing ({p.pricing_model or '?'}): {tiers}\n"
         f"Strengths: {ins(p.strengths)}\nWeaknesses: {ins(p.weaknesses)}\nRecent: {ins(p.recent_moves)}\n"
         f"Customers praise: {ins(p.customer_praise)}\nCustomers complain: {ins(p.customer_complaints)}\n"
         f"Best for: {p.best_for or '-'}\nSentiment: {p.sentiment_summary or '-'}")
    return truncate(s, max_len)
