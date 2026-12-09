"""Intake: the Brief Writer turns what the person typed into a precise research brief."""

from __future__ import annotations

import re
from typing import Literal

from ..llm import LLMModel
from ..schemas import SearchResult
from ..security import (
    clean_snippet,
    fenced,
    make_nonce,
    sanitize_untrusted,
    spotlight_rules,
)
from ..tools import domain_of
from .base import (
    Agent,
    client_block,
    strip_refs,
)
from .common import plausible_official, render_results, safe_search


class IntakeOutput(LLMModel):
    name: str = ""  # the name the business uses for itself
    target_kind: Literal["company", "product", "market"] = "company"
    target_description: str = ""
    industry: str | None = None
    target_url: str | None = None
    customer_segments: list[str] = []
    suggested_focus: list[str] = []


class BriefWriter(Agent):
    key = "brief_writer"

    async def intake(self) -> None:
        ctx, b = self.ctx, self.ctx.brief
        self.emit("start", f"Scoping the engagement for '{b.target}'")
        site = domain_of(b.target_url) if b.target_url else ""
        if site:
            # The client named the website, so it decides which business this is: read its homepage and search by its
            # domain. A name search alone found a namesake (fix-it.ai was described from fixit.ru, a logistics firm).
            results = await safe_search(ctx, f"{site} {b.target}", max_results=6)
            results += await safe_search(ctx, b.target, kind="reference", max_results=2)
            results = [r for r in results if self._about_site(r, site)]
            homepage = await self._homepage(b.target_url)
        else:
            results = await safe_search(ctx, f"{b.target} {b.industry or ''}".strip(), max_results=6)
            results += await safe_search(ctx, b.target, kind="reference", max_results=2)
            homepage = ""
        user = (
            f"Client request:\n- target: {b.target}\n- stated website: {b.target_url or 'unknown'}\n"
            f"- stated industry: {b.industry or 'unknown'}\n"
            f"{client_block(b, notes=True)}\n\n"
            + (f"The target's own homepage ({site}):\n{homepage}\n\n" if homepage else "")
            + f"Web results about the target:\n{render_results(results) or '(none)'}\n\n"
            "Give the business's own name exactly as its homepage or the results write it (name). "
            "Classify the target: a company, a single product, or a whole market/category. Describe it in 1-2 factual "
            "sentences, give its industry, its official website ONLY if it appears in the results, its main customer "
            "segments, and up to 4 research focus suggestions for a competitive analysis."
        )
        which = (f"The client gave the official website ({site}), so describe the business at that website, using its "
                 "homepage first. Ignore results about other businesses with a similar name. " if site else
                 "If the results are ambiguous, prefer the most prominent business that matches the name. ")
        try:
            out, resp = await self.ask(IntakeOutput, user, rules=which + "Do not invent URLs.\n"
                                       + spotlight_rules("SEARCH_RESULTS") + "\n" + spotlight_rules("HOMEPAGE"))
        except Exception as e:  # noqa: BLE001 - intake is best-effort
            ctx.errors.append(f"intake: {e}")
            self.emit("warn", "Intake LLM unavailable - proceeding with the brief as given")
            return
        if homepage and self._named_from_domain(b.target, site):
            # "fix-it.ai" only gave the guess "Fix-it"; the site calls itself "Fixit AI". Take its own name, if the
            # homepage really writes it.
            own = " ".join(strip_refs(out.name or "").split())[:80]
            # it comes from a web page, so only a plain name passes: letters, digits and a little punctuation
            if (re.fullmatch(r"[\w][\w .&'+-]{0,59}", own) and own.lower() != b.target.lower()
                    and own.lower() in homepage.lower()):
                self.emit("info", f"Using the name the website uses: {own}")
                b.target = own
        result_domains = {domain_of(r.url) for r in results}
        if not b.target_url:
            if out.target_url and domain_of(out.target_url) in result_domains:
                b.target_url = out.target_url
            else:
                b.target_url = next((r.url for r in results if plausible_official(b.target, r.url)), None)
        b.target_description = b.target_description or strip_refs(out.target_description) or None
        b.industry = b.industry or out.industry
        ctx.target_kind = out.target_kind
        if out.suggested_focus:
            ctx.notes.append("Intake focus suggestions: " + "; ".join(out.suggested_focus[:4]))
        self.emit("done", f"Brief ready: {ctx.target_kind} in {b.industry or 'unknown industry'}"
                          f"{' (' + domain_of(b.target_url) + ')' if b.target_url else ''}", model=resp.signature)

    @staticmethod
    def _named_from_domain(target: str, site: str) -> bool:
        """True when the name is only what the website address suggests ("fix-it.ai" -> "Fix-it")."""
        core = site.split(".")[0] if site else ""
        return bool(core) and re.sub(r"[^a-z0-9]", "", target.lower()) == re.sub(r"[^a-z0-9]", "", core.lower())

    @staticmethod
    def _about_site(r: SearchResult, site: str) -> bool:
        """A result on the client's site, or one that names it; a page about a namesake elsewhere is neither."""
        dom = domain_of(r.url)
        return dom == site or dom.endswith("." + site) or site in f"{r.title or ''} {r.snippet or ''}".lower()

    async def _homepage(self, url: str) -> str:
        """The client's homepage as a fenced, sanitised block (empty if it can't be read). Fetched politely like any
        page: robots.txt and the site's terms still apply."""
        ctx = self.ctx
        if not ctx.budget.can("pages"):
            return ""
        ctx.budget.spend("pages")
        try:
            page = await ctx.fetcher.fetch(url)
        except Exception as e:  # noqa: BLE001 - best-effort, like the searches
            ctx.errors.append(f"intake homepage: {type(e).__name__}")
            return ""
        text = re.sub(r"\s+", " ", sanitize_untrusted(page.text or "")[0]).strip()[:1500]
        if len(text) < 80:
            return ""
        meta = clean_snippet(page.title or "", 120)
        return fenced("HOMEPAGE", "H1", meta, text, make_nonce())
