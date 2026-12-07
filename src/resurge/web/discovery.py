"""What search engines and AI assistants read about the site: robots.txt, sitemap.xml and llms.txt.

Built per request from the site's own address (RESURGE_PUBLIC_URL), so one image serves any domain. Search engines
and AI assistants (ChatGPT, Claude, Perplexity, Gemini, Copilot ...) may read and cite the public pages; the API,
reports (private to their owner) and the pages behind the log-in are kept out of their indexes (robots.txt here,
plus an ``X-Robots-Tag: noindex`` header on those paths in resurge.web.hosted).

llms.txt follows the llmstxt.org proposal: a short Markdown summary an AI assistant can read in one request. It
states only what the product really does, with the site's own limits filled in.

IndexNow (indexnow.org) tells Bing, and through it Yandex, Naver, Seznam and others, about the public pages without
any account: the site proves it is the sender with a key file it serves itself. Done once per website build.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from xml.sax.saxutils import escape

import httpx

log = logging.getLogger(__name__)

INDEXNOW_API = "https://api.indexnow.org/indexnow"
INDEXNOW_KEY_PATH = "/indexnow-key.txt"

# public pages worth a search result (the log-in page is reachable but not worth listing)
PUBLIC_PAGES = ("/", "/signup", "/privacy")
SAMPLE_PAGE = "/sample"  # listed too when the site has a public sample report (resurge.web.sample)
DEPTHS = {"quick": "quick (3 competitors, about 10 to 20 minutes)",
          "standard": "standard (4 competitors, about 25 to 40 minutes)",
          "deep": "deep (6 competitors, about an hour)"}


def robots_txt(origin: str) -> str:
    return (
        "# Search engines and AI assistants are welcome to read and cite the public pages.\n"
        "# Reports are private to the person who ordered them; the API and account pages are not for indexing.\n"
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "Disallow: /a/\n"
        "Disallow: /s/\n"
        "Disallow: /dashboard\n"
        "Disallow: /account\n"
        "Disallow: /analysis\n"
        f"\nSitemap: {origin}/sitemap.xml\n"
    )


def sitemap_xml(origin: str, lastmod: str | None, pages: tuple[str, ...] = PUBLIC_PAGES) -> str:
    when = f"<lastmod>{escape(lastmod)}</lastmod>" if lastmod else ""
    urls = "".join(f"<url><loc>{escape(origin + p)}</loc>{when}</url>" for p in pages)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')


def llms_txt(origin: str, cfg: Any, sample: str | None = None) -> str:
    """``sample``: the company the public sample report is about, when the site has one."""
    depths = [DEPTHS[d] for d in getattr(cfg, "allowed_depths", ["quick", "standard"]) if d in DEPTHS]
    per_day = getattr(cfg, "runs_per_user_day", 2)
    limit = f"Each account can run {per_day} analyses a day." if per_day else "There is no daily limit."
    example = (f"- [Sample report]({origin}{SAMPLE_PAGE}): a full report Resurge made on {sample}, readable without "
               "an account, with its PDF and slide deck\n" if sample else "")
    return f"""# Resurge

> Resurge is a free web app for AI company and competitor research. You type a company or its website; AI agents \
research it and its competitors from public web pages, check every fact against its source and produce a report with \
an action plan, pricing and feature comparisons, risks, and a chat that answers questions with citations. People \
use it to prepare for a stakeholder meeting, a client call or a review, or as the start of their own analysis.

## What it does

- Input: a company name or website. Optionally: the competitors to compare, up to three questions, and the depth: \
{", ".join(depths) or "quick"}.
- Output: a report website, a PDF, a slide deck and a chat over the research. Every fact links to the page it came \
from and the exact quote.
- Meeting brief: for a finished report, one page for a stakeholder update, manager review, investor conversation, \
client call or job interview: talking points, numbers to quote, likely questions with answers, each tied to a fact.
- Share and refresh: a report can be shared by a link that needs no account, and refreshed later to see what changed.
- No competitors: when none are found, for example for a first-of-its-kind business, the report covers the company \
alone: what it sells, its prices, what customers say, the market, an action plan and the risks.
- Fact checking: each fact must quote its source word for word; code checks the quote is on the page, and a second \
AI model from a different provider checks the claim. Facts that fail are left out.
- For investors: when the company or a competitor is listed on a stock exchange, the report adds its listings with \
links to the live share price, yearly revenue and profit with growth, margins, free cash flow and cash, quarterly \
revenue growth, a short comparison of the companies and recent filings, from SEC EDGAR for US-listed companies, \
ESEF annual reports for EU and UK ones and Wikidata otherwise, plus the latest results the research finds in each \
company's own announcements. It is factual only and gives no investment advice.
- Collection: public pages only. It follows robots.txt and each site's terms, and never logs in, uses proxies or gets \
around a block.
- Who it is for: founders, product managers, marketers, sales teams, consultants and investors who need a quick, \
checkable view of a company and its competitors before a meeting or a decision.

## Price

- Free; no card needed. {limit}

## Pages

- [Home]({origin}/): what Resurge does, what a report contains and how it works, with answers to common questions
{example}- [Create an account]({origin}/signup): free sign-up
- [Privacy]({origin}/privacy): what is stored and who sees what you type
"""


def indexnow_key(data_dir: Path) -> str:
    """This site's IndexNow key: random, made once and kept with the data (it is public by design)."""
    path = Path(data_dir) / "indexnow.key"
    try:
        key = path.read_text().strip()
    except OSError:
        key = ""
    if not re.fullmatch(r"[0-9a-f]{32}", key):
        key = secrets.token_hex(16)
        path.write_text(key)
    return key


async def announce(origin: str, key: str, version: str, state_file: Path,
                   transport: httpx.AsyncBaseTransport | None = None, pages: tuple[str, ...] = PUBLIC_PAGES) -> bool:
    """Submit the public pages to IndexNow once per website build (``version``) and set of pages; True when it was
    accepted."""
    from ..tools.http import make_client

    state_file = Path(state_file)
    try:
        done = json.loads(state_file.read_text())
    except (OSError, ValueError):
        done = {}
    state = {"origin": origin, "version": version}
    if pages != PUBLIC_PAGES:
        state["pages"] = list(pages)
    if done == state:
        return False
    body = {"host": urlparse(origin).hostname, "key": key, "keyLocation": origin + INDEXNOW_KEY_PATH,
            "urlList": [origin + p for p in pages]}
    async with make_client(profile="api", timeout=20, transport=transport, follow_redirects=False) as client:
        r = await client.post(INDEXNOW_API, json=body)
    if r.status_code not in (200, 202):  # 403: key not found yet, 422: URLs not on this host, 429: too often
        log.info("IndexNow did not accept the pages (HTTP %s)", r.status_code)
        return False
    state_file.write_text(json.dumps(state))
    log.info("IndexNow: %d public pages submitted", len(body["urlList"]))
    return True


__all__ = ["INDEXNOW_KEY_PATH", "PUBLIC_PAGES", "SAMPLE_PAGE", "announce", "indexnow_key", "llms_txt", "robots_txt",
           "sitemap_xml"]
