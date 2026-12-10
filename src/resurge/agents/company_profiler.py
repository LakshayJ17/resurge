"""Company Profiler: one profile per company, built ONLY from verified facts.

Tagged facts supply company details and pricing. The model writes the analysis. Code checks insight citations
and labels uncited insights as ``inferred``.
"""

from __future__ import annotations

import re

from ..llm import LLMModel
from ..schemas import (
    CompetitorProfile,
    Fact,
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


class ProfileOut(LLMModel):
    summary: str = ""
    target_customers: list[str] = []
    products: list[str] = []
    key_features: list[str] = []
    pricing_model: str | None = None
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
- products: the main products or businesses, up to 10, each "Name: what it is" in <= 12 words
  (e.g. "bigbasket: online grocery delivery"). Exclude price plans and subscription tiers from products.
- strengths / weaknesses: 3-6 concrete items each (a capability, number or customer fact - not adjectives), citing fact IDs.
- recent_moves: launches, pricing changes, funding, acquisitions, leadership changes - start each with the date when known
  (e.g. "Sep 2026: acquired by Bending Spoons for $1.285B"), citing fact IDs.
- customer_praise / customer_complaints: 0-4 items each, ONLY from reviews, community or survey facts (what real users
  say, with numbers when given, e.g. "45% of reviews criticise the mobile app"), citing fact IDs. Empty if no such facts.
- best_for: one sentence naming the buyer this product suits best (team size, use case), from the facts; null if unclear.
- sentiment_score: -1 (very negative) .. 1 (very positive) from customer_sentiment facts; null if none.
- threat_level: 1-5 competitive threat to the client (null for the client itself), with a one-sentence threat_rationale."""


# Complaint wording that never describes a strength ("users report call drops", "engine is mediocre").
_COMPLAINT = re.compile(r"\b(complain\w*|criticis\w*|mediocre|lagging|jerky|hit or miss|call drops|outages?|"
                        r"users? report (?:issues|problems|bugs)|report(?:s|ed)? (?:issues|problems) with|steep learning)\b",
                        re.I)


def _fill_tagged_fields(profile: CompetitorProfile, facts: list[Fact]) -> None:
    seen_tiers: set[str] = set()
    for fact in sorted(facts, key=lambda f: (-f.confidence, f.id)):
        if fact.field is None:
            continue
        if fact.field == "pricing_tier":
            name = (fact.tier_name or "").strip()
            if not name or name.casefold() in seen_tiers:
                continue
            seen_tiers.add(name.casefold())
            profile.pricing.append(PricingTier(
                name=name, price=fact.value or fact.quote, price_monthly_usd=fact.price_monthly_usd,
                billing=fact.billing, per_seat=fact.per_seat, fact_ids=[fact.id],
            ))
        elif getattr(profile, fact.field) is None:
            setattr(profile, fact.field, (fact.value or fact.claim).strip())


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
        _fill_tagged_fields(prof, facts)
        if not facts:
            prof.summary = "Insufficient verified information was found for this company."
            return prof

        def check(o: ProfileOut) -> list[str]:
            wrong = [x.text for x in o.strengths if _COMPLAINT.search(x.text)]
            return [f"these describe problems, so they belong in weaknesses, not strengths: {'; '.join(wrong[:3])}"] \
                if wrong else []

        try:
            out, resp = await self.ask(ProfileOut, user, rules=PROFILE_RULES, temperature=0.1, validator=check,
                                       max_attempts=2)
        except Exception as e:
            self.ctx.errors.append(f"profile {subject.name}: {e}")
            prof.summary = "Profile unavailable."
            return prof
        self.ctx.artifact_producers[f"profile:{subject.name}"] = (self.profile.role or "", resp.model_id)
        prof.summary = out.summary.strip()
        prof.target_customers, prof.products = out.target_customers[:8], [x.strip()[:120] for x in out.products[:10] if x.strip()]
        prof.key_features, prof.pricing_model = out.key_features[:12], out.pricing_model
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
        self.emit("done", f"Profile ready: {subject.name} ({len(prof.pricing)} pricing tiers, {len(prof.key_features)} features)",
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
