"""The Coordinator: after research it decides which empty company-topic cells are worth the leftover budget for this
reader, and sends those Research Agents back with a focus. Which group runs next is decided by code."""

from __future__ import annotations

from pydantic import Field

from ..llm import LLMModel
from ..security import clean_snippet
from .base import Agent


class Pick(LLMModel):
    company: str = ""
    topic: str = ""
    why: str = ""


class FocusPlan(LLMModel):
    picks: list[Pick] = Field(default_factory=list)
    reason: str = ""


RULES = """Research is done, but some company-topic cells have no verified facts, and there is budget left for one
focused round. Pick the gaps that matter most for this reader: what they need to know, decide or say. Usually the
client's own company and the core topics (overview, products_features, pricing) come first, then what the client's
questions and focus areas point to. A topic empty for every company leaves a whole report section blank, so it
usually beats one more cell on a topic the others already cover. Skip gaps that rarely have public answers for this kind of company. Pick only
from the listed gaps, give each a short reason, and give one sentence on the plan as a whole."""


class Coordinator(Agent):
    key = "coordinator"

    async def focus(self, situation: str, gaps: list[tuple[str, str]], limit: int
                    ) -> tuple[list[tuple[str, str, str]], str]:
        """Up to `limit` of the gaps, most useful first, each with a reason. Falls back to the gaps' own order."""
        by_key = {(c.lower(), t.lower()): (c, t) for c, t in gaps}
        user = (f"{situation}\n\nEmpty cells (company | topic):\n" + "\n".join(f"- {c} | {t}" for c, t in gaps)
                + f"\n\nPick at most {limit}.")

        def check(p: FocusPlan) -> list[str]:
            bad = [f"{x.company} | {x.topic}" for x in p.picks
                   if (x.company.strip().lower(), x.topic.strip().lower()) not in by_key]
            if bad:
                return [f"not a listed gap: {bad[0]}; pick only from the list"]
            return [] if p.picks else ["pick at least one gap"]
        try:
            out, _ = await self.ask(FocusPlan, user, rules=RULES, temperature=0.1, validator=check, max_attempts=2)
        except Exception as e:  # noqa: BLE001 - the gaps' own order (client and core topics first) is a safe default
            self.ctx.errors.append(f"coordinator: {e}")
            return [(c, t, "") for c, t in gaps[:limit]], "the model was unavailable, so the default order"
        picks, seen = [], set()
        for x in out.picks:
            key = (x.company.strip().lower(), x.topic.strip().lower())
            if key in by_key and key not in seen:
                seen.add(key)
                picks.append((*by_key[key], clean_snippet(x.why, 160)))
        return picks[:limit], clean_snippet(out.reason, 240)
