"""The run as a LangGraph state graph, checkpointed after every step so an interrupted run resumes.

    intake -> competitors -> plan -> research -> next
    next -> research | replace | analysis | risks | summary      (a code rule picks the next group)
    (research, review and check return to next; summary -> finish)

Only plain data is saved (a :class:`Snapshot`); live objects are rebuilt per process. Only the newest checkpoint of a
run is kept, and it is deleted when the run ends. The research agents' list of tried queries is not saved, so a
resumed run may repeat a few cached searches.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from .. import checks as rules
from ..agents.battlecard_writer import BattlecardWriter
from ..agents.brief_writer import BriefWriter
from ..agents.company_profiler import CompanyProfiler
from ..agents.competitor_finder import CompetitorFinder
from ..agents.fact_checker import score_confidence
from ..agents.org import ORG, match_dimension
from ..agents.research_agent import (
    CORE_TOPICS,
    ResearchAgent,
    ResearchLead,
    ResearchTools,
    plan_research,
    share_for,
)
from ..agents.reviewer import Reviewer, facts_for_review
from ..agents.risk_analyst import RiskAnalyst
from ..checks import citation_checks
from ..agents.run_reviewer import RunReviewer
from ..agents.strategy_analyst import StrategyAnalyst
from ..agents.summary_writer import SummaryWriter
from ..events import (
    ANALYSIS,
    LEARNING,
    OPS,
    REPORTING,
    RESEARCH,
    RISKS,
    SCOPING,
)
from ..schemas import (
    Battlecard,
    Competitor,
    CompetitorProfile,
    Evidence,
    ExecutiveSummary,
    Fact,
    FeatureMatrix,
    HeadToHead,
    InvestorView,
    Lesson,
    MarketAnalysis,
    ModelUsage,
    PositioningMap,
    Recommendation,
    ResearchBrief,
    ResearchPlan,
    ResearchReport,
    Risk,
    StageReview,
)
from ..tools import domain_of
from .context import NothingFound, RunContext

if TYPE_CHECKING:
    from .orchestrator import ResurgeCompany

RECURSION_LIMIT = 80  # graph steps per run; the longest (every loop taken) is about 22
FOCUS_STEPS = 3  # decisions per Research Agent in the focused round
FOCUS_PICKS = 6  # maximum company/topic pairs in one focused round
FOCUS_HOLD = (8, 8)  # searches and pages kept back from the first round for the focused round


class Snapshot(BaseModel):
    """Everything a run has worked out so far, as plain data (what a checkpoint stores)."""

    t_start: float
    brief: ResearchBrief
    today: str
    # RunContext working memory
    target_kind: str = "company"
    competitors: list[Competitor] = Field(default_factory=list)
    target_subject: Competitor | None = None
    plan: ResearchPlan | None = None
    evidence: dict[str, Evidence] = Field(default_factory=dict)
    facts: dict[str, Fact] = Field(default_factory=dict)
    reviews: list[StageReview] = Field(default_factory=list)
    official_domains: dict[str, str] = Field(default_factory=dict)
    alt_domains: dict[str, set[str]] = Field(default_factory=dict)
    identities: dict[str, str] = Field(default_factory=dict)
    fetched_urls: set[str] = Field(default_factory=set)
    investors: InvestorView | None = None
    fact_producers: dict[str, tuple[str, str, str]] = Field(default_factory=dict)
    artifact_producers: dict[str, tuple[str, str]] = Field(default_factory=dict)
    lessons_used: dict[str, list[str]] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    security: dict[str, int] = Field(default_factory=dict)
    security_log: list[str] = Field(default_factory=list)
    stage_timings: dict[str, float] = Field(default_factory=dict)
    kb_reused: int = 0
    # spending so far (so a resumed run keeps to the same budget)
    budget_used: dict[str, int] = Field(default_factory=dict)
    llm_usage: dict[str, ModelUsage] = Field(default_factory=dict)
    # the analysis so far
    profiles: list[CompetitorProfile] = Field(default_factory=list)
    analysed: bool = False
    phase: str = ""  # what just finished: research | review | check
    next: str = ""  # the next group, chosen by code
    targets: list[tuple[str, str]] = Field(default_factory=list)  # (company, topic) to research next
    why: dict[str, str] = Field(default_factory=dict)  # "company|topic" -> why the focused round goes back for it
    leads: dict[str, list[ResearchLead]] = Field(default_factory=dict)
    replaced: int = 0
    focused: int = 0
    review_verdict: str = ""
    check_verdict: str = ""
    matrix: FeatureMatrix = Field(default_factory=FeatureMatrix)
    h2h: list[HeadToHead] = Field(default_factory=list)
    positioning: PositioningMap = Field(default_factory=PositioningMap)
    market: MarketAnalysis = Field(default_factory=MarketAnalysis)
    recs: list[Recommendation] = Field(default_factory=list)
    qa_attempt: int = 0
    qa_avoid_family: str = ""
    feedback: str = ""
    check_attempt: int = 0
    check_feedback: str = ""
    risks: list[Risk] = Field(default_factory=list)
    battlecards: list[Battlecard] = Field(default_factory=list)
    exec_summary: ExecutiveSummary = Field(default_factory=ExecutiveSummary)


CTX_FIELDS = ("target_kind", "competitors", "target_subject", "plan", "evidence", "facts", "reviews",
              "official_domains", "alt_domains", "identities", "fetched_urls", "investors", "fact_producers",
              "artifact_producers", "lessons_used", "notes", "errors", "security_log", "stage_timings", "kb_reused")
WORK_FIELDS = ("profiles", "analysed", "phase", "next", "targets", "why", "leads", "replaced", "focused", "review_verdict",
               "check_verdict", "matrix", "h2h", "positioning", "market", "recs", "qa_attempt", "qa_avoid_family",
               "feedback", "check_attempt", "check_feedback", "risks", "battlecards", "exec_summary")
MOVE_NODE = {"replace": "replace", "focus": "research", "analyse": "analysis", "revise": "analysis",
             "risks": "risks", "rework": "risks", "summary": "summary"}


class State(TypedDict):
    snap: dict


class LatestOnlySaver(AsyncSqliteSaver):
    """The SQLite checkpointer, keeping only the newest checkpoint of each run (resuming needs nothing older)."""

    async def aput(self, config, checkpoint, metadata, new_versions):
        saved = await super().aput(config, checkpoint, metadata, new_versions)
        thread, keep = saved["configurable"]["thread_id"], saved["configurable"]["checkpoint_id"]
        async with self.lock:
            await self.conn.execute("DELETE FROM checkpoints WHERE thread_id=? AND checkpoint_id<>?", (thread, keep))
            await self.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_id<>?", (thread, keep))
            await self.conn.commit()
        return saved


@asynccontextmanager
async def checkpointer(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    async with LatestOnlySaver.from_conn_string(str(path)) as saver:
        await saver.conn.execute("PRAGMA journal_mode=WAL")  # several runs may save at once
        await saver.conn.execute("PRAGMA busy_timeout=10000")
        yield saver


class Engagement:
    """One run: the live objects, the work so far, and the graph's nodes."""

    def __init__(self, company: ResurgeCompany, ctx: RunContext, *, out_dir: Path | None, formats: set[str] | None,
                 reuse_days: float, publish: bool, t_start: float) -> None:
        self.company, self.ctx = company, ctx
        self.out_dir, self.formats, self.reuse_days, self.publish = out_dir, formats, reuse_days, publish
        self.work = Snapshot(t_start=t_start, brief=ctx.brief, today=ctx.today)
        self.loaded = False  # the snapshot of a resumed run has been loaded into ctx
        self.result: tuple[ResearchReport, list[Lesson], dict[str, Any], Path] | None = None
        self._tools: ResearchTools | None = None

    def snapshot(self) -> dict:
        ctx, w = self.ctx, self.work
        data = {k: getattr(ctx, k) for k in CTX_FIELDS}
        data.update({k: getattr(w, k) for k in WORK_FIELDS})
        data.update(t_start=w.t_start, brief=ctx.brief, today=ctx.today, security=dict(ctx.security),
                    budget_used=dict(ctx.budget.used), llm_usage=dict(ctx.llm.usage))
        return Snapshot.model_validate(data).model_dump(mode="json")

    def load(self, data: dict) -> None:
        snap = Snapshot.model_validate(data)
        ctx = self.ctx
        for k in CTX_FIELDS:
            setattr(ctx, k, getattr(snap, k))
        ctx.brief, ctx.today, ctx.security = snap.brief, snap.today, Counter(snap.security)
        ctx.budget.used.update(snap.budget_used)
        ctx.llm.usage = dict(snap.llm_usage)
        self.work = snap

    def node(self, fn: Callable[[], Awaitable[None]]) -> Callable[[State], Awaitable[State]]:
        async def run(state: State) -> State:
            if not self.loaded:
                if state.get("snap"):
                    self.load(state["snap"])
                self.loaded = True
            await fn()
            return {"snap": self.snapshot()}
        run.__name__ = fn.__name__
        return run

    def build(self, saver) -> Any:
        g = StateGraph(State)
        steps = [("intake", self.intake), ("competitors", self.competitors), ("plan", self.plan),
                 ("research", self.research), ("next", self.route), ("replace", self.replace),
                 ("analysis", self.analysis), ("review", self.review), ("risks", self.risks), ("check", self.check),
                 ("summary", self.summary), ("finish", self.finish)]
        for name, fn in steps:
            g.add_node(name, self.node(fn))
        g.add_edge(START, "intake")
        for a, b in [("intake", "competitors"), ("competitors", "plan"), ("plan", "research"),
                     ("research", "next"), ("replace", "research"), ("analysis", "review"),
                     ("review", "next"), ("risks", "check"), ("check", "next"), ("summary", "finish")]:
            g.add_edge(a, b)
        g.add_conditional_edges("next", lambda _s: MOVE_NODE[self.work.next], sorted(set(MOVE_NODE.values())))
        g.add_edge("finish", END)
        return g.compile(checkpointer=saver)

    async def stage(self, name: str, stage: str, fn: Callable[[], Awaitable[Any]], required: bool = False) -> Any:
        return await self.company._stage(self.ctx, name, stage, fn, required)

    @property
    def tools(self) -> ResearchTools:
        if self._tools is None:
            self._tools = ResearchTools(self.ctx)
        return self._tools

    def ordered(self) -> tuple[list[CompetitorProfile], CompetitorProfile | None, list[CompetitorProfile]]:
        """(target first, then competitors), the target's profile, the competitors' profiles."""
        profiles = self.work.profiles
        comps = [p for p in profiles if not self.ctx.is_target(p.name)]
        target = next((p for p in profiles if self.ctx.is_target(p.name)), None)
        return ([target] if target else []) + comps, target, comps

    async def run_agents(self, questions, steps: int | None = None, why: dict[str, str] | None = None,
                         hold: tuple[int, int] = (0, 0)) -> None:
        """One Research Agent per company, a few at a time, each with an equal share fixed before anyone spends."""
        ctx = self.ctx
        by_company = {s.name: [q for q in questions if q.competitor == s.name] for s in ctx.subjects()}
        by_company = {k: v for k, v in by_company.items() if v}
        shares = {k: share_for(ctx.budget, len(by_company), steps, hold) for k in by_company}
        sem = asyncio.Semaphore(3)

        async def one(subj):
            focus = {k.split("|", 1)[1]: v for k, v in (why or {}).items() if k.split("|", 1)[0] == subj.name}
            async with sem:
                leads = await ResearchAgent(ctx, self.tools, subj, by_company[subj.name], shares[subj.name], focus).run()
                self.work.leads[subj.name] = leads or []
        await asyncio.gather(*(one(s) for s in ctx.subjects() if s.name in by_company))
        ctx.notes[:] = [n for n in ctx.notes if not n.startswith("Conflict")]
        ctx.notes.extend(score_confidence(ctx, list(ctx.facts.values())))

    async def intake(self) -> None:
        writer = BriefWriter(self.ctx)
        await self.stage("Intake", SCOPING, writer.intake)
        if self.ctx.brief.feedback_history and not self.ctx.brief.preferences:
            self.ctx.brief.preferences = list(await self.stage("Reader preferences", SCOPING, writer.preferences) or [])

    async def competitors(self) -> None:
        from .orchestrator import _name_key

        ctx = self.ctx
        b, budget, scout = ctx.brief, ctx.budget, CompetitorFinder(ctx)
        if b.competitors:
            seen: set[str] = set()
            target_key = _name_key(b.target)
            for c in b.competitors:
                key = _name_key(c)
                if not key or key in seen:
                    continue
                if key == target_key:
                    ctx.events.emit(SCOPING, "Workflow", "warn",
                                    f"'{c}' is the client itself - researched as the baseline, not as a competitor")
                    continue
                seen.add(key)
                product, sep, owner = c.strip().rpartition(" by ")
                ctx.competitors.append(Competitor(name=c.strip(), product_name=product if sep and owner else None,
                                                  rationale="Specified by client",
                                                  website=b.competitor_urls.get(c.strip())))
            ctx.competitors = ctx.competitors[:8]

            async def resolve():
                await asyncio.gather(*(scout.resolve_website(c) for c in ctx.competitors))
            await self.stage("Competitor websites", SCOPING, resolve)
        named = bool(ctx.competitors)
        if not named:
            n = max(1, min(b.max_competitors, budget.limits.competitors))
            ctx.competitors = await self.stage("Competitor discovery", SCOPING, lambda: scout.discover(n),
                                               required=True) or []
        if ctx.competitors:
            wanted = len(b.competitors) if named else max(1, min(b.max_competitors, budget.limits.competitors))
            no_site = [c.name for c in ctx.competitors if not c.website]
            ctx.reviews.append(rules.check_competitor_set(len(ctx.competitors), wanted, no_site))
        elif ctx.target_kind == "market":
            raise RuntimeError(f"No companies could be found in the market '{b.target}'. Try a more specific market "
                               "name, or name a company in it.")
        else:  # a first-of-its-kind business: the report covers the company alone, without comparison chapters
            ctx.notes.append(f"No competitors or substitutes were found for {b.target}: the report covers "
                             f"{b.target} alone.")
            ctx.events.emit(SCOPING, "Workflow", "warn", f"No competitors found - researching {b.target} on its own")
            ctx.reviews.append(rules.check_no_competitors())
        if ctx.target_kind != "market":  # the client is the baseline every comparison needs
            ctx.target_subject = Competitor(name=b.target, website=b.target_url, category="direct",
                                            rationale="Client baseline")
        for s in ctx.subjects():
            if s.website:
                ctx.official_domains[s.name] = domain_of(s.website)

    async def plan(self) -> None:
        """Last part of Scoping, all code. Known facts first: official filings (open data) and verified facts under a
        few days old, so the plan skips what they already answer. Then the research to-do list."""
        ctx, days = self.ctx, self.reuse_days

        async def known_facts():  # reuse first: it needs no network, so a failed filings lookup can't skip it
            if days and days > 0:
                reuse()
            if self.company.settings.market_data:
                ctx.investors = await self.company._investor_view(ctx)

        def reuse():
            for s in ctx.subjects():
                for d in ctx.storage.get_facts(competitor=s.name, max_age_s=days * 86400):
                    f = Fact.model_validate({k: v for k, v in d.items() if not k.startswith("_")})
                    if f.id not in ctx.facts:
                        f.verification_notes = ((f.verification_notes or "") + " [reused from knowledge base]").strip()
                        ctx.facts[f.id] = f
                        ctx.kb_reused += 1
            if ctx.kb_reused:
                ctx.events.emit(SCOPING, "Known facts", "info",
                                f"Reusing {ctx.kb_reused} verified facts < {days:g} days old (saves quota)")
        await self.stage("Known facts", SCOPING, known_facts)

        async def make_plan():
            return plan_research(ctx)
        ctx.plan = await self.stage("Research planning", SCOPING, make_plan, required=True)
        if ctx.kb_reused:
            cov = ctx.coverage()
            before = len(ctx.plan.questions)
            ctx.plan.questions = [q for q in ctx.plan.questions if q.question in ctx.brief.questions
                                  or cov.get(q.competitor, {}).get(q.dimension, 0) < 2]
            ctx.notes.append(f"Knowledge base covered {before - len(ctx.plan.questions)} research questions")
        ctx.events.emit(SCOPING, "Plan", "info",
                        f"Research plan: {len(ctx.plan.dimensions)} topics for {len(ctx.subjects())} companies")

    async def research(self) -> None:
        from .orchestrator import _web_compliance_stats

        ctx, w = self.ctx, self.work
        if w.next in ("replace", "focus") and not w.targets:  # nothing new to research
            w.phase = "research"
            return
        ctx.budget.reserved_llm_calls = 18  # so analysis and reporting can always finish
        steps, why, hold = None, None, (FOCUS_HOLD if w.focused < 1 else (0, 0))
        if w.targets:
            wanted = {tuple(t) for t in w.targets}
            questions = [q for q in ctx.plan.questions if (q.competitor, q.dimension) in wanted]
            if w.next == "focus":
                leads = {lead.question_id: lead for items in w.leads.values() for lead in items}
                if leads:
                    questions = [q.model_copy(update={"queries": [leads[q.id].query]})
                                 for q in questions if q.id in leads]
                name, steps, why, hold = "Focused research", FOCUS_STEPS, w.why, (0, 0)
            else:
                name = "New competitor research"
        else:
            questions, name = ctx.plan.questions, "Research & verification"
        await self.stage(name, RESEARCH,
                         lambda: self.run_agents(questions, steps, why, hold))
        ctx.reviews.append(rules.check_research(ctx, "research"))
        w.targets, w.why, w.phase = [], {}, "research"
        if not ctx.evidence and not ctx.kb_reused:
            web = _web_compliance_stats(ctx)
            refused = {k.removeprefix("web_"): v for k, v in web.items() if v and any(
                s in k for s in ("robots", "denied", "tos", "circuit", "rate_limited", "legal"))}
            msg = ("No sources could be retrieved for any company. Likely causes: no internet connection, the free "
                   "search service is rate-limiting, or every result was a site Resurge may not fetch"
                   + (f" ({', '.join(f'{k}: {v}' for k, v in refused.items())})" if refused else "")
                   + ". Fixes: check connectivity, or retry later.")
            ctx.errors.append(msg)
            ctx.events.emit(RESEARCH, ORG["research_agent"].title, "error", msg)

    def next_move(self) -> tuple[str, str]:
        """The next group, by rule. Optional work only while the AI budget allows it (below 85% used)."""
        ctx, w, b = self.ctx, self.work, self.ctx.budget
        room = b.llm_pressure() < 0.85
        if w.phase == "research":
            weak = self.weak_competitors()
            if weak and not ctx.brief.competitors and w.replaced < 1 and room:
                return "replace", f"replace {', '.join(weak)} (almost nothing verifiable found) with another competitor"
            if (self.gaps() and w.focused < 1 and room and b.remaining("searches") >= 4
                    and b.remaining("pages") >= 3):
                return "focus", "research unresolved questions with fresh leads"
            return "analyse", "write the analysis from the verified facts"
        if w.phase == "review":
            if w.review_verdict == "revise" and w.qa_attempt <= b.limits.revision_rounds and room:
                return "revise", "rewrite the analysis to fix the reviewer's issues"
            return "risks", "move on to the risks and battlecards"
        if w.check_verdict == "revise" and w.check_attempt <= b.limits.revision_rounds and room:
            return "rework", "rewrite the risks and battlecards to fix the reviewer's issues"
        return "summary", "write the summary and publish"

    def weak_competitors(self) -> list[str]:
        return [c.name for c in self.ctx.competitors if len(self.ctx.usable_facts(c.name)) < 2]

    def gaps(self) -> list[tuple[str, str, ResearchLead]]:
        """Prioritize actionable leads tied to questions on the current plan."""
        ctx = self.ctx
        questions = {q.id: q for q in ctx.plan.questions} if ctx.plan else {}
        focus = {match_dimension(item) for item in ctx.brief.focus_areas}
        ranked = []
        for subject in ctx.subjects():
            for lead in self.work.leads.get(subject.name, []):
                q = questions.get(lead.question_id)
                if q and q.competitor == subject.name:
                    rank = (q.question not in ctx.brief.questions, q.dimension not in focus,
                            q.dimension not in CORE_TOPICS, q.priority)
                    ranked.append((rank, q.competitor, q.dimension, lead))
        picks = {}
        for _, company, topic, lead in sorted(ranked, key=lambda entry: entry[0]):
            picks.setdefault((company, topic), lead)
        return [(company, topic, lead) for (company, topic), lead in picks.items()]

    async def route(self) -> None:
        """Which group runs next, by rule (next_move). For a focused round, the most useful gaps by rule (gaps)."""
        ctx, w = self.ctx, self.work
        move, text = self.next_move()
        if move == "focus":
            w.focused += 1
            picks = self.gaps()[:FOCUS_PICKS]
            w.targets = [(company, topic) for company, topic, _ in picks]
            w.leads = {}
            for company, topic, lead in picks:
                w.leads.setdefault(company, []).append(lead)
                w.why[f"{company}|{topic}"] = f"{lead.missing} — try {lead.query}"
            text = "research again: " + ", ".join(
                f"{company} {topic} ({w.why[f'{company}|{topic}']})" for company, topic in w.targets)
        w.next = move
        ctx.events.emit(OPS, "Workflow", "handoff", f"Next: {text}")

    async def replace(self) -> None:
        """Swap competitors with almost no verifiable facts for the next-best one, and give it a to-do list."""
        ctx, w = self.ctx, self.work
        weak = self.weak_competitors()
        w.replaced += 1
        exclude = frozenset(c.name.lower() for c in ctx.competitors)
        found = await self.stage("Competitor replacement", RESEARCH,
                                 lambda: CompetitorFinder(ctx).discover(len(weak), exclude=exclude)) or []
        if not found:
            return
        ctx.competitors = [c for c in ctx.competitors if c.name not in weak[: len(found)]] + found
        for c in found:
            if c.website:
                ctx.official_domains[c.name] = domain_of(c.website)
        fresh = [q for q in plan_research(ctx).questions if q.competitor in {c.name for c in found}]
        ctx.plan.questions += fresh
        ctx.plan.competitors = ctx.subjects()
        w.targets = sorted({(q.competitor, q.dimension) for q in fresh})
        ctx.events.emit(SCOPING, "Workflow", "info",
                        f"Replaced {', '.join(weak[: len(found)])} with {', '.join(c.name for c in found)}")

    async def analysis(self) -> None:
        if self.work.next == "revise":
            await self.revise()
        else:
            await self.analyse()

    async def analyse(self) -> None:
        ctx, w = self.ctx, self.work
        if ctx.solo and not ctx.usable_facts():  # an unknown name: say so instead of an empty report
            raise NothingFound(f"No competitors and no verifiable public information were found for "
                               f"'{ctx.brief.target}'. Check the spelling, or give the company's website.")
        ctx.budget.reserved_llm_calls = 0
        ctx.events.emit(ANALYSIS, "Workflow", "handoff", f"{len(ctx.usable_facts())} verified facts handed to Analysis")
        analyst = CompanyProfiler(ctx)

        async def build():
            sem = asyncio.Semaphore(2)

            async def one(subj):
                async with sem:
                    try:
                        return await analyst.build_profile(subj, ctx.usable_facts(subj.name), ctx.is_target(subj.name))
                    except Exception as e:  # noqa: BLE001
                        ctx.errors.append(f"profile {subj.name}: {e}")
                        return CompetitorProfile(name=subj.name, website=subj.website, summary="Profile unavailable.",
                                                 category="target" if ctx.is_target(subj.name) else subj.category)
            return await asyncio.gather(*(one(s) for s in ctx.subjects()))
        profiles = await self.stage("Competitor profiles", ANALYSIS, build) or []
        cov = ctx.coverage()
        for p in profiles:
            p.coverage = cov.get(p.name, {})
        w.profiles = list(profiles)
        usable, ordered = ctx.usable_facts(), self.ordered()[0]
        if not (usable and ordered):
            ctx.events.emit(ANALYSIS, "Workflow", "warn", "No verified facts - analysis skipped")
            return
        strat = StrategyAnalyst(ctx)
        if not ctx.solo:
            w.matrix = await self.stage("Feature matrix", ANALYSIS,
                                        lambda: strat.feature_matrix(ordered, usable)) or w.matrix
            sp = await self.stage("Head-to-head & positioning", ANALYSIS, lambda: strat.head_to_head(ordered, usable))
            if sp:
                w.h2h, w.positioning = sp
        mk = await self.stage("Market analysis", ANALYSIS, lambda: strat.market(ordered, usable))
        if mk:
            w.market, w.recs = mk
        w.analysed = True
        from .orchestrator import registry_family

        w.qa_avoid_family = registry_family(ctx, ctx.artifact_producers.get("market", ("", ""))[1])

    async def revise(self) -> None:
        ctx, w = self.ctx, self.work
        usable, ordered = ctx.usable_facts(), self.ordered()[0]
        strat = StrategyAnalyst(ctx)
        sp = None if ctx.solo else await self.stage("Head-to-head & positioning (revision)", ANALYSIS,
                                                    lambda: strat.head_to_head(ordered, usable, w.feedback))
        if sp:
            w.h2h, w.positioning = sp
        mk = await self.stage("Market analysis (revision)", ANALYSIS, lambda: strat.market(ordered, usable, w.feedback))
        if mk:
            w.market, w.recs = mk

    async def review(self) -> None:
        ctx, w = self.ctx, self.work
        w.phase, w.review_verdict = "review", ""
        if not w.analysed:
            return
        w.qa_attempt += 1
        content, checks = self.company._analysis_for_review(ctx, self.ordered()[0], w.matrix, w.h2h, w.positioning,
                                                            w.market, w.recs, ctx.usable_facts())
        review = await self.stage("QA review" + (f" (attempt {w.qa_attempt})" if w.qa_attempt > 1 else ""), ANALYSIS,
                                  lambda: Reviewer(ctx).review("analysis", content, checks,
                                                                 avoid_families={w.qa_avoid_family}))
        if not review:
            return
        review.attempt = w.qa_attempt
        ctx.reviews.append(review)
        w.review_verdict = review.verdict
        w.feedback = "\n".join(f"- {i}" for i in review.issues + review.suggestions)

    async def risks(self) -> None:
        ctx, w = self.ctx, self.work
        ordered, target, comps = self.ordered()
        usable = ctx.usable_facts()
        if w.next == "rework":
            async def redo() -> None:
                risks = await RiskAnalyst(ctx).assess(ordered, w.market, usable, w.check_feedback)
                if any(r.category != "research_quality" for r in risks):  # keep the old ones if the rewrite failed
                    w.risks = list(risks)
                if w.battlecards:
                    w.battlecards = await BattlecardWriter(ctx).battlecards(target, comps, usable, w.check_feedback,
                                                                            w.h2h) or w.battlecards
            await self.stage("Risk & battlecard revision", RISKS, redo)
            return
        analyst = RiskAnalyst(ctx)
        risks = await self.stage("Risk register", RISKS, lambda: analyst.assess(ordered, w.market, usable)) \
            if ordered else None
        if risks is None:
            risks = analyst.research_quality_risks(list(ctx.facts.values()))
            for i, r in enumerate(risks, 1):
                r.id = f"R-{i:02d}"
        w.risks = list(risks)
        if ctx.target_kind != "market" and comps and usable:
            w.battlecards = await self.stage(
                "Battlecards", RISKS,
                lambda: BattlecardWriter(ctx).battlecards(target, comps, usable, head_to_head=w.h2h)) or []

    async def check(self) -> None:
        ctx, w = self.ctx, self.work
        w.phase, w.check_verdict = "check", ""
        risks = [r for r in w.risks if r.category != "research_quality"]
        if not (risks or w.battlecards):
            return
        w.check_attempt += 1
        content, checks = review_content(risks, w.battlecards, ctx.usable_facts())
        from .orchestrator import registry_family

        avoid = {registry_family(ctx, ctx.artifact_producers.get(k, ("", ""))[1]) for k in ("risks", "battlecards")}
        review = await self.stage("Risk & battlecard review" + (f" (attempt {w.check_attempt})" if w.check_attempt > 1
                                                                else ""),
                                  RISKS, lambda: Reviewer(ctx).review("risks_battlecards", content, checks,
                                                                     avoid_families=avoid - {""}))
        if not review:
            return
        review.attempt = w.check_attempt
        ctx.reviews.append(review)
        w.check_verdict = review.verdict
        w.check_feedback = "\n".join(f"- {i}" for i in review.issues + review.suggestions)

    async def summary(self) -> None:
        ctx, w = self.ctx, self.work
        usable = ctx.usable_facts()
        if not usable:
            return
        digest = self.company._digest(self.ordered()[0], w.matrix, w.market, w.recs, w.risks)
        w.exec_summary = await self.stage("Executive summary", REPORTING,
                                          lambda: SummaryWriter(ctx).executive_summary(digest, usable)) or w.exec_summary
        ctx.reviews.append(rules.check_summary([(k.text, k.fact_ids) for k in w.exec_summary.key_findings],
                                               {f.id for f in usable}))

    async def finish(self) -> None:
        from ..guardrails import guard_report

        ctx, w, company = self.ctx, self.work, self.company
        report = company._assemble(ctx, self.ordered()[0], w.matrix, w.h2h, w.positioning, w.market, w.recs,
                                   w.risks, w.battlecards, w.exec_summary, w.t_start)
        report.investors = ctx.investors
        fixed = guard_report(report)  # output guardrails: secrets, personal data, instruction residue, script links
        if fixed:
            ctx.events.emit(REPORTING, ORG["security_screener"].title, "warn", "Output guardrails cleaned the report: "
                            + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(fixed.items())))
        final_dir = Path(self.out_dir) if self.out_dir else (company.settings.reports_dir / ctx.run_id)
        artifacts: dict[str, Any] = {}
        if self.publish:
            artifacts = await self.stage("Publishing", REPORTING,
                                         lambda: company._publish(ctx, report, final_dir, self.formats)) or {}
            await company._index_for_chat(ctx, report)
        new_lessons = await self.stage("Retrospective & learning", LEARNING,
                                       lambda: RunReviewer(ctx).retrospective(report)) or []
        ctx.storage.save_facts(ctx.run_id, ctx.brief.target, [f.model_dump(mode="json") for f in report.facts])
        ctx.storage.update_run(ctx.run_id, status="done", report_dir=str(final_dir), finished_at=time.time(),
                               metrics=report.metrics.model_dump(mode="json"), quality=report.metrics.quality_score)
        ctx.events.emit(OPS, "Workflow", "done",
                        f"Engagement closed: quality {report.metrics.quality_score}/100, {report.metrics.facts_usable} "
                        f"verified facts, {report.metrics.llm_calls} LLM calls, $0.00 spent")
        self.result = (report, new_lessons, artifacts, final_dir)


async def run_engagement(eng: Engagement, db: Path) -> tuple[ResearchReport, list[Lesson], dict[str, Any], Path]:
    """Run the graph for ``eng.ctx.run_id``, resuming from its last saved step when there is one."""
    ctx = eng.ctx
    config = {"configurable": {"thread_id": ctx.run_id}, "recursion_limit": RECURSION_LIMIT}
    async with checkpointer(db) as saver:
        graph = eng.build(saver)
        saved = await graph.aget_state(config)
        if saved.next and saved.values.get("snap"):
            step = saved.next[0]
            ctx.events.emit(OPS, "Workflow", "info", f"Resuming the engagement at '{step}' (finished steps are kept)")
            todo = None  # continue from the checkpoint
        else:
            todo = {"snap": {}}
        try:
            await graph.ainvoke(todo, config, durability="sync")  # each step is saved before the next starts
        except (asyncio.CancelledError, KeyboardInterrupt):
            raise  # keep the checkpoint: the run can resume
        except BaseException:
            await saver.adelete_thread(ctx.run_id)
            raise
        await saver.adelete_thread(ctx.run_id)
    if eng.result is None:
        raise RuntimeError("The engagement ended without a report.")
    return eng.result


async def has_checkpoint(db: Path, run_id: str) -> bool:
    if not db.is_file():
        return False
    async with checkpointer(db) as saver:
        return await saver.aget_tuple({"configurable": {"thread_id": run_id}}) is not None


async def forget(db: Path, run_id: str) -> None:
    if db.is_file():
        async with checkpointer(db) as saver:
            await saver.adelete_thread(run_id)


def review_content(risks: list[Risk], cards: list[Battlecard], usable: list[Fact]) -> tuple[str, list[str]]:
    """What the reviewer reads for the risks and battlecards, plus the deterministic citation checks."""
    allowed = {f.id for f in usable}
    checks = citation_checks([(r.title, r.fact_ids) for r in risks], allowed, "risks") if risks else []
    if cards:
        checks += citation_checks([(c.one_liner, c.fact_ids) for c in cards], allowed, "battlecards")
    content = ("RISKS\n" + "\n".join(
        f"- {r.title} (likelihood {r.likelihood}, impact {r.impact}): {r.description} | mitigation: {r.mitigation} "
        f"| signals: {'; '.join(r.signals)} {r.fact_ids}" for r in risks)
        + "\n\nBATTLECARDS\n" + "\n".join(
        f"{c.competitor}: {c.one_liner} | why we win: {'; '.join(c.why_we_win)} | landmines: {'; '.join(c.landmines)} "
        f"| objections: {'; '.join(f'{o.objection} -> {o.response}' for o in c.objections)} "
        f"| pricing: {c.pricing_talk_track} {c.fact_ids}" for c in cards)
        )
    return content + "\n\nVERIFIED FACTS (for checking)\n" + facts_for_review(usable, content), checks
