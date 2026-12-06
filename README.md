# Resurge

**Free, multi-agent competitor research where every finding is tied to a source and checked by a second model.**

Give Resurge a company name. A team of 23 AI agents finds its competitors, researches them on the public web,
verifies every claim against its source, and delivers a one-page report, a PDF, a slide deck and a chat that answers
follow-up questions from the research. It runs entirely on free model tiers, so a report costs $0.

```bash
resurge run "Notion" --competitors "Coda,ClickUp,Confluence"
```

![A report produced by Resurge (from `resurge demo`; every company and number is fictional)](docs/images/report.png)

## Highlights

- **Evidence, not guesses.** Every fact carries a source link and a verbatim quote. Code confirms the quote appears on
  the page, then a model from a different family re-reads the source. Claims that fail never reach the report.
- **Costs nothing to run.** Calls are routed across the free tiers of Groq, Google AI Studio, OpenRouter, Mistral,
  NVIDIA NIM, Cloudflare and Cerebras, or a local Ollama model, with quota tracking, automatic failover and caching.
- **Organised like a consulting firm.** 23 agents in 10 departments (strategy, research, quality assurance, analysis,
  risk, communications and more) hand work to each other through validated contracts.
- **Built for decisions.** Pricing and cost by team size, a feature matrix, head-to-head comparisons, a positioning
  map, a risk register, sales battlecards and an action plan with first steps and owners.
- **Ask follow-up questions.** Each finished report becomes a chat that answers only from its verified facts, with
  citations, and says so when the research doesn't cover a question.
- **Polite and safe by design.** robots.txt and site terms are always honoured, web text is screened for prompt
  injection, and requests and answers pass layered guardrails.
- **Survives restarts.** The stages run as a LangGraph graph that saves its progress after every step, so a run
  interrupted by a crash or reboot continues where it stopped instead of starting over.
- **Improves with every run.** Validated outcomes update model rankings, source reliability, search strategy and
  per-agent lessons.

## Quick start

Requires Python 3.11+. Node 20.9+ is needed only to build the website.

```bash
git clone https://github.com/LakshayJ17/resurge.git && cd resurge
python -m venv .venv && source .venv/bin/activate
pip install -e ".[web,rag]"

resurge init                        # creates .env and lists where to get free API keys
resurge doctor                      # checks your keys and search backends
resurge demo                        # sample deliverables with fictional data, no keys needed
resurge run "Linear" --depth quick  # competitors are found automatically
resurge chat                        # ask questions about the latest report
```

**API keys.** One free key is enough to start: Groq, Gemini (Google AI Studio) or OpenRouter. More keys add
capacity and model variety, which strengthens cross-model checking. With no keys at all, run fully locally:
`ollama pull qwen2.5:7b`, then add `--local` (private and unlimited, but lower quality).

**Search** needs no keys: it uses Parallel's free hosted MCP server and the official Hacker News, Wikipedia and GitHub
APIs. Set `RESURGE_CONTACT` so sites know who is crawling.

## How it works

```mermaid
flowchart LR
  A["Company"] --> B["Brief and<br/>competitor discovery"]
  B --> C["Research plan"]
  C --> D["Search and<br/>polite fetching"]
  D --> E["Facts with<br/>exact quotes"]
  E --> F["Verification<br/>quote check +<br/>second model"]
  F --> G["Analysis and<br/>QA review"]
  G --> H["Risks, battlecards,<br/>summary"]
  H --> I["Report, PDF,<br/>deck and chat"]
  I -. "lessons for the next run" .-> C
```

1. **Brief and competitive set.** The Chief of Staff turns the request into a brief; the Market Scout finds the main
   competitors, or resolves the websites of the ones you name.
2. **Research.** The Research Strategist plans questions per company and topic. Four specialist researchers search,
   fetch pages politely and extract claims, each with a verbatim quote from its source.
3. **Verification.** Code rejects any quote that isn't on the page. A Fact Checker from a different model family
   re-reads the source, and each surviving fact gets a confidence score.
4. **Analysis.** Analysts build profiles, pricing tables, the feature matrix, head-to-head comparisons and an action
   plan from verified facts only. A QA Reviewer scores the work and sends weak sections back.
5. **Delivery.** The Risk Office, Enablement Writer and CEO add the risk register, battlecards and executive summary.
   The QA Reviewer checks the risks and battlecards too (on standard and deep it sends weak ones back once).
   The Publishing Desk builds every format and indexes the run for chat.
6. **Learning.** A retrospective turns this run's failures into lessons and updates model and source reputations.
7. **Your feedback.** On the website you can rate each report (thumbs up or down, with reasons). Before your next
   analysis the Client Success Manager turns your own ratings into a few preferences for the writers, such as
   "more pricing detail" or "shorter". They change emphasis and length only, never the facts or the checks.

Architecture, all 12 stages, model routing, the agent roster, validation, guardrails and self-improvement are
covered in **[docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)**.

## What you get

| Output | Contents |
|---|---|
| `report.html` | The whole report on one page; works offline, light and dark, phone-friendly, prints well |
| `ask.html` | **Ask the research**: a chat page that answers from the report's verified facts (when served by the web app) |
| `report.pdf` | The complete report as an A4 document (about 25 to 40 pages), with clickable contents, a chapter per competitor and every verified fact with its quote and source |
| `report.pptx` | A slide deck whose titles state the finding; citations in the speaker notes. Opens in PowerPoint, Keynote and Google Slides |
| `report.json` | The full report as data |
| `charts/*.png` | Pricing, cost by team size, feature heatmap, positioning map, risk heatmap and more |
| For investors | When the company or a competitor is listed: its exchanges and tickers with live-price links, yearly revenue, profit and growth, margins, free cash flow and cash from official annual reports (SEC in the US, ESEF in the EU and UK, Wikidata as a marked fallback), revenue growth for the last four quarters (US), a short comparison of the companies, recent filings and insider trading reports, and the latest results the research found in each company's own announcements. Facts with dates and sources, never buy or sell advice |

Prices on charts come only from cited facts; a price no fact contains is left off.

The investor page uses open data only, with no key: listings from Wikidata (matched by the company's official
website), filings and results from SEC EDGAR, annual reports of EU and UK listed companies from filings.xbrl.org, and
Wikidata's revenue and profit as a marked fallback. India's exchanges do not allow automated collection, so companies
listed only there get Wikidata's figures plus the latest results the research finds in their own announcements. With a free `ALPHAVANTAGE_API_KEY` it also records each listed company's
share price when the report is made. Free price data is licensed for personal use, so the hosted site leaves prices
out unless `RESURGE_SHOW_PRICES=1` says your data plan allows showing them to others.

<p>
  <img src="docs/images/demo-pricing.png" alt="Pricing ladder: cheapest and most expensive paid tier per competitor" width="56%">
  <img src="docs/images/demo-positioning.png" alt="Positioning map: price against breadth of offering" width="40%">
</p>

## Ways to use it

| Interface | Start it with | Use it to |
|---|---|---|
| Command line | `resurge run`, `resurge chat` | Run analyses and ask questions from the terminal |
| Hosted web app | `resurge serve` | Let people sign up, type a company and get the report and chat, with nothing to install |
| MCP server | `resurge mcp` | Use Resurge from Claude Desktop or any MCP client |
| Monitoring | `resurge watch`, [GitHub Actions workflow](.github/workflows/resurge-watch.yml) | Re-run on a schedule and report what changed, such as a plan's price going from $10 to $12 |

### Hosted web app

![The Resurge website: landing page](docs/images/website.png)

`resurge serve` runs a public website: a landing page that explains Resurge, and the app behind it. People create an
account, type a company or its website, follow the analysis live (each step, pages read, facts verified and the
agents' activity) and then open the report, PDF, slides and Ask page. Your API keys stay on the server, protected by
daily limits per account, per network and site-wide, a run queue, login throttling and guardrails.

To build the website once: `cd frontend && npm install && npm run build`. It ships as a Docker image with automatic
HTTPS through Caddy; see **[docs/DEPLOY.md](docs/DEPLOY.md)**.

### Command reference

```
resurge run TARGET [-c a,b] [--depth quick|standard|deep] [--focus pricing,AI] [-q "question"] [--local] [--private]
                   [--providers groq,gemini] [--reuse-days 3] [-v]
resurge discover TARGET                  # competitive set only
resurge watch TARGET [--interval-hours 24]   # monitoring + "what changed"
resurge resume RUN_ID                    # continue a stopped run from its last finished step
resurge chat [RUN_ID]                    # ask questions about a run
resurge publish RUN_ID [--formats pdf]
resurge doctor [--ping]                  # keys, live models, quota used today, search backends
resurge models [--role fact_checker]
resurge org | runs | learn | kb "pricing"
resurge index [RUN_ID]                   # (re)build the chat index
resurge purge [--knowledge --learning --history --reports]   # data retention
resurge mcp | serve | init | demo | admin EMAIL
```

## Trust and safety

- **Lawful, polite crawling.** An honest bot identity, robots.txt always on, `Crawl-delay`, one request at a time per
  site, `Retry-After` back-off and a circuit breaker. Refusals are final: no proxies, CAPTCHA solving, logins or
  paywall bypass. Sites whose terms forbid scraping contribute search snippets only.
- **Prompt-injection defence.** Hidden text is stripped, instruction-like text is quarantined, evidence is fenced
  with a random marker a web page can't predict, and agents have no tools they could be tricked into using.
- **Guardrails.** Requests and chat questions pass rules, Llama Prompt Guard 2 and a policy model with a written
  acceptable-use policy. Answers and reports are checked for prompt leaks, API keys and personal data.
- **Privacy.** Email addresses and phone numbers are redacted before storage or model calls; `resurge purge` handles
  retention. Reports use a strict Content-Security-Policy.

Full policy: [docs/COMPLIANCE.md](docs/COMPLIANCE.md).

## Limitations

- **Free tiers change often.** Limits and model line-ups move monthly. `resurge doctor` checks what's available,
  the router adapts, and [`config/models.yaml`](config/models.yaml) is the single place to edit.
- **Data use.** Some free tiers may train on prompts. Keep confidential strategy out of briefs, or use `--private`
  or `--local`.
- **Public web only.** Logged-in, paywalled and "no automated access" sites are never fetched, so some facts will be
  missing. Optional official search keys improve coverage.
- **"Unknown" isn't "no".** The feature matrix keeps *unknown* when sources are silent; check coverage and confidence
  before drawing conclusions.
- **Verification is strong, not perfect.** Two models can still agree on a misreading. Confirm decision-critical
  numbers, such as prices and funding, on the linked official page.
- **Local models extract less.** A 7B local model works, but finds fewer facts than the free cloud tiers.
- **Investor data is not advice, and not complete.** Wikidata can lag behind renames, new listings and results,
  and official figures cover only companies that file with the SEC or an EU/UK regulator. Check a ticker on the exchange before you trade.

## Project layout

```
config/            models, quotas and role routing (models.yaml); sites never fetched (compliance.yaml)
src/resurge/
  agents/          the org chart and one module per department
  pipeline/        orchestrator, the LangGraph step graph (saved after each step) and the shared run context
  llm/             model registry, rate limiter, gateway (routing, failover, JSON repair)
  tools/           search backends, polite fetcher, compliance, safe HTTP, MCP client
  outputs/         the report page, chat page, PDF, slides, charts, JSON
  rag/             chat over a run: chunking, local embeddings, Qdrant, cited answers
  web/             the hosted web app
  security.py, input_guard.py, guardrails.py   web-content screening and guardrails
frontend/          the website (React + Next.js, exported as static files)
tests/             offline unit and end-to-end tests, plus optional live tests
docs/              how it works, deployment, chat, compliance, research
```

## Development

```bash
pip install -e ".[web,rag,dev]"
python -m pytest -q                                # offline tests: engine, tools, outputs, pipeline, web API
cd frontend && npm run build                       # type-checks and builds the website
RESURGE_LIVE_TESTS=1 python -m pytest -q -m live   # live checks against the free search backends
```

## Documentation

| Document | Covers |
|---|---|
| [How it works](docs/HOW_IT_WORKS.md) | Architecture, the 12 stages, model routing, agents, validation, guardrails, self-improvement |
| [Deployment](docs/DEPLOY.md) | Hosting the web app with Docker and HTTPS |
| [Chat (RAG)](docs/RAG.md) | How questions are answered from a run's verified facts |
| [Compliance](docs/COMPLIANCE.md) | Crawling, data protection and prompt-injection policy |
| [Research](docs/RESEARCH.md) | The provider and search research behind the design, with sources |
