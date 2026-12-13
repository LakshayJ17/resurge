"""Live progress of one analysis for the website, derived from the run's event log: plain-language steps, running
counts and a clean feed (internal lines and server paths left out)."""

from __future__ import annotations

import re
from typing import Any

from ..events import STAGES
from ..outputs.tables import pretty_dimension

# The 6 stages of a run (events.STAGES, in run order) in plain words for visitors. Each event carries its stage.
TITLES = {"Scoping": "Find the company and competitors", "Research": "Read and check sources",
          "Analysis": "Analyse", "Risks & battlecards": "Risks and battlecards",
          "Reporting": "Write and publish", "Learning": "Learn for next time"}
PHASES: tuple[tuple[str, str], ...] = tuple((TITLES[s], s) for s in STAGES)  # (title, stage)
# Typical seconds per stage (from real runs).
TYPICAL_S = (50, 495, 400, 220, 45, 10)
TYPICAL = "usually 15 to 25 minutes"
SLOW_AFTER_S = 35 * 60  # past this, say the free models are slow

# What each pipeline stage is doing, in words a visitor understands
STEP_TEXT = {
    "Intake": "Reading your request",
    "Reader preferences": "Using your feedback on earlier reports",
    "Competitor websites": "Finding the competitors' websites",
    "Competitor discovery": "Searching for the closest competitors",
    "Competitor replacement": "Replacing a competitor with almost no public information",
    "Known facts": "Reading official filings and facts found in the last few days",
    "Research planning": "Listing the topics to research for each company",
    "Research & verification": "An agent per company is searching, reading pages and checking every fact",
    "New competitor research": "An agent is researching the competitor that replaced a weak one",
    "Focused research": "Researching the gaps that matter most for you",
    "Competitor profiles": "Profiling each company",
    "Feature matrix": "Comparing features side by side",
    "Head-to-head": "Comparing each competitor with the company",
    "Market analysis": "Market trends, gaps and recommendations",
    "QA review": "A reviewer is scoring the draft",
    "Risk register": "Listing the risks",
    "Battlecards": "Writing sales battlecards",
    "Risk & battlecard review": "A reviewer is checking the risks and battlecards",
    "Risk & battlecard revision": "Fixing the risks and battlecards the reviewer flagged",
    "Executive summary": "Writing the summary and answering your questions",
    "Publishing": "Building the report, PDF and slides",
    "Retrospective": "Saving lessons for next time",
}

_ATTEMPT = re.compile(r"\(attempt (\d+)\)")
# Only recognise the research agent's structured lines, never a quoted search result.
_COMPANY = re.compile(r"^(.+?): (?:researching [0-9]+ topics in up to [0-9]+ steps|"
                      r"fetched ([0-9]+)/[0-9]+ pages, [0-9]+ evidence chunks(?: |$)|"
                      r"([0-9]+) verified facts [(][0-9]+ searches, [0-9]+ pages[)])")
_PAGES = re.compile(r"fetched (\d+)/\d+ pages")
_VERIFIED = re.compile(r"Batch verified: (\d+)/\d+ usable")
_REUSED = re.compile(r"Reusing (\d+) verified facts")
_HANDOFF = re.compile(r"(\d+) verified facts handed")
_DIMENSIONS = re.compile(r"\(([a-z_]+(?:, [a-z_]+)*)\)$")
_FILE_LINE = re.compile(r"^[a-z_]+: (?:/|[A-Za-z]:\\)")  # "pdf: /srv/reports/.../report.pdf"
# absolute paths wherever they appear ('.../x', (.../x), =/x, ~/x), but not the path part of a URL (after ":" or "/")
_ABS_PATH = re.compile(r"(?<![\w.:/])~?(?:/[\w.\-]+){2,}/?|(?<![\w])[A-Za-z]:\\[^\s'\")]+")
# 'unknown industry (acme.com)' -> 'acme.com'
_UNKNOWN_INDUSTRY = re.compile(r"^unknown industry \((.+)\)$")
_TECH_AGENTS = ("Model Router",)
# What a finished step produced, shown under its title: (step, pattern, template)
_RESULTS = (
    (0, re.compile(r"^Competitive set: (.+)$"), "{0}"),
    (1, re.compile(r"^(\d+) verified facts handed"), "{0} verified facts"),
    (2, re.compile(r"^analysis: ([\d.]+)/10"), "Reviewer score {0} of 10"),
    (3, re.compile(r"^risks_battlecards: ([\d.]+)/10"), "Reviewer score {0} of 10"),
    (4, re.compile(r"^Executive summary written"), "Summary and answers written"),
    (5, re.compile(r"^Engagement closed: quality ([\d.]+)/100"), "Quality score {0} of 100"),
)


def stage_name(message: str) -> str:
    return message.removeprefix("▶").strip()


def phase_of(stage: str) -> int | None:
    """Which of the 6 stages an event belongs to (None for messages about the run as a whole)."""
    return next((i for i, (_, s) in enumerate(PHASES) if s == stage), None)


def step_text(stage: str) -> str:
    text = next((t for key, t in STEP_TEXT.items() if stage.startswith(key)), stage)
    m = _ATTEMPT.search(stage)
    if "(revision)" in stage or (m and int(m.group(1)) > 1):
        return f"{text} (second pass)"
    return text


def typical_seconds() -> float:
    """How long a whole run usually takes."""
    return float(sum(TYPICAL_S))


def clean_message(message: str) -> str:
    """Readable feed text: no stage arrows, dimension keys in words, no file locations."""
    text = stage_name(message)
    if m := _DIMENSIONS.search(text):
        text = text[: m.start()] + "(" + ", ".join(pretty_dimension(d) for d in m.group(1).split(", ")) + ")"
    return _ABS_PATH.sub(lambda m: re.split(r"[/\\]", m.group(0).rstrip("/\\"))[-1], text).strip()


def summarize(events: list[dict[str, Any]], status: str) -> dict[str, Any]:
    phases: list[dict[str, Any]] = [{"title": t, "state": "pending", "started": None, "ended": None, "step": "",
                                     "result": "", "expected_s": TYPICAL_S[i]} for i, (t, _) in enumerate(PHASES)]
    counts = {"pages": 0, "facts": 0, "ai_calls": 0}
    companies: dict[str, dict[str, Any]] = {}
    verified = reused = 0
    handed: int | None = None
    current: int | None = None
    feed: list[dict[str, Any]] = []

    for e in events:
        kind, agent, message = e.get("kind") or "", str(e.get("agent") or ""), str(e.get("message") or "")
        ts = float(e.get("ts") or 0)
        if kind == "stage":
            stage = stage_name(message)
            p = phase_of(str(e.get("stage") or ""))
            if p is None:
                continue
            if current is not None and p != current:
                phases[current]["ended"] = ts
            for skipped in range(p):  # a step that never ran (e.g. competitors given) counts as done
                if phases[skipped]["started"] is None:
                    phases[skipped]["state"] = "done"
            if phases[p]["started"] is None:
                phases[p]["started"] = ts
            if current is not None and p != current:
                phases[current]["state"] = "done"
            phases[p]["ended"] = None
            phases[p]["state"] = "active"
            phases[p]["step"] = step_text(stage)
            current = p
            continue
        if kind == "llm":
            counts["ai_calls"] += 1
        for step, pattern, template in _RESULTS:
            if m := pattern.search(message):
                phases[step]["result"] = _UNKNOWN_INDUSTRY.sub(r"\1", template.format(*m.groups()))[:160]
        if m := _COMPANY.match(message):
            name, pages, facts = m.groups()
            company = companies.setdefault(name, {"name": name, "pages": 0, "facts": None})
            if pages is not None:
                company["pages"] += int(pages)
            if facts is not None:
                company["facts"] = int(facts)
        if m := _PAGES.search(message):
            counts["pages"] += int(m.group(1))
        if m := _VERIFIED.search(message):
            verified += int(m.group(1))
        if m := _REUSED.search(message):
            reused += int(m.group(1))
        if m := _HANDOFF.search(message):
            handed = int(m.group(1))
        if _FILE_LINE.match(message):
            continue  # where the server wrote each file is nobody else's business
        feed.append({"id": int(e.get("id") or len(feed)), "ts": ts, "agent": agent[:60], "kind": kind,
                     "tech": kind == "llm" or agent.startswith(_TECH_AGENTS),
                     "message": clean_message(message)[:220]})
    counts["facts"] = handed if handed is not None else verified + reused

    last_ts = float(events[-1].get("ts") or 0) if events else None
    if status == "done":
        for ph in phases:
            ph["state"] = "done"
        if current is not None and phases[current]["ended"] is None:
            phases[current]["ended"] = last_ts
    elif status == "failed" and current is not None:
        phases[current]["state"] = "failed"
        phases[current]["ended"] = last_ts
    elif status == "queued":
        for ph in phases:
            ph.update(state="pending", started=None, ended=None, step="", result="")
    return {"companies": list(companies.values()), "phases": phases, "counts": counts, "current": current, "feed": feed,
            "typical": TYPICAL, "slow_after_s": SLOW_AFTER_S}
