"""Resurge command line.

    resurge doctor                    # check providers, keys, models, search backends
    resurge run "Notion" -c "Coda,ClickUp"
    resurge serve                     # the web app (the Docker image starts this)
    resurge admin EMAIL               # create the admin account (on the server)
    resurge sample [RUN_ID]           # choose the sample report shown before sign-up

Everything else (resume, publish, chat, runs, sharing) is done in the web app.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import typer
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from .config import load_settings
from .events import (
    ANALYSIS,
    LEARNING,
    OPS,
    REPORTING,
    RESEARCH,
    RISKS,
    SCOPING,
    Event,
)
from .pipeline.context import CompanyUnclear
from .schemas import ResearchBrief

app = typer.Typer(help="Resurge - a free AI company and competitor research tool.",
                  no_args_is_help=True, add_completion=False, rich_markup_mode="rich")
console = Console()

STAGE_STYLE = {SCOPING: "bold magenta", RESEARCH: "blue", ANALYSIS: "yellow", RISKS: "red",
              REPORTING: "bright_magenta", LEARNING: "bright_cyan", OPS: "dim"}
KIND_ICON = {"start": ">", "done": "✓", "warn": "!", "error": "✗", "review": "*", "handoff": ">>", "stage": "▶",
             "info": "-", "llm": "~"}


def _settings(private: bool = False, providers: str = "", no_cache: bool = False):
    s = load_settings()
    if private:
        s.private_mode = True
    if providers:
        s.providers_allow = [p.strip() for p in providers.split(",") if p.strip()]
    if no_cache:
        s.use_cache = False
    return s


def _printer(verbose: bool):
    def on_event(e: Event) -> None:
        if e.kind == "llm" and not verbose:
            return
        style = STAGE_STYLE.get(e.stage, "white")
        icon = KIND_ICON.get(e.kind, "-")
        ts = time.strftime("%H:%M:%S", time.localtime(e.ts))
        model = f" [dim]({e.data['model']})[/dim]" if e.data.get("model") else ""
        msg = e.message.replace("[", "\\[")
        if e.kind == "stage":
            console.rule(f"[bold]{msg}[/bold] [dim]{e.stage}[/dim]", style=style)
            return
        level = {"warn": "yellow", "error": "bold red"}.get(e.kind, "")
        body = f"[{level}]{msg}[/{level}]" if level else msg
        console.print(f"[dim]{ts}[/dim] [{style}]{icon} {e.agent}[/{style}] {body}{model}")
    return on_event


def _keep_awake() -> bool:
    from .system import keep_awake

    return keep_awake(tie_to_process=True) is not None




def _split(x: str) -> list[str]:
    """Comma-separated list; use ';' instead when names contain commas ("Acme, Inc.;Beta Corp")."""
    sep = ";" if ";" in (x or "") else ","
    return [p.strip() for p in (x or "").split(sep) if p.strip()]


# --------------------------------------------------------------------------- #
@app.command()
def run(
    target: str = typer.Argument("", help="Company, product or market to research for (e.g. 'Notion')"),
    brief_file: Path | None = typer.Option(None, "--brief", help="YAML brief (see examples/briefs); CLI flags override"),
    competitors: str = typer.Option("", "--competitors", "-c", help="Comma-separated competitors (else auto-discovered)"),
    url: str | None = typer.Option(None, help="Target's website"),
    industry: str | None = typer.Option(None, help="Industry / category"),
    region: str = typer.Option("global", help="Market region"),
    focus: str = typer.Option("", help="Comma-separated focus areas, e.g. 'pricing,AI features'"),
    question: list[str] = typer.Option([], "--question", "-q", help="Custom client question (repeatable)"),
    max_competitors: int = typer.Option(4, "--max", "-n", help="Max competitors to auto-discover"),
    audience: str = typer.Option("executive team", help="Who reads the deliverables"),
    out: Path | None = typer.Option(None, help="Output directory (default reports/<run_id>)"),
    formats: str = typer.Option("", help="Subset: charts,html,ask,pdf,pptx,json (default all)"),
    private: bool = typer.Option(False, help="Exclude providers whose free tier may train on prompts"),
    providers: str = typer.Option("", help="Restrict to providers, e.g. 'groq,gemini'"),
    no_cache: bool = typer.Option(False, help="Bypass caches"),
    reuse_days: float = typer.Option(3.0, help="Reuse verified KB facts younger than N days (0 = off)"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show every LLM call"),
    keep_awake: bool = typer.Option(True, help="macOS: stop idle sleep from stalling the run (caffeinate)"),
):
    """Run a full research engagement."""
    from .pipeline.orchestrator import ResurgeCompany, new_run_id

    s = _settings(private, providers, no_cache)
    data: dict = {}
    if brief_file:
        import yaml

        data = yaml.safe_load(brief_file.read_text()) or {}
    cli = {"target": target or None, "target_url": url, "industry": industry,
           "region": region if region != "global" else None, "competitors": _split(competitors) or None,
           "max_competitors": max_competitors if max_competitors != 4 else None, "focus_areas": _split(focus) or None,
           "questions": list(question) or None,
           "audience": audience if audience != "executive team" else None}
    data.update({k: v for k, v in cli.items() if v is not None})
    if not data.get("target"):
        console.print("[red]A target is required (argument or 'target:' in --brief).[/red]")
        raise typer.Exit(2)
    from .input_guard import InputRejected, website_input

    data.update(_site_target(data["target"], data.get("target_url")))
    if data.get("competitors"):  # a competitor may be a website: "clickup.com" -> ClickUp's name and address
        names, sites = [], {}
        for c in data["competitors"]:
            try:
                site = website_input(c)
            except InputRejected:
                site = None
            names.append(site[0] if site else c)
            if site:
                sites[site[0]] = site[1]
        data["competitors"], data["competitor_urls"] = names, {**sites, **(data.get("competitor_urls") or {})}
    brief = ResearchBrief.model_validate(data)
    target = brief.target
    company = ResurgeCompany(s)
    console.print(Panel.fit(f"[bold]Resurge[/bold] engagement: [cyan]{target}[/cyan]"
                            + (", [green]private[/green]" if s.private_mode else ""), border_style="magenta"))
    if keep_awake and _keep_awake():
        console.print("[dim]Keeping the Mac awake while this run is active (lid-close still sleeps).[/dim]")
    run_id = new_run_id(target)
    try:
        result = asyncio.run(company.run(brief, out_dir=out, formats=set(_split(formats)) or None,
                                         on_event=_printer(verbose), reuse_days=reuse_days, run_id=run_id))
    except CompanyUnclear as e:
        console.print(f"[bold yellow]More than one business is called {escape(e.name)}. Which one did you mean?"
                      "[/bold yellow]")
        for c in e.choices:
            console.print(f"  • {escape(c['name'])} ({c['website']}): {escape(c['description'])}")
        console.print("Run again with its website, for example: "
                      f"[cyan]resurge run {e.choices[0]['website'].split('//')[-1]}[/cyan]")
        raise typer.Exit(2) from None
    except RuntimeError as e:
        console.print(f"[bold red]✗ {e}[/bold red]")
        raise typer.Exit(1) from e
    except KeyboardInterrupt:
        console.print(f"[yellow]Run stopped. Continue it from its last finished step with: resurge resume {run_id}"
                      "[/yellow]")
        raise typer.Exit(130) from None
    _summary(result)


def _summary(result) -> None:
    r, m = result.report, result.report.metrics
    console.rule("[bold magenta]Deliverables")
    if r.executive_summary.headline:
        console.print(Panel(f"[bold]{r.executive_summary.headline}[/bold]\n\n{r.executive_summary.summary}",
                            title="Executive summary", border_style="magenta"))
    t = Table(title="Run scorecard", show_header=False, box=None)
    for k, v in [("Quality score", f"{m.quality_score}/100"),
                 ("Verified facts", f"{m.facts_usable}/{m.facts_total} ({m.verification_rate:.0%}), grounding {m.grounding_rate:.0%}"),
                 ("Coverage", f"{m.coverage:.0%} of competitor × dimension cells"),
                 ("QA score", f"{m.avg_qa_score}/10"),
                 ("LLM calls", f"{m.llm_calls} (+{m.cache_hits} cache hits, {m.llm_failures} failovers)"),
                 ("Tokens", f"{m.tokens_in + m.tokens_out:,}"),
                 ("Searches / pages", f"{m.searches} / {m.pages_fetched}"),
                 ("Cost", f"$0.00 (about ${m.estimated_paid_cost_usd:.2f} on a paid frontier API)"),
                 ("Duration", f"{m.duration_s:.0f}s")]:
        t.add_row(f"[dim]{k}[/dim]", v)
    console.print(t)
    a = Table(title="Artifacts", show_header=False, box=None)
    for k, v in result.artifacts.items():
        a.add_row(f"[{'red' if k.endswith('_error') else 'cyan'}]{k}[/]", str(v))
    console.print(a)
    if result.new_lessons:
        console.print("[bright_cyan]New playbook lessons:[/bright_cyan]")
        for lesson in result.new_lessons:
            console.print(f"  [dim]{lesson.id}[/dim] ({lesson.role}) {lesson.text}")
    if r.changes_since_last_run:
        console.print(f"[yellow]{len(r.changes_since_last_run)} changes since last run[/yellow] (see report)")
    page = result.artifacts.get("html")
    if page and not str(page).endswith("_error"):
        console.print(f"\n[bold]Open the report:[/bold] {Path(str(page)).resolve().as_uri()}")




def _site_target(target: str, url: str | None) -> dict:
    """A website typed as the target becomes a name plus that website, as on the web app: "https://www.fix-it.ai" ->
    "Fix-it" at https://fix-it.ai (the intake then takes the name the site itself uses)."""
    from .input_guard import InputRejected, website_input

    try:
        site = website_input(target)
    except InputRejected:
        site = None
    return {"target": site[0], "target_url": url or site[1]} if site else {"target": target, "target_url": url}


@app.command()
def doctor(ping: bool = typer.Option(False, help="Send a tiny test request to each model"),
           providers: str = ""):
    """Check API keys, live model availability, today's quota usage and search backends."""
    from .llm import Registry
    from .llm.doctor import run_doctor
    from .storage import Storage

    s = _settings(providers=providers)
    s.ensure_dirs()
    st = Storage(s.db_path)
    reg = Registry.load(s.models_file)
    rows = asyncio.run(run_doctor(reg, s, st, ping=ping))
    t = Table(title="LLM providers (free tiers)")
    for col in ("Provider", "Status", "Models", "Missing", "Trains on data", "Key env", "Get a free key"):
        t.add_column(col, overflow="fold")
    for r in rows:
        ok = str(r["status"]).startswith("ok")
        t.add_row(r["provider"], f"[{'green' if ok else 'yellow'}]{r['status']}[/]", str(r["models"]),
                  ", ".join(r["missing"]) or "-", "yes" if r["trains_on_data"] else "no", r["key_env"], r["signup"])
    console.print(t)
    for r in rows:
        if r.get("usage_today"):
            console.print(f"[dim]{r['provider']} usage today:[/dim] " + "; ".join(f"{k}: {v}" for k, v in r["usage_today"].items()))
        if r.get("ping"):
            console.print(f"[dim]{r['provider']} ping:[/dim] " + "; ".join(f"{k}: {v}" for k, v in r["ping"].items()))
    try:
        from .tools import SearchRouter
        router = SearchRouter()
        st2 = Table(title="Search & data backends")
        st2.add_column("Kind")
        st2.add_column("Available backends (priority order)")
        for kind in ("web", "news", "community", "reference", "code"):
            st2.add_row(kind, ", ".join(b.name for b in router.available_backends(kind)) or "-")
        console.print(st2)
    except Exception as e:  # noqa: BLE001
        console.print(f"[yellow]Search backends unavailable: {e}[/yellow]")
    active = [r for r in rows if str(r["status"]).startswith("ok")]
    if not active:
        console.print("[bold yellow]No LLM provider is ready.[/bold yellow] Run [cyan]resurge init[/cyan] and add at least "
                      "one free key (Groq, Gemini or OpenRouter take ~1 minute).")


@app.command()
def admin(email: str = typer.Argument(..., help="The admin's email address (also listed in RESURGE_ADMIN_EMAILS)"),
          password_stdin: bool = typer.Option(False, "--password-stdin", help="Read the password from standard input")):
    """Create the admin account for the hosted web app (or take over that inbox's account and reset its password).

    Admins are only ever made here, on the server: the web sign-up refuses addresses listed in RESURGE_ADMIN_EMAILS,
    so nobody can claim the admin address before you do. In Docker: docker compose exec resurge resurge admin EMAIL"""
    from .web.accounts import AccountError, Accounts
    from .web.hosted import HostedConfig

    s = _settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    cfg = HostedConfig()
    password = (sys.stdin.readline().rstrip("\n") if password_stdin
                else typer.prompt("Password (10+ characters)", hide_input=True, confirmation_prompt=True))
    try:
        user = Accounts(s.data_dir / "accounts.db", cfg.admin_emails).make_admin(email, password)
    except AccountError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1) from e
    if user.is_admin:
        console.print(f"[green]Admin account ready:[/green] {user.email}. Log in on the website.")
    else:
        console.print(f"[yellow]Saved {user.email}, but it is not in RESURGE_ADMIN_EMAILS yet: add it there (and "
                      "restart) to give it admin rights.[/yellow]")


@app.command()
def sample(run_id: str = typer.Argument("", help="The finished analysis to show (blank: list them)"),
           off: bool = typer.Option(False, "--off", help="Remove the public sample")):
    """Choose the public sample report: anyone can read it at /sample, without an account.

    The report page, PDF and slides are copied, so the sample stays even if that account is deleted. Pick an analysis
    you are happy for everyone to see. In Docker: docker compose exec resurge resurge sample RUN_ID"""
    from .web import sample as sample_report

    s = _settings()
    if off:
        console.print("Sample removed." if sample_report.remove(s.data_dir) else "There was no sample.")
        return
    current = sample_report.info(s.data_dir)
    if not run_id:
        console.print(f"Current sample: {current['target']} ({current['run_id']})" if current else "No sample yet.")
        runs = sorted(p.parent.name for p in Path(s.reports_dir).glob("*/report.html"))
        console.print("Finished analyses:\n  " + "\n  ".join(runs) if runs else "No finished analyses.")
        return
    run_dir = Path(s.reports_dir) / run_id
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", run_id) or not (run_dir / "report.html").is_file():
        console.print(f"[red]No finished analysis called {run_id!r}.[/red] Run `resurge sample` to list them.")
        raise typer.Exit(1)
    try:
        target = json.loads((run_dir / "report.json").read_text())["brief"]["target"]
    except (OSError, ValueError, KeyError, TypeError):
        target = run_id
    sample_report.publish(s.data_dir, run_dir, str(target)[:120], run_id)
    console.print(f"[green]The sample is now the report on {target}.[/green] Open /sample on the website.")


@app.command()
def serve(host: str = typer.Option("0.0.0.0", help="Interface to listen on"),
          port: int = typer.Option(int(os.getenv("PORT", "8000")), help="Port (the PORT env var is honoured)")):
    """Run the hosted multi-user web app: sign up, log in, type a company (for Docker and servers)."""
    try:
        import uvicorn
    except ImportError as e:
        console.print("[red]Install the web extra: pip install 'resurge[web,rag]'[/red]")
        raise typer.Exit(1) from e
    from urllib.parse import urlparse

    from .web.hosted import create_hosted_app, default_frontend_dir

    site = Path(os.getenv("RESURGE_FRONTEND_DIR") or default_frontend_dir())
    if not (site / "index.html").is_file():
        console.print(f"[yellow]The website is not built yet ({site}). Build it once: "
                      "cd frontend && npm install && npm run build[/yellow]")
    trust_proxy = os.getenv("RESURGE_TRUST_PROXY", "0").strip().lower() in ("1", "true", "yes", "caddy")
    console.print(f"[magenta]Resurge web app[/magenta]: http://{host}:{port}"
                  + (" (trusting proxy headers)" if trust_proxy else ""))
    public = os.getenv("RESURGE_PUBLIC_URL", "").strip()
    if public.startswith("http://") and urlparse(public).hostname not in ("localhost", "127.0.0.1", "::1"):
        console.print("[yellow]RESURGE_PUBLIC_URL starts with http://: passwords and session cookies would travel "
                      "unencrypted. Put HTTPS in front (Caddy) and use the https:// address.[/yellow]")
    # no "server: uvicorn" header: nothing that tells a visitor which server and version answer
    uvicorn.run(create_hosted_app(), host=host, port=port, log_level="info", proxy_headers=trust_proxy,
                forwarded_allow_ips="*" if trust_proxy else "127.0.0.1", server_header=False)

