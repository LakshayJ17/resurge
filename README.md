# Resurge

**Free AI company research where every finding is tied to a source and checked by a second model.**

Give Resurge a company name or website. A team of 13 roles, three of them AI agents, researches the company and its market on the public
web, verifies every claim against its source, and delivers a one-page report, a PDF, a slide deck, a chat that answers
follow-up questions from the research, and a one-page brief for the meeting you are preparing for: a stakeholder
update, a manager review, an investor conversation, a client call or a job interview. It runs entirely on free model
tiers, so a report costs $0.

For example, enter **Notion** in your workspace and add **Coda, ClickUp, Confluence** under **Research options**.

![A report produced by Resurge (a sample; every company and number is fictional)](docs/images/report.png)

## Highlights

- **Evidence, not guesses.** Every fact carries a source link and a verbatim quote. Code confirms the quote appears on
  the page, then a model from a different family re-reads the source. Claims that fail never reach the report.
- **Costs nothing to run.** Calls are routed across the free tiers of Groq, Google AI Studio (Gemini) and OpenRouter,
  with quota tracking, automatic failover and caching.
- **Three agents, ten focused roles.** 13 roles in 6 stages that run in order (Scoping, Research, Analysis, Risks &
  battlecards, Reporting, Learning); a role can run many times (one Research Agent per company), so a run makes about
  40 to 100 AI calls. An agent here is a model with tools (plain functions) and a step limit, all sharing one loop:
  the **Brief Writer** (given only a name) searches and opens pages until it knows which business you mean, or asks;
  the **Competitor Finder** searches until it can name the rivals; a **Research Agent** per company searches (web,
  news, community, reference or code), reads, extracts facts and decides when to stop. Ten roles are one checked AI
  call each time they run. Plain code does the rest (known facts, the plan, the code checks, the gap rule and the report build) and is not counted as a role. Code sets every limit and makes every routing decision, including
  which unresolved questions have a fresh search worth a second, focused round.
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
pip install -e ".[rag]"

cp .env.example .env                # set an API key, RESURGE_OWNER_EMAIL and RESURGE_OWNER_SETUP_TOKEN
(cd frontend && npm ci && npm run build)
python -m resurge.web.server
```

Open **http://127.0.0.1:8000/setup**, enter your one-time token, and choose your password. Log in with your configured owner email to open **/admin**. Visitors can sign up for regular accounts.

**API keys.** One free key is enough to start: Groq, Gemini (Google AI Studio) or OpenRouter. All three add
capacity and model variety, which strengthens cross-model checking.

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
   the main competitors and names the specific product when one offering competes. It resolves the websites of the ones you name; if there are none, the report covers the
   company alone.
2. **Research.** One Research Agent per company works from a to-do list of topics with suggested searches: it
   searches, reads the results it picks (fetched politely), asks the Fact Extractor for facts with a verbatim quote
   from the source, sees what is verified, and chases the empty topics until done. A competitor with almost no public
   information may be replaced. A focused round requires a planned question, a missing detail, an untried query,
   and enough budget. The router prioritizes your questions, then focus areas and core topics.
3. **Verification.** The Security Screener removes hidden instructions from every page, code checks reject
   any quote that isn't on the page, and a Fact Checker from a different model family
   re-reads the source, and each surviving fact gets a confidence score.
4. **Analysis.** The Company Profiler builds one profile per company; the Strategy Analyst builds the feature matrix,
   head-to-head comparisons and an action plan, from verified facts only. The Reviewer scores the work; a draft it
   marks "revise" gets one rewrite.
5. **Delivery.** The Risk Analyst writes the risk register. The Battlecard Writer turns the head-to-head into sales
   battlecards (it reuses who wins where instead of writing it a second time, and adds objections, landmine questions
   and a pricing talk track). The Reviewer checks the risks and battlecards too (weak ones go back
   once). The Summary Writer writes the executive summary, and the report build (code) produces every format and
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

## Hosted web app

![The Resurge website: landing page](docs/images/website.png)

People create an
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
`RESURGE_CONTACT` and `RESURGE_OWNER_EMAIL` in `~/resurge/.env` (see [`.env.example`](.env.example)), then
`docker compose --profile caddy up -d`.

### Owner setup and recovery

1. Put the owner's exact email in `RESURGE_OWNER_EMAIL`. Set `RESURGE_OWNER_SETUP_TOKEN` to a fresh random secret, for example 64 hex characters generated by a password manager.
2. Restart the local server, or recreate the Compose container with `docker compose --profile caddy up -d`. Open `/setup` on the site, enter the token, and choose a password.
3. Log in and open `/admin`. Under **Analyses**, select a finished report to publish or remove the public sample. Under **AI models**, run provider and search diagnostics.

Each successful setup consumes its token. Remove it from deployment configuration afterwards. To recover your owner account, repeat with a new random token. Recovery revokes the account's existing sessions.

Research settings such as private mode (`RESURGE_PRIVATE=1`), provider selection (`RESURGE_PROVIDERS`) and caching (`RESURGE_CACHE`) are deployment settings. Browser users enter their research brief on the dashboard and download the generated files from the analysis page.

## Trust and safety

- **Lawful, polite crawling.** An honest bot identity, robots.txt always on, `Crawl-delay`, one request at a time per
  site, `Retry-After` back-off and a circuit breaker. Refusals are final: no proxies, CAPTCHA solving, logins or
  paywall bypass. Sites whose terms forbid scraping contribute search snippets only.
- **Prompt-injection defence.** Hidden text is stripped, instruction-like text is quarantined, evidence is fenced
  with a random marker a web page can't predict, and the agents' only tools are search and read, run by code that keeps robots.txt, site terms, screening and
  budgets, so a hostile page can at most waste a few of their steps.
- **Guardrails.** Requests and chat questions pass rules, Llama Prompt Guard 2 and a policy model with a written
  acceptable-use policy. Answers and reports are checked for prompt leaks, API keys and personal data.
- **Privacy.** Email addresses and phone numbers are redacted before storage or model calls; caches expire by themselves.
  Reports use a strict Content-Security-Policy. Deleting an analysis or an account removes the reports,
  chat and files; stopping a running analysis erases it. Share links are unguessable, not indexed and can be turned
  off.

## Limitations

- **Free tiers change often.** Limits and model line-ups move monthly. The admin dashboard checks what's available,
  the router adapts, and [`config/models.yaml`](config/models.yaml) is the single place to edit.
- **Data use.** Some free tiers may train on prompts. Keep confidential strategy out of briefs, or enable `RESURGE_PRIVATE=1`.
- **Public web only.** Logged-in, paywalled and "no automated access" sites are never fetched, so some facts will be
  missing.
- **"Unknown" isn't "no".** The feature matrix keeps *unknown* when sources are silent; check coverage and confidence
  before drawing conclusions.
- **Verification is strong, not perfect.** Two models can still agree on a misreading. Confirm decision-critical
  numbers, such as prices and funding, on the linked official page.
- **Investor data is not advice, and not complete.** Wikidata can lag behind renames, new listings and results,
  and official figures cover only companies that file with the SEC or an EU/UK regulator. Check a ticker on the exchange before you trade.

## Project layout

```
config/            models, quotas and role routing (models.yaml); sites never fetched (compliance.yaml)
src/resurge/
  agents/          one file per role (all 15 listed in org.py), plus shared helpers and the agent loop in base.py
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
pip install -e ".[rag,dev]"
python -m pytest -q                                # offline tests: engine, tools, outputs, pipeline, web API
cd frontend && npm run build                       # type-checks and builds the website
RESURGE_LIVE_TESTS=1 python -m pytest -q -m live   # live checks against the free search backends
```
