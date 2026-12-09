"""Meeting brief: one page to walk into a meeting with, written from a finished report.

The reader picks the meeting; one model call turns the report's verified facts into talking points, numbers worth
quoting, the questions they will be asked (with answers), questions worth asking and claims to stay away from. Like
everything else in a report, a line is only as good as the facts under it: every number must cite a verified fact,
and each cited fact is listed with its quote and source.
"""

from __future__ import annotations

from typing import Any

from .agents.base import fact_line, valid_ids
from .llm import LLMModel
from .schemas import ResearchReport
from .security import clean_snippet, fenced, make_nonce, spotlight_rules
from .tools import domain_of

# key -> (label, who the reader is, shown under the choice)
KINDS: dict[str, tuple[str, str, str]] = {
    "stakeholder": ("Stakeholder update",
                    "The reader works at {t} and is updating senior stakeholders on where {t} stands and what to do.",
                    "You work at the company and are updating senior people on where it stands."),
    "manager": ("Manager review",
                ("The reader works at {t} and has a short review with their manager: what they found and what they "
                "propose to do next."),
                "You work at the company and are taking findings and next steps to your manager."),
    "investor": ("Investor conversation",
                 ("The reader represents {t} in a conversation with investors, who will test the market, the "
                 "competition, the pricing and the risks."),
                 "You are speaking for the company to investors, who will test every claim."),
    "client": ("Client or prospect call",
               ("The reader does NOT work at {t}. {t} is their client or prospect, and they have a call with people "
               "from {t}. They need to understand {t}'s business, pressures and priorities to be useful to them."),
               "The company is your client or prospect and you want to understand its business first."),
    "interview": ("Job interview",
                  ("The reader does NOT work at {t}. They are a candidate interviewing for a job at {t} and want to "
                  "show they understand its business, customers, competitors and challenges."),
                  "You are interviewing at the company and want to show you understand its business."),
}

MAX_FACTS = 60


class Point(LLMModel):
    text: str = ""
    fact_ids: list[str] = []


class Number(LLMModel):
    value: str = ""
    meaning: str = ""
    fact_ids: list[str] = []


class Answered(LLMModel):
    question: str = ""
    answer: str = ""
    fact_ids: list[str] = []


class BriefOut(LLMModel):
    opener: str = ""
    talking_points: list[Point] = []
    numbers: list[Number] = []
    questions: list[Answered] = []
    ask: list[str] = []
    avoid: list[str] = []


def kinds() -> list[dict[str, str]]:
    return [{"key": k, "label": label, "hint": hint} for k, (label, _, hint) in KINDS.items()]


def build_prompt(report: ResearchReport, kind: str) -> tuple[str, str, list]:
    """(system, user, the facts offered). Facts come from web pages, so they are passed as data, never as instructions."""
    label, reader, _ = KINDS[kind]
    t = report.brief.target
    es = report.executive_summary
    facts = sorted((f for f in report.facts if f.is_usable), key=lambda f: -f.confidence)[:MAX_FACTS]
    comps = ", ".join(c.name for c in report.competitors) or "none were found; the report covers the company alone"
    recs = "\n".join(f"- {r.title}" for r in report.recommendations[:5]) or "-"
    risks = "\n".join(f"- {r.title}" for r in report.risks[:5] if r.category != "research_quality") or "-"
    system = (
        "You prepare people for meetings. You write short, plain, specific lines a person can say out loud. You use "
        "only the verified facts you are given and never add a number, name or date that is not in them.\n"
        + spotlight_rules("FACTS"))
    user = (
        f"MEETING: {label}. {reader.format(t=t)}\n\n"
        f"COMPANY: {t} - {report.brief.target_description or 'see the facts'}\nCOMPETITORS: {comps}\n"
        f"REPORT HEADLINE: {es.headline}\nREPORT SUMMARY: {es.summary}\n\nRECOMMENDED ACTIONS:\n{recs}\n\n"
        f"RISKS:\n{risks}\n\n"
        + fenced("FACTS", "F1", "verified facts", "\n".join(f"{fact_line(f, 200)} | about {f.competitor}" for f in facts),
                 make_nonce()) + "\n\n"
        "Write the one-page brief for this meeting:\n"
        "- opener: one or two sentences the reader can open the meeting with (<= 45 words).\n"
        "- talking_points: 5 points, most important first. Each is one sentence (<= 35 words) with a name, number "
        "or date from the facts, and cites the fact IDs it rests on.\n"
        "- numbers: 3-5 figures worth quoting. value = the figure exactly as the fact gives it (e.g. '$10 per user "
        "a month'); meaning = what it shows, in <= 20 words. Each must cite the fact it comes from.\n"
        "- questions: the 4 questions the reader is most likely to be asked in THIS meeting, each with an answer of "
        "1-3 sentences from the facts, citing fact IDs. If the facts do not answer one, say what is not known.\n"
        "- ask: 3 questions worth asking the other side in this meeting.\n"
        "- avoid: 2-3 claims the reader should NOT make because the research does not support them (a gap in the "
        "facts, or something only assumed).\n"
        "Write for the reader described above, from their side of the table. No filler and no jargon.")
    return system, user, facts


def _line(text: str, n: int) -> str:
    return clean_snippet(" ".join((text or "").split()), n)


def finalize(out: BriefOut, report: ResearchReport, kind: str, facts: list) -> dict[str, Any]:
    """Keep only what the facts back: unknown fact IDs are dropped, and a number with no valid fact is left out."""
    by_id = {f.id: f for f in facts}
    order: list[str] = []

    def cites(ids: list[str]) -> list[int]:
        nums = []
        for fid in valid_ids(ids, set(by_id))[:4]:
            if fid not in order:
                order.append(fid)
            nums.append(order.index(fid) + 1)
        return nums

    points = [{"text": _line(p.text, 320), "cites": cites(p.fact_ids)} for p in out.talking_points[:6] if p.text.strip()]
    numbers = [{"value": _line(n.value, 60), "meaning": _line(n.meaning, 160), "cites": c}
               for n in out.numbers[:5] if n.value.strip() and (c := cites(n.fact_ids))]
    questions = [{"question": _line(q.question, 200), "answer": _line(q.answer, 600), "cites": cites(q.fact_ids)}
                 for q in out.questions[:5] if q.question.strip() and q.answer.strip()]
    sources = []
    for n, fid in enumerate(order, 1):
        f = by_id[fid]
        url = next((u for u in f.source_urls if u.startswith(("http://", "https://"))), "")
        sources.append({"n": n, "claim": _line(f.claim, 300), "quote": _line(f.quote, 400), "url": url,
                        "domain": domain_of(url) if url else ""})
    return {"kind": kind, "label": KINDS[kind][0], "target": report.brief.target,
            "opener": _line(out.opener, 400), "talking_points": points, "numbers": numbers, "questions": questions,
            "ask": [_line(a, 220) for a in out.ask[:4] if a.strip()],
            "avoid": [_line(a, 220) for a in out.avoid[:4] if a.strip()], "sources": sources}


async def write_brief(llm, report: ResearchReport, kind: str) -> dict[str, Any]:
    """One model call. Raises ValueError when the report has no verified facts to write from."""
    if kind not in KINDS:
        raise ValueError("unknown meeting")
    system, user, facts = build_prompt(report, kind)
    if not facts:
        raise ValueError("no verified facts")
    allowed = {f.id for f in facts}

    def check(o: BriefOut) -> list[str]:
        problems = []
        if sum(1 for p in o.talking_points if valid_ids(p.fact_ids, allowed)) < min(3, len(allowed)):
            problems.append("at least 3 talking points must cite fact IDs from the FACTS block, like F-1a2b3c4d")
        if len(o.questions) < 3:
            problems.append("give the 4 questions the reader is most likely to be asked, each with an answer")
        if not o.ask or not o.avoid:  # a model that ran short once returned half a page
            problems.append("ask (questions worth asking) and avoid (claims not to make) are both required")
        return problems

    out, _ = await llm.complete_json(role="summary_writer", system=system, user=user, schema=BriefOut,
                                     agent="Meeting brief", temperature=0.3, max_attempts=3, validator=check)
    return finalize(out, report, kind, facts)
