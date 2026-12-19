"""Fact Extractor: pulls atomic facts out of the pages read for a topic, each with the exact sentence it came from.

It sees only the BM25-top chunks for its questions; each fact needs an exact quote that the code checks find in
the cited chunk, or it is rejected before any model verification.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from ..llm import LLMModel
from ..schemas import Competitor, Evidence, Fact, FactTags, ResearchQuestion, SearchResult
from ..security import (
    FLAG_AT,
    REMOVED,
    fenced,
    make_nonce,
    scan,
    spotlight_rules,
)
from ..text import (
    BM25,
    GROUNDING_THRESHOLD,
    GroundingIndex,
    short_hash,
    truncate,
)
from .base import Agent
from .org import DIMENSIONS, match_dimension
from ..checks import ground_quote

NEAR_GROUNDING = 0.45  # below GROUNDING_THRESHOLD but above this: not rejected, but must pass the fact checker
CHUNKS_PER_QUESTION, MAX_CHUNKS, MAX_FACTS = 3, 10, 10  # per extraction call


class ExtractedFact(FactTags, LLMModel):
    question_id: str | None = None
    dimension: str = ""
    claim: str
    value: str | None = None
    quote: str = ""
    evidence_id: str = ""
    as_of: str | None = None


class ExtractionOutput(LLMModel):
    facts: list[ExtractedFact] = []


EXTRACTION_RULES = """1. Use ONLY the evidence provided. Every fact needs `evidence_id` (the chunk it comes from) and `quote`:
   an exact, contiguous excerpt of 5-40 words copied VERBATIM from that chunk that proves the claim.
2. One atomic claim per fact (one price point, one feature, one funding round, one complaint theme...).
   Prefer numbers, names and dates. Write the claim as a complete sentence naming the subject.
3. The claim must be about the SUBJECT, not about other companies mentioned in the text. Sources sometimes describe a
   DIFFERENT organisation that only shares the name (different website or industry) - skip anything about it.
   For a named product, name that product in the claim. Its parent may have other businesses: only extract
   evidence about the competing product, and skip complaints or prices attributed to another service.
4. If the evidence does not answer a question, skip it. Never guess, never use outside knowledge.
5. `value`: short normalized value when applicable (e.g. "$10/user/month billed annually", "Series C, $100M, 2025").
6. `as_of`: the date the information refers to if stated (YYYY or YYYY-MM), else null.
7. `dimension` must be one of the allowed dimensions listed; file each fact under the dimension it really informs
   (e.g. a price -> pricing, a customer's own results -> target_customers, not the subject's financials).
8. Tag a fact with `field` when the quote directly states the subject's headquarters (including "based in"),
   founding date, employee count, funding, or a named pricing tier. Use headquarters, founded, headcount, funding,
   or pricing_tier respectively. For the first four, put the concise answer in `value` (e.g. "San Francisco").
   Leave all tags null on other facts.
9. For pricing_tier, extract one plan per fact. Copy the plan name to tier_name and its display price to value
   (keep the currency and units). Set billing to the stated billing terms and per_seat to true for a per-user,
   seat or member rate, false for a flat rate, or null if unclear. Give price_monthly_usd only for a quoted
   monthly USD price or a quoted annual USD price divided by 12. Use 0 for an explicit $0, and null for
   custom, non-USD or unstated amounts. Leave these pricing tags null on other facts.
10. Most decision-relevant facts first. Do not repeat the same fact twice."""


CLAIM_DIMENSION_RULES = [
    ("pricing", re.compile(r"[$€£]\s?\d|per (user|seat|member|month)|pricing|\bplans?\b|free (tier|plan)|subscription", re.I)),
    ("funding_financials", re.compile(r"\braised\b|funding|series [a-f]\b|valuation|investors?|\bipo\b|\barr\b", re.I)),
    ("team_hiring", re.compile(r"employees|headcount|hiring|\bceo\b|co-?founder|careers", re.I)),
    ("recent_news", re.compile(r"announc|launch|acquir|partnership|released|introduc", re.I)),
    ("customer_sentiment", re.compile(r"review|praise|complain|frustrat|rating|users (love|like|dislike)", re.I)),
    ("target_customers", re.compile(r"customers|used by|organi[sz]ations|enterprises|\bsmbs?\b|fortune 500|industries", re.I)),
    ("technology", re.compile(r"\bapi\b|integrat|\bsdk\b|open[- ]source|github|\bai\b|machine learning", re.I)),
    ("products_features", re.compile(r"feature|offers|lets (you|teams)|allows|templates?|workspace|dashboard", re.I)),
    ("overview", re.compile(r"founded|headquarter|based in|is an? ", re.I)),
]


def claim_dimension(claim: str, allowed: set[str]) -> str | None:
    """Deterministic fallback when a model files a fact under a dimension this call did not ask about."""
    for dim, rx in CLAIM_DIMENSION_RULES:
        if dim in allowed and rx.search(claim or ""):
            return dim
    return None


def _norm_eid(raw: str) -> str:
    raw = (raw or "").strip().strip("[]() ")
    m = re.search(r"([0-9a-f]{8})", raw.lower())
    return f"E-{m.group(1)}" if m else raw


@dataclass
class SubjectWorkspace:
    subject: Competitor
    results: dict[str, SearchResult] = field(default_factory=dict)  # norm url -> best result
    tried: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))  # dimension -> queries


class FactExtractor(Agent):
    key = "fact_extractor"

    async def extract(self, subject: Competitor, questions: list[ResearchQuestion], pool: list[Evidence],
                      bm: BM25, gindex: dict[str, GroundingIndex]) -> list[Fact]:
        ctx = self.ctx
        per_q, max_chunks, max_facts = CHUNKS_PER_QUESTION, MAX_CHUNKS, MAX_FACTS
        official_set = ctx.official_set(subject.name)
        chosen: list[int] = []
        for q in sorted(questions, key=lambda q: q.priority):
            spec = DIMENSIONS.get(q.dimension)
            query = f"{subject.name} {q.question} {spec.keywords if spec else ''}"
            idxs = bm.top_k(query, k=per_q + 2)
            picked = 0
            if spec and spec.prefer_official and official_set:  # make sure the official voice is heard
                for i in idxs:
                    if pool[i].domain in official_set and i not in chosen:
                        chosen.append(i)
                        picked += 1
                        break
            for i in idxs:
                if picked >= per_q:
                    break
                if i not in chosen:
                    chosen.append(i)
                    picked += 1
        chosen = chosen[:max_chunks]
        if not chosen:
            self.emit("warn", f"No evidence matched {subject.name}'s {len(questions)} questions")
            return []
        evidence = [pool[i] for i in chosen]
        budget_chars, blocks = 14_000, []
        nonce = make_nonce()  # per-call fence: a page cannot forge the end of its own data block
        for e in evidence:
            body = truncate(e.text, 1100)
            if budget_chars - len(body) < 0:
                break
            budget_chars -= len(body)
            meta = " | ".join(x for x in (e.domain, e.source_type, e.published, truncate(e.title or "", 70)) if x)
            if e.risk >= FLAG_AT:
                meta += " | CAUTION: contained instruction-like text (removed)"
            blocks.append(fenced("EVIDENCE", e.id, meta, body, nonce))
        evidence = evidence[: len(blocks)]
        qlines = "\n".join(f"[{q.id}] ({q.dimension}) {q.question}" for q in questions)
        role_note = "the client's own company (baseline)" if ctx.is_target(subject.name) else subject.category
        allowed_dims = sorted({q.dimension for q in questions})
        dim_help = "; ".join(f"{d} = {DIMENSIONS[d].label}" if d in DIMENSIONS else d for d in allowed_dims)
        user = (f"SUBJECT: {subject.name} - {ctx.identity_line(subject.name)} ({role_note})\n"
                f"ALLOWED DIMENSIONS: {dim_help}\n\n"
                f"RESEARCH QUESTIONS:\n{qlines}\n\nEVIDENCE (cite by the id after EVIDENCE, e.g. E-1a2b3c4d):\n" + "\n\n".join(blocks) +
                f"\n\nExtract up to {max_facts} atomic, verifiable facts about {subject.name} that answer the questions.")
        self.emit("start", f"Reading {len(evidence)} sources on {subject.name} ({', '.join(sorted({q.dimension for q in questions}))})")
        try:
            out, resp = await self.ask(ExtractionOutput, user, rules=EXTRACTION_RULES + "\n" + spotlight_rules(),
                                       temperature=0.0)
        except Exception as e:  # noqa: BLE001
            ctx.errors.append(f"{self.title} on {subject.name}: {e}")
            self.emit("error", f"Extraction failed for {subject.name}: {str(e)[:160]}")
            return []
        provided = {e.id: e for e in evidence}
        qdims = {q.id: q.dimension for q in questions}
        default_dim = questions[0].dimension
        facts: list[Fact] = []
        product = (re.compile(r"(?<!\w)" + re.escape(subject.product_name) + r"(?!\w)", re.I)
                   if subject.product_name else None)
        for ef in out.facts[: max_facts + 4]:
            claim = re.sub(r"\s+", " ", ef.claim or "").strip()
            if len(claim) < 8:
                continue
            if scan(f"{claim} {ef.quote or ''}").suspicious or REMOVED in (ef.quote or ""):
                ctx.security["facts_rejected_injection"] += 1
                ctx.security_log.append(f"rejected instruction-like fact for {subject.name}: {truncate(claim, 80)}")
                continue
            eid = _norm_eid(ef.evidence_id)
            eid, support = ground_quote(ef.quote, eid, provided, gindex)
            dim = match_dimension(ef.dimension) or qdims.get((ef.question_id or "").strip("[] "), default_dim)
            if dim not in allowed_dims:
                dim = claim_dimension(claim, set(allowed_dims)) or qdims.get((ef.question_id or "").strip("[] "), default_dim)
            grounded = support >= GROUNDING_THRESHOLD and eid in provided
            near = not grounded and support >= NEAR_GROUNDING and eid in provided  # paraphrased quote: verifier decides
            ev = provided.get(eid)
            status = "pending" if grounded or near else "rejected"
            note = None
            if not grounded:
                note = (f"quote only approximately matches its source (support {support:.2f}); sent to verifier" if near
                        else f"quote not found in cited source (support {support:.2f})")
            if product and ev and (not product.search(claim) or not product.search(f"{ev.title or ''} {ev.text}")):
                status = "rejected"
                note = f"Claim or cited passage does not identify the competing product {subject.product_name}"
            facts.append(Fact(
                id=f"F-{short_hash(subject.name.lower(), claim.lower())}", competitor=subject.name, dimension=dim,
                claim=claim, value=(ef.value or None), quote=(ef.quote or "").strip()[:600],
                **ef.model_dump(include=set(FactTags.model_fields)),
                evidence_ids=[eid] if ev else [], source_urls=[ev.url] if ev else [], as_of=ef.as_of or (ev.published if ev else None),
                extracted_by=f"{self.title}@{resp.model_id}", status=status, grounded=grounded, verification_notes=note,
            ))
            # the first producer keeps attribution (later duplicates merge into it)
            ctx.fact_producers.setdefault(facts[-1].id, (self.profile.role or "", resp.model_id, resp.family))
        g = sum(f.grounded for f in facts)
        self.emit("done", f"{subject.name}: {len(facts)} facts extracted, {g} grounded in sources", model=resp.signature)
        return facts
