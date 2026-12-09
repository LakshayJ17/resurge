"""Writing: the Summary Writer (executive summary), the Battlecard Writer (battlecards) and the methodology text.

Charts, deck, PDF and the HTML report are produced by the deterministic Publisher in ``resurge.outputs``.
"""

from __future__ import annotations

from ..llm import LLMModel
from ..schemas import (
    Battlecard,
    ExecutiveSummary,
    HeadToHead,
    Insight,
    ObjectionHandler,
    QuestionAnswer,
    ResearchReport,
    best_battlecards,
)
from .analysis import _match_name, profile_digest
from .base import (
    Agent,
    client_block,
    fact_line,
    jargon,
    reader_block,
    solo_block,
    strip_refs,
    valid_ids,
)


class FindingOut(LLMModel):
    text: str
    so_what: str = ""
    fact_ids: list[str] = []


class AnswerOut(LLMModel):
    question_number: int = 0
    answer: str = ""
    answered: bool = True
    fact_ids: list[str] = []


class ExecSummaryOutput(LLMModel):
    headline: str = ""
    summary: str = ""
    key_findings: list[FindingOut] = []
    top_threats: list[str] = []
    top_opportunities: list[str] = []
    scope: str = ""
    answers: list[AnswerOut] = []


class SummaryWriter(Agent):
    key = "summary_writer"

    async def executive_summary(self, digest: str, facts, feedback: str = "") -> ExecutiveSummary:
        allowed = {f.id for f in facts}
        top = sorted(facts, key=lambda f: -f.confidence)[:60]
        questions = list(self.ctx.brief.questions)
        asked = ""
        if questions:  # the questions travel as fenced DATA; the model answers them by number only
            numbered = "\n".join(f"{i}. see question {i} in the block" for i in range(1, len(questions) + 1))
            asked = (f"\n\n{client_block(self.ctx.brief, focus=False)}\n"
                     f"- answers: one per client question ({len(questions)} in total, numbered in the order given):\n"
                     f"{numbered}\n  For each: question_number, then answer = 2-4 sentences (40-90 words) that answer it "
                     "directly from the facts, with names, prices, numbers and dates, citing fact IDs. If the facts "
                     "do not answer it, say so plainly in one sentence and set answered=false.")
        user = (
            f"Engagement: competitive analysis for {self.ctx.brief.target} "
            f"({self.ctx.brief.target_description or self.ctx.target_kind}).\n\n"
            f"ANALYSIS DIGEST:\n{digest}\n\nTOP VERIFIED FACTS:\n" + "\n".join(fact_line(f, 160) for f in top)
            + (f"\n\nREVIEWER FEEDBACK TO ADDRESS:\n{feedback}" if feedback else "") + solo_block(self.ctx)
            + reader_block(self.ctx.brief)
            + "\n\nWrite the executive summary of the full report:\n"
              "- headline: the single most important takeaway in <= 12 words, naming a company or a number.\n"
              f"- summary: two short paragraphs separated by a blank line, 120-180 words in total. First: open with "
              f"one sentence on who {self.ctx.brief.target} is and what it sells (from its profile), then what is "
              "happening in this market and among the companies in it, with names and numbers. Second: what it means "
              "for the client and what to do first.\n"
              "- scope: 1-2 sentences on what this report compares and why. If the client has several businesses "
              "(a group or conglomerate) or the evidence centres on one of them, name the businesses it covers, e.g. "
              "'Tata Group spans steel, autos, IT services and retail; this report compares it with other Indian "
              "conglomerates, and most evidence covers its consumer and digital businesses.'\n"
              "- key_findings: 5-7 findings. text = the fact with its number/name/date (<= 30 words); so_what = "
              "what it means for the client and what to do about it (<= 30 words). Cite fact IDs.\n"
              "- top_threats / top_opportunities: 3-4 each, each naming the competitor or segment and the specific move."
            + asked
        )

        def check(o: ExecSummaryOutput) -> list[str]:
            problems = []
            if not o.headline or not o.summary:
                problems.append("headline and summary are required")
            if questions and len({a.question_number for a in o.answers if a.answer.strip()}) < len(questions):
                problems.append(f"answer every client question: {len(questions)} answers, numbered 1-{len(questions)}")
            if sum(1 for k in o.key_findings if valid_ids(k.fact_ids, allowed)) < min(2, len(allowed)):
                problems.append("key_findings must cite valid fact IDs from the list")
            if o.key_findings and sum(1 for k in o.key_findings if k.so_what.strip()) < len(o.key_findings) // 2 + 1:
                problems.append("every key finding needs a so_what (what it means for the client)")
            bad = jargon(" ".join([o.headline, o.summary] + [f"{k.text} {k.so_what}" for k in o.key_findings]))
            if bad:
                problems.append(f"replace jargon with specifics: {', '.join(bad)}")
            return problems

        out, resp = await self.ask(ExecSummaryOutput, user, temperature=0.3, validator=check,
                                   rules="Lead with what matters most to the client's strategy. Every key finding must "
                                         "cite at least one fact ID from the list.")
        self.ctx.artifact_producers["executive_summary"] = (self.profile.role or "", resp.model_id)
        conf_of = {f.id: f.confidence for f in facts}

        def confidence(ids: list[str]) -> float | None:
            return round(sum(conf_of[i] for i in ids) / len(ids), 2) if ids else None

        findings = []
        for k in out.key_findings[:7]:
            ids = valid_ids(k.fact_ids, allowed)
            findings.append(Insight(text=k.text, fact_ids=ids, confidence=confidence(ids), inferred=not ids,
                                    so_what=k.so_what.strip()[:300] or None))
        answers = []
        by_number = {a.question_number: a for a in out.answers if a.answer.strip()}
        for n, q in enumerate(questions, 1):  # the question text comes from the brief, never from the model
            a = by_number.get(n)
            ids = valid_ids(a.fact_ids, allowed) if a else []
            text = a.answer.strip()[:900] if a else ""
            answers.append(QuestionAnswer(
                question=q, answer=text or "The verified research does not answer this question.",
                fact_ids=ids, confidence=confidence(ids), answered=bool(a and a.answered and text and ids)))
        self.emit("done", "Executive summary written", model=resp.signature)
        return ExecutiveSummary(headline=out.headline.strip(), summary=strip_refs(out.summary), key_findings=findings,
                                top_threats=out.top_threats[:4], top_opportunities=out.top_opportunities[:4],
                                answers=answers, scope=strip_refs(out.scope)[:500])


class ObjectionOut(LLMModel):
    objection: str
    response: str


class BattlecardOut(LLMModel):
    competitor: str
    one_liner: str = ""
    landmines: list[str] = []
    objections: list[ObjectionOut] = []
    pricing_talk_track: str = ""
    fact_ids: list[str] = []


class BattlecardsOut(LLMModel):
    battlecards: list[BattlecardOut] = []


def _texts(items) -> list[str]:
    return [i.text for i in items if i.text.strip()]


def _comparison(name: str, h2h: HeadToHead | None) -> str:
    if h2h is None:
        return ""
    return (f"Settled comparison with {name} (from the head-to-head; build on it, don't restate it):\n"
            f"  they win: {'; '.join(_texts(h2h.they_win)) or '-'}\n  we win: {'; '.join(_texts(h2h.we_win)) or '-'}\n"
            f"  verdict: {h2h.verdict or '-'}")


class BattlecardWriter(Agent):
    """Writes only what is unique to a battlecard. Where each side wins was already decided (and reviewed) in the
    head-to-head, and each company's weaknesses in its profile: the card reuses those instead of writing a third
    version that could contradict them."""

    key = "battlecard_writer"

    async def battlecards(self, target_profile, competitor_profiles, facts, feedback: str = "",
                          head_to_head: list[HeadToHead] | None = None) -> list[Battlecard]:
        ctx = self.ctx
        allowed = {f.id for f in facts}
        h2h = {h.competitor: h for h in head_to_head or []}
        out_cards: list[Battlecard] = []
        us = profile_digest(target_profile, 1200) if target_profile else (
            f"== {ctx.brief.target}: {ctx.brief.target_description or 'the client'}")
        for i in range(0, len(competitor_profiles), 2):  # 2 cards per call keeps prompts small
            group = competitor_profiles[i: i + 2]
            them = "\n".join(profile_digest(p, 1200) + ("\n" + _comparison(p.name, h2h.get(p.name))
                                                        if p.name in h2h else "") for p in group)
            user = (f"OUR COMPANY:\n{us}\n\nCOMPETITORS:\n{them}"
                    + "\n\nWrite one sales battlecard per competitor for our sellers: a one-liner on how to position "
                      "against them, 2-3 landmine questions that steer a buyer toward where we win, 3 objections a "
                      "buyer raises (drawn from where they win) with crisp, truthful responses, a pricing talk track, "
                      "and the fact IDs used. Never claim capabilities the profiles don't support. Be concrete: quote "
                      "prices, plan names, numbers and named features; every line must be something a seller can say "
                      "on a call."
                    + (f"\n\nREVIEWER FEEDBACK TO ADDRESS:\n{feedback}" if feedback else "") + reader_block(ctx.brief))
            try:
                out, resp = await self.ask(BattlecardsOut, user, temperature=0.4)
            except Exception as e:  # noqa: BLE001
                ctx.errors.append(f"battlecards: {e}")
                continue
            for bc in out.battlecards:  # only the competitors this call was about: models sometimes repeat earlier ones
                comp = _match_name(bc.competitor, [p.name for p in group])
                if not comp:
                    continue
                prof = next(p for p in group if p.name == comp)
                h = h2h.get(comp)
                cited = [x for i in ((h.they_win + h.we_win) if h else []) for x in i.fact_ids]
                out_cards.append(Battlecard(
                    competitor=comp, one_liner=bc.one_liner[:300],
                    their_strengths=_texts(h.they_win if h else prof.strengths)[:5],
                    their_weaknesses=_texts(prof.weaknesses)[:5],
                    why_we_win=_texts(h.we_win)[:5] if h else [],
                    landmines=bc.landmines[:4],
                    objections=[ObjectionHandler(objection=o.objection[:200], response=o.response[:400]) for o in bc.objections[:4]],
                    pricing_talk_track=bc.pricing_talk_track[:500],
                    fact_ids=valid_ids(list(dict.fromkeys(bc.fact_ids + cited)), allowed)))
            ctx.artifact_producers["battlecards"] = (self.profile.role or "", resp.model_id)
            self.emit("done", f"Battlecards: {', '.join(p.name for p in group)}", model=resp.signature)
        return best_battlecards(out_cards)


def methodology_text(report: ResearchReport, ctx) -> str:
    m = report.metrics
    models = ", ".join(u.model_id for u in m.model_usage if u.calls) or "cache only"
    backends = ", ".join(sorted(k for k, v in (ctx.search.stats() or {}).items() if v.get("calls"))) \
        if hasattr(ctx.search, "stats") else "web search"
    return (
        f"Resurge ran this engagement as a virtual company of {len(report.org_chart)} specialised agents. "
        + (f"The Competitor Finder found no competitors or substitutes for {report.brief.target} in the search results, so "
           f"this report covers {report.brief.target} alone; the " if ctx.solo else
           f"The Competitor Finder {'discovered' if not ctx.brief.competitors else 'qualified'} the competitive set; the ")
        +
        f"Research Planner planned {len(report.plan.questions) if report.plan else 0} research questions across "
        f"{len(report.plan.dimensions) if report.plan else 0} dimensions; four specialist researchers searched "
        f"({backends}) and read {m.pages_fetched} pages, extracting {m.facts_total} candidate facts, each with a "
        f"verbatim quote. The Rule Checker checked every quote against its source "
        f"({m.grounding_rate:.0%} grounded) and the Fact Checker - always a different model family from the extractor - "
        f"verified the claims ({m.facts_usable} usable, {m.verification_rate:.0%}). Confidence blends the verdict, learned "
        f"source reliability and cross-source corroboration. Analysts worked only from verified facts; every insight "
        f"cites fact IDs or is labelled as inferred. A Reviewer scored the deliverables (avg {m.avg_qa_score:.1f}/10) "
        f"and the Risk Analyst logged market and research-quality risks. Models used (all free tiers): {models}. "
        f"{m.llm_calls} LLM calls, {m.cache_hits} cache hits, {m.tokens_in + m.tokens_out:,} tokens - about "
        f"${m.estimated_paid_cost_usd:.2f} on a paid frontier API; actual cost $0.00. "
        + security_sentence(m.security)
    )


def security_sentence(sec: dict[str, int]) -> str:
    s = sec or {}
    skipped = sum(v for k, v in s.items() if k.startswith("web_") and any(
        w in k for w in ("robots", "denied", "tos", "circuit", "legal")))
    return ("Security & compliance: public sources only, robots.txt and site terms honoured, polite per-site pacing "
            "with no block circumvention"
            + (f" ({skipped} restricted pages skipped)" if skipped else "")
            + "; every page was screened for prompt injection ("
            f"{s.get('chunks_quarantined', 0) + s.get('chunks_quarantined_ml', 0)} chunks quarantined, "
            f"{s.get('chunks_neutralised', 0)} neutralised, {s.get('facts_rejected_injection', 0)} instruction-like "
            f"claims rejected) and personal contact data was redacted ({s.get('pii_redacted', 0)} chunks). "
            "Models had no tools, so web text could not trigger actions.")
