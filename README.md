# Resurge

**Free AI company research where every finding is tied to a source and checked by a second model.**

Give Resurge a company name or website. A team of 16 roles, four of them AI agents, researches the company and its market on the public
web, verifies every claim against its source, and delivers a one-page report, a PDF, a slide deck, a chat that answers
follow-up questions from the research, and a one-page brief for the meeting you are preparing for: a stakeholder
update, a manager review, an investor conversation, a client call or a job interview. It runs entirely on free model
tiers, so a report costs $0.

```bash
resurge run "Notion" --competitors "Coda,ClickUp,Confluence"
```

![A report produced by Resurge (from `resurge demo`; every company and number is fictional)](docs/images/report.png)

## Highlights

- **Evidence, not guesses.** Every fact carries a source link and a verbatim quote. Code confirms the quote appears on
  the page, then a model from a different family re-reads the source. Claims that fail never reach the report.
- **Costs nothing to run.** Calls are routed across the free tiers of Groq, Google AI Studio, OpenRouter, Mistral,
  NVIDIA NIM, Cloudflare and Cerebras, or a local Ollama model, with quota tracking, automatic failover and caching.
- **Four agents, twelve focused roles.** 16 roles in 7 stages that run in order (Scoping, Research, Focus, Analysis, Risks &
  battlecards, Reporting, Learning); a role can run many times (one Research Agent per
  company), so a run makes about 40 to 100 AI calls. Given only a name, the **Brief Writer** searches, may search
  again or open a page, and asks which business you meant when several share the name. The **Coordinator** decides, after research, which empty
  topics matter most to the reader and sends those Research Agents back for a focused round; the **Competitor Finder** searches again before it answers, and a
  **Research Agent** per company decides what to search (web, news, community, reference or code), what to read and
  extract, and when to stop. Ten roles are one checked AI call each time they run, and two are plain code. Code sets every
  limit: agent steps, searches, pages and AI calls.
- **Built for decisions.** Pricing and cost by team size, a feature matrix, head-to-head comparisons, a positioning
  map, a risk register, sales battlecards and an action plan with first steps and owners.
- **Ready for the meeting.** Pick the meeting and get one page to walk in with: an opener, talking points, numbers
  worth quoting, the questions you will likely be asked (with answers) and claims to avoid, every line tied to a
  verified fact.
- **Not only competitors.** When nothing on the web competes with a company (a first-of-its-kind business), the
  report covers the company alone and says so, instead of inventing rivals.
- **Ask follow-up questions.** Each finished report becomes a chat that answers only from its verified facts, with
  citations, and says so when the research doesn't cover a question.
- **Polite and safe by design.** robots.txt and site terms are always honoured, web text is screened for prompt
  injection, and requests and answers pass layered guardrails.
- **Survives restarts.** The stages run as a LangGraph graph that saves its progress after every step, so a run
  interrupted by a crash or reboot continues where it stopped instead of starting over.
- **Improves with every run.** Validated outcomes update model rankings, source reliability, search strategy and
  per-step lessons.

## Quick start

Requires Python 3.11+. Node 20.9+ is needed only to build the website.

```bash
git clone https://github.com/LakshayJ17/resurge.git && cd resurge
python -m venv .venv && source .venv/bin/activate
pip install -e ".[web,rag]"

resurge init                        # creates .env and lists where to get free API keys
resurge doctor                      # checks your keys and search backends
resurge demo                        # sample deliverables with fictional data, no keys needed
resurge run "Linear"                # competitors are found automatically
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

1. **Brief and competitive set.** The Brief Writer turns the request into a brief. A website you give decides
   which business it is: its homepage (including how the site describes itself) is read first, the name it uses for
   itself replaces a name guessed from the address, and results about namesakes are dropped. The Competitor Finder finds
   the main competitors, or resolves the websites of the ones you name; if there are none, the report covers the
   company alone.
2. **Research.** One Research Agent per company works from a to-do list of topics with suggested searches: it
   searches, reads the results it picks (fetched politely), asks the Fact Extractor for facts with a verbatim quote
   from the source, sees what is verified, and chases the empty topics until done. A competitor with almost no public
   information is replaced. Then the Coordinator picks the empty topics that matter most to the reader (your
   questions and focus areas count) and sends those Research Agents back with a focus.
3. **Verification.** The Security Screener removes hidden instructions from every page, the Rule Checker (code) rejects
   any quote that isn't on the page, and a Fact Checker from a different model family
   re-reads the source, and each surviving fact gets a confidence score.
4. **Analysis.** The Company Profiler builds one profile per company; the Strategy Analyst builds the feature matrix,
   head-to-head comparisons and an action plan, from verified facts only. The Reviewer scores the work; a draft it
   marks "revise" gets one rewrite.
5. **Delivery.** The Risk Analyst writes the risk register. The Battlecard Writer turns the head-to-head into sales
   battlecards (it reuses who wins where instead of writing it a second time, and adds objections, landmine questions
   and a pricing talk track). The Reviewer checks the risks and battlecards too (weak ones go back
   once). The Summary Writer writes the executive summary, and the Publisher builds every format and
   indexes the run for chat.
6. **Learning.** The Run Reviewer turns this run's failures into lessons and updates model and source reputations.
7. **Your feedback.** On the website you can rate each report (thumbs up or down, with reasons). Before your next
   analysis the Brief Writer turns your own ratings into a few preferences for the writers, such as
   "more pricing detail" or "shorter". They change emphasis and length only, never the facts or the checks.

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

### Hosted web app

![The Resurge website: landing page](docs/images/website.png)

`resurge serve` runs a public website: a landing page that explains Resurge, and the app behind it. People create an
account, type a company or its website, follow the analysis live (each step, pages read, facts verified and the
activity of each step) and then open the report, PDF, slides and Ask page. From a finished report they can:

- write a **meeting brief** for the meeting they pick (saved with the report),
- make a **share link**, a private read-only link they can turn off at any time,
- **refresh** it: research the company again and see **what changed** since their last report,
- **delete** it, with its report, chat and files.

A queued or running analysis can be **stopped**: it is cancelled and erased, with nothing kept that names the company
or links it to the person. Your API keys stay on the server, protected by daily limits per account, per network and
site-wide, a run queue, login throttling and guardrails.

To build the website once: `cd frontend && npm install && npm run build`. It ships as a Docker image with automatic
HTTPS through Caddy. On a fresh Ubuntu 24.04 server: run
[`deploy/setup-server.sh`](deploy/setup-server.sh), put your keys and `DOMAIN`, `RESURGE_PUBLIC_URL`,
`RESURGE_CONTACT` and `RESURGE_ADMIN_EMAILS` in `~/resurge/.env` (see [`.env.example`](.env.example)), then
`docker compose --profile caddy up -d` and `docker compose exec resurge resurge admin you@example.com`.

### Command reference

```
resurge run TARGET [-c a,b] [--focus pricing,AI] [-q "question"] [--local] [--private]
                   [--providers groq,gemini] [--reuse-days 3] [-v]
                                         # TARGET: a name, or a website such as fix-it.ai
resurge discover TARGET                  # competitive set only
resurge resume RUN_ID                    # continue a stopped run from its last finished step
resurge chat [RUN_ID]                    # ask questions about a run
resurge publish RUN_ID [--formats pdf]
resurge doctor [--ping]                  # keys, live models, quota used today, search backends
resurge models [--role fact_checker]
resurge org | runs | learn | kb "pricing"
resurge index [RUN_ID]                   # (re)build the chat index
resurge purge [--knowledge --learning --history --reports]   # data retention
resurge serve | init | demo | admin EMAIL | sample [RUN_ID]
```

## Trust and safety

- **Lawful, polite crawling.** An honest bot identity, robots.txt always on, `Crawl-delay`, one request at a time per
  site, `Retry-After` back-off and a circuit breaker. Refusals are final: no proxies, CAPTCHA solving, logins or
  paywall bypass. Sites whose terms forbid scraping contribute search snippets only.
- **Prompt-injection defence.** Hidden text is stripped, instruction-like text is quarantined, evidence is fenced
  with a random marker a web page can't predict, and the agents' only tools are search and read, run by code that keeps robots.txt, site terms, screening and
  budgets, so a hostile page can at most waste a few of their steps.
- **Guardrails.** Requests and chat questions pass rules, Llama Prompt Guard 2 and a policy model with a written
  acceptable-use policy. Answers and reports are checked for prompt leaks, API keys and personal data.
- **Privacy.** Email addresses and phone numbers are redacted before storage or model calls; `resurge purge` handles
  retention. Reports use a strict Content-Security-Policy. Deleting an analysis or an account removes the reports,
  chat and files; stopping a running analysis erases it. Share links are unguessable, not indexed and can be turned
  off.

## Limitations

- **Free tiers change often.** Limits and model line-ups move monthly. `resurge doctor` checks what's available,
  the router adapts, and [`config/models.yaml`](config/models.yaml) is the single place to edit.
- **Data use.** Some free tiers may train on prompts. Keep confidential strategy out of briefs, or use `--private`
  or `--local`.
- **Public web only.** Logged-in, paywalled and "no automated access" sites are never fetched, so some facts will be
  missing.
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
  agents/          one file per role (all 16 listed in org.py), plus shared helpers in base.py
  pipeline/        orchestrator, the LangGraph step graph (saved after each step) and the shared run context
  llm/             model registry, rate limiter, gateway (routing, failover, JSON repair)
  tools/           search backends, polite fetcher, compliance, safe HTTP, MCP client
  outputs/         the report page, chat page, PDF, slides, charts, JSON
  rag/             chat over a run: chunking, local embeddings, Qdrant, cited answers
  web/             the hosted web app
  security.py, input_guard.py, guardrails.py   web-content screening and guardrails
frontend/          the website (React + Next.js, exported as static files)
tests/             offline unit and end-to-end tests, plus optional live tests
deploy/            server setup, Caddy, automatic deploys, nightly backups
```

## Development

```bash
pip install -e ".[web,rag,dev]"
python -m pytest -q                                # offline tests: engine, tools, outputs, pipeline, web API
cd frontend && npm run build                       # type-checks and builds the website
RESURGE_LIVE_TESTS=1 python -m pytest -q -m live   # live checks against the free search backends
```
