"""The Resurge org chart and the research-dimension playbook.

Every agent has a plain job title that says what it does, a department (a stage of the run), a mission and a
*router role* (``config/models.yaml -> roles``) that decides which free models it uses. Four of them are plain code
(``role=None``: Budget Keeper, Model Router, Rule Checker, Publisher): never spend tokens on what code can do.
"""

from __future__ import annotations

from dataclasses import dataclass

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
from ..schemas import Depth


@dataclass(frozen=True)
class AgentProfile:
    key: str
    title: str
    department: str
    role: str | None
    mission: str


ORG: dict[str, AgentProfile] = {p.key: p for p in [
    # Intake: understand the request
    AgentProfile("brief_writer", "Brief Writer", INTAKE, "brief_writer",
                 "Turns what the person typed into a precise brief: which company (a stated website decides), its "
                 "industry, the competitors and questions they named."),
    AgentProfile("feedback_reader", "Feedback Reader", INTAKE, "feedback_reader",
                 "Turns the person's ratings of their earlier reports into up to five reading preferences for the "
                 "writers. Never facts, never checks."),
    # Planning: decide who and what to research
    AgentProfile("competitor_finder", "Competitor Finder", PLANNING, "competitor_finder",
                 "Finds the competitors. A name is kept only if it appears in search results; directories and rivals "
                 "of a namesake company are dropped."),
    AgentProfile("research_planner", "Research Planner", PLANNING, "research_planner",
                 "Plans the questions and searches for every company, then a second round for whatever is still "
                 "missing."),
    # Research: read the web and pull out facts, each with the sentence it came from
    AgentProfile("researcher_product", "Product & Pricing Researcher", RESEARCH, "researcher_product",
                 "Finds what each company sells, how it is packaged and priced, and how it describes itself."),
    AgentProfile("researcher_market", "Market & Funding Researcher", RESEARCH, "researcher_market",
                 "Tracks funding, news, go-to-market moves and hiring."),
    AgentProfile("researcher_voice", "Customer Voice Researcher", RESEARCH, "researcher_voice",
                 "Reads reviews and community discussion for praise, complaints and who the customers are."),
    AgentProfile("researcher_tech", "Technology Researcher", RESEARCH, "researcher_tech",
                 "Maps integrations, APIs, AI features and open-source work (standard and deep runs)."),
    # Checking: nothing is used until it is checked
    AgentProfile("security_screener", "Security Screener", CHECKING, "security_screener",
                 "Screens every web page for hidden instructions (rules on all text, Prompt Guard on borderline text) "
                 "and hides personal contact data."),
    AgentProfile("rule_checker", "Rule Checker", CHECKING, None,
                 "Code checks at every hand-off: each quote really appears in its source, each citation points to a "
                 "real fact, every company is covered."),
    AgentProfile("fact_checker", "Fact Checker", CHECKING, "fact_checker",
                 "Checks that each quote really supports its claim, using a different model family from the one that "
                 "extracted it."),
    AgentProfile("reviewer", "Reviewer", CHECKING, "reviewer",
                 "Scores each draft against a rubric and sends weak work back once with specific fixes."),
    # Analysis: from verified facts to comparisons
    AgentProfile("profile_writer", "Profile Writer", ANALYSIS, "profile_writer",
                 "Writes one profile per company (what it sells, prices, strengths, weaknesses) from verified facts "
                 "only."),
    AgentProfile("strategy_analyst", "Strategy Analyst", ANALYSIS, "strategy_analyst",
                 "Compares the companies: feature matrix, head-to-head, positioning map, market moves, white space and "
                 "the action plan."),
    AgentProfile("risk_analyst", "Risk Analyst", ANALYSIS, "risk_analyst",
                 "Lists the risks in the market and in the research itself (thin evidence, missing prices), each with "
                 "an owner and early warning signs."),
    # Writing: what the reader gets
    AgentProfile("summary_writer", "Summary Writer", WRITING, "summary_writer",
                 "Writes the executive summary and answers the brief's questions, citing verified facts."),
    AgentProfile("battlecard_writer", "Battlecard Writer", WRITING, "battlecard_writer",
                 "Turns the head-to-head into sales battlecards: a one-liner, landmine questions, objection handling "
                 "and a pricing talk track."),
    AgentProfile("publisher", "Publisher", WRITING, None,
                 "Draws the charts and builds every file: report page, chat page, PDF, slides and JSON."),
    # Learning: get better next time
    AgentProfile("run_reviewer", "Run Reviewer", LEARNING, "run_reviewer",
                 "Scores the run and turns concrete failures into lessons; code then checks, de-duplicates and caps "
                 "them before any is kept."),
    # Operations: keep it free and running
    AgentProfile("budget_keeper", "Budget Keeper", OPS, None,
                 "Sets each run's budget of AI calls, searches and pages, and stops spending before a free-tier limit."),
    AgentProfile("model_router", "Model Router", OPS, None,
                 "Sends each AI task to the best free model with quota left, and switches provider when one fails."),
]}


@dataclass(frozen=True)
class DimensionSpec:
    key: str
    label: str
    specialist: str  # ORG key of the owning researcher
    kinds: tuple[str, ...]  # search kinds to use, in order
    question: str  # template, {c} = subject, {t} = target
    queries: tuple[str, ...]  # query templates
    prefer_official: bool = False
    keywords: str = ""  # extra BM25 terms


DIMENSIONS: dict[str, DimensionSpec] = {d.key: d for d in [
    DimensionSpec("overview", "Company overview", "researcher_product", ("web", "reference"),
                  "What is {c} - what does it do, when was it founded, where is it based and how big is it?",
                  ("{c} company overview", "{c} founded headquarters employees"), True,
                  "founded headquarters company employees about mission"),
    DimensionSpec("products_features", "Products & features", "researcher_product", ("web",),
                  "What products and key features does {c} offer?",
                  ("{c} features", "{c} product key capabilities"), True, "features product platform capabilities"),
    DimensionSpec("pricing", "Pricing & packaging", "researcher_product", ("web",),
                  "What are {c}'s pricing plans and prices (free tier, per seat, enterprise)?",
                  ("{c} pricing", "{c} pricing plans per user per month"), True,
                  "pricing price plan month user seat free enterprise annual $"),
    DimensionSpec("positioning", "Positioning & messaging", "researcher_product", ("web",),
                  "How does {c} position itself - tagline, messaging, claimed differentiators?",
                  ("{c} why choose", "{c} vs {t}"), True, "best leading platform why differentiator unlike"),
    DimensionSpec("target_customers", "Target customers", "researcher_voice", ("web",),
                  "Who are {c}'s target customers - segments, industries, company sizes, notable customers?",
                  ("{c} customers case studies", "{c} used by teams companies"), True,
                  "customers teams companies enterprise small business industries trusted"),
    DimensionSpec("customer_sentiment", "Customer sentiment", "researcher_voice", ("web", "community"),
                  "What do customers praise and complain about regarding {c}?",
                  ("{c} reviews pros cons", "{c} complaints problems"), False,
                  "review pros cons love hate slow expensive easy difficult support"),
    DimensionSpec("funding_financials", "Funding & financials", "researcher_market", ("news", "web"),
                  "How is {c} funded (rounds, investors, valuation) and what revenue or growth signals exist?",
                  ("{c} raises funding round", "{c} valuation revenue growth"), False,
                  "raised funding series valuation investors revenue arr million billion"),
    DimensionSpec("recent_news", "Recent moves", "researcher_market", ("news",),
                  "What launches, partnerships, acquisitions or changes has {c} announced in the last 12 months?",
                  ("{c} announces", "{c} launches"), False, "announced launch partnership acquires new release"),
    DimensionSpec("go_to_market", "Go-to-market", "researcher_market", ("web", "news"),
                  "How does {c} go to market - sales motion, channels, partnerships, marketing?",
                  ("{c} partners partnership program", "{c} sales strategy marketing"), False,
                  "partner channel sales marketing self-serve enterprise community"),
    DimensionSpec("team_hiring", "Team & hiring", "researcher_market", ("web", "news"),
                  "How many employees does {c} have, who leads it, and what is it hiring for?",
                  ("{c} number of employees CEO", "{c} careers hiring"), False,
                  "employees ceo founder headcount hiring jobs team leadership"),
    DimensionSpec("technology", "Technology & integrations", "researcher_tech", ("web", "code"),
                  "What integrations, APIs, AI capabilities and technology does {c} offer or use?",
                  ("{c} integrations API", "{c} AI features"), False,
                  "api integrations ai sdk open source github developer platform"),
]}

DEPTH_DIMENSIONS: dict[Depth, list[str]] = {
    Depth.quick: ["overview", "products_features", "pricing", "target_customers", "customer_sentiment", "recent_news"],
    Depth.standard: ["overview", "products_features", "pricing", "positioning", "target_customers",
                     "customer_sentiment", "funding_financials", "recent_news", "technology"],
    Depth.deep: list(DIMENSIONS),
}

TARGET_DIMENSIONS = ["overview", "products_features", "pricing", "positioning", "customer_sentiment"]

SPECIALISTS = ["researcher_product", "researcher_market", "researcher_voice", "researcher_tech"]

# Aggregators / media that show up in "X alternatives" searches but are not competitors.
NOT_COMPETITORS = {
    "g2", "capterra", "trustradius", "gartner", "forrester", "getapp", "software advice", "producthunt", "product hunt",
    "reddit", "quora", "wikipedia", "youtube", "medium", "forbes", "techcrunch", "zapier", "alternativeto",
    "slant", "saasworthy", "softwareadvice", "trustpilot", "crunchbase", "linkedin", "github", "the verge", "pcmag",
}


def match_dimension(text: str) -> str | None:
    """Map a free-form focus area / LLM label to a canonical dimension key."""
    t = (text or "").lower().replace("-", "_").replace(" ", "_")
    if t in DIMENSIONS:
        return t
    rules = [
        ("pric", "pricing"), ("cost", "pricing"), ("plan", "pricing"), ("feature", "products_features"),
        ("product", "products_features"), ("position", "positioning"), ("messag", "positioning"),
        ("brand", "positioning"), ("customer_sent", "customer_sentiment"), ("sentiment", "customer_sentiment"),
        ("review", "customer_sentiment"), ("custom", "target_customers"), ("segment", "target_customers"),
        ("icp", "target_customers"), ("fund", "funding_financials"), ("financ", "funding_financials"),
        ("revenue", "funding_financials"), ("invest", "funding_financials"), ("news", "recent_news"),
        ("launch", "recent_news"), ("recent", "recent_news"), ("gtm", "go_to_market"), ("go_to", "go_to_market"),
        ("market", "go_to_market"), ("partner", "go_to_market"), ("sales", "go_to_market"), ("hiring", "team_hiring"),
        ("team", "team_hiring"), ("employee", "team_hiring"), ("talent", "team_hiring"), ("tech", "technology"),
        ("integrat", "technology"), ("api", "technology"), ("ai", "technology"), ("overview", "overview"),
        ("about", "overview"), ("company", "overview"),
    ]
    for needle, dim in rules:
        if needle in t:
            return dim
    return None
