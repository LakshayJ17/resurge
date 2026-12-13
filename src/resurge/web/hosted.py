"""Hosted multi-user web app: sign up, log in, type a company (or its website), get a report.

The browser app is a Next.js static export (``frontend/``) served by this process from the same origin, so the
session cookie, the Origin checks and the Content-Security-Policy cover it. Everything else is JSON under /api.

Pages (static, rendered in the browser)       API (same origin, session cookie, JSON)
  /            what Resurge is, how it works    GET  /api/session                  who is logged in, limits, options
  /signup      create an account                POST /api/signup  /api/login  /api/logout
  /login       log in                           POST /api/account/password | logout-everywhere | delete
  /dashboard   new analysis, your analyses      GET  /api/analyses                 your analyses
  /analysis    progress, then the report        POST /api/analyses                 queue an analysis
  /account     password, sessions, delete       GET  /api/analyses/{id}            progress, summary, downloads
  /admin       usage, accounts, events          GET  /api/admin   POST /api/admin/users/{id}/{action}
  /privacy     what is stored                   GET  /api/runs/{id}/chat/status   POST /api/runs/{id}/chat
  /sample      a public sample report           GET  /a/{id}/{path}                report files (owner or admin only)
                                                GET  /healthz                      liveness (and backup age) for the host

Open sign-up shares one set of free API keys between everyone, so the app enforces daily analysis limits per
account, per IP and site-wide, a bounded queue with a fixed number of concurrent runs, and a daily chat limit.

Log-in security: scrypt hashes, lockouts with growing delays (persisted), per-network throttling,
identical responses and timing for unknown accounts, optional breached-password check (k-anonymity, the password
never leaves the server), session rotation on log-in, 3-day idle and 14-day absolute session expiry, ``__Host-``
cookies over HTTPS, "log out everywhere", password change revoking every session, Origin checks on every POST,
a honeypot and a proof-of-work bot check on sign-up, and an audit log.

Prompt-injection safety for user input: company names, competitors and questions are length- and shape-checked and
scanned (resurge.security) before they reach any model, and questions are passed to agents as a fenced DATA block.
A web address typed as the company keeps only its host name. Chat questions and the client-supplied chat history are
scanned too; instruction-like input is refused without a model call, and answers stay grounded in cited research.

Guardrails (resurge.guardrails): after the cheap checks and limits, each research request and chat question is
classified by Llama Prompt Guard 2 (jailbreak/injection) and gpt-oss-safeguard-20b against Resurge's acceptable-use
policy (harmful help, espionage, private people, fake reviews). Chat answers and reports pass output checks (prompt
leaks via a canary token, secrets, personal data). Accounts with ``guard_strikes`` blocked attempts in 24 hours are
paused for the rest of that window.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import shutil
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from .. import guardrails as G
from .. import meeting
from ..agents.feedback import REASONS
from ..config import load_settings
from ..budget import BudgetLimits
from ..input_guard import (
    MAX_NAMED_COMPETITORS,
    INJECTION_REPLY,
    InputRejected,
    looks_like_injection,
    parse_competitors,
    screen_brief_inputs,
    screen_chat,
    screen_feedback_comment,
    untrusted_brief,
    website_input,
)
from ..llm.registry import Registry
from ..schemas import PastFeedback, ResearchBrief, ResearchReport
from ..storage import Storage
from ..outputs.html_report import PREVIOUS_HASH, is_previous_report, upgrade_report
from . import sample as sample_report
from .accounts import (
    AccountError,
    Accounts,
    RateLimiter,
    TokenBucket,
    User,
    canonical_email,
    start_of_day,
)
from .admin_stats import PROBLEM_EVENTS, models_view, people_stats, usage_stats
from .captcha import DEFAULT_MAX_NUMBER, ProofOfWork
from .discovery import (
    INDEXNOW_KEY_PATH,
    PUBLIC_PAGES,
    SAMPLE_PAGE,
    announce,
    indexnow_key,
    llms_txt,
    robots_txt,
    sitemap_xml,
)
from .progress import PHASES, summarize, typical_seconds

log = logging.getLogger(__name__)

# Report pages are served next to the API, so they get a second CSP layer: only the scripts Resurge itself writes may
# run (the Ask page and the report's print button).


def _report_csp() -> str:
    from ..outputs.ask_page import ASK_HASH
    from ..outputs.html_report import SCRIPT_HASH

    # Keep filtering and deep links working in previously generated static reports.
    previous = PREVIOUS_HASH.decode()
    allowed = " ".join(f"'{h}'" for h in (ASK_HASH, SCRIPT_HASH, previous))
    return ("default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; connect-src 'self'; "
            f"script-src {allowed}; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


REPORT_CSP = _report_csp()
COOKIE = "resurge_session"
SECURE_COOKIE = "__Host-resurge_session"  # browsers only accept it over HTTPS, host-only, path=/
MAX_BODY = 64 * 1024
# Blocked attempts that count toward a 24-hour pause (shape mistakes such as "too many competitors" do not)
STRIKE_EVENTS = ("input_blocked", "chat_blocked", "guardrail_blocked")
BRIEFS_PER_DAY = 10  # new meeting briefs a person can have written in a day (saved ones are free to reopen)
PAUSED_MSG = ("Your account is paused for 24 hours because several requests were blocked by the safety checks. "
              "If this is a mistake, contact the site owner.")
STATUS_TEXT = {"queued": "Waiting in line", "running": "Researching", "done": "Ready", "failed": "Did not finish",
               "unclear": "Which one did you mean?"}
DOWNLOADS = {"report.pdf": "Full report (PDF)", "report.pptx": "Slide deck"}
# What a web run produces: the report page, the PDF and the slides, plus the data the app itself reads (report.json,
# the Ask page). No Markdown: nobody downloads it from the web app.
HOSTED_FORMATS = {"charts", "html", "pdf", "pptx", "json", "ask"}
NO_STORE = {"Cache-Control": "no-store"}
PICTURES = {".png", ".webp", ".avif", ".jpg", ".jpeg", ".gif", ".svg", ".ico"}
SECURITY_HEADERS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY",
                    "Cross-Origin-Opener-Policy": "same-origin",
                    # other sites may not embed this site's files (report images, PDFs, API answers)
                    "Cross-Origin-Resource-Policy": "same-origin",
                    "X-Permitted-Cross-Domain-Policies": "none",
                    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
                                          "browsing-topics=()"}
# JSON answers never need to load or run anything
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
# no request limit for the health check (the container's own probe) or content-hashed static files
UNLIMITED_PATHS = ("/healthz", "/_next/static/")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# touched by deploy/backup.sh each time a backup reaches off-site storage; /healthz reports its age
BACKUP_MARKER = ".last-backup"
# files a run folder may serve: the report page, its site, charts and the downloads (never report.json or anything
# else a run might leave there)
SERVABLE_SUFFIXES = frozenset({".html", ".pdf", ".pptx", ".png", ".md"})
_TRUSTED_PROXY_VALUES = ("1", "true", "yes", "caddy")


def _network(ip: str) -> str:
    """The unit every per-visitor limit counts: an IPv4 address, or the /64 an IPv6 address belongs to (one home line
    or server gets a whole /64, so counting single IPv6 addresses would give it endless fresh limits)."""
    try:
        addr = ipaddress.ip_address(ip.strip("[]"))
    except ValueError:
        return ip[:64]
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def _origin_of(url: str) -> str:
    """``scheme://host[:port]`` (lower case) of a URL, or "" when it has no scheme or host (e.g. ``Origin: null``)."""
    try:
        parts = urlparse(url.strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    return f"{parts.scheme}://{parts.netloc.lower()}"


def _is_admin_page(path: str) -> bool:
    """The exported admin page in any of its forms: /admin, /admin.html, /admin.txt, /admin/... (case-insensitive,
    like macOS's file system)."""
    first = path.strip("/").split("/", 1)[0].lower()
    return first.split(".", 1)[0] == "admin"


def _hostname(host_header: str) -> str:
    """The name part of a Host header (no port, no IPv6 brackets), lower case."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host[1:host.find("]")] if "]" in host else ""
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class BodyLimit:
    """Refuses request bodies over ``max_bytes`` while they stream in. A Content-Length check alone misses chunked
    uploads, which the framework would otherwise read (and parse) in full before any handler ran."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body = message.get("body", b"")
            size += len(body)
            if size > self.max_bytes:
                resp = JSONResponse({"detail": "Request too large."}, status_code=413,
                                    headers={**SECURITY_HEADERS, **NO_STORE, "Connection": "close"})
                return await resp(scope, receive, send)
            chunks.append(body)
            if not message.get("more_body", False):
                break
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_set(name: str) -> set[str]:
    return {e.strip().lower() for e in os.getenv(name, "").split(",") if e.strip()}


@dataclass
class HostedConfig:
    signup_open: bool = field(default_factory=lambda: os.getenv("RESURGE_SIGNUP_OPEN", "1") != "0")
    owner_email: str = field(default_factory=lambda: os.getenv("RESURGE_OWNER_EMAIL", ""))
    runs_per_user_day: int = field(default_factory=lambda: _env_int("RESURGE_RUNS_PER_USER_DAY", 2))
    runs_per_ip_day: int = field(default_factory=lambda: _env_int("RESURGE_RUNS_PER_IP_DAY", 4))
    runs_total_day: int = field(default_factory=lambda: _env_int("RESURGE_RUNS_PER_DAY", 20))
    max_concurrent: int = field(default_factory=lambda: max(1, _env_int("RESURGE_MAX_CONCURRENT_RUNS", 1)))
    max_queue: int = field(default_factory=lambda: _env_int("RESURGE_MAX_QUEUE", 15))
    chat_per_user_day: int = field(default_factory=lambda: _env_int("RESURGE_CHAT_PER_USER_DAY", 40))
    # self-hosted proof-of-work bot check on sign-up and log-in (resurge.web.captcha); RESURGE_CAPTCHA=off disables it
    captcha: bool = field(default_factory=lambda: os.getenv("RESURGE_CAPTCHA", "on").strip().lower()
                          not in ("0", "off", "false", "no"))
    captcha_max_number: int = field(default_factory=lambda: _env_int("RESURGE_CAPTCHA_MAX", DEFAULT_MAX_NUMBER))
    # general request limit per network on everything but static files: a burst, then a steady rate per second
    request_burst: int = field(default_factory=lambda: _env_int("RESURGE_REQUEST_BURST", 120))
    request_rate: float = field(default_factory=lambda: float(os.getenv("RESURGE_REQUEST_RATE", "2") or 2))
    public_url: str = field(default_factory=lambda: os.getenv("RESURGE_PUBLIC_URL", "").strip().rstrip("/"))
    # behind Caddy (or any proxy that appends the visitor's address to X-Forwarded-For): "1"
    trust_proxy: bool = field(default_factory=lambda: os.getenv("RESURGE_TRUST_PROXY", "0").strip().lower()
                              in _TRUSTED_PROXY_VALUES)
    # extra Host names the server answers to (besides localhost and the RESURGE_PUBLIC_URL host), e.g. a LAN address
    allowed_hosts: set[str] = field(default_factory=lambda: _env_set("RESURGE_ALLOWED_HOSTS"))
    private_mode: bool = field(default_factory=lambda: os.getenv("RESURGE_PRIVATE", "0") == "1")
    pwned_check: bool = field(default_factory=lambda: os.getenv("RESURGE_PWNED_CHECK", "1") != "0")
    guard_strikes: int = field(default_factory=lambda: _env_int("RESURGE_GUARD_STRIKES", 5))
    # the built Next.js site (frontend/out); empty = the repository's frontend/out
    frontend_dir: str = field(default_factory=lambda: os.getenv("RESURGE_FRONTEND_DIR", "").strip())
    # extra origins allowed to POST, for the Next.js dev server only (e.g. http://localhost:3000)
    extra_origins: set[str] = field(default_factory=lambda: _env_set("RESURGE_ALLOWED_ORIGINS"))


def _sha(script: str | bytes) -> str:
    data = script.encode() if isinstance(script, str) else script
    return "sha256-" + base64.b64encode(hashlib.sha256(data).digest()).decode()


async def pwned_count(password: str, timeout: float = 3.0) -> int:
    """Times the password appears in known breaches (Have I Been Pwned, k-anonymity: only the first 5 hex chars of its
    SHA-1 leave the server). Fails open (0) when the service is unreachable."""
    digest = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()  # noqa: S324 - required by the API
    prefix, suffix = digest[:5], digest[5:]
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.get(f"https://api.pwnedpasswords.com/range/{prefix}", headers={"Add-Padding": "true",
                                                                                         "User-Agent": "Resurge"})
        if r.status_code != 200:
            return 0
        for line in r.text.splitlines():
            h, _, n = line.partition(":")
            if h.strip() == suffix:
                return int(n.strip() or 0)
    except Exception:  # noqa: BLE001
        return 0
    return 0


# --------------------------------------------------------------------------- request bodies
# Generous caps (the real limits, with friendly messages, are in input_guard and accounts); the 64 KB body limit
# in the middleware applies first.
class SignupBody(BaseModel):
    email: str = Field("", max_length=320)
    password: str = Field("", max_length=1000)
    website: str = Field("", max_length=500)  # honeypot: the field is invisible to people
    captcha: str = Field("", max_length=2000)  # the solved proof-of-work puzzle (JSON)


class LoginBody(BaseModel):
    email: str = Field("", max_length=320)
    password: str = Field("", max_length=1000)
    captcha: str = Field("", max_length=2000)


class OwnerSetupBody(BaseModel):
    model_config = {"extra": "forbid"}

    password: str = Field(max_length=200)
    token: str = Field(max_length=256)


class SampleBody(BaseModel):
    run_id: str | None = Field(pattern=r"^[A-Za-z0-9_-]{1,120}$")


class PasswordBody(BaseModel):
    current: str = Field("", max_length=1000)
    new: str = Field("", max_length=1000)


class DeleteBody(BaseModel):
    password: str = Field("", max_length=1000)
    confirm: str = Field("", max_length=50)


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., max_length=4000)


class ShareRequest(BaseModel):
    on: bool = True


class BriefRequest(BaseModel):
    kind: str = Field(..., min_length=1, max_length=20)
    again: bool = False  # write it afresh instead of returning the saved one


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)
    history: list[ChatTurn] = Field(default_factory=list, max_length=8)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("question must not be empty")
        return v


class FeedbackBody(BaseModel):
    rating: int
    reasons: list[str] = Field(default_factory=list, max_length=10)
    comment: str = Field("", max_length=2000)


DISCOVERY_LIMIT = BudgetLimits().competitors


class AnalysisBody(BaseModel):
    company: str = Field("", max_length=400)
    competitors: str = Field("", max_length=1000)
    questions: str = Field("", max_length=2000)
    industry: str = Field("", max_length=100)
    audience: str = Field("executive team", max_length=100)
    max_competitors: int = Field(DISCOVERY_LIMIT, ge=1, le=DISCOVERY_LIMIT)
    region: str = Field("global", max_length=80)
    focus: str = Field("", max_length=400)


class ChooseBody(BaseModel):
    website: str = Field("", max_length=300)  # one of the offered choices, or the website the person typed


# --------------------------------------------------------------------------- static frontend
_INLINE_SCRIPT = re.compile(rb"<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script>", re.S | re.I)
# The website is built without knowing its own address (frontend/app/layout.tsx): canonical links, link previews and
# structured data use this stand-in, replaced with the real address when a page is sent.
SITE_PLACEHOLDER = b"https://site.invalid"
# never in search results: the API, reports (private to their owner) and the pages behind the log-in
# (not /admin: to anyone but an admin it must look exactly like a page that doesn't exist; admins get the header
# with the page itself)
# /s/ = reports shared by link: open to whoever has the link, but never listed by a search engine
PRIVATE_PREFIXES = ("/api", "/a/", "/s/", "/dashboard", "/account", "/analysis", "/setup", "/healthz")
# the dashboard holds every account: its data needs a password log-in from the last 12 hours, not just any session
ADMIN_FRESH_S = 12 * 3600
_STATIC_REF = re.compile(rb"/(_next/static/[^\s\"'\\)]+)")


def default_frontend_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "frontend" / "out"


class Frontend:
    """Serves the Next.js static export. Each HTML page gets a CSP that allows exactly its own inline scripts (by
    SHA-256 hash) and same-origin files, so the strict policy of the old server-rendered pages still holds."""

    def __init__(self, root: Path, origin: str = ""):
        self.root = root.resolve()
        self.origin = origin  # the public address (RESURGE_PUBLIC_URL); else taken from each request
        self._pages: dict[Path, tuple[float, str, bytes, str | None]] = {}
        self._admin_assets: tuple[float, frozenset[str]] | None = None

    @property
    def built(self) -> bool:
        return (self.root / "index.html").is_file()

    def admin_assets(self) -> frozenset[str]:
        """Built files (scripts, styles) that only the admin page loads. They hold the dashboard's code, so like the
        page itself they are served to admins only. Worked out from the build, cached until it changes."""
        marker = self.root / "admin.html"
        try:
            mtime = marker.stat().st_mtime
        except OSError:
            return frozenset()
        if self._admin_assets and self._admin_assets[0] == mtime:
            return self._admin_assets[1]
        mine: set[str] = set()
        others: set[str] = set()
        for f in self.root.rglob("*"):
            if f.suffix not in (".html", ".txt") or not f.is_file():
                continue
            refs = {m.group(1).decode(errors="ignore") for m in _STATIC_REF.finditer(f.read_bytes())}
            (mine if _is_admin_page(f.relative_to(self.root).as_posix()) else others).update(refs)
        assets = frozenset(mine - others)
        self._admin_assets = (mtime, assets)
        return assets

    def resolve(self, path: str) -> Path | None:
        path = path.strip("/")
        parts = path.split("/")
        # no "." or ".." anywhere (the server has already decoded %2e) and no empty segments in between
        if "\x00" in path or any(p in (".", "..") for p in parts) or "" in parts[:-1]:
            return None
        names = ["index.html"] if not path else [path, f"{path}.html", f"{path}/index.html"]
        for name in names:
            p = (self.root / name).resolve()
            if (p == self.root or self.root in p.parents) and p.is_file():
                return p
        return None

    def render(self, page: Path, origin: str) -> tuple[bytes, str | None]:
        """The page with its real address filled in, and (for HTML) its CSP, cached until the file changes."""
        mtime = page.stat().st_mtime
        hit = self._pages.get(page)
        if hit and hit[0] == mtime and hit[1] == origin:
            return hit[2], hit[3]
        data = page.read_bytes().replace(SITE_PLACEHOLDER, origin.encode())
        policy = self.csp(data) if page.suffix == ".html" else None
        self._pages[page] = (mtime, origin, data, policy)
        return data, policy

    @staticmethod
    def csp(data: bytes) -> str:
        hashes = sorted({_sha(m.group(1)) for m in _INLINE_SCRIPT.finditer(data) if m.group(1).strip()})
        script = ["'self'", *(f"'{h}'" for h in hashes)]
        policy = ["default-src 'self'", "img-src 'self' data:", "style-src 'self' 'unsafe-inline'", "font-src 'self'",
                  "connect-src 'self'", "form-action 'self'", "frame-ancestors 'none'", "base-uri 'none'",
                  "object-src 'none'"]
        policy.append("script-src " + " ".join(script))
        return "; ".join(policy)

    def response(self, page: Path, status_code: int = 200, origin: str = "") -> Response:
        if page.suffix in (".html", ".txt"):  # pages and their client-side navigation data carry the address
            data, policy = self.render(page, self.origin or origin)
            kind = "text/html; charset=utf-8" if page.suffix == ".html" else "text/plain; charset=utf-8"
            resp = Response(data, status_code=status_code, media_type=kind)
            if policy:
                resp.headers["Content-Security-Policy"] = policy
        else:
            resp = FileResponse(page, status_code=status_code)
        if "/_next/static/" in page.as_posix():
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"  # content-hashed file names
        elif page.suffix.lower() in PICTURES:
            resp.headers["Cache-Control"] = "public, max-age=86400"  # landing-page pictures: repeat visits load at once
            # public pictures (the link-preview image among them) may be shown by other sites; reports' own images
            # are served elsewhere (/a/...) and stay same-origin
            resp.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
        else:
            resp.headers["Cache-Control"] = "private, no-store"  # a new deploy shows up at once
        return resp

    def not_found(self, status_code: int = 404, origin: str = "") -> Response:
        page = self.resolve("404")
        if page:
            return self.response(page, status_code, origin)
        return HTMLResponse("<!doctype html><title>Not found</title><p>Not found. <a href='/'>Back to Resurge</a></p>",
                            status_code=status_code, headers={"Cache-Control": "private, no-store"})


NOT_BUILT = """<!doctype html><html lang="en"><meta charset="utf-8"><title>Resurge</title>
<body style="font:16px/1.6 system-ui;max-width:40rem;margin:4rem auto;padding:0 1rem">
<h1>The website has not been built yet</h1>
<p>Build it once, then reload this page:</p>
<pre>cd frontend
npm install
npm run build</pre>
<p>The API is running; <code>/healthz</code> reports its status.</p></body></html>"""


def create_hosted_app(config: HostedConfig | None = None, settings=None) -> FastAPI:
    settings = settings or load_settings()
    cfg = config or HostedConfig()
    if not os.getenv("RESURGE_GUARDRAILS"):
        settings.guardrails = "strict"  # strangers' requests: refuse when the policy check cannot run
    # free price feeds are licensed for personal use: on a public site (RESURGE_PUBLIC_URL set), prices only with
    # RESURGE_SHOW_PRICES=1 (a data plan that allows showing them to others); on your own computer they are on.
    # Listings, filings and financials are open data either way.
    shown = os.getenv("RESURGE_SHOW_PRICES", "").strip().lower()
    settings.show_prices = shown in ("1", "true", "yes", "on") if shown else not cfg.public_url
    settings.ensure_dirs()
    storage = Storage(settings.db_path)
    accounts = Accounts(settings.data_dir / "accounts.db", cfg.owner_email)
    limiter = RateLimiter()
    pow_check = ProofOfWork(cfg.captcha_max_number)
    requests_bucket = TokenBucket(cfg.request_burst, cfg.request_rate) if cfg.request_burst > 0 else None
    frontend = Frontend(Path(cfg.frontend_dir).expanduser() if cfg.frontend_dir else default_frontend_dir(),
                        cfg.public_url)
    queue: asyncio.Queue[str] = asyncio.Queue()
    workers: list[asyncio.Task] = []
    guard_state: dict = {"llm": None, "tried": 0.0}
    guard_lock = asyncio.Lock()
    sample_lock = asyncio.Lock()
    diagnostics_lock = asyncio.Lock()
    running: dict[str, asyncio.Task] = {}
    hashing = asyncio.Semaphore(4)  # password hashing runs in threads, at most four at once

    for url in (cfg.public_url, *cfg.extra_origins):
        if url and not _origin_of(url):
            raise ValueError(f"{url!r} must be a full address such as https://example.org (RESURGE_PUBLIC_URL / "
                             "RESURGE_ALLOWED_ORIGINS)")
    allowed_origins = {_origin_of(u) for u in (cfg.public_url, *cfg.extra_origins) if u}
    allowed_hosts = (set(LOOPBACK_HOSTS) | {_hostname(urlparse(u).netloc) for u in allowed_origins}
                     | {h.strip().lower() for h in cfg.allowed_hosts if h.strip()})

    async def hashed(fn, *args):
        """Run a password-hashing call off the event loop (scrypt takes tens of ms and would stall every request)."""
        async with hashing:
            return await run_in_threadpool(fn, *args)

    def purge_run(run_id: str) -> None:
        """Remove everything a deleted run (or a deleted account's run) left behind: report files, research records, chat
        index and saved progress."""
        row = storage.get_run(run_id)
        d = Path(row["report_dir"]).resolve() if row and row.get("report_dir") else None
        if d and Path(settings.reports_dir).resolve() in d.parents and d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
        try:
            storage.delete_run(run_id)
        except Exception as e:  # noqa: BLE001
            log.warning("could not delete records of %s: %s", run_id, type(e).__name__)
        try:
            from .. import rag

            rag.forget_run(settings, run_id)
        except Exception as e:  # noqa: BLE001
            log.warning("could not drop the chat index of %s: %s", run_id, type(e).__name__)
        try:
            from ..pipeline import graph

            asyncio.run(graph.forget(settings.data_dir / "checkpoints.db", run_id))  # a saved, unfinished run
        except Exception as e:  # noqa: BLE001
            log.warning("could not drop the saved progress of %s: %s", run_id, type(e).__name__)

    report_csp = REPORT_CSP

    # ---------------------------------------------------------------- engine
    async def worker() -> None:
        from ..pipeline.context import CompanyUnclear, NothingFound
        from ..pipeline.orchestrator import ResurgeCompany

        while True:
            run_id = await queue.get()
            try:
                job = accounts.job(run_id)
                if not job or job["status"] != "queued":
                    continue
                accounts.set_job(run_id, status="running", started_at=time.time())
                brief = ResearchBrief.model_validate_json(job["brief"])
                brief.feedback_history = past_feedback(job["user_id"], run_id)
                # "what changed" is measured against this person's own last report on the company, and a repeat
                # is researched afresh (reused facts would show no change)
                brief.compare_with = accounts.previous_run(job["user_id"], brief.target, run_id)
                # A copy of the app's own settings (not a fresh load_settings()): runs must land in the data and
                # reports folders this app serves from, and the per-run private flag must not leak into `settings`.
                s = replace(settings)
                s.private_mode = s.private_mode or cfg.private_mode
                task = asyncio.create_task(ResurgeCompany(s, storage).run(
                    brief, run_id=run_id, formats=set(HOSTED_FORMATS), **({"reuse_days": 0} if brief.compare_with else {})))
                running[run_id] = task
                try:
                    try:
                        await asyncio.wait({task})
                    except asyncio.CancelledError:  # the server is stopping
                        task.cancel()
                        raise
                    finally:
                        running.pop(run_id, None)
                    gone = (accounts.job(run_id) or {}).get("status") in (None, "cancelled")
                    if task.cancelled() or gone:  # the account was deleted while it ran
                        await asyncio.to_thread(purge_run, run_id)
                        continue
                    if task.exception() is not None:
                        raise task.exception()
                    row = storage.get_run(run_id) or {}
                    ok = row.get("status") == "done"
                    accounts.set_job(run_id, status="done" if ok else "failed", finished_at=time.time(),
                                     error=None if ok else "The research could not finish. Please try again later.")
                except asyncio.CancelledError:
                    raise
                except CompanyUnclear as e:  # the person picks the business they meant, then it starts again
                    accounts.set_job(run_id, status="unclear", finished_at=time.time(), choices=json.dumps(e.choices),
                                     error=(f"More than one business is called {e.name}. Which one did you mean?" if e.choices else
                                           f"We couldn't tell which business {e.name} is. What is its website?"))
                except Exception as e:  # noqa: BLE001 - details go to the server log, never to the user
                    log.warning("analysis %s failed: %s: %s", run_id, type(e).__name__, str(e)[:300])
                    msg = ("We couldn't find enough public information about this company to write a report. "
                           "Check the spelling, or enter its website instead." if isinstance(e, NothingFound)
                           else "No free AI model is available right now. Please try again in an hour."
                           if "provider" in str(e).lower() or "model" in str(e).lower()
                           else "The research could not finish. Please try again later.")
                    accounts.set_job(run_id, status="failed", finished_at=time.time(), error=msg)
            finally:
                queue.task_done()

    # IndexNow: only for a real public https address, and off with RESURGE_INDEXNOW=off
    indexnow = (cfg.public_url.startswith("https://")
                and os.getenv("RESURGE_INDEXNOW", "on").strip().lower() not in ("0", "off", "false", "no"))
    index_key = indexnow_key(settings.data_dir) if indexnow else ""

    async def announce_pages() -> None:
        """A minute after start (the site is reachable by then), tell IndexNow about a new website build."""
        await asyncio.sleep(60)
        home = frontend.resolve("")
        if not home:
            return
        try:
            await announce(cfg.public_url, index_key, str(int(home.stat().st_mtime)),
                           settings.data_dir / "indexnow.json", pages=public_pages())
        except Exception as e:  # noqa: BLE001 - search engines can always find the site later
            log.info("IndexNow failed: %s", type(e).__name__)

    def public_pages() -> tuple[str, ...]:
        return PUBLIC_PAGES + ((SAMPLE_PAGE,) if sample_report.info(settings.data_dir) else ())

    async def housekeeping() -> None:
        """Once a day: drop expired sessions, old security-log rows, stale failure counters and expired cache rows."""
        while True:
            await asyncio.sleep(86400)
            try:
                await run_in_threadpool(accounts.purge_expired_sessions)
                await run_in_threadpool(storage.purge_expired)  # search, page and model-answer caches past their TTL
            except Exception as e:  # noqa: BLE001 - never let cleanup stop the app
                log.warning("housekeeping failed: %s", type(e).__name__)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        accounts.purge_expired_sessions()
        for job in accounts.recover_after_restart():
            queue.put_nowait(job["run_id"])
        for _ in range(cfg.max_concurrent):
            workers.append(asyncio.create_task(worker()))
        workers.append(asyncio.create_task(housekeeping()))
        if indexnow:
            workers.append(asyncio.create_task(announce_pages()))
        if not frontend.built:
            log.warning("website not built: run `npm install && npm run build` in frontend/ (looked in %s)",
                        frontend.root)
        try:
            yield
        finally:
            for w in workers:
                w.cancel()
            if guard_state["llm"] is not None:
                await guard_state["llm"].aclose()

    app = FastAPI(title="Resurge", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.accounts, app.state.queue, app.state.config, app.state.frontend = accounts, queue, cfg, frontend
    app.state.storage = storage

    # --------------------------------------------------------------- helpers
    def client_ip(request: Request) -> str:
        """The visitor's address. Behind the trusted proxy (Caddy), only the address it appended to X-Forwarded-For
        is read: the last entry is the real one; anything before it came from the visitor and could be made up."""
        if cfg.trust_proxy:
            ip = request.headers.get("x-forwarded-for", "").split(",")[-1]
            if ip.strip():
                return _network(ip.strip())
        return _network(request.client.host if request.client else "unknown")

    def secure_cookies(request: Request) -> bool:
        return cfg.public_url.startswith("https://") or request.url.scheme == "https" or (
            cfg.trust_proxy and request.headers.get("x-forwarded-proto") == "https")

    def session_token(request: Request) -> str | None:
        # over HTTPS only the __Host- cookie counts: a plain cookie could have been planted by a sibling subdomain or
        # over plain HTTP, which would log the visitor into someone else's account
        return request.cookies.get(SECURE_COOKIE) if secure_cookies(request) else request.cookies.get(COOKIE)

    def current_user(request: Request) -> User | None:
        return accounts.session_user(session_token(request))

    def require_user(request: Request) -> User:
        user = current_user(request)
        if not user:
            raise HTTPException(401, "Please log in.")
        return user

    def own_origin(request: Request) -> str:
        scheme = request.url.scheme
        if cfg.trust_proxy and request.headers.get("x-forwarded-proto") in ("http", "https"):
            scheme = request.headers["x-forwarded-proto"]
        return _origin_of(f"{scheme}://{request.headers.get('host', '')}")

    def same_origin(request: Request) -> None:
        """Every state-changing request must come from this site (CSRF defence on top of SameSite cookies). The whole
        origin must match (scheme, host and port); with RESURGE_PUBLIC_URL set, only that origin (and the configured
        extras) is accepted, otherwise the server's own origin, whose host has already passed the Host allowlist."""
        source = _origin_of(request.headers.get("origin") or request.headers.get("referer") or "")
        if not source:
            raise HTTPException(403, "Request refused: missing origin.")
        allowed = set(allowed_origins) if cfg.public_url else {own_origin(request), *allowed_origins}
        if source not in allowed:
            raise HTTPException(403, "Request refused: it did not come from this site.")

    def owned_job(user: User, run_id: str, request: Request | None = None) -> dict:
        job = accounts.job(run_id)
        if not job or (job["user_id"] != user.id and not user.is_admin):
            raise HTTPException(404, "Not found.")
        # an admin opening someone else's analysis is logged (once an hour per analysis: a report page loads many files)
        if job["user_id"] != user.id and limiter.hit(f"audit-view:{user.id}:{run_id}", 1, 3600):
            accounts.audit("admin_viewed_analysis", user_id=user.id, email=user.email,
                           ip=client_ip(request) if request else "", detail=f"{run_id} of user {job['user_id']}")
        return job

    def reply(data: dict | None = None, status_code: int = 200) -> JSONResponse:
        return JSONResponse(data if data is not None else {"ok": True}, status_code=status_code, headers=NO_STORE)

    def fail(message: str, status_code: int = 400, **extra) -> JSONResponse:
        return JSONResponse({"detail": message, **extra}, status_code=status_code, headers=NO_STORE)

    def set_session(resp: Response, request: Request, user_id: int, password_checked_at: float | None = None) -> None:
        old = session_token(request)
        if old:  # rotate: never keep a token that existed before log-in (session fixation)
            accounts.end_session(old)
        secure = secure_cookies(request)
        token = accounts.create_session(user_id, password_checked_at)
        resp.set_cookie(SECURE_COOKIE if secure else COOKIE, token, max_age=14 * 86400,
                        httponly=True, samesite="lax", secure=secure, path="/")

    def clear_session(resp: Response) -> None:
        resp.delete_cookie(COOKIE, path="/")
        resp.delete_cookie(SECURE_COOKIE, path="/", secure=True)

    async def guard_llm():
        """Shared gateway for input guardrails, created on first use (retried every 5 minutes if no provider)."""
        if settings.guardrails == "off":
            return None
        async with guard_lock:
            if guard_state["llm"] is None and time.time() - guard_state["tried"] > 300:
                guard_state["tried"] = time.time()
                try:
                    guard_state["llm"] = await G.make_gateway(settings, "guardrails")
                except Exception as e:  # noqa: BLE001 - the rule layer still runs
                    log.warning("guardrail gateway unavailable: %s", type(e).__name__)
            return guard_state["llm"]

    def paused(user: User) -> bool:
        return (not user.is_admin and cfg.guard_strikes > 0
                and accounts.count_events(user.id, STRIKE_EVENTS, time.time() - 86400) >= cfg.guard_strikes)

    def remaining_today(user: User) -> int | None:
        if user.is_admin:
            return None  # no limit
        return max(0, cfg.runs_per_user_day - accounts.jobs_since(start_of_day(), email=user.email))

    def session_view(user: User | None) -> dict:
        conf = {"signup_open": cfg.signup_open, "captcha": cfg.captcha,
                "discovery_limit": DISCOVERY_LIMIT, "named_limit": MAX_NAMED_COMPETITORS,
                "runs_per_user_day": cfg.runs_per_user_day,
                "chat_per_user_day": cfg.chat_per_user_day, "private_mode": cfg.private_mode,
                "sample": (sample_report.info(settings.data_dir) or {}).get("target")}
        me = None
        if user:
            me = {"email": user.email, "is_admin": user.is_admin, "remaining": remaining_today(user),
                  "paused": paused(user), "admin_url": "/admin" if user.is_admin else None}
        return {"user": me, "config": conf}

    def wait_minutes(job: dict) -> int | None:
        """Rough wait before a queued run starts: what is left of the runs going now plus the usual length of each
        queued run ahead of it, shared across the workers."""
        if job["status"] != "queued":
            return None
        now, left = time.time(), 0.0
        for j in accounts.running_jobs():
            left += max(60.0, typical_seconds() - (now - (j.get("started_at") or now)))
        for j in accounts.queued_jobs():
            if j["created_at"] >= job["created_at"]:
                break
            left += typical_seconds()
        return max(1, round(left / cfg.max_concurrent / 60))

    def past_feedback(user_id: int, run_id: str = "") -> list[PastFeedback]:
        """The person's latest ratings of their other reports, for the Feedback Reader."""
        return [PastFeedback(target=f.get("target") or "", rating=f["rating"], reasons=f["reasons"],
                             comment=f.get("comment") or "")
                for f in accounts.feedback_history(user_id) if f["run_id"] != run_id]

    def status_text(job: dict) -> str:
        if job["status"] == "queued":
            pos = accounts.queue_position(job["run_id"])
            wait = wait_minutes(job)
            about = f", about {wait} min" if wait and wait > 1 else ""
            if pos <= 1:
                return "Next in line" + about
            suffix = "th" if 10 <= pos % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(pos % 10, "th")
            return f"{pos}{suffix} in line{about}"
        return STATUS_TEXT.get(job["status"], job["status"])

    def change_line(text: str) -> str:
        """A "what changed" line for the page: no fact code, and the topic in words ("recent_news" -> "Recent moves")."""
        from ..agents.org import DIMENSIONS

        text = re.sub(r"\s*\[F-[0-9a-zA-Z]+\]$", "", text)
        return re.sub(r", (\w+)\):", lambda m: f", {DIMENSIONS[m.group(1)].label.lower()}):"
                      if m.group(1) in DIMENSIONS else m.group(0), text, count=1)

    def job_view(job: dict) -> dict:
        return {"run_id": job["run_id"], "target": job["target"], "status": job["status"],
                "status_text": status_text(job), "created_at": job["created_at"],
                "started_at": job.get("started_at"), "finished_at": job.get("finished_at"),
                "error": job.get("error") if job["status"] in ("failed", "unclear") else None,
                "choices": json.loads(job.get("choices") or "[]") if job["status"] == "unclear" else [],
                "report_url": f"/a/{job['run_id']}/report.html" if job["status"] == "done" else None}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # DNS rebinding: a page on another site can point its own name at this server; refuse unknown Host names
        if _hostname(request.headers.get("host", "")) not in allowed_hosts:
            return JSONResponse({"detail": "Unknown host."}, status_code=421, headers={**SECURITY_HEADERS, **NO_STORE})
        try:
            length = int(request.headers.get("content-length") or 0)
        except ValueError:
            length = MAX_BODY + 1
        if length > MAX_BODY:
            return JSONResponse({"detail": "Request too large."}, status_code=413,
                                headers={**SECURITY_HEADERS, **NO_STORE})
        if requests_bucket is not None and not request.url.path.startswith(UNLIMITED_PATHS):
            wait = requests_bucket.take(client_ip(request))
            if wait:
                return JSONResponse({"detail": "Too many requests. Please slow down and try again shortly."},
                                    status_code=429, headers={**SECURITY_HEADERS, **NO_STORE,
                                                              "Retry-After": str(max(1, round(wait)))})
        resp = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        if request.url.path.startswith(PRIVATE_PREFIXES):
            resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
        if resp.headers.get("content-type", "").startswith("application/json"):
            resp.headers.setdefault("Content-Security-Policy", API_CSP)
        if secure_cookies(request):
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    app.add_middleware(BodyLimit, max_bytes=MAX_BODY)

    @app.exception_handler(Exception)
    async def crashed(request: Request, exc: Exception):
        log.warning("unhandled error on %s: %s", request.url.path, type(exc).__name__)
        return JSONResponse({"detail": "Something went wrong. Please try again."}, status_code=500,
                            headers={**SECURITY_HEADERS, **NO_STORE})

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith("/api/") or "application/json" in request.headers.get("accept", ""):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=NO_STORE)
        if exc.status_code == 401:  # a report link opened while logged out: log in, then come back
            path = request.url.path
            plain = path.startswith("/a/") and "//" not in path and "/." not in path and "\\" not in path
            return RedirectResponse("/login?next=" + quote(path if plain else "/dashboard", safe="/"), status_code=303)
        return frontend.not_found(exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def bad_body(request: Request, exc: RequestValidationError):
        return fail("Please check what you entered and try again.", 400)

    # ------------------------------------------------------------- session
    @app.get("/healthz")
    def healthz():
        out = {"ok": True, "queued": queue.qsize(), "website": frontend.built}
        try:  # hours since the last backup reached off-site storage (only once backups are set up)
            out["backup_age_h"] = round((time.time() - (settings.data_dir / BACKUP_MARKER).stat().st_mtime) / 3600, 1)
        except OSError:
            pass
        return out

    @app.get("/api/session")
    def get_session(request: Request):
        return reply(session_view(current_user(request)))

    @app.get("/api/challenge")
    def challenge():
        """A fresh proof-of-work puzzle for the sign-up and log-in forms (the browser solves it automatically)."""
        return reply(pow_check.issue() if cfg.captcha else {"enabled": False})

    def audit_refusal(event: str, email: str, ip: str, detail: str = "") -> None:
        """Log a refused request once per network and kind every 10 minutes: enough to see an attack, while a flood
        of refusals can't fill the security log or push real events out of the admin's view."""
        if limiter.hit(f"audit:{event}:{ip}", 1, 600):
            accounts.audit(event, email=email, ip=ip, detail=detail)

    def captcha_ok(solution: str, email: str, ip: str) -> bool:
        if not cfg.captcha or pow_check.verify(solution):
            return True
        audit_refusal("captcha_failed", canonical_email(email)[:120], ip)
        return False

    CAPTCHA_MSG = "The automatic check that you are not a bot did not finish. Please try again."

    @app.post("/api/owner/setup")
    async def owner_setup(request: Request, body: OwnerSetupBody):
        same_origin(request)
        secret = os.getenv("RESURGE_OWNER_SETUP_TOKEN", "")
        if not accounts.owner_email or len(secret) < 32:
            raise HTTPException(404, "Not found.")
        ip = client_ip(request)
        if not limiter.hit(f"owner-setup:{ip}", 8, 600):
            return fail("Too many attempts. Try again later.", 429)
        if not hmac.compare_digest(secret.encode(), body.token.encode()):
            return fail("Check the setup token.", 403)
        if cfg.pwned_check and len(body.password) >= 10 and await pwned_count(body.password) > 0:
            return fail("That password appears in a known data breach. Please choose another.")
        digest = hashlib.sha256(secret.encode()).hexdigest()
        try:
            async with hashing:
                await run_in_threadpool(accounts.set_owner_password, body.password, setup_digest=digest, ip=ip)
        except AccountError as exc:
            return fail(str(exc))
        return reply({"ok": True})

    @app.post("/api/signup")
    async def signup(request: Request, body: SignupBody):
        same_origin(request)
        ip = client_ip(request)
        if not cfg.signup_open:
            return fail("Sign-up is closed. Ask the owner of this site for an account.", 403)
        if body.website:  # honeypot: humans never see this field
            audit_refusal("signup_bot", body.email, ip, "honeypot")
            return fail("Sign-up failed. Please try again.")
        if not limiter.hit(f"signup:{ip}", 5, 3600) or accounts.signups_from_ip(ip, time.time() - 86400) >= 5:
            audit_refusal("signup_throttled", body.email, ip)
            return fail("Too many sign-ups from your network. Try tomorrow.", 429)
        if not captcha_ok(body.captcha, body.email, ip):
            return fail(CAPTCHA_MSG)
        if cfg.pwned_check and len(body.password) >= 10 and await pwned_count(body.password) > 0:
            return fail("That password has appeared in a known data breach. Please choose another.")
        try:
            user = await hashed(accounts.create_user, body.email, body.password, ip)
        except AccountError as e:
            return fail(str(e))
        resp = reply(session_view(user), 201)
        set_session(resp, request, user.id)
        return resp

    @app.post("/api/login")
    async def login(request: Request, body: LoginBody):
        same_origin(request)
        ip = client_ip(request)
        key = canonical_email(body.email)[:120]  # the same identity the account lookup uses
        if not limiter.hit(f"login-ip:{ip}", 20, 900):
            audit_refusal("login_throttled", key, ip)
            return fail("Too many attempts. Please wait a while and try again.", 429)
        if not captcha_ok(body.captcha, body.email, ip):  # before the (costly) password check
            return fail(CAPTCHA_MSG)
        checked_at = time.time()
        try:
            user = await hashed(accounts.authenticate, body.email, body.password, ip)
            resp = reply(session_view(user))
            set_session(resp, request, user.id, checked_at)
        except AccountError as e:
            return fail(str(e))
        return resp

    @app.post("/api/logout")
    async def logout(request: Request):
        same_origin(request)
        user = current_user(request)
        accounts.end_session(session_token(request))
        if user:
            accounts.audit("logout", user_id=user.id, email=user.email, ip=client_ip(request))
        resp = reply()
        clear_session(resp)
        return resp

    # --------------------------------------------------------------- account
    @app.post("/api/account/password")
    async def change_password(request: Request, body: PasswordBody):
        same_origin(request)
        user = require_user(request)
        if not limiter.hit(f"pwchange:{user.id}", 5, 900):
            return fail("Too many attempts. Wait 15 minutes.", 429)
        if cfg.pwned_check and len(body.new) >= 10 and await pwned_count(body.new) > 0:
            return fail("That password has appeared in a known data breach. Please choose another.")
        try:
            await hashed(accounts.change_password, user.id, body.current, body.new, client_ip(request))
        except AccountError as e:
            return fail(str(e))
        resp = reply({"ok": True, "message": "Password changed. You have been logged out everywhere else."})
        set_session(resp, request, user.id)  # this device stays logged in with a fresh token
        return resp

    @app.post("/api/account/logout-everywhere")
    async def logout_everywhere(request: Request):
        same_origin(request)
        user = require_user(request)
        accounts.revoke_sessions(user.id)
        accounts.audit("sessions_revoked", user_id=user.id, email=user.email, ip=client_ip(request))
        resp = reply()
        clear_session(resp)
        return resp

    @app.post("/api/account/delete")
    async def delete_account(request: Request, body: DeleteBody):
        same_origin(request)
        user = require_user(request)
        if body.confirm.strip().lower() != "delete":
            return fail("Type DELETE to confirm.")
        if not limiter.hit(f"delete:{user.id}", 5, 900):
            return fail("Too many attempts. Wait 15 minutes.", 429)
        try:
            run_ids = await hashed(accounts.delete_user, user.id, body.password, client_ip(request))
        except AccountError as e:
            return fail(str(e))
        for run_id in run_ids:  # remove the reports too: deleting an account deletes its data
            task = running.get(run_id)
            if task is not None:
                task.cancel()  # the worker removes what the run wrote once it has stopped
            else:
                await asyncio.to_thread(purge_run, run_id)
        resp = reply({"ok": True, "message": "Your account, your analyses and their reports have been deleted."})
        clear_session(resp)
        return resp

    # -------------------------------------------------------------- analyses
    @app.get("/api/analyses")
    def list_analyses(request: Request):
        user = require_user(request)
        jobs = []
        for j in accounts.jobs_for(user.id):
            view = job_view(j)
            if j["status"] == "running":  # which of the research steps it is on
                prog = summarize(storage.get_events(j["run_id"], after_id=0, limit=5000), "running")
                if prog["current"] is not None:
                    view["step"], view["steps"] = prog["current"] + 1, len(PHASES)
                    view["status_text"] = f"Step {prog['current'] + 1} of {len(PHASES)}: {PHASES[prog['current']][0]}"
            jobs.append(view)
        return reply({"jobs": jobs, "remaining": remaining_today(user)})

    @app.post("/api/analyses")
    async def new_analysis(request: Request, body: AnalysisBody):
        same_origin(request)
        user = require_user(request)
        ip = client_ip(request)
        if paused(user):
            return fail(PAUSED_MSG, 429)
        try:
            site = website_input(body.company)  # "linear.app" -> ("Linear", "https://linear.app")
            name, comps, qs = screen_brief_inputs(site[0] if site else body.company, body.competitors, body.questions)
            region = body.region.strip() or "global"
            focus = [part.strip() for part in body.focus.split(",") if part.strip()]
            if len(focus) > 8 or any(len(part) > 80 for part in focus):
                raise InputRejected("Enter up to eight focus areas of 80 characters each.")
            industry = body.industry.strip()
            audience = body.audience.strip() or "executive team"
            if any(looks_like_injection(part) for part in [region, audience, industry, *focus]):
                raise InputRejected("Use plain text for industry, audience, region and focus areas.", suspicious=True)
        except InputRejected as e:
            accounts.audit("input_blocked" if e.suspicious else "input_rejected", user_id=user.id, email=user.email,
                           ip=ip, detail=str(e)[:120])
            return fail(str(e))
        from ..pipeline.orchestrator import new_run_id

        try:
            brief = untrusted_brief(target=name, target_url=site[1] if site else None, competitors=comps,
                                    competitor_urls=parse_competitors(body.competitors)[1], questions=qs,
                                    region=region, focus_areas=focus, industry=industry or None, audience=audience,
                                    max_competitors=body.max_competitors)
        except ValueError:
            return fail("Enter the name of a company, product or market.")
        run_id = new_run_id(brief.target)
        # check every limit and hold the slot in one step, before the (slow) model checks: otherwise parallel
        # requests would all pass the checks while none of them had been counted yet
        held = accounts.reserve_job(run_id, user, brief.target, brief.model_dump(mode="json"), ip,
                                    per_user=cfg.runs_per_user_day, per_ip=cfg.runs_per_ip_day,
                                    total=cfg.runs_total_day, max_queue=cfg.max_queue)
        if isinstance(held, dict):  # double click or reload: show the analysis that is already running
            return reply({"run_id": held["run_id"], "existing": True})
        if held is not None:
            return fail({"total": "Today's free research capacity is used up. Please come back tomorrow.",
                         "user": f"You have used your {cfg.runs_per_user_day} analyses for today. More tomorrow.",
                         "ip": "Your network has reached today's analysis limit. More tomorrow.",
                         "queue": "The queue is full right now. Please try again in an hour."}[held], 429)
        # model guardrails run last, so requests refused by the cheap checks above cost no model calls
        try:
            text = G.request_text(name, comps, qs)
            if region != "global" or focus:
                text += f"\nRegion: {region}\nFocus areas: {', '.join(focus)}"
            if industry or audience != "executive team":
                text += f"\nIndustry: {industry}\nAudience: {audience}"
            verdict = await G.Guardrails(await guard_llm(), settings.guardrails).check(text)
        except BaseException:
            accounts.drop_job(run_id)
            raise
        if not verdict.allowed:
            accounts.drop_job(run_id)
            event = "guardrail_unavailable" if verdict.category == "UNAVAILABLE" else "guardrail_blocked"
            accounts.audit(event, user_id=user.id, email=user.email, ip=ip, detail=f"request {verdict.summary()}")
            return fail(verdict.message, 503 if verdict.category == "UNAVAILABLE" else 400)
        if verdict.degraded:
            accounts.audit("guardrail_degraded", user_id=user.id, email=user.email, ip=ip,
                           detail="request checked by: " + ", ".join(verdict.checked))
        if not accounts.confirm_job(run_id):  # the account was deleted meanwhile
            return fail("Please log in.", 401)
        accounts.audit("analysis_started", user_id=user.id, email=user.email, ip=ip,
                       detail=f"{run_id} {brief.target}" + (f" ({brief.target_url})" if brief.target_url else ""))
        await queue.put(run_id)
        return reply({"run_id": run_id, "existing": False}, 201)

    @app.post("/api/analyses/{run_id}/share")
    def share_analysis(request: Request, run_id: str, body: ShareRequest):
        """Turn the report's share link on or off. Anyone with the link can read the report page and download the
        PDF and slides, without an account; the chat, the brief and the rest of the account stay private."""
        same_origin(request)
        user = require_user(request)
        if not limiter.hit(f"share:{user.id}", 30, 3600):
            return fail("Too many changes in a short time. Please try again later.", 429)
        token = accounts.set_share(user.id, run_id, body.on, client_ip(request))
        if token is None:
            raise HTTPException(404, "Not found.")
        return reply({"share_url": f"/s/{token}" if token else None})

    @app.post("/api/analyses/{run_id}/refresh")
    async def refresh_analysis(request: Request, run_id: str):
        """Research the same company again, with the same competitors and questions. It is a new analysis
        (it uses one of today's), and its report says what changed since this one."""
        same_origin(request)
        user = require_user(request)
        job = accounts.job(run_id)
        if not job or job["user_id"] != user.id or job["status"] not in ("done", "failed"):
            raise HTTPException(404, "Not found.")
        old = ResearchBrief.model_validate_json(job["brief"])
        body = AnalysisBody(company=old.target_url or old.target,
                            max_competitors=min(old.max_competitors, DISCOVERY_LIMIT),
                            competitors=", ".join(old.competitor_urls.get(c, c) for c in old.competitors),
                            questions="\n".join(old.questions))
        return await new_analysis(request, body)

    @app.post("/api/analyses/{run_id}/choose")
    async def choose_company(request: Request, run_id: str, body: ChooseBody):
        """The name was unclear: start the analysis again from the website of the business the person meant, with
        the same competitors and questions. The unclear one is removed (it never counted toward the daily limit)."""
        same_origin(request)
        user = require_user(request)
        job = accounts.job(run_id)
        if not job or job["user_id"] != user.id or job["status"] != "unclear":
            raise HTTPException(404, "Not found.")
        if not website_input(body.website):
            return fail("Enter the company's website, for example acme.com.")
        old = ResearchBrief.model_validate_json(job["brief"])
        res = await new_analysis(request, AnalysisBody(company=body.website,
                                                       max_competitors=min(old.max_competitors, DISCOVERY_LIMIT),
                                                       competitors=", ".join(old.competitor_urls.get(c, c) for c in old.competitors),
                                                       questions="\n".join(old.questions)))
        if res.status_code == 201:
            accounts.forget_unclear(run_id)
            await asyncio.to_thread(purge_run, run_id)
        return res

    @app.post("/api/analyses/{run_id}/feedback")
    def give_feedback(request: Request, run_id: str, body: FeedbackBody):
        same_origin(request)
        user = require_user(request)
        job = accounts.job(run_id)
        if not job or job["user_id"] != user.id:  # only the person who ran it rates it (admins included)
            raise HTTPException(404, "Not found.")
        if job["status"] != "done":
            return fail("You can rate a report once it is ready.")
        if body.rating not in (1, -1):
            return fail("Choose thumbs up or thumbs down.")
        if not limiter.hit(f"feedback:{user.id}", 30, 3600):
            return fail("Too many ratings in a short time. Please try again later.", 429)
        reasons = [r for r in dict.fromkeys(body.reasons) if r in REASONS and REASONS[r][1] == (body.rating > 0)]
        try:
            comment = screen_feedback_comment(body.comment)
        except InputRejected as e:
            accounts.audit("input_blocked" if e.suspicious else "input_rejected", user_id=user.id, email=user.email,
                           ip=client_ip(request), detail="feedback: " + str(e)[:100])
            return fail(str(e))
        accounts.set_feedback(run_id, user.id, body.rating, reasons, comment)
        return reply({"rating": body.rating, "reasons": reasons, "comment": comment})

    @app.post("/api/analyses/{run_id}/delete")
    async def delete_analysis(request: Request, run_id: str):
        same_origin(request)
        user = require_user(request)
        if not limiter.hit(f"delete-run:{user.id}", 30, 3600):
            return fail("Too many deletions in a short time. Please try again later.", 429)
        status = accounts.delete_job(user.id, run_id, client_ip(request))
        if status is None:  # not theirs, or no such analysis: the same answer either way
            raise HTTPException(404, "Not found.")
        task = running.get(run_id)
        if task is not None:
            task.cancel()  # the worker removes what the run wrote once it has stopped
        else:
            await asyncio.to_thread(purge_run, run_id)
        return reply({"ok": True})

    @app.post("/api/analyses/{run_id}/stop")
    async def stop_analysis(request: Request, run_id: str):
        """Stop a queued or running analysis and erase it: nothing of it is kept for the person or in the records."""
        same_origin(request)
        user = require_user(request)
        if not limiter.hit(f"delete-run:{user.id}", 30, 3600):
            return fail("Too many requests in a short time. Please try again later.", 429)
        if accounts.stop_job(user.id, run_id, client_ip(request)) is None:
            raise HTTPException(404, "Not found.")  # not theirs, no such analysis, or it has already finished
        task = running.get(run_id)
        if task is not None:
            task.cancel()  # the worker removes what the run wrote once it has stopped
        else:  # queued: the worker skips it; nothing was written, but clear any trace all the same
            await asyncio.to_thread(purge_run, run_id)
        return reply({"ok": True})

    @app.get("/api/analyses/{run_id}")
    def analysis(request: Request, run_id: str):
        user = require_user(request)
        job = owned_job(user, run_id, request)
        out = job_view(job)
        out["position"], out["wait_minutes"] = accounts.queue_position(run_id), wait_minutes(job)
        prog = summarize(storage.get_events(run_id, after_id=0, limit=5000), job["status"])
        if job["status"] == "running":
            current = prog["current"]
            out["status_text"] = prog["phases"][current]["step"] if current is not None else "Getting started"
        out["now"], out["typical"], out["slow_after_s"] = time.time(), prog["typical"], prog["slow_after_s"]
        out["progress"] = {key: prog[key] for key in ("phases", "counts", "companies")}
        out["events"] = prog["feed"][-60:]
        out["summary"], out["files"], out["missing"] = None, [], False
        out["feedback"], out["tailored"] = None, []
        out["feedback_options"] = [{"key": k, "label": label, "positive": pos} for k, (label, pos, _) in REASONS.items()]
        out["can_rate"] = job["status"] == "done" and job["user_id"] == user.id
        if out["can_rate"]:
            fb = accounts.feedback_for(run_id)
            out["feedback"] = {"rating": fb["rating"], "reasons": fb["reasons"], "comment": fb["comment"]} if fb else None
        if job["status"] == "done":
            row = storage.get_run(run_id) or {}
            d = Path(row["report_dir"]) if row.get("report_dir") else None
            if d and (d / "report.json").is_file():
                rep = ResearchReport.model_validate_json((d / "report.json").read_text())
                has_site = (d / "site" / "index.html").is_file()  # runs made before ask.html existed
                out["tailored"] = list(rep.brief.preferences)
                out["summary"] = {"headline": rep.executive_summary.headline, "summary": rep.executive_summary.summary,
                                  "competitors": [c.name for c in rep.competitors],
                                  "facts": rep.metrics.facts_usable, "quality": rep.metrics.quality_score}
                # runs made before report.html existed fall back to their old site
                out["report_url"] = (f"/a/{run_id}/report.html" if (d / "report.html").is_file()
                                     else f"/a/{run_id}/site/index.html" if has_site else None)
                out["ask_url"] = (f"/a/{run_id}/ask.html" if (d / "ask.html").is_file()
                                  else f"/a/{run_id}/site/ask.html" if has_site else None)
                out["pdf_url"] = f"/a/{run_id}/report.pdf" if (d / "report.pdf").is_file() else None
                out["files"] = [{"label": label, "href": f"/a/{run_id}/{name}"} for name, label in DOWNLOADS.items()
                                if (d / name).is_file()]
                if rep.brief.compare_with:  # a repeat: what moved since the person's last report
                    before = accounts.job(rep.brief.compare_with) or {}
                    out["changes"] = {"since": before.get("finished_at"),
                                      "items": [change_line(c) for c in rep.changes_since_last_run[:12]]}
                if job["user_id"] == user.id:  # only the owner sees and controls the share link
                    out["share_url"] = f"/s/{job['share_token']}" if job.get("share_token") else None
                out["brief_kinds"] = [{**k, "ready": (d / f"brief-{k['key']}.json").is_file()} for k in meeting.kinds()]
            else:
                out["missing"], out["report_url"] = True, None
        return reply(out)

    @app.get("/a/{run_id}/{name:path}")
    def report_file(request: Request, run_id: str, name: str):
        user = require_user(request)
        owned_job(user, run_id, request)
        row = storage.get_run(run_id)
        if not row or not row.get("report_dir"):
            raise HTTPException(404, "Not found.")
        if "\x00" in name or "\\" in name:
            raise HTTPException(404, "Not found.")
        try:
            base = Path(row["report_dir"]).resolve()
            path = (base / name).resolve()
        except (OSError, ValueError):
            raise HTTPException(404, "Not found.") from None
        # an allowlist of file types (the comparison is case-insensitive, like macOS's file system)
        if base not in path.parents or not path.is_file() or path.suffix.lower() not in SERVABLE_SUFFIXES:
            raise HTTPException(404, "Not found.")
        resp: Response
        if path.name in ("report.html", "ask.html") and is_previous_report(path):
            resp = Response(upgrade_report(path.read_bytes()), media_type="text/html")
        else:
            resp = FileResponse(path)
        resp.headers["Cache-Control"] = "private, no-store"
        if path.suffix.lower() in (".pdf", ".pptx"):  # save with a readable name
            stem = re.sub(r"[^A-Za-z0-9]+", "-", (accounts.job(run_id) or {}).get("target", "report")).strip("-")[:60]
            resp.headers["Content-Disposition"] = (f'attachment; filename="{stem or "report"}-research-report'
                                                   f'{"" if path.stem == "report" else "-" + path.stem}{path.suffix}"')
        if path.suffix.lower() in (".html", ".htm"):  # report text comes from the web: second CSP layer
            resp.headers["Content-Security-Policy"] = report_csp
        return resp

    # --------------------------------------------------------- meeting brief
    @app.post("/api/analyses/{run_id}/brief")
    async def meeting_brief(request: Request, run_id: str, req: BriefRequest):
        """One page for a meeting, written from the report's verified facts. Saved beside the report, so asking for
        the same meeting again costs nothing and deleting the analysis removes it."""
        from .. import rag

        same_origin(request)
        user = require_user(request)
        job = owned_job(user, run_id, request)
        if req.kind not in meeting.KINDS:
            return fail("Choose one of the meetings listed.", 400)
        row = storage.get_run(run_id) or {}
        d = Path(row["report_dir"]) if row.get("report_dir") else None
        if job["status"] != "done" or not d or not (d / "report.json").is_file():
            raise HTTPException(409, "This analysis has no finished report.")
        saved = d / f"brief-{req.kind}.json"
        if saved.is_file() and not req.again:
            return reply(json.loads(saved.read_text()))
        if paused(user):
            raise HTTPException(429, PAUSED_MSG)
        if not user.is_admin and accounts.usage_since(user.id, "brief", start_of_day()) >= BRIEFS_PER_DAY:
            raise HTTPException(429, f"You have written {BRIEFS_PER_DAY} meeting briefs today. More tomorrow.")
        if not user.is_admin and not limiter.hit(f"brief-burst:{user.id}", 3, 60):
            raise HTTPException(429, "Please wait a minute before writing another brief.")
        accounts.record_usage(user.id, "brief")
        report = ResearchReport.model_validate_json((d / "report.json").read_text())
        llm = None
        try:
            llm = await rag.make_gateway(settings, run_id)
            brief = await meeting.write_brief(llm, report, req.kind)
        except ValueError:
            raise HTTPException(409, "This report has no verified facts to write a brief from.") from None
        except Exception as e:  # never echo provider errors
            log.warning("meeting brief failed for %s: %s", run_id, type(e).__name__)
            raise HTTPException(503, "No free model could write the brief right now. Please try again in a "
                                     "minute.") from e
        finally:
            if llm is not None:
                await rag._close(llm)
        if (accounts.job(run_id) or {}).get("status") == "done":  # not deleted while it was being written
            saved.write_text(json.dumps(brief))
        return reply(brief)

    # ------------------------------------------------------------------ chat
    @app.get("/api/runs/{run_id}/chat/status")
    def chat_status(request: Request, run_id: str):
        from .. import rag

        user = require_user(request)
        owned_job(user, run_id, request)
        try:
            st = rag.status(settings, run_id)
        except Exception:  # noqa: BLE001
            st = {"indexed": False, "chunks": 0, "backend": "unavailable"}
        return reply(st)

    @app.post("/api/runs/{run_id}/chat")
    async def chat(request: Request, run_id: str, req: ChatRequest):
        from .. import rag

        same_origin(request)
        user = require_user(request)
        job = owned_job(user, run_id, request)
        if job["status"] != "done":
            raise HTTPException(409, "This analysis is not finished yet.")
        if paused(user):
            raise HTTPException(429, PAUSED_MSG)
        if not user.is_admin and accounts.usage_since(user.id, "chat", start_of_day()) >= cfg.chat_per_user_day:
            raise HTTPException(429, f"You have asked {cfg.chat_per_user_day} questions today. More tomorrow.")
        # a burst limit too: the daily quota alone would let a script fire all its questions (model calls) at once
        if not user.is_admin and not limiter.hit(f"chat-burst:{user.id}", 6, 60):
            raise HTTPException(429, "You are asking very quickly. Please wait a minute and try again.")
        ok, history = screen_chat(req.question, [t.model_dump() for t in req.history])
        accounts.record_usage(user.id, "chat")
        if not ok:
            accounts.audit("chat_blocked", user_id=user.id, email=user.email, ip=client_ip(request), detail=run_id)
            return reply({"answer": INJECTION_REPLY, "citations": [], "confidence": "low", "followups": [],
                          "grounded": False, "backend": "screen"})
        if not rag.available():
            raise HTTPException(503, "Questions are not available on this server.")
        try:
            out = await rag.ask(settings, run_id, req.question, history)
        except Exception as e:  # noqa: BLE001 - never echo provider errors
            log.warning("chat failed for %s: %s", run_id, type(e).__name__)
            raise HTTPException(503, "No free model could answer right now. Please try again in a minute.") from e
        g = out.pop("guardrail", None)  # which layer fired stays server-side (no hints for someone probing it)
        if g:
            event = "guardrail_unavailable" if g.get("category") == "UNAVAILABLE" else "guardrail_blocked"
            accounts.audit(event, user_id=user.id, email=user.email, ip=client_ip(request),
                           detail=f"chat {g.get('category')} via {g.get('layer')} ({run_id})")
        return reply(out)

    # ----------------------------------------------------------------- admin
    def require_admin(request: Request) -> User:
        """An admin with a recent password log-in. Anyone else, logged in or not, gets the same answer as for an
        address that doesn't exist, so the dashboard's API can't even be confirmed by probing it."""
        user = current_user(request)
        if not (user and user.is_admin):
            raise HTTPException(404, "Not found.")
        if not limiter.hit(f"admin-api:{user.id}", 120, 600):
            raise HTTPException(429, "Too many requests. Please slow down and try again shortly.")
        if time.time() - user.signed_in_at > ADMIN_FRESH_S:
            if limiter.hit(f"audit-reauth:{user.id}", 1, 600):
                accounts.audit("admin_reauth_required", user_id=user.id, email=user.email, ip=client_ip(request))
            raise HTTPException(401, "For safety, the admin dashboard needs a log-in from the last 12 hours. "
                                     "Please log in again.")
        return user

    def running_view(job: dict, email: str) -> dict:
        return {**job_view(job), "email": email, "typical_s": typical_seconds()}

    @app.get("/api/admin")
    def admin(request: Request, days: int = 30):
        user = require_admin(request)
        if limiter.hit(f"audit-panel:{user.id}", 1, 600):  # the panel shows every account: log who opened it
            accounts.audit("admin_viewed_panel", user_id=user.id, email=user.email, ip=client_ip(request))
        now = time.time()
        users = accounts.list_users()
        emails = {u["id"]: u["email"] for u in users}
        all_jobs = accounts.stats_jobs()
        qualities = storage.qualities()
        jobs = [{**job_view(j), "email": emails.get(j["user_id"], "(deleted)"), "error": j.get("error"),
                 "quality": qualities.get(j["run_id"])}
                for j in accounts.all_jobs(200)]
        per_person = people_stats(all_jobs)
        people = [{"id": u["id"], "email": u["email"], "is_admin": bool(u["is_admin"]), "created_at": u["created_at"],
                   "last_login": u.get("last_login"), "failed_logins": u.get("failed_logins") or 0,
                   "disabled": bool(u["disabled"]), "locked": (u.get("locked_until") or 0) > now,
                   "you": u["id"] == user.id, **per_person.get(u["id"], {"runs": 0, "failed": 0, "last_run": None})}
                  for u in users]
        events = [{"ts": e["ts"], "event": e["event"], "email": e.get("email") or "", "ip": e.get("ip") or "",
                   "detail": e.get("detail") or "", "problem": e["event"] in PROBLEM_EVENTS}
                  for e in accounts.recent_audit(150)]
        counts = accounts.audit_counts(now - 7 * 86400)
        backup = None
        try:
            backup = round((now - (settings.data_dir / BACKUP_MARKER).stat().st_mtime) / 3600, 1)
        except OSError:
            pass
        right_now = {
            "running": [running_view(j, emails.get(j["user_id"], "(deleted)")) for j in accounts.running_jobs()],
            "queued": [running_view(j, emails.get(j["user_id"], "(deleted)")) for j in accounts.queued_jobs()],
            "today": accounts.jobs_since(start_of_day()), "cap": cfg.runs_total_day, "users": len(users),
            "backup_age_h": backup, "server_time": now,
        }
        try:
            models = models_view(Registry.load(settings.models_file), storage, settings, now)
        except Exception:  # the rest of the dashboard still loads
            log.warning("admin: model health unavailable", exc_info=True)
            models = {"providers": [], "models": [], "disabled": []}
        return reply({
            "now": right_now,
            "usage": usage_stats(all_jobs, qualities, accounts.all_feedback(), now, days),
            "jobs": jobs, "users": people, "models": models,
            "security": {"events": events, "week": [{"event": k, "count": v, "problem": k in PROBLEM_EVENTS}
                                                     for k, v in sorted(counts.items(), key=lambda x: -x[1])]},
        })

    @app.get("/api/admin/sample")
    def sample_choices(request: Request):
        require_admin(request)
        return reply({"current": sample_report.info(settings.data_dir), "runs": accounts.finished_run_ids()})

    @app.post("/api/admin/sample")
    async def set_sample(request: Request, body: SampleBody):
        user = require_admin(request)
        same_origin(request)
        async with sample_lock:
            if body.run_id is None:
                await run_in_threadpool(sample_report.remove, settings.data_dir)
            else:
                directory = settings.reports_dir / body.run_id
                if directory.is_symlink() or any((directory / f).is_symlink() for f in sample_report.FILES):
                    return fail("Invalid report.", 400)
                job = accounts.job(body.run_id)
                if not job or not job["user_id"] or job["status"] != "done" or not (directory / "report.html").is_file():
                    return fail("Choose a finished analysis.", 404)
                await run_in_threadpool(sample_report.publish, settings.data_dir, directory, job["target"], body.run_id)
            accounts.audit("sample_updated", user_id=user.id, email=user.email, detail=body.run_id or "removed")
        return reply({"current": sample_report.info(settings.data_dir)})

    @app.post("/api/admin/diagnostics")
    async def diagnostics(request: Request, ping: bool = False):
        user = require_admin(request)
        same_origin(request)
        if diagnostics_lock.locked() or not limiter.hit("provider-check", 1, 60):
            return fail("A provider check is running or was just requested. Try again in a minute.", 429)
        from ..llm.doctor import run_doctor
        from ..tools import SearchRouter

        async with diagnostics_lock:
            accounts.audit("provider_check", user_id=user.id, email=user.email)
            rows = await run_doctor(Registry.load(settings.models_file), settings, storage, ping=ping)
            router = SearchRouter()
            backends = {kind: [b.name for b in router.available_backends(kind)]
                        for kind in ("web", "news", "community", "reference", "code")}
            return reply({"providers": rows, "search": backends})

    @app.post("/api/admin/users/{user_id}/{action}")
    async def admin_user(request: Request, user_id: int, action: str):
        user = require_admin(request)  # first: to anyone else this address doesn't exist
        same_origin(request)
        if action not in ("disable", "enable") or user_id == user.id or not 0 < user_id < 2 ** 53:
            raise HTTPException(404, "Not found.")
        accounts.set_disabled(user_id, action == "disable", by=user.email, ip=client_ip(request))
        return reply()

    # ------------------------------------------------- search engines and AI assistants
    def site_origin(request: Request) -> str:
        return cfg.public_url or str(request.base_url).rstrip("/")

    def plain(text: str, kind: str = "text/plain; charset=utf-8") -> Response:
        return Response(text, media_type=kind, headers={"Cache-Control": "public, max-age=3600"})

    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    def robots(request: Request):
        return plain(robots_txt(site_origin(request)))

    @app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
    def sitemap(request: Request):
        home = frontend.resolve("")
        day = time.strftime("%Y-%m-%d", time.gmtime(home.stat().st_mtime)) if home else None
        return plain(sitemap_xml(site_origin(request), day, public_pages()), "application/xml; charset=utf-8")

    @app.api_route(INDEXNOW_KEY_PATH, methods=["GET", "HEAD"], include_in_schema=False)
    def indexnow_key_file():
        if not indexnow:
            raise HTTPException(404, "Not found.")
        return plain(index_key)

    @app.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
    def llms(request: Request):
        sample = sample_report.info(settings.data_dir)
        return plain(llms_txt(site_origin(request), cfg, sample and sample["target"]), "text/markdown; charset=utf-8")

    # ------------------------------------------------------- public sample report
    @app.get("/api/sample/excerpts")
    def public_excerpts(summary: bool = False):
        preview = sample_report.preview(settings.data_dir)
        return JSONResponse(preview if summary else preview["excerpts"], headers=NO_STORE)

    def sample_file(request: Request, name: str) -> Response:
        about = sample_report.info(settings.data_dir)
        path = sample_report.folder(settings.data_dir) / name
        if not about or not path.is_file():
            return frontend.not_found(origin=site_origin(request))
        if name == "report.html":  # the report with the sample banner; report text comes from the web: same CSP
            resp: Response = Response(upgrade_report(sample_report.page(settings.data_dir)), media_type="text/html; charset=utf-8")
            resp.headers["Content-Security-Policy"] = report_csp
        else:
            resp = FileResponse(path)
            stem = re.sub(r"[^A-Za-z0-9]+", "-", about["target"]).strip("-")[:60] or "sample"
            resp.headers["Content-Disposition"] = f'attachment; filename="{stem}-sample-research-report{path.suffix}"'
        resp.headers["Cache-Control"] = "public, max-age=3600"
        return resp

    @app.api_route(SAMPLE_PAGE, methods=["GET", "HEAD"], include_in_schema=False)
    def sample_page(request: Request):
        return sample_file(request, "report.html")

    @app.api_route(SAMPLE_PAGE + "/", methods=["GET", "HEAD"], include_in_schema=False)
    def sample_slash():
        return RedirectResponse(SAMPLE_PAGE, status_code=308)

    @app.api_route(SAMPLE_PAGE + "/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    def sample_download(request: Request, name: str):
        if name not in sample_report.DOWNLOADS:  # only the PDF and the slides; never about.json
            return frontend.not_found(origin=site_origin(request))
        return sample_file(request, name)

    # ------------------------------------------------- reports shared by link
    def shared_file(request: Request, token: str, name: str) -> Response:
        gone = frontend.not_found(origin=site_origin(request))
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,60}", token) or not limiter.hit(f"shared:{client_ip(request)}", 120, 600):
            return gone
        job = accounts.shared_job(token)
        row = storage.get_run(job["run_id"]) if job else None
        d = Path(row["report_dir"]) if row and row.get("report_dir") else None
        if not d or not (d / name).is_file():
            return gone
        if name == "report.html":
            links = " &middot; Download it as a " + " or ".join(
                f'<a href="/s/{token}/{n}">{"PDF" if n.endswith(".pdf") else "slide deck"}</a>'
                for n in sample_report.DOWNLOADS if (d / n).is_file())
            banner = sample_report.SHARED_BANNER.replace("{downloads}", links if "href" in links else "")
            page = sample_report.with_banner((d / name).read_text(encoding="utf-8"), banner)
            resp: Response = Response(upgrade_report(page.encode()), media_type="text/html; charset=utf-8")
            resp.headers["Content-Security-Policy"] = report_csp
        else:
            resp = FileResponse(d / name)
            stem = re.sub(r"[^A-Za-z0-9]+", "-", job["target"]).strip("-")[:60] or "report"
            resp.headers["Content-Disposition"] = f'attachment; filename="{stem}-research-report{Path(name).suffix}"'
        resp.headers["Cache-Control"] = "private, no-store"  # turning the link off takes effect at once
        resp.headers["Referrer-Policy"] = "no-referrer"  # the link is the key: don't pass it to sites the report links to
        return resp

    @app.api_route("/s/{token}", methods=["GET", "HEAD"], include_in_schema=False)
    def shared_page(request: Request, token: str):
        return shared_file(request, token, "report.html")

    @app.api_route("/s/{token}/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    def shared_download(request: Request, token: str, name: str):
        if name not in sample_report.DOWNLOADS:  # only the PDF and the slides; never report.json, the chat or a brief
            return frontend.not_found(origin=site_origin(request))
        return shared_file(request, token, name)

    # -------------------------------------------------------------- website
    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def website(request: Request, path: str):
        if path.startswith("api/") or path == "api":
            raise HTTPException(404, "Not found.")
        def is_admin() -> bool:
            user = current_user(request)
            return bool(user and user.is_admin)

        # the admin page and the files only it uses don't exist for anyone else: the same 404 page, status and
        # headers as any missing address. Checked on the requested path and again on the file that would be served,
        # so no spelling of the path can reach it.
        origin = site_origin(request)
        if _is_admin_page(path) and not is_admin():
            return frontend.not_found(origin=origin)
        if not frontend.built:
            return HTMLResponse(NOT_BUILT, status_code=503, headers={"Cache-Control": "no-store"})
        page = frontend.resolve(path)
        if not page:
            return frontend.not_found(origin=origin)
        rel = page.relative_to(frontend.root).as_posix()
        admin_file = _is_admin_page(rel) or rel in frontend.admin_assets()
        if admin_file and not is_admin():
            return frontend.not_found(origin=origin)
        resp = frontend.response(page, origin=origin)
        if admin_file:
            resp.headers["X-Robots-Tag"] = "noindex, nofollow"
            if rel.startswith("_next/static/"):  # never kept by a shared cache
                resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        return resp

    @app.api_route("/api/{path:path}", methods=["POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def no_such_api(path: str):
        """Unknown API addresses answer 404 for every method, like the admin API does for non-admins."""
        raise HTTPException(404, "Not found.")

    return app


__all__ = ["HostedConfig", "InputRejected", "create_hosted_app", "pwned_count", "screen_brief_inputs", "screen_chat"]
