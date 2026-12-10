"""The roles of a run and the research topics.

A role is a job, not a count: one role can run many times in a run (a Research Agent per company, the Fact
Checker per batch). Each role has a plain job title, a stage, a mission and a router role (``config/models.yaml -> roles``) that picks its
free models. ``role=None`` means plain code (four roles: Known Facts, Planner, Rule Checker, Publisher). Three roles
are agents (a model with tools, in a loop): the Brief Writer (when only a name is given), the Competitor Finder and the
Research Agent.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..events import (
    ANALYSIS,
    LEARNING,
    REPORTING,
    RESEARCH,
    RISKS,
    SCOPING,
)


@dataclass(frozen=True)
class AgentProfile:
    key: str
    title: str
    stage: str
    role: str | None
    mission: str


ORG: dict[str, AgentProfile] = {p.key: p for p in [
    AgentProfile("brief_writer", "Brief Writer", SCOPING, "brief_writer",
                 "An agent when only a name is given: searches, may search again or open a page, and asks the person "
                 "which business they meant if several share the name. With a website, one call. Also turns ratings "
                 "of earlier reports into up to five reading preferences."),
    AgentProfile("competitor_finder", "Competitor Finder", SCOPING, "competitor_finder",
                 "An agent: reads the first searches, searches again if it needs to, then names the competitors. A "
                 "name is kept only if it appears in search results."),
    AgentProfile("known_facts", "Known Facts", SCOPING, None,
                 "Collects what is already known before any searching: verified facts under a few days old, and "
                 "official figures from filings (Wikidata, SEC EDGAR) for listed companies."),
    AgentProfile("planner", "Planner", SCOPING, None,
                 "Builds the research to-do list: the topics for each company with suggested searches and the "
                 "person's own questions, skipping what the known facts already answer."),
    AgentProfile("research_agent", "Research Agent", RESEARCH, "research_agent",
                 "An agent, one per company: decides what to search, which results to read, when to extract facts, "
                 "which empty topics to chase and when to stop."),
    AgentProfile("security_screener", "Security Screener", RESEARCH, "security_screener",
                 "Screens every web page for hidden instructions (rules on all text, Prompt Guard on borderline text) "
                 "and hides personal contact data."),
    AgentProfile("fact_extractor", "Fact Extractor", RESEARCH, "fact_extractor",
                 "Pulls atomic facts out of the pages read for a topic, each with the exact sentence it came from."),
    AgentProfile("rule_checker", "Rule Checker", RESEARCH, None,
                 "Code checks at every hand-off: each quote really appears in its source, each citation points to a "
                 "real fact, every company is covered."),
    AgentProfile("fact_checker", "Fact Checker", RESEARCH, "fact_checker",
                 "Checks that each quote really supports its claim, using a different model family from the one that "
                 "extracted it."),
    AgentProfile("company_profiler", "Company Profiler", ANALYSIS, "company_profiler",
                 "Writes one profile per company (what it sells, prices, strengths, weaknesses) from verified facts."),
    AgentProfile("strategy_analyst", "Strategy Analyst", ANALYSIS, "strategy_analyst",
                 "Compares the companies: feature matrix, head-to-head, positioning map, market moves, white space and "
                 "the action plan."),
    AgentProfile("reviewer", "Reviewer", ANALYSIS, "reviewer",
                 "Scores each draft against a rubric and lists what is weak or missing."),
    AgentProfile("risk_analyst", "Risk Analyst", RISKS, "risk_analyst",
                 "Lists the risks in the market and in the research itself, each with an owner and warning signs."),
    AgentProfile("battlecard_writer", "Battlecard Writer", RISKS, "battlecard_writer",
                 "Turns the head-to-head into sales battlecards: a one-liner, landmine questions, objection handling "
                 "and a pricing talk track."),
    AgentProfile("summary_writer", "Summary Writer", REPORTING, "summary_writer",
                 "Writes the executive summary and answers the brief's questions, citing verified facts."),
    AgentProfile("publisher", "Publisher", REPORTING, None,
                 "Draws the charts and builds every file: report page, chat page, PDF, slides and JSON."),
    AgentProfile("run_reviewer", "Run Reviewer", LEARNING, "run_reviewer",
                 "Scores the run and turns concrete failures into lessons; code checks, de-duplicates and caps them."),
]}


@dataclass(frozen=True)
class DimensionSpec:
    key: str
    label: str
    group: str  # topics of one group are extracted together
    kinds: tuple[str, ...]  # search kinds to use, in order
    question: str  # template, {c} = subject, {t} = target
    queries: tuple[str, ...]  # query templates
    prefer_official: bool = False
    keywords: str = ""  # extra BM25 terms


DIMENSIONS: dict[str, DimensionSpec] = {d.key: d for d in [
    DimensionSpec("overview", "Company overview", "product", ("web", "reference"),
                  "What is {c} - what does it do, when was it founded, where is it based and how big is it?",
                  ("{c} company overview", "{c} founded headquarters employees"), True,
                  "founded headquarters company employees about mission"),
    DimensionSpec("products_features", "Products & features", "product", ("web",),
                  "What products and key features does {c} offer?",
                  ("{c} features", "{c} product key capabilities"), True, "features product platform capabilities"),
    DimensionSpec("pricing", "Pricing & packaging", "product", ("web",),
                  "What are {c}'s pricing plans and prices (free tier, per seat, enterprise)?",
                  ("{c} pricing", "{c} pricing plans per user per month"), True,
                  "pricing price plan month user seat free enterprise annual $"),
    DimensionSpec("positioning", "Positioning & messaging", "product", ("web",),
                  "How does {c} position itself - tagline, messaging, claimed differentiators?",
                  ("{c} why choose", "{c} vs {t}"), True, "best leading platform why differentiator unlike"),
    DimensionSpec("target_customers", "Target customers", "voice", ("web",),
                  "Who are {c}'s target customers - segments, industries, company sizes, notable customers?",
                  ("{c} customers case studies", "{c} used by teams companies"), True,
                  "customers teams companies enterprise small business industries trusted"),
    DimensionSpec("customer_sentiment", "Customer sentiment", "voice", ("web", "community"),
                  "What do customers praise and complain about regarding {c}?",
                  ("{c} reviews pros cons", "{c} complaints problems"), False,
                  "review pros cons love hate slow expensive easy difficult support"),
    DimensionSpec("funding_financials", "Funding & financials", "market", ("news", "web"),
                  "How is {c} funded (rounds, investors, valuation) and what revenue or growth signals exist?",
                  ("{c} raises funding round", "{c} valuation revenue growth"), False,
                  "raised funding series valuation investors revenue arr million billion"),
    DimensionSpec("recent_news", "Recent moves", "market", ("news",),
                  "What launches, partnerships, acquisitions or changes has {c} announced in the last 12 months?",
                  ("{c} announces", "{c} launches"), False, "announced launch partnership acquires new release"),
    DimensionSpec("go_to_market", "Go-to-market", "market", ("web", "news"),
                  "How does {c} go to market - sales motion, channels, partnerships, marketing?",
                  ("{c} partners partnership program", "{c} sales strategy marketing"), False,
                  "partner channel sales marketing self-serve enterprise community"),
    DimensionSpec("team_hiring", "Team & hiring", "market", ("web", "news"),
                  "How many employees does {c} have, who leads it, and what is it hiring for?",
                  ("{c} number of employees CEO", "{c} careers hiring"), False,
                  "employees ceo founder headcount hiring jobs team leadership"),
    DimensionSpec("technology", "Technology & integrations", "tech", ("web", "code"),
                  "What integrations, APIs, AI capabilities and technology does {c} offer or use?",
                  ("{c} integrations API", "{c} AI features"), False,
                  "api integrations ai sdk open source github developer platform"),
]}

# The topics every run covers (core first); the others are added when a person names them as focus areas.
TOPICS = ["overview", "products_features", "pricing", "positioning", "target_customers", "customer_sentiment",
          "funding_financials", "recent_news"]

TARGET_DIMENSIONS = ["overview", "products_features", "pricing", "positioning", "customer_sentiment"]

# Review sites and media that show up in "X alternatives" searches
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
