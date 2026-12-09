"""The engagement as a LangGraph state graph, saved after every step so an interrupted run can resume.

    intake -> competitors -> investors -> knowledge -> plan -> research -> [gaps]* -> profiles
           -> analysis -> [qa -> revise]* -> risk -> battlecards -> [check -> rework]* -> summary -> finish

Each node is one stage of the Coordinator's playbook (see ``orchestrator``). After a node finishes, LangGraph saves the graph
state to a SQLite checkpoint (``data/checkpoints.db``, one thread per run id). If the process dies - a server restart,
a deploy, running out of memory - running the same run id again continues from the next node instead of starting
over, so finished searches and model calls are not repeated.

What is saved: only plain data (a :class:`Snapshot`: the brief, competitors, plan, evidence, facts, reviews, the
analysis so far, budget and model-usage counters). The live objects (model gateway, search router, page fetcher,
database, event bus) cannot be saved; they are rebuilt for every process and the snapshot is loaded back into a fresh
``RunContext`` before the first node of a resumed run.

Only the newest checkpoint of a run is kept, and a run's checkpoints are deleted when it finishes or fails, so the
file stays small. Not saved: the research department's list of queries already tried, so a run resumed during
research may repeat a few (mostly cached) searches.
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

from ..agents.analysis import ProfileWriter, StrategyAnalyst
from ..agents.checking import (
    FactChecker,
    Reviewer,
    citation_checks,
    facts_for_review,
    score_confidence,
)
from ..agents.feedback import FeedbackReader
from ..agents.intake import BriefWriter
from ..agents.learning import RunReviewer
from ..agents.org import ORG
from ..agents.planning import CompetitorFinder, ResearchPlanner
from ..agents.research import ResearchDepartment
from ..agents.risk import RiskAnalyst
from ..agents.writing import BattlecardWriter, SummaryWriter
from ..events import (
    ANALYSIS,
    CHECKING,
    INTAKE,
    LEARNING,
    OPS,
    PLANNING,
    RESEARCH,
    WRITING,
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

RECURSION_LIMIT = 80  # graph steps per run; the longest (deep, every loop taken) is about 25
MAX_RESEARCH_GAP_TARGETS = 10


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
    gap_round: int = 0
    gaps_done: bool = False
    profiles: list[CompetitorProfile] = Field(default_factory=list)
    analysed: bool = False
    matrix: FeatureMatrix = Field(default_factory=FeatureMatrix)
    h2h: list[HeadToHead] = Field(default_factory=list)
    positioning: PositioningMap = Field(default_factory=PositioningMap)
    market: MarketAnalysis = Field(default_factory=MarketAnalysis)
    recs: list[Recommendation] = Field(default_factory=list)
    qa_attempt: int = 0
    qa_done: bool = False
    qa_avoid_family: str = ""
    feedback: str = ""
    check_attempt: int = 0
    check_done: bool = False
    check_feedback: str = ""
    risks: list[Risk] = Field(default_factory=list)
    battlecards: list[Battlecard] = Field(default_factory=list)
    exec_summary: ExecutiveSummary = Field(default_factory=ExecutiveSummary)


CTX_FIELDS = ("target_kind", "competitors", "target_subject", "plan", "evidence", "facts", "reviews",
              "official_domains", "alt_domains", "identities", "fetched_urls", "investors", "fact_producers",
              "artifact_producers", "lessons_used", "notes", "errors", "security_log", "stage_timings", "kb_reused")
WORK_FIELDS = ("gap_round", "gaps_done", "profiles", "analysed", "matrix", "h2h", "positioning", "market", "recs",
               "qa_attempt", "qa_done", "qa_avoid_family", "feedback", "check_attempt", "check_done", "check_feedback",
               "risks", "battlecards", "exec_summary")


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
        self._dept: ResearchDepartment | None = None

    # ------------------------------------------------------------ saving and loading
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
        steps = [("intake", self.intake), ("competitors", self.competitors), ("investors", self.investors),
                 ("knowledge", self.knowledge), ("plan", self.plan), ("research", self.research), ("gaps", self.gaps),
                 ("profiles", self.profiles), ("analysis", self.analysis), ("qa", self.qa), ("revise", self.revise),
                 ("risk", self.risk), ("battlecards", self.battlecards), ("check", self.check), ("rework", self.rework),
                 ("summary", self.summary),
                 ("finish", self.finish)]
        for name, fn in steps:
            g.add_node(name, self.node(fn))
        g.add_edge(START, "intake")
        for a, b in [("intake", "competitors"), ("competitors", "investors"), ("investors", "knowledge"),
                     ("knowledge", "plan"), ("plan", "research"), ("profiles", "analysis"), ("revise", "qa"),
                     ("risk", "battlecards"), ("battlecards", "check"), ("rework", "check"), ("summary", "finish")]:
            g.add_edge(a, b)
        g.add_conditional_edges("research", self.after_research, ["gaps", "profiles"])
        g.add_conditional_edges("gaps", self.after_research, ["gaps", "profiles"])
        g.add_conditional_edges("analysis", lambda _s: "qa" if self.work.analysed else "risk", ["qa", "risk"])
        g.add_conditional_edges("qa", lambda _s: "risk" if self.work.qa_done else "revise", ["revise", "risk"])
        g.add_conditional_edges("check", lambda _s: "summary" if self.work.check_done else "rework", ["rework", "summary"])
        g.add_edge("finish", END)
        return g.compile(checkpointer=saver)

    # ------------------------------------------------------------ helpers
    async def stage(self, name: str, dept: str, fn: Callable[[], Awaitable[Any]], required: bool = False) -> Any:
        return await self.company._stage(self.ctx, name, dept, fn, required)

    @property
    def dept(self) -> ResearchDepartment:
        if self._dept is None:
            self._dept = ResearchDepartment(self.ctx)
        return self._dept

    def ordered(self) -> tuple[list[CompetitorProfile], CompetitorProfile | None, list[CompetitorProfile]]:
        """(target first, then competitors), the target's profile, the competitors' profiles."""
        profiles = self.work.profiles
        comps = [p for p in profiles if not self.ctx.is_target(p.name)]
        target = next((p for p in profiles if self.ctx.is_target(p.name)), None)
        return ([target] if target else []) + comps, target, comps

    async def research_round(self, questions) -> None:
        ctx, budget = self.ctx, self.ctx.budget
        sem = asyncio.Semaphore(2)
        share = max(2, budget.remaining("searches") // max(1, len(ctx.subjects())))  # fair share per company

        async def one(subj):
            qs = [q for q in questions if q.competitor == subj.name]
            async with sem:
                return await self.dept.research_subject(subj, qs, max_searches=share)
        await asyncio.gather(*(one(s) for s in ctx.subjects()))
        await FactChecker(ctx).verify([f for f in ctx.facts.values() if f.status == "pending"])
        ctx.notes[:] = [n for n in ctx.notes if not n.startswith("Conflict")]
        ctx.notes.extend(score_confidence(ctx, list(ctx.facts.values())))

    # ------------------------------------------------------------ 1 intake and the competitive set
    async def intake(self) -> None:
        await self.stage("Intake", INTAKE, BriefWriter(self.ctx).intake)
        if self.ctx.brief.feedback_history and not self.ctx.brief.preferences:
            prefs = await self.stage("Reader preferences", INTAKE, FeedbackReader(self.ctx).preferences)
            self.ctx.brief.preferences = list(prefs or [])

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
                    ctx.events.emit(PLANNING, "Coordinator", "warn", f"'{c}' is the client itself - researched as the baseline, "
                                                              "not as a competitor")
                    continue
                seen.add(key)
                ctx.competitors.append(Competitor(name=c.strip(), rationale="Specified by client"))
            ctx.competitors = ctx.competitors[:8]

            async def resolve():
                await asyncio.gather(*(scout.resolve_website(c) for c in ctx.competitors))
            await self.stage("Competitor websites", PLANNING, resolve)
        named = bool(ctx.competitors)
        if not named:  # none named (or only the client itself was named): look for them
            n = max(1, min(b.max_competitors, budget.limits.competitors))
            ctx.competitors = await self.stage("Competitor discovery", PLANNING, lambda: scout.discover(n),
                                               required=True) or []
        if ctx.competitors:
            wanted = len(b.competitors) if named else max(1, min(b.max_competitors, budget.limits.competitors))
            no_site = [c.name for c in ctx.competitors if not c.website]
            set_score = round(10 * min(1.0, len(ctx.competitors) / wanted) - 1.5 * len(no_site), 1)
            ctx.reviews.append(StageReview(
                stage="competitive_set", reviewer="Rule Checker (code)", score=max(0.0, set_score),
                verdict="pass" if set_score >= 7 else "revise",
                issues=[f"{len(ctx.competitors)}/{wanted} competitors qualified (each grounded in search results)"]
                       + [f"no official website resolved for {n}" for n in no_site]))
        elif ctx.target_kind == "market":
            raise RuntimeError(f"No companies could be found in the market '{b.target}'. Try a more specific market "
                               "name, or name a company in it.")
        else:
            # A first-of-its-kind business, or one too new or too niche to have known rivals: still worth a report.
            # The company is researched on every topic and the comparison chapters are left out.
            ctx.notes.append(f"No competitors or substitutes were found for {b.target}: the report covers "
                             f"{b.target} alone.")
            ctx.events.emit(PLANNING, "Coordinator", "warn", f"No competitors found - researching {b.target} on its own")
            ctx.reviews.append(StageReview(
                stage="competitive_set", reviewer="Rule Checker (code)", score=7.0, verdict="pass",
                issues=["no competitors or substitutes found in the search results; the company is covered alone"]))
        # The client is researched as a baseline at every depth: head-to-head, pricing and feature comparisons
        # need evidence about "us" too, not just about the competitors.
        if ctx.target_kind != "market":
            ctx.target_subject = Competitor(name=b.target, website=b.target_url, category="direct",
                                            rationale="Client baseline")
        for s in ctx.subjects():
            if s.website:
                ctx.official_domains[s.name] = domain_of(s.website)

    async def investors(self) -> None:
        # Listings, official filings and financials, by code from open data (no model involved). Before planning,
        # so listed companies without official figures get a research question about their results.
        if self.company.settings.market_data:
            self.ctx.investors = await self.stage("Investor data", ANALYSIS,
                                                  lambda: self.company._investor_view(self.ctx))

    # ------------------------------------------------------------ 3-6 knowledge reuse, plan, research, gap closing
    async def knowledge(self) -> None:
        ctx, days = self.ctx, self.reuse_days
        if not days or days <= 0:
            return
        for s in ctx.subjects():
            for d in ctx.storage.get_facts(competitor=s.name, max_age_s=days * 86400):
                f = Fact.model_validate({k: v for k, v in d.items() if not k.startswith("_")})
                if f.id not in ctx.facts:
                    f.verification_notes = ((f.verification_notes or "") + " [reused from knowledge base]").strip()
                    ctx.facts[f.id] = f
                    ctx.kb_reused += 1
        if ctx.kb_reused:
            ctx.events.emit(RESEARCH, "Knowledge Base", "info",
                            f"Reusing {ctx.kb_reused} verified facts < {days:g} days old (saves quota)")

    async def plan(self) -> None:
        ctx = self.ctx
        ctx.plan = await self.stage("Research planning", PLANNING, ResearchPlanner(ctx).plan, required=True)
        if ctx.kb_reused:
            cov = ctx.coverage()
            before = len(ctx.plan.questions)
            ctx.plan.questions = [q for q in ctx.plan.questions if cov.get(q.competitor, {}).get(q.dimension, 0) < 2]
            ctx.notes.append(f"Knowledge base covered {before - len(ctx.plan.questions)} research questions")

    async def research(self) -> None:
        from .orchestrator import _web_compliance_stats

        ctx = self.ctx
        ctx.budget.reserved_llm_calls = 18  # held back so analysis and reporting can always finish
        if ctx.budget.limits.follow_up_rounds:  # and some searches, or the main research spends them all on itself
            ctx.budget.reserved_searches = min(8, ctx.budget.limits.searches // 6)
        await self.stage("Research & verification", RESEARCH, lambda: self.research_round(ctx.plan.questions))
        ctx.reviews.append(self.company._research_review(ctx, "research"))
        if not ctx.evidence and not ctx.kb_reused:
            web = _web_compliance_stats(ctx)
            refused = {k.removeprefix("web_"): v for k, v in web.items() if v and any(
                s in k for s in ("robots", "denied", "tos", "circuit", "rate_limited", "legal"))}
            msg = ("No sources could be retrieved for any company. Likely causes: no internet connection, the free "
                   "search service is rate-limiting, or every result was a site Resurge may not fetch"
                   + (f" ({', '.join(f'{k}: {v}' for k, v in refused.items())})" if refused else "")
                   + ". Fixes: check connectivity, or retry later.")
            ctx.errors.append(msg)
            ctx.events.emit(RESEARCH, "Research Lead", "error", msg)

    def after_research(self, _state: State) -> str:
        w = self.work
        return "profiles" if w.gaps_done or w.gap_round >= self.ctx.budget.limits.follow_up_rounds else "gaps"

    async def gaps(self) -> None:
        """One gap-closing round: research the empty (company, topic) cells that matter most."""
        ctx, w, budget = self.ctx, self.work, self.ctx.budget
        budget.reserved_llm_calls = 18
        budget.reserved_searches = 0  # the searches held back for this round
        w.gap_round += 1
        cov = ctx.coverage()
        priority = set(ctx.plan.dimensions[:6])
        gaps = [(s, d) for s, row in cov.items() for d, n in row.items()
                if n == 0 and d in priority]  # a row holds only the topics researched for that company
        gaps.sort(key=lambda g: not ctx.is_target(g[0]))  # the report is about the company: its own gaps first
        if not gaps or budget.llm_pressure() > 0.75 or budget.remaining("searches") < 6:
            if gaps:  # say why topics stay empty instead of skipping in silence
                ctx.events.emit(PLANNING, ORG["research_planner"].title, "info",
                                f"{len(gaps)} topics have no verified facts; the research budget is spent")
            w.gaps_done = True
            return
        follow = await self.stage(f"Gap closing (round {w.gap_round})", PLANNING,
                                  lambda: ResearchPlanner(ctx).follow_up(gaps[:MAX_RESEARCH_GAP_TARGETS],
                                                                            self.dept.tried_queries()))
        if not follow:
            w.gaps_done = True
            return
        ctx.plan.questions.extend(follow)
        await self.stage(f"Follow-up research (round {w.gap_round})", RESEARCH, lambda: self.research_round(follow))

    # ------------------------------------------------------------ 7-8 analysis and the review loop
    async def profiles(self) -> None:
        ctx = self.ctx
        if ctx.solo and not ctx.usable_facts():
            # an unknown name (a typo, or a company with no public footprint): say so instead of an empty report
            raise NothingFound(f"No competitors and no verifiable public information were found for "
                               f"'{ctx.brief.target}'. Check the spelling, or give the company's website.")
        ctx.budget.reserved_llm_calls = 0
        ctx.events.emit(ANALYSIS, "Coordinator", "handoff", f"{len(ctx.usable_facts())} verified facts handed to Analysis")
        analyst = ProfileWriter(ctx)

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
        self.work.profiles = list(profiles)

    async def analysis(self) -> None:
        ctx, w = self.ctx, self.work
        usable, ordered = ctx.usable_facts(), self.ordered()[0]
        if not (usable and ordered):
            ctx.events.emit(ANALYSIS, "Coordinator", "warn", "No verified facts - analysis skipped")
            return
        strat = StrategyAnalyst(ctx)
        if not ctx.solo:  # the comparisons need someone to compare with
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

    async def qa(self) -> None:
        """One review; sends the analysis back for revision while rounds and budget allow."""
        ctx, w = self.ctx, self.work
        w.qa_attempt += 1
        attempt, rounds = w.qa_attempt, ctx.budget.limits.revision_rounds
        usable, ordered = ctx.usable_facts(), self.ordered()[0]
        content, checks = self.company._analysis_for_review(ctx, ordered, w.matrix, w.h2h, w.positioning, w.market,
                                                            w.recs, usable)
        review = await self.stage("QA review" + (f" (attempt {attempt})" if attempt > 1 else ""), CHECKING,
                                  lambda: Reviewer(ctx).review("analysis", content, checks,
                                                                 avoid_families={w.qa_avoid_family}))
        if not review:
            w.qa_done = True
            return
        review.attempt = attempt
        ctx.reviews.append(review)
        if review.verdict in ("pass", "skipped") or attempt > rounds or ctx.budget.llm_pressure() > 0.85:
            w.qa_done = True
            return
        w.feedback = "\n".join(f"- {i}" for i in review.issues + review.suggestions)
        ctx.events.emit(CHECKING, ORG["reviewer"].title, "handoff",
                        f"Sent back to Analysis for revision ({len(review.issues)} issues)")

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

    # ------------------------------------------------------------ 9-10 risks, battlecards, executive summary
    async def risk(self) -> None:
        ctx, w = self.ctx, self.work
        ordered = self.ordered()[0]
        officer = RiskAnalyst(ctx)
        risks = await self.stage("Risk register", ANALYSIS, lambda: officer.assess(ordered, w.market, ctx.usable_facts())) \
            if ordered else None
        if risks is None:
            risks = officer.research_quality_risks(list(ctx.facts.values()))
            for i, r in enumerate(risks, 1):
                r.id = f"R-{i:02d}"
        w.risks = list(risks)

    async def battlecards(self) -> None:
        ctx = self.ctx
        _, target, comps = self.ordered()
        usable = ctx.usable_facts()
        if ctx.target_kind != "market" and comps and usable:
            self.work.battlecards = await self.stage(
                "Battlecards", WRITING,
                lambda: BattlecardWriter(ctx).battlecards(target, comps, usable, head_to_head=self.work.h2h)) or []

    async def check(self) -> None:
        """QA review of the risks and battlecards, which are written after the analysis review. On standard and deep
        a weak review sends them back once (rework); quick only records the score."""
        ctx, w = self.ctx, self.work
        risks = [r for r in w.risks if r.category != "research_quality"]
        if not (risks or w.battlecards):
            w.check_done = True
            return
        w.check_attempt += 1
        attempt = w.check_attempt
        content, checks = review_content(risks, w.battlecards, ctx.usable_facts())
        from .orchestrator import registry_family

        avoid = {registry_family(ctx, ctx.artifact_producers.get(k, ("", ""))[1]) for k in ("risks", "battlecards")}
        review = await self.stage("Risk & battlecard review" + (f" (attempt {attempt})" if attempt > 1 else ""),
                                  CHECKING, lambda: Reviewer(ctx).review("risks_battlecards", content, checks,
                                                                     avoid_families=avoid - {""}))
        if not review:
            w.check_done = True
            return
        review.attempt = attempt
        ctx.reviews.append(review)
        if review.verdict in ("pass", "skipped") or attempt > min(1, ctx.budget.limits.revision_rounds) \
                or ctx.budget.llm_pressure() > 0.85:
            w.check_done = True
            return
        w.check_feedback = "\n".join(f"- {i}" for i in review.issues + review.suggestions)
        ctx.events.emit(CHECKING, ORG["reviewer"].title, "handoff",
                        f"Sent risks and battlecards back for revision ({len(review.issues)} issues)")

    async def rework(self) -> None:
        ctx, w = self.ctx, self.work
        ordered, target, comps = self.ordered()
        usable = ctx.usable_facts()

        async def redo() -> None:
            risks = await RiskAnalyst(ctx).assess(ordered, w.market, usable, w.check_feedback)
            if any(r.category != "research_quality" for r in risks):  # keep the old ones if the rewrite failed
                w.risks = list(risks)
            if w.battlecards:
                w.battlecards = await BattlecardWriter(ctx).battlecards(target, comps, usable, w.check_feedback, w.h2h) \
                    or w.battlecards
        await self.stage("Risk & battlecard revision", WRITING, redo)

    async def summary(self) -> None:
        ctx, w = self.ctx, self.work
        usable = ctx.usable_facts()
        if not usable:
            return
        digest = self.company._digest(self.ordered()[0], w.matrix, w.market, w.recs, w.risks)
        w.exec_summary = await self.stage("Executive summary", WRITING,
                                          lambda: SummaryWriter(ctx).executive_summary(digest, usable)) or w.exec_summary
        ids = [(k.text, k.fact_ids) for k in w.exec_summary.key_findings]
        checks = citation_checks(ids, {f.id for f in usable}, "key findings")
        cited = sum(1 for _, x in ids if x)
        ctx.reviews.append(StageReview(stage="executive_summary", reviewer="Rule Checker (code)",
                                       score=round(10 * cited / max(1, len(ids)), 1),
                                       verdict="pass" if cited >= max(1, len(ids) // 2) else "revise", issues=checks))

    # ------------------------------------------------------------ 11-12 publish and learn
    async def finish(self) -> None:
        from ..guardrails import guard_report

        ctx, w, company = self.ctx, self.work, self.company
        report = company._assemble(ctx, self.ordered()[0], w.matrix, w.h2h, w.positioning, w.market, w.recs,
                                   w.risks, w.battlecards, w.exec_summary, w.t_start)
        report.investors = ctx.investors
        fixed = guard_report(report)  # output guardrails: secrets, personal data, instruction residue, script links
        if fixed:
            ctx.events.emit(CHECKING, ORG["security_screener"].title, "warn", "Output guardrails cleaned the report: "
                            + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(fixed.items())))
        final_dir = Path(self.out_dir) if self.out_dir else (company.settings.reports_dir / ctx.run_id)
        artifacts: dict[str, Any] = {}
        if self.publish:
            artifacts = await self.stage("Publishing", WRITING,
                                         lambda: company._publish(ctx, report, final_dir, self.formats)) or {}
            await company._index_for_chat(ctx, report)
        new_lessons = await self.stage("Retrospective & learning", LEARNING,
                                       lambda: RunReviewer(ctx).retrospective(report)) or []
        ctx.storage.save_facts(ctx.run_id, ctx.brief.target, [f.model_dump(mode="json") for f in report.facts])
        ctx.storage.update_run(ctx.run_id, status="done", report_dir=str(final_dir), finished_at=time.time(),
                               metrics=report.metrics.model_dump(mode="json"), quality=report.metrics.quality_score)
        ctx.events.emit(OPS, "Coordinator", "done",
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
            ctx.events.emit(OPS, "Coordinator", "info", f"Resuming the engagement at '{step}' (finished steps are kept)")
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
    """What the CHECKING reviewer reads for the risks and battlecards, plus the deterministic citation checks."""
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
