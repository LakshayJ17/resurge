"""Research Agent: one per company; it chooses its own next actions to research that company.

Each step it picks up to five actions, which code runs: search, read (a no-AI BM25 skim of each page), extract (the
Fact Extractor pulls quoted facts, the Fact Checker checks them) or finish. It stops when it finishes, at its step cap,
or at its share of searches and pages; unextracted reading is extracted first.

It steers only: every page still goes through security screening, quote checking and fact checking.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urlparse

from ..llm import LLMModel
from ..schemas import (
    Competitor,
    Evidence,
    Fact,
    Page,
    ResearchPlan,
    ResearchQuestion,
    SearchResult,
)
from ..security import (
    clean_snippet,
    fenced,
    make_nonce,
    sanitize_untrusted,
    spotlight_rules,
    strip_invisible,
)
from ..text import (
    BM25,
    GroundingIndex,
    chunk_text,
    short_hash,
    truncate,
)
from ..tools import classify_source, domain_of, normalize_url
from .base import ToolCall, Agent, safe_search
from .fact_checker import FactChecker, _namesake
from .fact_extractor import FactExtractor, SubjectWorkspace
from .org import DIMENSIONS, TOPICS, match_dimension
from ..checks import same_fact
from .security_screener import SecurityScreener

SKIP_FETCH_DOMAINS = {"youtube.com", "facebook.com", "instagram.com", "tiktok.com", "x.com", "twitter.com",
                      "linkedin.com", "pinterest.com"}
SKIP_FETCH_HOSTS = ("apps.apple.com", "play.google.com", "chromewebstore.google.com")  # matched on the full host


try:  # site-terms policy from the tools layer (config/compliance.yaml); permissive stub only if unavailable
    from ..tools import may_fetch as _may_fetch
except ImportError:  # pragma: no cover
    def _may_fetch(url: str) -> tuple[bool, str]:
        return True, ""


def _skip_fetch(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return domain_of(url) in SKIP_FETCH_DOMAINS or any(host == h or host.endswith("." + h) for h in SKIP_FETCH_HOSTS)


def _terms_forbid(url: str) -> bool:
    """True when the site's terms forbid automated collection: use its search snippet, never fetch it."""
    try:
        allowed, _reason = _may_fetch(url)
    except Exception:  # noqa: BLE001
        return False
    return not allowed


class ResearchTools:
    """The Research Agents' tools: search, polite reading (screened by the Security Screener) and extraction."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.extractor = FactExtractor(ctx)
        self.security = SecurityScreener(ctx)
        self.workspaces: dict[str, SubjectWorkspace] = {}
        self._search_sem = asyncio.Semaphore(3)

    async def search(self, ws: SubjectWorkspace, dimension: str, query: str, kind: str) -> list[str]:
        """One search; returns the normalized URLs of the results, best first."""
        ctx = self.ctx
        timelimit = "y" if dimension in ("recent_news", "funding_financials") and kind == "news" else None
        async with self._search_sem:
            results = await safe_search(ctx, query, kind=kind, max_results=ctx.budget.limits.results_per_query,
                                        timelimit=timelimit)
        ws.tried[dimension].append(query if kind == "web" else f"{query} ({kind})")
        urls = []
        for r in results:
            nu = normalize_url(r.url)
            prev = ws.results.get(nu)
            if prev is None or len(r.snippet or "") > len(prev.snippet or ""):
                ws.results[nu] = r
            urls.append(nu)
        return list(dict.fromkeys(urls))

    def _learn_identity(self, subj: Competitor, urls: list[str], pages: list[Page]) -> None:
        """Official redirects (notion.so -> notion.com) and the homepage title disambiguate namesakes."""
        ctx = self.ctx
        official = ctx.official_domains.get(subj.name)
        if not official:
            return
        for url, page in zip(urls, pages):
            if domain_of(url) != official:
                continue
            final = domain_of(page.final_url) if page.final_url else official
            if final and final != official:
                ctx.alt_domains.setdefault(subj.name, set()).add(final)
            if subj.name not in ctx.identities and page.title and page.text:
                ctx.identities[subj.name] = truncate(" ".join(page.title.split()), 140)

    def _page_to_evidence(self, subj: Competitor, page: Page, fallback: SearchResult | None) -> list[Evidence]:
        ctx = self.ctx
        url = page.final_url or page.url
        dom = domain_of(url)
        st = classify_source(url, ctx.official_set(subj.name))
        out: list[Evidence] = []
        if page.text and len(page.text) >= 200:
            title = clean_snippet(page.title or "", 200) or None
            for i, chunk in enumerate(chunk_text(page.text, max_chars=1100, overlap=120)[:30]):
                ev = self._guarded(Evidence(id=f"E-{short_hash(url, str(i))}", url=url, domain=dom, title=title,
                                            published=page.published, source_type=st, text=chunk, competitor=subj.name))
                if ev is not None:
                    out.append(ev)
        elif fallback is not None and len(fallback.snippet or "") > 40:
            ev = self._snippet_evidence(subj, fallback)
            if ev is not None:
                out.append(ev)
        return out

    def _snippet_evidence(self, subj: Competitor, r: SearchResult) -> Evidence | None:
        return self._guarded(Evidence(id=f"E-{short_hash(r.url, 'snippet')}", url=r.url, domain=domain_of(r.url),
                                      title=clean_snippet(r.title or "", 200) + " (search snippet)", published=r.published,
                                      source_type=classify_source(r.url, self.ctx.official_set(subj.name)),
                                      text=f"{r.title}. {r.snippet}".strip(), competitor=subj.name))

    def _guarded(self, ev: Evidence) -> Evidence | None:
        """Security gate for every chunk: redact PII, score injection risk, neutralise or quarantine."""
        sec = self.ctx.security
        original = ev.text
        clean, result = sanitize_untrusted(original)
        if clean != strip_invisible(original) and ("[email]" in clean or "[phone]" in clean):
            sec["pii_redacted"] += 1
        if result.quarantine:
            sec["chunks_quarantined"] += 1
            self.ctx.security_log.append(f"quarantined {ev.url} ({', '.join(result.hits)})")
            return None
        if result.suspicious:
            sec["chunks_neutralised"] += 1
            self.ctx.security_log.append(f"neutralised {ev.url} ({', '.join(result.hits)})")
        ev.text, ev.risk, ev.flags = clean, result.score, result.hits
        return ev if len(clean.strip()) >= 40 else None

    def workspace(self, subject: Competitor) -> SubjectWorkspace:
        return self.workspaces.setdefault(subject.name, SubjectWorkspace(subject))

    async def read(self, subject: Competitor, urls: list[str], snippets: list[SearchResult] = ()) -> list[Evidence]:
        """Fetch pages (and keep search snippets) and turn them into screened evidence. Returns the new chunks."""
        ctx, ws = self.ctx, self.workspace(subject)
        pages: list[Page] = []
        if urls:
            ctx.budget.spend("pages", len(urls))
            pages = await ctx.fetcher.fetch_many(urls)
            ctx.fetched_urls.update(urls)
        self._learn_identity(subject, urls, pages)
        new_ev: list[Evidence] = []
        for url, page in zip(urls, pages):
            new_ev += self._page_to_evidence(subject, page, ws.results.get(url))
        new_ev += [e for e in (self._snippet_evidence(subject, r) for r in snippets) if e is not None]
        flagged_ml = await self.security.screen(new_ev)  # optional Prompt Guard second opinion on borderline chunks
        if flagged_ml:
            new_ev = [e for e in new_ev if e.id not in flagged_ml]
        for e in new_ev:
            ctx.evidence.setdefault(e.id, e)
        return new_ev

    async def extract(self, subject: Competitor, questions: list[ResearchQuestion]) -> list[Fact]:
        """The Fact Extractor pulls facts for these questions out of all evidence gathered on the company."""
        ctx = self.ctx
        pool = [e for e in ctx.evidence.values() if e.competitor == subject.name]
        if not pool or not questions:
            return []
        bm = BM25([f"{e.title or ''} {e.text}" for e in pool])
        gindex = {e.id: GroundingIndex(e.text) for e in pool}
        groups: dict[str, list[ResearchQuestion]] = defaultdict(list)
        for q in questions:  # one call per topic group keeps each prompt focused
            groups[DIMENSIONS.get(q.dimension, DIMENSIONS["overview"]).group].append(q)
        results = await asyncio.gather(*(self.extractor.extract(subject, qs, pool, bm, gindex) for qs in groups.values()))
        facts = [f for group in results for f in group]
        return self._merge(facts)

    def _merge(self, facts: list[Fact]) -> list[Fact]:
        """Add to the blackboard, merging exact and near-duplicate claims."""
        ctx = self.ctx
        added: dict[str, Fact] = {}
        for f in facts:
            existing = ctx.facts.get(f.id) or next((o for o in ctx.facts.values() if same_fact(f, o)), None)
            if existing is None:
                ctx.facts[f.id] = f
                added[f.id] = f
                continue
            if f.status == "rejected" and existing.status != "rejected":
                continue
            if f.grounded and (not existing.grounded or (f.field and not existing.field)
                               or (existing.status == "rejected" and f.status == "pending")):
                # Keep the tag with its own claim and quote, and send this representative to the verifier.
                f.id = existing.id
                ctx.facts[f.id] = added[f.id] = f
                if not existing.grounded or existing.status == "rejected":
                    continue
                existing, f = f, existing
            for eid in f.evidence_ids:
                if eid not in existing.evidence_ids:
                    existing.evidence_ids.append(eid)
            for u in f.source_urls:
                if u not in existing.source_urls:
                    existing.source_urls.append(u)
        return list(added.values())


SEARCH_KINDS = ("web", "news", "community", "reference", "code")
OFFICIAL_PAGES = {"overview": "/", "pricing": "/pricing"}  # topic -> official page offered to the agent
MAX_ACTIONS = 5  # per step; the actions of one step run at the same time
MAX_READ = 4  # pages per read action
SHOWN_RESULTS = 30  # unread results shown to the agent


class AgentAction(ToolCall):  # tool: search | read | extract | finish
    topic: str = ""
    query: str = ""
    kind: str = ""  # for search: web | news | community | reference | code
    results: list[str] = []  # R ids, for read
    topics: list[str] = []  # for extract


class ResearchLead(LLMModel):
    question_id: str
    missing: str
    query: str


class AgentStep(LLMModel):
    thought: str = ""
    actions: list[AgentAction] = []
    followup_leads: list[ResearchLead] = []


RULES = """You run the research on one company, one step at a time. Each step, return a short `thought` (what is
missing and your plan) and up to 5 `actions`. Searches and reads run at the same time; an extract runs after them:
- {"tool": "search", "topic": <topic>, "query": "<2-8 word search>", "kind": <kind>}: you get numbered results (R
  ids). Kinds: web (default), news (funding, launches), community (Reddit, Hacker News: what users say), reference
  (Wikipedia), code (GitHub).
- {"tool": "read", "topic": <topic>, "results": ["R3", "R7"]}: up to 4 results are fetched; you see what each page
  says about the topic. With no pages left, a read uses the results' search snippets instead.
- {"tool": "extract", "topics": [<topic>, ...]}: an extractor pulls facts with exact quotes from everything read for
  those topics and a fact checker verifies them; you see the verified facts per topic.
- {"tool": "finish"}: when every topic is covered or not worth more effort.
How to work:
1. Start broad: search several topics in one step (the suggested searches are a good start; improve them).
2. Read the 1-3 most promising results per topic: the official site for overview, products and pricing, review sites
   for what customers say, news for funding and launches. Skip results marked "namesake": another organisation.
3. Extract once a few topics have useful pages, then check which topics are still at 0 and go after those with
   different words (product names, the official domain, site:g2.com, site:crunchbase.com, the year).
4. Give up after repeated unsuccessful searches. Finish early when the questions have usable answers.
5. When finishing or on your last decision, optionally return followup_leads. Each must name a listed question_id,
   the specific detail still missing, and a new targeted search query likely to find it. Consider existing facts
   across ALL topics for the same product. Prioritize the reader's explicit questions. An empty topic, spare
   budget, or a detail only the reader can supply is insufficient. Return an empty list when no useful lead remains."""


@dataclass
class Seen:
    rid: str
    topic: str
    url: str
    result: SearchResult


@dataclass
class Share:
    """One company's share of the run's budget."""
    steps: int
    searches: int
    pages: int
    used_searches: int = 0
    used_pages: int = 0


def share_for(budget, n_subjects: int, steps: int | None = None, hold: tuple[int, int] = (0, 0)) -> Share:
    """An equal share of the searches and pages for each company, after `hold` (searches, pages) is set aside."""
    n = max(1, n_subjects)
    searches = max(0, budget.remaining("searches") - hold[0])
    pages = max(0, budget.remaining("pages") - hold[1])
    return Share(steps=steps or budget.limits.research_agent_steps, searches=max(4, searches // n),
                 pages=max(3, min(budget.limits.pages_per_competitor, pages // n)))


class ResearchAgent(Agent):
    key = "research_agent"

    def __init__(self, ctx, tools: ResearchTools, subject: Competitor, questions: list[ResearchQuestion],
                 share: Share, focus: dict[str, str] | None = None) -> None:
        super().__init__(ctx)
        self.tools, self.subject, self.share = tools, subject, share
        self.focus = focus or {}  # topic -> why a focused round sent this agent back for it
        self.questions: dict[str, ResearchQuestion] = {}  # one per topic; extra ones (the client's own) ride along
        for q in questions:
            self.questions.setdefault(q.dimension, q)
        self.extra_questions = [q for q in questions if self.questions[q.dimension] is not q]
        self.ws = tools.workspace(subject)
        self.seen: dict[str, Seen] = {}
        self.by_url: dict[str, str] = {}
        self.read_urls: set[str] = set()
        self.unextracted: set[str] = set()  # topics with pages read since their last extraction
        self.history: list[str] = []

    @property
    def name(self) -> str:
        return self.subject.name

    def say(self, kind: str, message: str, **data) -> None:
        self.emit(kind, f"{self.name}: {message}", **data)

    def _topic(self, raw: str) -> str | None:
        d = match_dimension(raw or "")
        return d if d in self.questions else None

    def verified(self) -> dict[str, int]:
        row = dict.fromkeys(self.questions, 0)
        for f in self.ctx.usable_facts(self.name):
            if f.dimension in row:
                row[f.dimension] += 1
        return row

    def _remember(self, topic: str, url: str) -> str:
        if url in self.by_url:
            return self.by_url[url]
        rid = f"R{len(self.seen) + 1}"
        self.seen[rid] = Seen(rid, topic, url, self.ws.results.get(url) or SearchResult(title="", url=url))
        self.by_url[url] = rid
        return rid

    def _seed_official(self) -> None:
        """The official homepage and pricing page are always worth offering, like search results."""
        dom = self.ctx.official_domains.get(self.name)
        if not dom:
            return
        for topic, path in OFFICIAL_PAGES.items():
            if topic in self.questions:
                url = normalize_url(f"https://{dom}{path}")
                self.ws.results.setdefault(url, SearchResult(title=f"{self.name} official {topic} page", url=url, snippet=""))
                self._remember(topic, url)

    def _label(self, x: Seen) -> str:
        dom = domain_of(x.url)
        st = classify_source(x.url, self.ctx.official_set(self.name))
        mark = " | namesake" if _namesake(self.ctx, self.name, dom, st) else ""
        r = x.result
        return (f"{x.rid} [{x.topic}] {clean_snippet(r.title or '', 90)} | {dom} ({st}){mark} | "
                f"{clean_snippet(r.snippet or '', 150)}")

    def _prompt(self, step: int) -> str:
        ctx, sh = self.ctx, self.share
        verified = self.verified()
        topics = []
        for d, q in self.questions.items():
            tried = self.ws.tried.get(d, [])
            plain = {t.rsplit(' (', 1)[0] if t.endswith(')') else t for t in tried}
            todo = [x for x in q.queries if x not in plain][:2]
            topics.append(f"- {d}: {verified[d] or 'NONE'} verified"
                          + (", read but not extracted yet" if d in self.unextracted else "")
                          + (f"; suggested searches: {'; '.join(todo)}" if todo else "")
                          + (f"; tried: {'; '.join(tried[-3:])}" if tried else ""))
        unread = [x for x in self.seen.values() if x.url not in self.read_urls][-SHOWN_RESULTS:]
        results = ("Results you can read:\n" + fenced("SEARCH_RESULTS", "results", "", "\n".join(map(self._label, unread)),
                                                      make_nonce())) if unread else "Results you can read: none yet."
        who = "the client" if ctx.is_target(self.name) else f"a {self.subject.category} competitor of {ctx.brief.target}"
        dom = ctx.official_domains.get(self.name)
        last = ("This is your LAST step: finish (what you read is extracted for you).\n" if step == sh.steps else "")
        asks = "".join(f"\n- ({q.dimension}) {clean_snippet(q.question, 200)}" for q in self.extra_questions)
        asks = f"\n\nThe client's own questions (answer them through the topic shown):{asks}" if asks else ""
        if step > 1 and not self.focus:
            questions = [*self.questions.values(), *self.extra_questions]
            asks += "\n\nQuestions eligible for a follow-up lead:\n" + "\n".join(
                f"{q.id}: {clean_snippet(q.question, 300)}" for q in questions)
            facts = "\n".join(f"{f.id} {truncate(f.claim, 180)}" for f in ctx.usable_facts(self.name))
            if facts:
                asks += "\n" + fenced("FACTS", "claims", "existing evidence across topics",
                                     truncate(facts, 6000), make_nonce())
        if self.focus:
            asks += ("\n\nYou are back for a focused round on these topics, with an unresolved question. Try new "
                     "angles, not the searches already tried:" + "".join(f"\n- {t}: {clean_snippet(w, 160)}"
                                                                        for t, w in self.focus.items()))
        return (f"Company: {self.name}, {who}. {ctx.identity_line(self.name)}"
                f"{f' Official site: {dom}.' if dom else ''}\n\nTopics (verified facts so far):\n" + "\n".join(topics) + asks
                + f"\n\nStep {step} of {sh.steps}. Searches left: {sh.searches - sh.used_searches}. "
                  f"Pages left: {sh.pages - sh.used_pages}.\n{last}\nWhat you did so far:\n"
                + ("\n".join(self.history[-8:]) or "(nothing yet)") + f"\n\n{results}")

    def _scoped_query(self, query: str) -> str:
        query = " ".join(query.split())
        product = self.subject.product_name
        if query and product and product.casefold() not in query.casefold():
            query = f"{product} {query}"
        return query[:120]

    async def _search(self, topic: str, query: str, kind: str = "") -> str:
        sh = self.share
        query = self._scoped_query(query)
        if not query:
            return "search skipped: empty query"
        kind = kind if kind in SEARCH_KINDS else (DIMENSIONS[topic].kinds or ("web",))[0]
        label = query if kind == "web" else f"{query} ({kind})"
        if any(label.lower() == q.lower() for qs in self.ws.tried.values() for q in qs):
            return f"search '{label}' skipped: already tried"
        if sh.used_searches >= sh.searches or self.ctx.budget.remaining("searches") <= 0:
            return "search skipped: no searches left"
        sh.used_searches += 1
        urls = await self.tools.search(self.ws, topic, query, kind)
        ids = [self._remember(topic, u) for u in [u for u in urls if u not in self.by_url][:8]]
        return f"search '{label}' ({topic}): {len(ids)} new results" + (f" ({ids[0]}-{ids[-1]})" if ids else "")

    def _skim(self, topic: str, evidence: list[Evidence]) -> str:
        """What the pages say about the topic: the best-matching passage of each, by BM25. No AI call."""
        if not evidence:
            return "nothing usable on the pages"
        q = self.questions[topic]
        bm = BM25([e.text for e in evidence])
        best: dict[str, Evidence] = {}
        for i in bm.top_k(f"{self.name} {q.question} {DIMENSIONS[topic].keywords}", k=len(evidence)):
            best.setdefault(evidence[i].url, evidence[i])  # best first: the first chunk seen per page wins
        return " / ".join(f"{e.domain}: \"{truncate(clean_snippet(e.text, 400), 160)}\"" for e in best.values())

    async def _read(self, topic: str, rids: list[str]) -> str:
        sh = self.share
        urls, snippets, skipped = [], [], []
        for rid in [r.strip().upper() for r in rids][:MAX_READ]:
            x = self.seen.get(rid)
            if x is None:
                skipped.append(f"{rid} unknown")
                continue
            if x.url in self.read_urls or x.url in self.ctx.fetched_urls:
                skipped.append(f"{rid} already read")
            elif _skip_fetch(x.url) or _terms_forbid(x.url):
                if x.result.snippet:
                    snippets.append(x.result)  # the site may not be fetched: its search snippet is still evidence
            else:
                urls.append(x.url)
            self.read_urls.add(x.url)
        room = max(0, min(sh.pages - sh.used_pages, self.ctx.budget.remaining("pages")))
        # out of pages: a search snippet is still evidence (news snippets usually carry the date and the event)
        snippets += [self.seen[self.by_url[u]].result for u in urls[room:] if self.seen[self.by_url[u]].result.snippet]
        urls = urls[:room]
        if not urls and not snippets:
            return f"read skipped ({', '.join(skipped) or 'no pages left'})"
        sh.used_pages += len(urls)
        evidence = await self.tools.read(self.subject, urls, snippets)
        ok = len({e.url for e in evidence if not (e.title or "").endswith("(search snippet)")})
        self.say("info", f"fetched {ok}/{len(urls)} pages, {len(evidence)} evidence chunks ({topic})")
        self.unextracted.add(topic)
        return (f"read {len(urls)} pages{f' and {len(snippets)} snippets' if snippets else ''} ({topic}): "
                + self._skim(topic, evidence))

    async def _extract(self, topics: list[str]) -> str:
        topics = [t for t in dict.fromkeys(topics) if t in self.questions]
        if not topics:
            return "extract skipped: no known topic"
        questions = [self.questions[t] for t in topics] + [q for q in self.extra_questions if q.dimension in topics]
        facts: list[Fact] = await self.tools.extract(self.subject, questions)
        pending = [f for f in facts if f.status == "pending"]
        if pending:
            await FactChecker(self.ctx).verify(pending)
        self.unextracted -= set(topics)
        verified = self.verified()
        return f"extract: {len(facts)} new facts; verified now " + ", ".join(f"{t} {verified[t]}" for t in topics)

    async def _planned_step(self) -> str | None:
        """A step without a model: the next planned search for the two emptiest topics, the top two unread results
        of each read, then extracted. None when there is nothing left to try."""
        verified = self.verified()
        notes = []
        for t in sorted(self.questions, key=lambda d: verified[d])[:2]:  # stable: plan order among ties
            tried = {q.lower() for q in self.ws.tried.get(t, [])}
            query = next((q for q in self.questions[t].queries if q.lower() not in tried), None)
            if query:
                notes.append(await self._search(t, query))
            unread = [x.rid for x in self.seen.values() if x.topic == t and x.url not in self.read_urls][:2]
            if unread:
                notes.append(await self._read(t, unread))
        if not notes:
            return None
        if self.unextracted:
            try:
                notes.append(await self._extract(sorted(self.unextracted)))
            except Exception as e:  # noqa: BLE001 - extracted again before the agent stops
                notes.append(f"extract failed: {str(e)[:120]}")
        return "; ".join(notes)

    def _check(self, step: AgentStep, n: int = 0, last: bool = False) -> list[str]:
        if not step.actions:
            return ["give at least one action (search, read, extract or finish)"]
        bad = [a.tool for a in step.actions if a.tool not in ("search", "read", "extract", "finish")]
        return [f"unknown tool {bad[0]!r}: use search, read, extract or finish"] if bad else []

    def _out_of_budget(self) -> bool:
        b, sh = self.ctx.budget, self.share
        return not b.can("llm_calls", 3) or (sh.used_searches >= sh.searches and sh.used_pages >= sh.pages)

    # the agent's tools: plain functions it calls by name
    async def tool_search(self, a: AgentAction) -> str:
        topic = self._topic(a.topic)
        if topic is None:
            return f"search skipped: unknown topic {a.topic!r}"
        self.say("info", f"searching: {clean_snippet(a.query, 100)} ({topic}"
                 + (f", {a.kind}" if a.kind in SEARCH_KINDS[1:] else "") + ")")
        return await self._search(topic, a.query, a.kind)

    async def tool_read(self, a: AgentAction) -> str:
        topic = self._topic(a.topic)
        if topic is None:
            return f"read skipped: unknown topic {a.topic!r}"
        self.say("info", f"reading {', '.join(a.results[:MAX_READ])} ({topic})")
        return await self._read(topic, a.results)

    async def tool_extract(self, a: AgentAction) -> str:
        topics = [t for t in dict.fromkeys(self._topic(x) for x in (a.topics or [a.topic])) if t]
        self.say("info", f"extracting facts on {', '.join(topics)}")
        return await self._extract(topics)

    async def run(self) -> list[ResearchLead]:
        if not self.questions:
            return []
        self._seed_official()
        self.say("start", f"researching {len(self.questions)} topics in up to {self.share.steps} steps")
        failed = []

        async def no_model(n: int, e: Exception) -> str | None:  # no model free: follow the plan for this step
            if not failed:
                self.ctx.errors.append(f"research agent on {self.name}: {e}")
            failed.append(n)
            self.say("info", "no model free to decide; following the plan for this step")
            return await self._planned_step()
        decision = await self.run_agent(step=AgentStep, prompt=lambda n, last: self._prompt(n),
                             tools={"search": self.tool_search, "read": self.tool_read, "extract": self.tool_extract},
                             max_steps=self.share.steps, rules=RULES + "\n" + spotlight_rules("SEARCH_RESULTS"),
                             check=self._check, max_calls=MAX_ACTIONS, after=("extract",), stop=self._out_of_budget,
                             no_model=no_model)
        needs_final_extraction = bool(self.unextracted)
        if needs_final_extraction:  # nothing the agent read is wasted
            self.history.append(await self._extract(sorted(self.unextracted)))
        verified = self.verified()
        empty = [d for d, n in verified.items() if n == 0]
        self.say("done", f"{sum(verified.values())} verified facts ({self.share.used_searches} searches, "
                         f"{self.share.used_pages} pages)" + (f"; nothing found on {', '.join(empty)}" if empty else ""))

        if not decision or self.focus or needs_final_extraction:
            return []
        known_ids = {q.id for q in [*self.questions.values(), *self.extra_questions]}
        tried = {query.split(" (")[0].casefold() for queries in self.ws.tried.values() for query in queries}
        leads = []
        for lead in decision[0].followup_leads:
            query = self._scoped_query(clean_snippet(lead.query, 120))
            missing = clean_snippet(lead.missing, 180)
            if (lead.question_id in known_ids and query and missing and query.casefold() not in tried
                    and "[removed" not in (query + missing)):
                leads.append(ResearchLead(question_id=lead.question_id, missing=missing, query=query))
                tried.add(query.casefold())
        return leads


QUERIES_PER_TOPIC = 2
CORE_TOPICS = ("overview", "products_features", "pricing")


def plan_research(ctx) -> ResearchPlan:
    """The Research Agents' to-do list, by code: the topics (core first, then the person's focus areas), each with
    suggested searches (plus a site: search learned from earlier runs), the person's own questions, and results
    questions for listed companies."""
    b = ctx.brief
    dims = list(TOPICS)
    dims += [d for d in (match_dimension(f) for f in b.focus_areas) if d and d not in dims]
    dims = [d for d in CORE_TOPICS if d in dims] + [d for d in dims if d not in CORE_TOPICS]
    per_q = QUERIES_PER_TOPIC
    learned = ctx.storage.kv_get("learn", "domain_yield") or {}
    questions: list[ResearchQuestion] = []
    for subj in ctx.subjects():
        for d in ctx.subject_dims(subj.name, dims):
            spec = DIMENSIONS[d]
            qs = [t.format(c=subj.name, t=b.target) for t in spec.queries[:per_q]]
            for dom, cnt in sorted((learned.get(d) or {}).items(), key=lambda kv: -kv[1])[:1]:
                if cnt >= 3 and dom != ctx.official_domains.get(subj.name):  # a site that often answered this topic
                    qs.append(f"{subj.name} {spec.label.split()[0].lower()} site:{dom}")
            questions.append(ResearchQuestion(
                id=f"Q-{short_hash(subj.name, d)}", competitor=subj.name, dimension=d,
                question=spec.question.format(c=subj.name, t=b.target), queries=list(dict.fromkeys(qs)),
                priority=1 if d in dims[:4] else 2))
        for text in b.questions[:6]:
            text = clean_snippet(text, 300)
            questions.append(ResearchQuestion(
                id=f"Q-{short_hash(subj.name, text)}", competitor=subj.name,
                dimension=match_dimension(text) or "products_features", question=text,
                queries=[f"{subj.name} {text[:60]}"], priority=1))
    questions += _results_questions(ctx)
    return ResearchPlan(competitors=ctx.subjects(), dimensions=dims, questions=questions,
                        rationale="Core topics first, then focus areas.")


def _results_questions(ctx) -> list[ResearchQuestion]:
    """Listed companies without figures from official filings: one fixed question about their latest results. Fixed
    text: nothing from the listing data (community-edited Wikidata) reaches a model."""
    names = {s.name for s in ctx.subjects()}
    out = []
    for c in (ctx.investors.listed if ctx.investors else []):
        if (c.financials and c.figures_from != "Wikidata") or c.company not in names:
            continue
        out.append(ResearchQuestion(
            id=f"Q-{short_hash(c.company, 'annual-results')}", competitor=c.company, dimension="funding_financials",
            question=f"What were {c.company}'s latest annual and quarterly results (revenue and net profit) as "
                     "announced to its stock exchange, and for which period?",
            queries=[f"{c.company} investor relations quarterly results press release revenue net profit",
                     f"{c.company} annual results revenue net profit"],
            priority=1))
    return out
