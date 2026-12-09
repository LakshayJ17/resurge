"""The Coordinator: runs the Resurge company end-to-end with quality gates.

The stages run as a LangGraph state graph (``pipeline.graph``) that is saved after every step, so a run interrupted by
a restart resumes where it stopped. Each stage is isolated: a failure degrades the deliverable instead of killing the
run, and every degradation is recorded as a risk.

 1 Intake .......... Brief Writer, Feedback Reader
 2 Competitors ..... Competitor Finder
 3 Research plan ... Research Planner
 4 Research ........ 4 researchers, Security Screener, Rule Checker, Fact Checker (+ gap round: Research Planner)
 5 Profiles ........ Profile Writer
 6 Analysis ........ Strategy Analyst, checked by the Reviewer (+ one revision)
 7 Risks and cards . Risk Analyst, Battlecard Writer, checked by the Reviewer (+ one revision)
 8 Summary ......... Summary Writer
 9 Publish ......... Publisher
10 Learning ........ Run Reviewer
Budget Keeper and Model Router (both code) work throughout.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..agents.analysis import profile_digest
from ..agents.checking import citation_checks, facts_for_review
from ..agents.intake import BriefWriter
from ..agents.learning import compute_scorecard
from ..agents.org import ORG
from ..agents.planning import CompetitorFinder
from ..agents.writing import methodology_text
from ..budget import Budget, BudgetExceeded
from ..config import Settings, load_settings
from ..events import ANALYSIS, OPS, WRITING, Event, EventBus
from ..llm import LLMGateway, Registry
from ..schemas import (
    AgentInfo,
    Competitor,
    Depth,
    Fact,
    Lesson,
    ResearchBrief,
    ResearchReport,
    Source,
    StageReview,
)
from ..storage import Storage
from ..text import slugify, tokenize, truncate
from ..tools import PRIOR_RELIABILITY, PageFetcher, SearchRouter, domain_of
from . import graph
from .context import RunContext

log = logging.getLogger(__name__)


@dataclass
class RunResult:
    report: ResearchReport
    artifacts: dict[str, Any]
    out_dir: Path
    new_lessons: list[Lesson]


class ResurgeCompany:
    """Facade used by the CLI and the hosted web app."""

    def __init__(self, settings: Settings | None = None, storage: Storage | None = None) -> None:
        self.settings = settings or load_settings()
        self.settings.ensure_dirs()
        self.storage = storage or Storage(self.settings.db_path)

    @property
    def checkpoint_db(self) -> Path:
        """Where each run's progress is saved after every step (see ``pipeline.graph``)."""
        return self.settings.data_dir / "checkpoints.db"

    def new_registry(self) -> Registry:
        return Registry.load(self.settings.models_file)

    def _search_router(self) -> SearchRouter:
        return SearchRouter(cache=self.storage if self.settings.use_cache else None)

    # ------------------------------------------------------------------ run
    async def run(self, brief: ResearchBrief, *, out_dir: Path | None = None, formats: set[str] | None = None,
                  on_event: Callable[[Event], None] | None = None, run_id: str | None = None,
                  reuse_days: float = 3.0, publish: bool = True) -> RunResult:
        t_start = time.time()
        run_id = run_id or new_run_id(brief.target)
        events = EventBus(self.storage, run_id)
        if on_event:
            events.subscribe(on_event)
        budget = Budget(brief.depth)
        registry = self.new_registry()
        await registry.discover(self.settings, cache=self.storage)
        llm = LLMGateway(registry, self.storage, self.settings, events, budget, run_id)
        if not llm.has_models():
            await llm.aclose()
            raise RuntimeError("No LLM provider is available. Add at least one free API key to .env (run `resurge init`; "
                               "Groq, Gemini and OpenRouter take a minute), or for fully local runs start Ollama "
                               "(`ollama serve`) and pull a model (`ollama pull qwen2.5:7b`). Check with `resurge doctor`.")
        cache = self.storage if self.settings.use_cache else None
        ctx = RunContext(run_id=run_id, brief=brief, settings=self.settings, storage=self.storage, registry=registry,
                         llm=llm, search=self._search_router(), fetcher=PageFetcher(cache=cache), events=events,
                         budget=budget)
        db = self.checkpoint_db
        if await graph.has_checkpoint(db, run_id):  # an interrupted run: continue it (graph.run_engagement)
            self.storage.update_run(run_id, status="running", error=None)
        else:
            self.storage.create_run(run_id, brief.target, brief.model_dump(mode="json"))
            events.emit(OPS, "Coordinator", "start", f"Engagement opened: {brief.target} ({brief.depth.value})", run_id=run_id)
            lim = budget.limits
            events.emit(OPS, ORG["budget_keeper"].title, "info",
                        f"Budget approved: up to {lim.llm_calls} LLM calls, {lim.searches} searches and {lim.pages} "
                        "pages. Spend: $0 (free tiers + cache)")
        events.emit(OPS, ORG["model_router"].title, "info",
                    f"{len(llm.active)} providers online ({', '.join(sorted(llm.active))}), "
                    f"{sum(1 for m in registry.models.values() if m.provider in llm.active)} models routable")
        eng = graph.Engagement(self, ctx, out_dir=out_dir, formats=formats, reuse_days=reuse_days, publish=publish,
                               t_start=t_start)
        try:
            report, new_lessons, artifacts, final_dir = await graph.run_engagement(eng, db)
        except (asyncio.CancelledError, KeyboardInterrupt):
            self.storage.update_run(run_id, status="cancelled", error="interrupted", finished_at=time.time())
            events.emit(OPS, "Coordinator", "warn", "Engagement interrupted - it can resume from its last finished step")
            raise
        except Exception as e:
            self.storage.update_run(run_id, status="failed", error=str(e)[:500], finished_at=time.time())
            log.warning("engagement %s failed: %s: %s", run_id, type(e).__name__, str(e)[:500])
            events.emit(OPS, "Coordinator", "error", f"Engagement failed ({type(e).__name__})")  # details: server log only
            raise
        finally:
            await llm.aclose()
        return RunResult(report=report, artifacts=artifacts, out_dir=final_dir, new_lessons=new_lessons)

    async def discover_only(self, brief: ResearchBrief, on_event: Callable[[Event], None] | None = None) -> list[Competitor]:
        """Intake + competitor discovery only (a few searches and 2 LLM calls)."""
        run_id = f"discover-{datetime.now():%Y%m%d-%H%M%S}"
        events = EventBus(self.storage, run_id)
        if on_event:
            events.subscribe(on_event)
        budget = Budget(Depth.quick)
        registry = self.new_registry()
        await registry.discover(self.settings, cache=self.storage)
        llm = LLMGateway(registry, self.storage, self.settings, events, budget, run_id)
        cache = self.storage if self.settings.use_cache else None
        ctx = RunContext(run_id=run_id, brief=brief, settings=self.settings, storage=self.storage, registry=registry,
                         llm=llm, search=self._search_router(), fetcher=PageFetcher(cache=cache), events=events,
                         budget=budget)
        try:
            await BriefWriter(ctx).intake()
            return await CompetitorFinder(ctx).discover(max(1, brief.max_competitors))
        finally:
            await llm.aclose()

    async def _stage(self, ctx: RunContext, name: str, dept: str, fn: Callable[[], Awaitable[Any]],
                     required: bool = False) -> Any:
        t0 = time.time()
        ctx.events.emit(dept, "Coordinator", "stage", f"▶ {name}")
        try:
            return await fn()
        except BudgetExceeded as e:
            ctx.errors.append(f"{name}: budget exhausted")
            ctx.events.emit(OPS, ORG["budget_keeper"].title, "warn", f"{name}: {e} - delivering with what we have")
            if required:
                raise
        except Exception as e:  # noqa: BLE001
            ctx.errors.append(f"{name}: {truncate(str(e), 300)}")
            ctx.events.emit(dept, "Coordinator", "error", f"{name} failed: {truncate(str(e), 200)}")
            if required:
                raise
        finally:
            ctx.stage_timings[name] = round(time.time() - t0, 1)
        return None

    # --------------------------------------------------------------- helpers
    async def _investor_view(self, ctx: RunContext):
        from ..tools.markets import investor_view

        subjects = ([ctx.target_subject] if ctx.target_subject else []) + ctx.competitors
        view = await investor_view([(s.name, s.website, ctx.is_target(s.name)) for s in subjects],
                                   cache=ctx.storage if self.settings.use_cache else None,
                                   alphavantage_key=self.settings.alphavantage_key, show_prices=self.settings.show_prices)
        listed = [f"{c.company} ({c.listings[0].exchange}: {c.listings[0].ticker})" for c in view.listed]
        ctx.events.emit(ANALYSIS, "Market Data Desk", "info",
                        f"Listed companies: {', '.join(listed)}" if listed else "No stock listings found for these companies")
        return view

    def _research_review(self, ctx: RunContext, stage: str) -> StageReview:
        facts = list(ctx.facts.values())
        if not facts:
            return StageReview(stage=stage, reviewer="Rule Checker (code)", score=0, verdict="fail",
                               issues=["no facts extracted"])
        grounded = sum(f.grounded for f in facts) / len(facts)
        usable = sum(f.is_usable for f in facts) / len(facts)
        cov = ctx.coverage()
        cells = [n for row in cov.values() for n in row.values()]
        coverage = sum(1 for n in cells if n) / max(1, len(cells))
        score = round(10 * (0.35 * grounded + 0.35 * usable + 0.3 * coverage), 1)
        issues = [f"grounding {grounded:.0%}, verified-usable {usable:.0%}, coverage {coverage:.0%}"]
        issues += [f"empty: {s}/{d}" for s, row in cov.items() for d, n in row.items() if n == 0][:8]
        return StageReview(stage=stage, reviewer="Rule Checker (code)", score=score,
                           verdict="pass" if score >= 6 else "revise", issues=issues)

    def _analysis_for_review(self, ctx, profiles, matrix, h2h, positioning, market, recs, usable):
        allowed = {f.id for f in usable}
        items = [(i.text, i.fact_ids) for p in profiles for i in p.strengths + p.weaknesses + p.recent_moves]
        items_h2h = [(i.text, i.fact_ids) for h in h2h for i in h.they_win + h.we_win]
        checks = citation_checks(items, allowed, "profile insights") + citation_checks(items_h2h, allowed, "head-to-head")
        checks += citation_checks([(t.text, t.fact_ids) for t in market.trends], allowed, "market trends")
        checks += citation_checks([(r.title, r.fact_ids) for r in recs], allowed, "recommendations")
        unknown = sum(1 for c in matrix.cells if c.status == "unknown")
        if matrix.cells:
            checks.append(f"feature matrix: {unknown}/{len(matrix.cells)} cells unknown")
        content = ("PROFILES\n" + "\n".join(profile_digest(p, 900) for p in profiles)
                   + "\n\nHEAD-TO-HEAD\n" + "\n".join(f"{h.competitor}: they win = {'; '.join(i.text for i in h.they_win)} | "
                                                      f"we win = {'; '.join(i.text for i in h.we_win)} | {h.verdict}" for h in h2h)
                   + f"\n\nPOSITIONING ({positioning.x_axis} vs {positioning.y_axis}): "
                   + "; ".join(f"{p.competitor} ({p.x:g},{p.y:g}) {p.rationale}" for p in positioning.points)
                   + f"\n\nMARKET: {market.summary}\nTrends: " + "; ".join(f"{t.text} {t.fact_ids}" for t in market.trends)
                   + "\nWhite space: " + "; ".join(w.text for w in market.white_space)
                   + "\n\nRECOMMENDATIONS\n" + "\n".join(f"- [{r.priority}/{r.timeframe}] {r.title}: {r.rationale} | first step: "
                                                         f"{r.first_step} | owner: {r.owner} | metric: {r.metric} {r.fact_ids}" for r in recs))
        return content + "\n\nVERIFIED FACTS (for checking)\n" + facts_for_review(usable, content), checks

    def _digest(self, profiles, matrix, market, recs, risks) -> str:
        parts = [profile_digest(p, 700) for p in profiles]
        parts.append(f"MARKET: {market.summary}")
        parts.append("WHITE SPACE: " + "; ".join(w.text for w in market.white_space))
        parts.append("RECOMMENDATIONS: " + "; ".join(f"[{r.priority}] {r.title}" for r in recs))
        parts.append("TOP RISKS: " + "; ".join(f"{r.title} ({r.score})" for r in (risks or [])[:5]))
        return "\n".join(parts)

    def _assemble(self, ctx: RunContext, profiles, matrix, h2h, positioning, market, recs, risks, battlecards,
                  exec_summary, t_start) -> ResearchReport:
        b = ctx.brief
        llm = ctx.llm
        tot = llm.totals()
        facts = sorted(ctx.facts.values(), key=lambda f: (f.competitor, f.dimension, -f.confidence))
        report = ResearchReport(
            run_id=ctx.run_id, title=f"{b.target}: research report", brief=b, competitors=ctx.competitors,
            plan=ctx.plan, executive_summary=exec_summary, profiles=profiles, feature_matrix=matrix, head_to_head=h2h,
            positioning=positioning, market=market, recommendations=recs, risks=risks or [], battlecards=battlecards,
            facts=facts, sources=self._sources(ctx, facts), reviews=ctx.reviews, org_chart=self._org_chart(ctx),
            lessons_applied=[Lesson(id=x["id"], role=x["role"], text=x["text"], helpful=x["helpful"], harmful=x["harmful"],
                                    source_run=x.get("source_run"))
                             for role, ids in ctx.lessons_used.items() for x in ctx.storage.get_lessons(role, 50)
                             if x["id"] in ids],
            changes_since_last_run=self._diff(ctx, facts),
        )
        m = report.metrics
        m.llm_calls, m.llm_failures, m.cache_hits = tot["calls"], tot["failures"], tot["cache_hits"]
        m.tokens_in, m.tokens_out = tot["tokens_in"], tot["tokens_out"]
        m.searches, m.pages_fetched = ctx.budget.used["searches"], ctx.budget.used["pages"]
        m.duration_s = round(time.time() - t_start, 1)
        m.model_usage = llm.usage_list()
        m.estimated_paid_cost_usd = ctx.registry.estimated_cost_usd(m.tokens_in, m.tokens_out)
        m.security = {**{k: int(v) for k, v in ctx.security.items()}, **_web_compliance_stats(ctx)}
        compute_scorecard(report, ctx)
        report.methodology = methodology_text(report, ctx)
        if ctx.errors:
            report.methodology += " Degradations during this run: " + "; ".join(truncate(e, 120) for e in ctx.errors[:6]) + "."
        return report

    def _sources(self, ctx: RunContext, facts: list[Fact]) -> list[Source]:
        agg: dict[str, Source] = {}
        for f in facts:
            if not f.is_usable:
                continue
            for eid in f.evidence_ids[:1]:
                ev = ctx.evidence.get(eid)
                if not ev:
                    continue
                s = agg.get(ev.url)
                if s is None:
                    prior = PRIOR_RELIABILITY.get(ev.source_type, 0.5)
                    s = agg[ev.url] = Source(url=ev.url, domain=ev.domain, title=ev.title, source_type=ev.source_type,
                                             published=ev.published,
                                             reliability=round(ctx.storage.source_reliability(ev.domain, prior), 3))
                s.fact_count += 1
            if not f.evidence_ids:
                for u in f.source_urls[:1]:
                    s = agg.setdefault(u, Source(url=u, domain=domain_of(u)))
                    s.fact_count += 1
        return sorted(agg.values(), key=lambda s: -s.fact_count)

    def _org_chart(self, ctx: RunContext) -> list[AgentInfo]:
        usage = ctx.llm.usage_list()
        out = []
        for p in ORG.values():
            models = [u.model_id for u in usage if p.role and p.role in u.roles and (u.calls or u.cache_hits)]
            if not p.role:
                models = ["deterministic (code)"]
            elif p.key == "security_screener":
                models = ["deterministic (code)"] + models  # Prompt Guard is an optional second opinion
            out.append(AgentInfo(key=p.key, title=p.title, department=p.department, mission=p.mission,
                                 models_used=models))
        return out

    def _diff(self, ctx: RunContext, facts: list[Fact]) -> list[str]:
        """Watch mode: what is genuinely new or changed since the previous engagement for this target."""
        chosen = ctx.brief.compare_with
        if chosen is None:
            prev = ctx.storage.latest_run_for(ctx.brief.target, exclude=ctx.run_id)
            chosen = prev["id"] if prev else ""
        old = ctx.storage.get_facts(run_id=chosen) if chosen and chosen != ctx.run_id else []
        return diff_facts(old, facts) if old else []

    async def _index_for_chat(self, ctx: RunContext, report: ResearchReport) -> None:
        """Make the run askable (RAG chat). Optional: skipped quietly when the 'rag' extra isn't installed."""
        try:
            from .. import rag
        except Exception as e:  # noqa: BLE001 - missing extra or a broken install must not fail the run
            if not isinstance(e, ImportError):
                ctx.errors.append(f"chat index unavailable: {type(e).__name__}")
            return
        if not rag.available():
            ctx.events.emit(WRITING, ORG["publisher"].title, "info",
                            "Chat index skipped (install the 'rag' extra to ask questions about this run)")
            return
        try:
            stats = await asyncio.to_thread(rag.index_run, self.settings, report, ctx.storage)
            ctx.events.emit(WRITING, ORG["publisher"].title, "info",
                            f"Chat index ready: {stats.get('chunks', 0)} passages ({stats.get('backend', '?')})")
        except Exception as e:  # noqa: BLE001 - chat is a bonus, never fail the run over it
            ctx.errors.append(f"chat index: {type(e).__name__}: {e}")

    async def _publish(self, ctx: RunContext, report: ResearchReport, out_dir: Path, formats) -> dict[str, Any]:
        from .. import outputs
        fmts = set(formats) if formats else None
        artifacts = await asyncio.to_thread(outputs.publish_all, report, out_dir, fmts)
        for k, v in artifacts.items():
            if k.endswith("_error"):  # the error text can name server paths: the exception type is enough here
                log.warning("publishing %s failed: %s", k.removesuffix("_error"), v)
                ctx.events.emit(WRITING, ORG["publisher"].title, "warn",
                                f"Could not build the {k.removesuffix('_error')} file ({str(v).split(':', 1)[0][:40]})")
            else:
                ctx.events.emit(WRITING, ORG["publisher"].title, "info", f"{k}: {v}")
        return artifacts


_NUMBER = re.compile(r"[$€£]?\d[\d,]*(?:\.\d+)?%?")


def new_run_id(target: str) -> str:
    """Timestamp + slug + random suffix: two runs started in the same second never collide."""
    import secrets

    return f"{datetime.now():%Y%m%d-%H%M%S}-{slugify(target, 24)}-{secrets.token_hex(2)}"


def _name_key(name: str) -> str:
    """Case/punctuation/legal-suffix-insensitive company key ('Coda Inc.' == 'coda')."""
    toks = [w for w in re.split(r"[^\w]+", (name or "").lower())
            if w and w not in {"inc", "llc", "ltd", "gmbh", "corp", "co", "the", "plc", "sa", "ag"}]
    return " ".join(toks)


def _stems(text: str) -> set[str]:
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in tokenize(_NUMBER.sub(" ", text))}


def diff_facts(old: list[dict], facts: list[Fact], limit: int = 20) -> list[str]:
    """Containment-based novelty (rephrasings are not news) + numeric change detection (prices, headcount...)."""
    by_cell: dict[tuple[str, str], list[dict]] = {}
    for d in old:
        by_cell.setdefault((str(d.get("competitor", "")).lower(), d.get("dimension", "")), []).append(d)
    changed, new = [], []
    known = {k[0] for k in by_cell}
    first_time: dict[str, int] = {}
    for f in facts:
        if f.is_usable and "[reused" not in (f.verification_notes or "") and f.competitor.lower() not in known:
            first_time[f.competitor] = first_time.get(f.competitor, 0) + 1
    for f in facts:
        if f.competitor in first_time:
            continue
        if not f.is_usable or "[reused" in (f.verification_notes or ""):
            continue
        toks = _stems(f.claim)
        nums = {n.replace(",", "") for n in _NUMBER.findall(f.claim)}
        best, best_c = None, 0.0
        for d in by_cell.get((f.competitor.lower(), f.dimension), []):
            ot = _stems(d.get("claim", ""))
            if toks and ot:
                c = len(toks & ot) / min(len(toks), len(ot))
                if c > best_c:
                    best, best_c = d, c
        if best is not None and best_c >= 0.6:
            onums = {n.replace(",", "") for n in _NUMBER.findall(best.get("claim", ""))}
            if nums and onums and nums != onums and best_c >= 0.75:
                changed.append(f"Changed ({f.competitor}, {f.dimension}): '{truncate(best.get('claim', ''), 90)}' is now "
                               f"'{truncate(f.claim, 90)}' [{f.id}]")
            continue
        new.append(f"New ({f.competitor}, {f.dimension}): {truncate(f.claim, 160)} [{f.id}]")
    added = [f"Added: {c}, researched for the first time ({n} verified facts)" for c, n in first_time.items()]
    return (changed + added + new)[:limit]


def _web_compliance_stats(ctx: RunContext) -> dict[str, int]:
    """Crawling-compliance counters from the tools layer (robots/ToS/access-denied/back-off), if exposed."""
    stats: dict[str, int] = {}
    sources = [getattr(ctx.fetcher, "compliance_stats", None), getattr(ctx.search, "compliance_stats", None)]
    try:
        from .. import tools as _tools
        sources.append(getattr(_tools, "compliance_stats", None))
    except Exception:  # noqa: BLE001
        pass
    for fn in sources:
        if callable(fn):
            try:
                for k, v in (fn() or {}).items():
                    if isinstance(v, (int, float)):
                        stats[f"web_{k}"] = max(stats.get(f"web_{k}", 0), int(v))
            except Exception:  # noqa: BLE001
                continue
    return stats


def registry_family(ctx: RunContext, model_id: str) -> str:
    m = ctx.registry.models.get(model_id)
    return m.family if m else ""
