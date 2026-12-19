# Resurge architecture

Resurge turns a company research brief into a cited competitive report. **LangGraph runs the workflow. Resurge’s own Python agents call models, use tools and check evidence.** LangChain Core enters through LangGraph’s dependency tree. The application has no direct LangChain imports. [Dependencies](../pyproject.toml) · [Lockfile](../uv.lock)

## Follow one report

1. **Submit.** The Next.js/React frontend is exported as static files and served by FastAPI. A hosted worker takes a queued request and calls `ResurgeCompany.run()`. This creates the shared `RunContext` with a model gateway, search router, page fetcher, budget, storage and event bus. The frontend polls for progress. [Hosted worker](../src/resurge/web/hosted.py) · [Orchestrator](../src/resurge/pipeline/orchestrator.py)
2. **Research.** One agent per company can request `search`, `read` and `extract`. For example, a pricing claim starts as a source passage. The extractor proposes a fact and a verbatim quote. Code checks the quote against the page, and the fact checker assesses support. Analysis uses the facts that pass the usability checks and cites their IDs. [Research tools](../src/resurge/agents/research_agent.py) · [Fact checker](../src/resurge/agents/fact_checker.py)
3. **Publish.** Analysis, risks, battlecards and the executive summary become one Pydantic `ResearchReport`. Output guardrails run before rendering. SQLite stores run records, events, facts and lessons. Generated reports live on disk. [Schemas](../src/resurge/schemas.py) · [Storage](../src/resurge/storage.py) · [Outputs](../src/resurge/outputs/)

## How LangGraph works here

`Engagement.build()` registers 12 async nodes in a `StateGraph`. The main path is **intake → competitors → plan → research → analysis/review → risks/check → summary → finish**. The `next` node runs after research, review and check. Its Python routing rule can replace a poorly documented competitor, research a gap or revise a draft while budget remains. Several agents can work inside one node. [Graph and routing rules](../src/resurge/pipeline/graph.py)

After each step, the graph saves a serializable `Snapshot` of evidence, facts, routing decisions and budget usage to `checkpoints.db`. The run ID is LangGraph’s `thread_id`. An interrupted run rebuilds its clients and resumes at the next pending node. The saver keeps the latest checkpoint and removes it on successful completion. [Checkpoint and resume implementation](../src/resurge/pipeline/graph.py)

## Model calls and tools

| Responsibility | Implementation |
|---|---|
| Agent loop | `Agent.run_agent()` executes named Python tools and feeds results into the next prompt. `Agent.ask()` calls `LLMGateway.complete_json()`, which validates structured responses with Pydantic. [Agent base](../src/resurge/agents/base.py) · [Gateway](../src/resurge/llm/gateway.py) |
| Model routing | Per-role YAML preferences select among configured Groq, Gemini and OpenRouter models. HTTPX sends chat-completion requests. The gateway handles limits and fallback. [Model configuration](../config/models.yaml) |
| Sources | Parallel Search via MCP handles web/news. GitHub, Hacker News and Wikipedia cover specialist searches. The router merges rankings and deduplicates URLs. Trafilatura extracts page text. Investor data can come from SEC EDGAR, ESEF and Wikidata. [Search router](../src/resurge/tools/search/router.py) · [Page fetcher](../src/resurge/tools/fetch.py) · [Market data](../src/resurge/tools/markets.py) |
| Delivery and optional chat | Jinja2 renders HTML, ReportLab builds PDFs, python-pptx builds slides and Matplotlib draws charts. Optional report chat combines FastEmbed embeddings, Qdrant vector search and BM25 keyword matching to retrieve passages for a cited answer. [Report builders](../src/resurge/outputs/) · [Retrieval](../src/resurge/rag/retrieve.py) |
| Hosting | Docker Compose runs the Python app under Uvicorn behind Caddy. Hosted accounts use `accounts.db`, separate from research records and graph checkpoints. [Compose setup](../docker-compose.yml) · [Accounts](../src/resurge/web/accounts.py) |
