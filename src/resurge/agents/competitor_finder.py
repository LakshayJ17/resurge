"""The Competitor Finder: an agent that can search again before it names the competitors."""

from __future__ import annotations

import re
from datetime import date

from ..llm import LLMModel
from ..schemas import (
    Competitor,
    SearchResult,
)
from ..security import clean_snippet, spotlight_rules
from ..text import truncate
from ..tools import domain_of
from .base import Agent, name_tokens, plausible_official, render_results, safe_search
from .org import NOT_COMPETITORS


class CandidateOut(LLMModel):
    name: str
    website: str | None = None
    category: str = "direct"
    rationale: str = ""
    evidence: list[str] = []
    namesake_rival: bool = False  # competes with another business that shares the target's name


class DiscoveryOutput(LLMModel):
    competitors: list[CandidateOut] = []
    none_found: bool = False  # the honest answer for a first-of-its-kind business
    reason: str = ""


class DiscoveryStep(DiscoveryOutput):
    """One step of the Competitor Finder: more searches, or the answer."""
    thought: str = ""
    searches: list[str] = []  # up to 2 more queries; empty means this is the answer


DISCOVERY_STEPS = 3  # decisions: up to two rounds of extra searches, then the answer


def _clean_name(name: str) -> str:
    name = re.sub(r"\s*\(.*?\)\s*", " ", name or "").strip(" -\u2013\u2014:|")
    return re.sub(r"\s+", " ", name)


class CompetitorFinder(Agent):
    key = "competitor_finder"

    async def discover(self, n: int, exclude: frozenset[str] = frozenset()) -> list[Competitor]:
        """Up to ``n`` competitors; names in ``exclude`` (lower case) are skipped."""
        ctx, b = self.ctx, self.ctx.brief
        year = date.today().year
        site = domain_of(b.target_url) if b.target_url else ""
        if ctx.target_kind == "market":
            queries = [f"top {b.target} companies", f"best {b.target} tools {year}", f"{b.target} market leaders"]
        elif site and b.industry:
            # a stated website pins the company: the bare name finds a namesake's rivals
            queries = [f"{b.target} {b.industry} competitors", f"{site} alternatives", f"{site} vs",
                       f"{b.industry} companies like {b.target}"]
        else:
            queries = [f"{b.target} competitors", f"{b.target} alternatives {year}", f"{b.target} vs"]
            if b.industry:
                queries.append(f"{b.industry} companies like {b.target}")
            if site:
                queries.append(f"{site} alternatives")
        self.emit("start", f"Scanning the market: {len(queries)} discovery searches")
        results: list[SearchResult] = []
        seen: set[str] = set()
        tried: list[str] = []

        async def search(qs: list[str]) -> int:
            added = 0
            for q in qs:
                tried.append(q)
                for r in await safe_search(ctx, q, max_results=8):
                    if r.url not in seen and len(results) < 44:
                        seen.add(r.url)
                        results.append(r)
                        added += 1
            return added
        await search(queries)
        if not results:
            # a very new or niche company
            self.emit("warn", f"No search results about competitors of {b.target}")
            return []
        task = (
            f"Target: {b.target}{' (' + site + ')' if site else ''} - {b.target_description or ctx.target_kind}. "
            f"Industry: {b.industry or 'unknown'}. Region: {b.region}.\n\n"
            f"Identify the {n + 3} most relevant competitors of {b.target}"
            f"{' (companies in this market)' if ctx.target_kind == 'market' else ''}. For each give the company/product "
            "name, official website if visible in the results, category (direct = same buyers & job-to-be-done; "
            "indirect = different approach to the same need; emerging = newer/smaller fast mover; substitute), "
            "a one-sentence rationale, and the result IDs (e.g. R3) that mention it. Order by competitive relevance. "
            f"Set namesake_rival=true for a company that competes with a different business named {b.target}, not "
            "with this one.\n"
            f"If no company does the same job, list the closest substitutes: what {b.target}'s customers use today "
            "instead. Only if the results show neither a competitor nor a substitute, return no competitors, set "
            "none_found=true and give the reason in one sentence.\n\n"
            "You may search before you answer. If the results are thin, mostly about a namesake business, or show "
            f"fewer than {n} real competitors, put up to 2 new queries in `searches` (2-8 words, different from those "
            "tried: product category words, 'alternatives', 'vs', review sites) and leave `competitors` empty; you "
            "will see the new results. Otherwise leave `searches` empty and answer. Start with a one-sentence `thought`."
        )
        rules = ("Only real companies/products that appear in the results. Exclude review sites, media, marketplaces, "
                 f"directories and {b.target} itself.\n"
                 + (f"Other companies share the name {b.target}. This one is the business described above"
                    f"{' at ' + site if site else ''}: skip results, and competitor lists, that are about a namesake "
                    "in another line of business, and skip the namesakes themselves.\n"
                    if ctx.target_kind != "market" else "")
                 + spotlight_rules("SEARCH_RESULTS"))

        # an empty list must be justified (none_found): rejecting it makes the gateway retry on another model
        def check(o: DiscoveryStep, last: bool) -> list[str]:
            if o.searches and not last:
                return []
            return [] if o.competitors or (o.none_found and o.reason.strip()) else [
                ("no competitors listed: name the competing companies or substitutes that appear in the results, or "
                 "set none_found=true with a reason")]
        force_answer = False
        for step in range(1, DISCOVERY_STEPS + 1):
            last = force_answer or step == DISCOVERY_STEPS or not ctx.budget.can("searches", 2)
            user = (f"{task}\n\nSearches tried: {'; '.join(tried)}\n"
                    + ("This is your last step: answer now, no more searches.\n" if last else "")
                    + f"\nSearch results:\n{render_results(results)}")
            out, resp = await self.ask(DiscoveryStep, user, rules=rules, temperature=0.2,
                                       validator=lambda o, last=last: check(o, last))
            if last or out.competitors or out.none_found:
                break
            more = [q for q in (" ".join(x.split())[:100] for x in out.searches[:2]) if q and q not in tried]
            if not more:  # only repeats: nothing new to learn, so answer
                force_answer = True
                continue
            self.emit("info", f"Searching again: {'; '.join(more)}"
                              + (f" ({truncate(clean_snippet(out.thought, 200), 160)})" if out.thought else ""),
                      model=resp.signature)
            if not await search(more):
                self.emit("info", "The new searches found nothing new")
                force_answer = True
        if not out.competitors:
            self.emit("done", f"No competitors or substitutes found for {b.target}", model=resp.signature)
            return []
        blob = " ".join(f"{r.title} {r.snippet}".lower() for r in results)
        candidates: list[tuple[float, Competitor]] = []
        names_seen: set[str] = set()
        target_toks = set(name_tokens(b.target))
        for rank, c in enumerate(out.competitors):
            name = _clean_name(c.name)
            key = name.lower()
            if not name or key in names_seen or key in NOT_COMPETITORS or set(name_tokens(name)) == target_toks:
                continue
            if c.namesake_rival or any(bad in key for bad in ("alternative", "competitor", "best ", "top ")):
                continue
            names_seen.add(key)
            mentions = blob.count(key)
            if mentions == 0 and not c.evidence:
                continue  # hallucination guard: must be grounded in the results
            cat = c.category if c.category in ("direct", "indirect", "emerging", "substitute") else "direct"
            src = []
            for rid in c.evidence:
                m = re.search(r"(\d+)", str(rid))
                if m and 0 < int(m.group(1)) <= len(results):
                    src.append(results[int(m.group(1)) - 1].url)
            # mentions are capped so a namesake's rivals can't swamp the model's own order
            score = min(mentions, 3) + len(src) * 0.5 - rank * 0.35 + (0.5 if cat == "direct" else 0)
            candidates.append((score, Competitor(name=name, website=c.website, category=cat, rationale=c.rationale,
                                                 source_urls=src[:3])))
        candidates.sort(key=lambda x: -x[0])
        chosen = [c for _, c in candidates if c.name.lower() not in exclude][:n]
        for comp in chosen:
            await self.resolve_website(comp)
        self.emit("done", f"Competitive set: {', '.join(c.name for c in chosen) or '(none)'}", model=resp.signature)
        return chosen

    async def resolve_website(self, comp: Competitor) -> None:
        """Make sure each competitor has a plausible official website (never trust an LLM URL blindly)."""
        if comp.website and not comp.website.startswith("http"):
            comp.website = "https://" + comp.website.strip("/")
        given = {domain_of(u) for u in self.ctx.brief.competitor_urls.values()}
        if comp.website and (domain_of(comp.website) in given or plausible_official(comp.name, comp.website)):
            return  # a website the client typed is theirs to say
        results = await safe_search(self.ctx, f"{comp.name} official site", max_results=5)
        for r in results:
            if plausible_official(comp.name, r.url):
                dom = domain_of(r.url)
                comp.website = f"https://{dom}"
                return
        if comp.website is None and results:
            dom = domain_of(results[0].url)
            if dom.split(".")[0] not in NOT_COMPETITORS:
                comp.website = f"https://{dom}"
