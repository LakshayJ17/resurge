"""Core data contracts shared by every team in the Resurge "company".

Everything an agent produces is one of these Pydantic models, so every hand-off
between teams is schema-validated. The final deliverable is ``ResearchReport``;
every output builder (report page, PDF, deck) renders from it.

Design rule: *no source, no claim*. Facts carry evidence IDs + an exact quote;
analysis items (``Insight``) carry the fact IDs they are derived from.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .pricing import grounded_monthly_usd


def _strip_invisible(text: str) -> str:
    """Zero-width / bidi / Unicode-tag characters can hide instructions inside innocent-looking input."""
    import re as _re

    return _re.sub("[\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]",
                   "", text)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# Enums / vocab
# --------------------------------------------------------------------------- #
# Canonical research dimensions. Planners may add custom ones (free-form str).
CORE_DIMENSIONS: list[str] = [
    "overview",            # what they are, founded, HQ, size
    "products_features",   # product lines and key features
    "pricing",             # plans, prices, packaging, free tier
    "target_customers",    # segments, ICP, industries, notable customers
    "positioning",         # messaging, differentiation, tagline
    "funding_financials",  # funding rounds, investors, revenue signals
    "team_hiring",         # headcount, hiring focus, leadership
    "technology",          # tech stack, integrations, AI, APIs, OSS
    "customer_sentiment",  # reviews, complaints, praise
    "recent_news",         # launches, partnerships, M&A, changes (last 12m)
    "go_to_market",        # channels, partnerships, sales motion, marketing
]

SourceType = Literal["official", "news", "review", "community", "reference", "code", "social", "other"]
FactStatus = Literal["pending", "supported", "partial", "unsupported", "contradicted", "rejected"]
Verdict = Literal["pass", "revise", "fail", "skipped"]  # skipped: no reviewer could run
CellStatus = Literal["yes", "no", "partial", "unknown"]
RiskCategory = Literal["competitive", "market", "research_quality", "compliance", "operational"]
Priority = Literal["high", "medium", "low"]
Timeframe = Literal["now", "next", "later"]


# --------------------------------------------------------------------------- #
# Scoping
# --------------------------------------------------------------------------- #
class PastFeedback(BaseModel):
    """One rating the same person gave an earlier report (hosted app only)."""

    target: str = ""
    rating: int = 0  # 1 = useful, -1 = not useful
    reasons: list[str] = Field(default_factory=list)  # keys of agents.feedback.REASONS
    comment: str = ""

    @field_validator("target", "comment", mode="before")
    @classmethod
    def _cap(cls, v, info):
        return " ".join(_strip_invisible(str(v or "")).split())[: 160 if info.field_name == "target" else 500]


class ResearchBrief(BaseModel):
    """What the client asked for. Produced by the Brief Writer at intake."""

    target: str = Field(..., description="Company/product we research FOR (or a market name)")
    target_url: str | None = None
    target_description: str | None = None
    industry: str | None = None
    region: str = "global"
    competitors: list[str] = Field(default_factory=list, description="User-specified competitors")
    competitor_urls: dict[str, str] = Field(default_factory=dict, description="Websites the client gave for some of them")
    max_competitors: int = 4
    focus_areas: list[str] = Field(default_factory=list, description="Dimensions/topics to emphasize")
    questions: list[str] = Field(default_factory=list, description="Custom client questions")
    audience: str = "executive team"
    notes: str | None = None
    # the person's ratings of earlier reports, and what the Brief Writer made of them (hosted app only)
    feedback_history: list[PastFeedback] = Field(default_factory=list, exclude=True)  # never saved with a report
    preferences: list[str] = Field(default_factory=list)
    # The earlier run "what changed" is measured against. None = the latest run of this target;
    # the hosted app sets the person's own previous report, or "" when they have none (never someone else's).
    compare_with: str | None = None

    @field_validator("target", "industry", "region", "audience", "target_url", "target_description", "notes",
                     mode="before")
    @classmethod
    def _cap_text(cls, v, info):
        if v is None:
            return v
        limit = {"notes": 1000, "target_description": 600, "target_url": 300}.get(info.field_name, 160)
        return " ".join(_strip_invisible(str(v)).split())[:limit]

    @field_validator("competitors", "focus_areas", "questions", mode="before")
    @classmethod
    def _cap_lists(cls, v, info):
        if not v:
            return []
        items, limit = (v, {"questions": 300}.get(info.field_name, 80))
        caps = {"competitors": 10, "focus_areas": 8, "questions": 6}
        cleaned = [" ".join(_strip_invisible(str(x)).split())[:limit] for x in items]
        return [x for x in cleaned if x][: caps[info.field_name]]

    @field_validator("feedback_history", mode="before")
    @classmethod
    def _cap_history(cls, v):
        return list(v or [])[:8]

    @field_validator("preferences", mode="before")
    @classmethod
    def _cap_preferences(cls, v):
        return [" ".join(_strip_invisible(str(x)).split())[:200] for x in (v or []) if str(x).strip()][:5]

    @field_validator("max_competitors")
    @classmethod
    def _cap_n(cls, v: int) -> int:
        return max(1, min(10, int(v)))


class Competitor(BaseModel):
    name: str
    product_name: str | None = None  # specific offering when only one product competes
    website: str | None = None
    description: str | None = None
    category: Literal["direct", "indirect", "emerging", "substitute"] = "direct"
    rationale: str | None = None
    source_urls: list[str] = Field(default_factory=list)


class ResearchQuestion(BaseModel):
    id: str
    competitor: str
    dimension: str
    question: str
    queries: list[str] = Field(default_factory=list)
    priority: int = 2  # 1 = highest


class ResearchPlan(BaseModel):
    competitors: list[Competitor]
    dimensions: list[str]
    questions: list[ResearchQuestion]
    rationale: str = ""


# --------------------------------------------------------------------------- #
# Research artefacts
# --------------------------------------------------------------------------- #
class SearchResult(BaseModel):
    title: str = ""
    url: str
    snippet: str = ""
    backend: str = ""  # parallel_mcp, hackernews, wikipedia, github
    kind: Literal["web", "news", "community", "reference", "code"] = "web"
    published: str | None = None
    rank: int = 0
    score: float = 0.0


class Page(BaseModel):
    url: str
    final_url: str | None = None
    title: str | None = None
    text: str = ""  # clean main-content text/markdown
    published: str | None = None
    fetched_via: str = ""  # httpx+trafilatura, jina, parallel_mcp, snippet
    status: int | None = None
    error: str | None = None
    retrieved_at: datetime = Field(default_factory=utcnow)


class Evidence(BaseModel):
    """A citable chunk of retrieved content."""

    id: str  # "E-<hash8>"
    url: str
    domain: str
    title: str | None = None
    published: str | None = None
    source_type: SourceType = "other"
    text: str
    competitor: str | None = None
    risk: float = 0.0  # prompt-injection score of the original text (0..1); text is already neutralised
    flags: list[str] = Field(default_factory=list)  # injection patterns that fired (see resurge.security)
    retrieved_at: datetime = Field(default_factory=utcnow)


class FactTags(BaseModel):
    field: Literal["headquarters", "founded", "headcount", "funding", "pricing_tier"] | None = None
    tier_name: str | None = None
    price_monthly_usd: float | None = None
    billing: str | None = None
    per_seat: bool | None = None


class Fact(FactTags):
    id: str  # "F-<hash8>"
    competitor: str
    dimension: str
    claim: str
    value: str | None = None  # normalized value, e.g. "$10/user/month"
    quote: str = ""  # exact supporting quote copied from evidence
    evidence_ids: list[str] = Field(default_factory=list)
    source_urls: list[str] = Field(default_factory=list)
    as_of: str | None = None
    extracted_by: str = ""  # "agent@provider/model"
    status: FactStatus = "pending"
    confidence: float = 0.0  # 0..1
    grounded: bool = False  # deterministic quote-in-source check passed
    verification_notes: str | None = None
    verified_by: str | None = None
    corroborations: int = 0  # number of independent domains agreeing

    @model_validator(mode="after")
    def _ground_tier(self):
        if self.field == "pricing_tier":
            if self.price_monthly_usd is not None and grounded_monthly_usd(self.price_monthly_usd, self.quote) is None:
                self.price_monthly_usd = None
                self.value = self.quote or None  # display the source wording when the normalized price failed
        else:
            self.tier_name = self.price_monthly_usd = self.billing = self.per_seat = None
        return self

    @field_validator("confidence")
    @classmethod
    def _clamp(cls, v: float) -> float:
        return max(0.0, min(1.0, float(v)))

    @property
    def is_usable(self) -> bool:
        return self.status in ("supported", "partial")


class Source(BaseModel):
    url: str
    domain: str
    title: str | None = None
    source_type: SourceType = "other"
    published: str | None = None
    reliability: float = 0.5  # learned domain reputation 0..1
    fact_count: int = 0


# --------------------------------------------------------------------------- #
# Analysis artefacts
# --------------------------------------------------------------------------- #
class Insight(BaseModel):
    text: str
    fact_ids: list[str] = Field(default_factory=list)
    confidence: float | None = None
    inferred: bool = False  # True when it's analyst judgement, not a direct fact
    so_what: str | None = None  # what it means for the client (executive findings)


class PricingTier(BaseModel):
    name: str
    price: str = ""  # display string, e.g. "$12 / user / month"
    price_monthly_usd: float | None = None  # normalized for charts; None if unknown/custom
    billing: str | None = None  # monthly, annual, usage-based, custom
    per_seat: bool | None = None  # True = price is per user/seat; False = flat; None = unknown
    highlights: list[str] = Field(default_factory=list)
    fact_ids: list[str] = Field(default_factory=list)


class CompetitorProfile(BaseModel):
    name: str
    website: str | None = None
    summary: str = ""
    category: str | None = None
    founded: str | None = None
    headquarters: str | None = None
    headcount: str | None = None
    funding: str | None = None
    target_customers: list[str] = Field(default_factory=list)
    products: list[str] = Field(default_factory=list)
    key_features: list[str] = Field(default_factory=list)
    pricing: list[PricingTier] = Field(default_factory=list)
    pricing_model: str | None = None  # freemium, per-seat, usage, enterprise
    strengths: list[Insight] = Field(default_factory=list)
    weaknesses: list[Insight] = Field(default_factory=list)
    recent_moves: list[Insight] = Field(default_factory=list)
    best_for: str | None = None  # which buyers pick this product, in one sentence
    customer_praise: list[Insight] = Field(default_factory=list)  # what customers like (from reviews/community)
    customer_complaints: list[Insight] = Field(default_factory=list)  # what customers complain about
    sentiment_summary: str | None = None
    sentiment_score: float | None = None  # -1..1
    threat_level: int | None = None  # 1..5 (analyst judgement)
    threat_rationale: str | None = None
    fact_ids: list[str] = Field(default_factory=list)
    coverage: dict[str, int] = Field(default_factory=dict)  # dimension -> # usable facts


class FeatureCell(BaseModel):
    feature: str
    competitor: str
    status: CellStatus = "unknown"
    note: str | None = None
    fact_ids: list[str] = Field(default_factory=list)


class FeatureMatrix(BaseModel):
    features: list[str] = Field(default_factory=list)
    competitors: list[str] = Field(default_factory=list)
    cells: list[FeatureCell] = Field(default_factory=list)

    def get(self, feature: str, competitor: str) -> FeatureCell | None:
        for c in self.cells:
            if c.feature == feature and c.competitor == competitor:
                return c
        return None


class PositionPoint(BaseModel):
    competitor: str
    x: float  # 0..10
    y: float  # 0..10
    rationale: str = ""
    is_target: bool = False


class PositioningMap(BaseModel):
    x_axis: str = "Price (low to high)"
    y_axis: str = "Breadth of offering (narrow to broad)"
    x_low: str = "Low"
    x_high: str = "High"
    y_low: str = "Low"
    y_high: str = "High"
    points: list[PositionPoint] = Field(default_factory=list)


class MarketAnalysis(BaseModel):
    summary: str = ""
    trends: list[Insight] = Field(default_factory=list)
    white_space: list[Insight] = Field(default_factory=list)  # unmet needs / gaps


class Recommendation(BaseModel):
    title: str
    rationale: str = ""
    priority: Priority = "medium"
    impact: int = 3  # 1..5
    effort: int = 3  # 1..5
    fact_ids: list[str] = Field(default_factory=list)
    first_step: str = ""  # something a team can start this week
    owner: str = ""  # Product, Sales, Marketing, Engineering, Leadership ...
    timeframe: Timeframe = "next"  # now = 0-30 days, next = 30-90 days, later = 90+ days
    metric: str = ""  # how to tell it worked
    competitors: list[str] = Field(default_factory=list)  # who it is aimed at


class HeadToHead(BaseModel):
    """Client vs one competitor, from buyers' point of view."""

    competitor: str
    they_win: list[Insight] = Field(default_factory=list)  # where buyers prefer the competitor
    we_win: list[Insight] = Field(default_factory=list)  # where buyers prefer the client
    verdict: str = ""  # one sentence: which buyer should pick which product


class Risk(BaseModel):
    id: str
    category: RiskCategory
    title: str
    description: str = ""
    likelihood: int = 3  # 1..5
    impact: int = 3  # 1..5
    mitigation: str = ""
    owner: str = ""  # which team should act
    related_competitors: list[str] = Field(default_factory=list)
    fact_ids: list[str] = Field(default_factory=list)
    signals: list[str] = Field(default_factory=list)  # early-warning signs to watch for

    @property
    def score(self) -> int:
        return int(self.likelihood) * int(self.impact)


class ObjectionHandler(BaseModel):
    objection: str
    response: str


class Battlecard(BaseModel):
    competitor: str
    one_liner: str = ""
    their_strengths: list[str] = Field(default_factory=list)
    their_weaknesses: list[str] = Field(default_factory=list)
    why_we_win: list[str] = Field(default_factory=list)
    landmines: list[str] = Field(default_factory=list)  # questions to plant
    objections: list[ObjectionHandler] = Field(default_factory=list)
    pricing_talk_track: str = ""
    fact_ids: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Governance artefacts (QA, metrics, learning)
# --------------------------------------------------------------------------- #
class StageReview(BaseModel):
    stage: str
    reviewer: str  # "agent@provider/model", or "Code checks" for checks done by code
    score: float = 0.0  # 0..10
    verdict: Verdict = "pass"
    issues: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    attempt: int = 1
    created_at: datetime = Field(default_factory=utcnow)


class ModelUsage(BaseModel):
    model_id: str  # provider/model
    calls: int = 0
    failures: int = 0
    cache_hits: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms_total: int = 0
    roles: list[str] = Field(default_factory=list)


class RunMetrics(BaseModel):
    llm_calls: int = 0
    llm_failures: int = 0
    cache_hits: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    searches: int = 0
    pages_fetched: int = 0
    duration_s: float = 0.0
    facts_total: int = 0
    facts_usable: int = 0
    facts_rejected: int = 0
    verification_rate: float = 0.0  # usable / total
    grounding_rate: float = 0.0  # grounded / total
    coverage: float = 0.0  # share of (competitor x dimension) cells with >=1 usable fact
    avg_qa_score: float = 0.0
    quality_score: float = 0.0  # composite 0..100 used by the learning loop
    estimated_paid_cost_usd: float = 0.0  # what the same tokens would cost on a paid frontier API
    actual_cost_usd: float = 0.0  # always 0 on free tiers
    model_usage: list[ModelUsage] = Field(default_factory=list)
    security: dict[str, int] = Field(default_factory=dict)  # injection quarantines/neutralisations, PII, compliance


class AgentInfo(BaseModel):
    key: str
    title: str
    stage: str = ""
    mission: str
    models_used: list[str] = Field(default_factory=list)


class Lesson(BaseModel):
    id: str
    role: str
    text: str
    helpful: int = 0
    harmful: int = 0
    source_run: str | None = None


class QuestionAnswer(BaseModel):
    """The answer to one question the client typed in the brief, from verified facts only."""

    question: str
    answer: str = ""
    fact_ids: list[str] = Field(default_factory=list)
    confidence: float | None = None
    answered: bool = True  # False when the verified research does not answer it


class ExecutiveSummary(BaseModel):
    headline: str = ""
    summary: str = ""
    key_findings: list[Insight] = Field(default_factory=list)
    top_threats: list[str] = Field(default_factory=list)
    top_opportunities: list[str] = Field(default_factory=list)
    answers: list[QuestionAnswer] = Field(default_factory=list)  # one per brief question, in order
    scope: str = ""  # what the report compares and why (e.g. which businesses of a group the evidence covers)


def best_battlecards(cards: list["Battlecard"]) -> list["Battlecard"]:
    """One card per competitor, the most complete one (a model sometimes repeats a competitor with an empty card)."""
    def size(c: "Battlecard") -> int:
        return (len(c.their_strengths) + len(c.their_weaknesses) + len(c.why_we_win) + len(c.landmines)
                + len(c.objections) + bool(c.one_liner) + bool(c.pricing_talk_track))
    best: dict[str, Battlecard] = {}
    for c in cards:
        if c.competitor not in best or size(c) > size(best[c.competitor]):
            best[c.competitor] = c
    return list(best.values())


# --------------------------------------------------------------------------- #
# Investor view: listings, official filings and financials (resurge.tools.markets)
# --------------------------------------------------------------------------- #
# Built by code from official or open data (SEC EDGAR, Wikidata, an optional price feed), never written by a model
# and never shown to one: facts only, no buy/sell/hold views (see resurge.tools.markets.DISCLAIMER).
class Listing(BaseModel):
    exchange: str  # short name, e.g. "NSE", "Nasdaq"
    ticker: str
    currency: str | None = None
    quote_url: str | None = None  # where to see the live price


class Filing(BaseModel):
    date: str  # YYYY-MM-DD
    form: str  # 10-K, 10-Q, 8-K ...
    title: str = ""  # what the form is, in plain words
    url: str


class PriceSnapshot(BaseModel):
    symbol: str
    exchange: str
    price: float
    currency: str | None = None
    change_pct: float | None = None  # against the previous close
    trading_day: str | None = None  # the trading day the price is from
    retrieved_at: datetime = Field(default_factory=utcnow)
    source: str = ""
    delay: str = ""  # e.g. "end of day"


class Financial(BaseModel):
    label: str  # Revenue, Net income
    value: float
    currency: str = "USD"
    period_end: str  # last day of the fiscal year, YYYY-MM-DD
    prior: float | None = None  # the same figure one fiscal year earlier
    form: str = ""  # the filing it comes from (10-K, 20-F)
    source_url: str = ""

    @property
    def growth(self) -> float | None:
        if not self.prior or self.prior < 0 or self.value < 0:
            return None  # growth from or into a loss is not meaningful as a percentage
        return self.value / self.prior - 1


class Quarter(BaseModel):
    """Revenue for one fiscal quarter. The fourth quarter is not filed on its own: it is the year's total (10-K)
    minus the first three quarters (10-Q), which is how it is usually worked out."""

    period_end: str  # last day of the quarter, YYYY-MM-DD
    revenue: float
    prior: float | None = None  # the same quarter one year earlier
    currency: str = "USD"
    derived: bool = False  # True for a fourth quarter worked out from the year's total

    @property
    def growth(self) -> float | None:
        if not self.prior or self.prior < 0 or self.revenue < 0:
            return None
        return self.revenue / self.prior - 1


class InvestorProfile(BaseModel):
    company: str
    is_target: bool = False
    listings: list[Listing] = Field(default_factory=list)
    parent: str | None = None  # listed through this parent company (the company itself is a product or unit)
    cik: str | None = None  # SEC Central Index Key (US filers)
    filer_url: str | None = None  # the company's page on SEC EDGAR
    figures_from: str = ""  # where the yearly figures come from: "SEC EDGAR", "ESEF annual report" or "Wikidata"
    figures_url: str | None = None  # the filing or Wikidata item they come from
    price: PriceSnapshot | None = None
    financials: list[Financial] = Field(default_factory=list)
    quarters: list[Quarter] = Field(default_factory=list)  # oldest first, at most the last eight
    filings: list[Filing] = Field(default_factory=list)
    insider_filings_90d: int | None = None  # SEC Form 4 filings in the 90 days before the report

    @property
    def listed(self) -> bool:
        return bool(self.listings)

    def figure(self, label: str) -> Financial | None:
        return next((f for f in self.financials if f.label == label), None)


class InvestorView(BaseModel):
    companies: list[InvestorProfile] = Field(default_factory=list)
    retrieved_at: datetime = Field(default_factory=utcnow)
    prices_note: str = ""  # why prices are or are not shown
    sources: list[str] = Field(default_factory=list)  # data providers used, e.g. "SEC EDGAR"

    @property
    def listed(self) -> list[InvestorProfile]:
        return [c for c in self.companies if c.listed]


# --------------------------------------------------------------------------- #
# Final deliverable
# --------------------------------------------------------------------------- #
class ResearchReport(BaseModel):
    run_id: str
    created_at: datetime = Field(default_factory=utcnow)
    title: str = ""
    brief: ResearchBrief
    competitors: list[Competitor] = Field(default_factory=list)
    plan: ResearchPlan | None = None
    executive_summary: ExecutiveSummary = Field(default_factory=ExecutiveSummary)
    profiles: list[CompetitorProfile] = Field(default_factory=list)
    feature_matrix: FeatureMatrix = Field(default_factory=FeatureMatrix)
    head_to_head: list[HeadToHead] = Field(default_factory=list)
    positioning: PositioningMap = Field(default_factory=PositioningMap)
    market: MarketAnalysis = Field(default_factory=MarketAnalysis)
    recommendations: list[Recommendation] = Field(default_factory=list)
    risks: list[Risk] = Field(default_factory=list)
    battlecards: list[Battlecard] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    reviews: list[StageReview] = Field(default_factory=list)
    metrics: RunMetrics = Field(default_factory=RunMetrics)
    org_chart: list[AgentInfo] = Field(default_factory=list)
    lessons_applied: list[Lesson] = Field(default_factory=list)
    methodology: str = ""
    changes_since_last_run: list[str] = Field(default_factory=list)  # watch-mode diff
    investors: InvestorView | None = None  # stock listings, filings and financials of listed companies

    # convenience lookups -------------------------------------------------- #
    def fact(self, fact_id: str) -> Fact | None:
        for f in self.facts:
            if f.id == fact_id:
                return f
        return None

    def usable_facts(self, competitor: str | None = None) -> list[Fact]:
        return [f for f in self.facts if f.is_usable and (competitor is None or f.competitor.lower() == competitor.lower())]

    def profile(self, name: str) -> CompetitorProfile | None:
        for p in self.profiles:
            if p.name.lower() == name.lower():
                return p
        return None
