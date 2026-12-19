"""Fact Checker: checks that each quote really supports its claim, using a different model family from the one
that extracted it; then each fact gets a confidence score (verdict x source reliability x corroboration).
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from typing import Literal

from ..llm import LLMModel
from ..schemas import Fact
from ..security import FLAG_AT, defang, fenced, make_nonce, spotlight_rules
from ..text import normalize_for_match, tokenize, truncate
from ..tools import PRIOR_RELIABILITY
from .base import Agent, name_tokens
from .org import match_dimension
from ..checks import detect_conflicts

BASE_CONFIDENCE = {"supported": 0.82, "partial": 0.55, "unsupported": 0.15, "contradicted": 0.05,
                   "pending": 0.45, "rejected": 0.0}


class Verdict(LLMModel):
    fact_id: str
    verdict: Literal["supported", "partial", "unsupported", "contradicted"] = "unsupported"
    corrected_claim: str | None = None
    dimension: str | None = None
    note: str = ""


class VerificationOutput(LLMModel):
    verdicts: list[Verdict] = []


VERIFY_RULES = """For each item decide, using ONLY the source excerpt:
- supported: the excerpt clearly states the claim (paraphrase is fine).
- partial: the excerpt supports part of it, or the claim overstates/generalises/misdates it.
- unsupported: the excerpt does not establish the claim, or it is about a different company - including a DIFFERENT
  organisation that merely shares the subject's name (compare the source domain and industry with the subject's identity).
- contradicted: the excerpt says something different (e.g. another price or date).
For a product within a parent company, check who the excerpt attributes the fact to. A parent-company metric,
another service's price, or a complaint about a rival is unsupported for this product, even if both names appear.
If a small edit would make the claim fully supported, give `corrected_claim`. If the fact is filed under the wrong
dimension, give the right one in `dimension`. Keep `note` under 20 words.
Return one verdict per item, using the exact fact IDs."""


EXCERPT_WIDTH, WIDE_EXCERPT = 420, 1500  # characters either side of the quote: first look, and the re-check
RANK = {"contradicted": 0, "unsupported": 1, "partial": 2, "supported": 3}


def _excerpt(text: str, quote: str, width: int = EXCERPT_WIDTH) -> str:
    norm_text, norm_q = normalize_for_match(text), normalize_for_match(quote)[:80]
    pos = norm_text.find(norm_q[:40]) if norm_q else -1
    if pos < 0:
        return truncate(text, width * 2)
    start = max(0, pos - width)
    return ("..." if start else "") + norm_text[start: pos + len(norm_q) + width] + "..."


OTHER_ENTITY = re.compile(r"(different|another|other|wrong) (company|organi[sz]ation|entity|product|business)"
                          r"|\bnot (about|related to|referring to)\b|\bis about\b[^.]*\bnot\b", re.I)


class FactChecker(Agent):
    key = "fact_checker"

    async def verify(self, facts: list[Fact], batch_size: int = 8) -> None:
        ctx = self.ctx
        todo = [f for f in facts if f.status == "pending" and f.evidence_ids]  # grounded or near-grounded
        if not todo:
            return
        self.emit("start", f"Verifying {len(todo)} grounded claims against their sources")
        scoped = {s.name for s in ctx.subjects() if s.product_name}

        def unverified(fact: Fact, reason: str) -> None:
            # A grounded parent-company quote alone cannot establish product attribution.
            fact.status = "pending" if fact.competitor in scoped else "partial"
            fact.verification_notes = reason

        wider: list[Fact] = []  # judged on an excerpt that was cut short: checked once more with more of the page
        for batch in [todo[i: i + batch_size] for i in range(0, len(todo), batch_size)]:
            if ctx.budget.llm_pressure() > 0.92:
                for f in batch:  # honest degradation: grounded but not LLM-verified
                    unverified(f, "quote grounded; LLM verification skipped (budget)")
                continue
            try:
                verdicts, resp = await self._judge(batch, EXCERPT_WIDTH)
            except Exception as e:  # noqa: BLE001
                ctx.errors.append(f"fact check batch: {e}")
                for f in batch:
                    unverified(f, "quote grounded; verifier unavailable")
                continue
            for f in batch:
                v = verdicts.get(f.id)
                f.verified_by = f"{self.title}@{resp.model_id}"
                if v is None:
                    unverified(f, "verifier returned no verdict")
                    continue
                self._apply(f, v)
                if self._cut_short(f, v):
                    wider.append(f)
            ok = sum(1 for f in batch if f.is_usable)
            self.emit("info", f"Batch verified: {ok}/{len(batch)} usable", model=resp.signature)
        if wider and ctx.budget.llm_pressure() <= 0.92:
            await self._recheck(wider[:batch_size])
        self.emit("done", f"Verification complete: {sum(f.is_usable for f in todo)}/{len(todo)} claims usable")

    async def _judge(self, batch: list[Fact], width: int) -> tuple[dict[str, Verdict], object]:
        """One call: a verdict per fact, each judged on `width` characters either side of its quote."""
        ctx = self.ctx
        families = {ctx.fact_producers.get(f.id, ("", "", ""))[2] for f in batch} - {""}
        items = []
        nonce = make_nonce()
        for f in batch:
            ev = ctx.evidence.get(f.evidence_ids[0]) if f.evidence_ids else None
            src = f"{ev.domain}, {ev.source_type}" if ev else "unknown"
            excerpt = fenced("EXCERPT", f.id, src, _excerpt(ev.text, f.quote, width) if ev else f.quote, nonce)
            items.append(f"[{f.id}] SUBJECT: {f.competitor} ({ctx.identity_line(f.competitor)}) | DIMENSION: {f.dimension}"
                         f"\nCLAIM: {f.claim}"
                         + (f"\nVALUE: {f.value}" if f.value else "")
                         + f"\nQUOTE: \"{defang(truncate(f.quote, 300))}\"\nSOURCE EXCERPT:\n{excerpt}")
        out, resp = await self.ask(VerificationOutput, "Verify these claims:\n\n" + "\n\n".join(items),
                                   rules=VERIFY_RULES + "\n" + spotlight_rules("EXCERPT"), temperature=0.0,
                                   avoid_families=families)
        verdicts = {}
        for v in out.verdicts:
            m = re.search(r"([0-9a-f]{8})", v.fact_id.lower())
            if m:
                verdicts[f"F-{m.group(1)}"] = v
        return verdicts, resp

    def _apply(self, f: Fact, v: Verdict) -> None:
        f.status = v.verdict
        f.verification_notes = v.note or None
        if v.verdict in ("supported", "partial") and OTHER_ENTITY.search(v.note or ""):
            f.status = "unsupported"  # the verifier's own note says the source is about another entity
            f.verification_notes = ((v.note or "") + " (overridden: source concerns another entity)").strip()
            return
        new_dim = match_dimension(v.dimension or "")
        if new_dim and new_dim != f.dimension and v.verdict in ("supported", "partial"):
            f.verification_notes = ((f.verification_notes or "") + f" (re-filed from {f.dimension})").strip()
            f.dimension = new_dim
        if v.corrected_claim and v.verdict in ("partial", "contradicted") and len(v.corrected_claim) > 10:
            f.claim, f.status = v.corrected_claim.strip(), "supported" if v.verdict == "partial" else "partial"
            f.verification_notes = ((f.verification_notes or "") + " (claim corrected by fact checker)").strip()

    def _cut_short(self, f: Fact, v: Verdict) -> bool:
        """Partial or unsupported only because the excerpt stopped too soon? (Not when the source is about another
        company, or the claim was already corrected: more text can't fix those.)"""
        if f.status not in ("partial", "unsupported") or OTHER_ENTITY.search(v.note or "") or v.corrected_claim:
            return False
        ev = self.ctx.evidence.get(f.evidence_ids[0]) if f.evidence_ids else None
        return bool(ev) and len(ev.text) > len(_excerpt(ev.text, f.quote, EXCERPT_WIDTH)) + 40

    async def _recheck(self, facts: list[Fact]) -> None:
        """One more call with WIDE_EXCERPT characters either side of the quote. A verdict can only get better: a
        wider view that still doesn't support the claim leaves it as it was."""
        try:
            verdicts, resp = await self._judge(facts, WIDE_EXCERPT)
        except Exception as e:  # noqa: BLE001
            self.ctx.errors.append(f"fact recheck: {e}")
            return
        better = 0
        for f in facts:
            v = verdicts.get(f.id)
            if v and RANK.get(v.verdict, 0) > RANK.get(f.status, 0) and not OTHER_ENTITY.search(v.note or ""):
                before = f.status
                self._apply(f, v)
                f.verification_notes = ((f.verification_notes or "") + f" (was {before} on a shorter excerpt; "
                                        "re-checked with more of the page)").strip()
                better += 1
        self.emit("info", f"Re-checked {len(facts)} claims with more of their page: {better} now better supported",
                  model=resp.signature)


def score_confidence(ctx, facts: list[Fact]) -> list[str]:
    """Assign confidence + corroboration; return human-readable conflict notes."""
    groups: dict[tuple[str, str], list[Fact]] = defaultdict(list)
    for f in facts:
        if f.is_usable:
            groups[(f.competitor.lower(), f.dimension)].append(f)
    this_year = date.today().year
    for f in facts:
        if f.status == "rejected":
            f.confidence = 0.0
            continue
        if "[reused" in (f.verification_notes or ""):
            continue  # scored in an earlier run whose evidence is not loaded now
        ev = ctx.evidence.get(f.evidence_ids[0]) if f.evidence_ids else None
        namesake = bool(ev) and _namesake(ctx, f.competitor, ev.domain, ev.source_type)
        if namesake and f.status == "partial":
            f.status = "unsupported"  # weak support from a same-name domain is not good enough
        prior = PRIOR_RELIABILITY.get(ev.source_type if ev else "other", 0.5)
        rel = ctx.storage.source_reliability(ev.domain, prior) if ev else 0.45
        conf = BASE_CONFIDENCE.get(f.status, 0.3) * (0.6 + 0.4 * rel)
        # corroboration: similar claims from other independent domains
        doms = {ctx.evidence[e].domain for e in f.evidence_ids if e in ctx.evidence}
        toks = set(tokenize(f.claim))
        for other in groups.get((f.competitor.lower(), f.dimension), []):
            if other.id == f.id or not toks:
                continue
            ot = set(tokenize(other.claim))
            if ot and len(toks & ot) / len(toks | ot) >= 0.45:
                doms |= {ctx.evidence[e].domain for e in other.evidence_ids if e in ctx.evidence}
        f.corroborations = max(0, len(doms) - 1)
        conf += min(0.15, 0.07 * f.corroborations)
        if not f.grounded:
            conf *= 0.85  # quote only approximately matched its source
        if ev and ev.risk >= FLAG_AT:
            conf *= 0.8  # source page contained instruction-like text (neutralised)
        if namesake:
            conf *= 0.6
            if "namesake" not in (f.verification_notes or ""):
                f.verification_notes = ((f.verification_notes or "") + " (possible namesake source - different domain "
                                        "carrying the subject's name)").strip()
        m = re.search(r"(20\d\d|19\d\d)", f.as_of or "")
        if m and this_year - int(m.group(1)) >= 2 and f.dimension in ("pricing", "funding_financials", "team_hiring", "recent_news"):
            conf -= 0.12
        f.confidence = round(max(0.0, min(0.99, conf)), 3)
    return detect_conflicts(groups)


def _namesake(ctx, subject: str, domain: str, source_type: str) -> bool:
    """coda.co vs coda.io: a non-official domain whose label is the subject's name is probably another organisation."""
    official = ctx.official_set(subject)
    if not official or domain in official or source_type not in ("other", "official"):
        return False
    label = domain.split(".")[0]
    toks = name_tokens(subject)
    return bool(toks) and (label == "".join(toks) or label == toks[0])
