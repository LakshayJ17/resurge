"""Battlecard Writer: turns the head-to-head into sales battlecards (objections, landmine questions and a pricing
talk track).
"""

from __future__ import annotations

from ..llm import LLMModel
from ..schemas import (
    Battlecard,
    HeadToHead,
    ObjectionHandler,
    best_battlecards,
)
from .base import (
    Agent,
    reader_block,
    valid_ids,
)
from .company_profiler import profile_digest
from .strategy_analyst import _match_name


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
