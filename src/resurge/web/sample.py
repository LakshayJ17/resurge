"""The public sample report: a copy of one finished analysis that anyone can read at /sample without an account, so
visitors can see what Resurge makes before they sign up.

Published or removed from the admin dashboard. It is a copy, not a link
to the run: the sample stays the same even if the account that ran it is deleted.
"""

from __future__ import annotations

from collections import Counter
import json
import re
import shutil
import time
from pathlib import Path

FOLDER = "sample"
FILES = ("report.html", "report.pdf", "report.pptx")
DOWNLOADS = ("report.pdf", "report.pptx")

# Shown at the top of the sample, so a visitor who lands on it from a search knows what it is and where to go next.
# Added when the page is served (see page()), so changing it needs no new sample.
BANNER = """<style>.resurge-sample{background:#103b30;color:#f8f8f2;padding:10px 16px;text-align:center;
font:15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}.resurge-sample a{color:#d2f6aa}
@media print{.resurge-sample{display:none}}</style>
<div class="resurge-sample">This is a sample report made by <a href="/">Resurge</a>, a free AI company and competitor
research tool. <a href="/signup">Make your own for free</a> &middot; Download it as a <a href="/sample/report.pdf">PDF</a> or
<a href="/sample/report.pptx">slide deck</a></div>
"""


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / FOLDER


def info(data_dir: Path) -> dict | None:
    """What the sample is about ({"target", "run_id", "published"}), or None when there is no sample."""
    try:
        about = json.loads((folder(data_dir) / "about.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(about, dict) or not isinstance(about.get("target"), str):
        return None
    return about if (folder(data_dir) / "report.html").is_file() else None


# The same strip on a report its owner shared by link (/s/<token>).
SHARED_BANNER = BANNER.split("<div", 1)[0] + """<div class="resurge-sample">This report was shared from
<a href="/">Resurge</a>, a free AI company and competitor research tool. Every fact links to its source.
<a href="/signup">Make your own for free</a>{downloads}</div>
"""


def with_banner(html: str, banner: str = BANNER) -> str:
    """The report page with a banner as the first thing in its body (samples published before the banner
    was added at serving time already carry one, and keep it)."""
    if 'class="resurge-sample"' in html:
        return html
    done, n = re.subn(r"(<body\b[^>]*>)", lambda m: m.group(1) + "\n" + banner, html, count=1, flags=re.IGNORECASE)
    return done if n else banner + html


def publish(data_dir: Path, run_dir: Path, target: str, run_id: str) -> Path:
    """Copy a finished run's report page, PDF and slides into the sample folder, replacing any earlier sample.
    The report is copied as it is; the banner is added when it is served.
    The new copy is built beside the old one and swapped in, so /sample never serves half a sample."""
    run_dir = Path(run_dir)
    if not (run_dir / "report.html").is_file():
        raise FileNotFoundError(f"{run_dir} has no report.html (is the analysis finished?)")
    dest = folder(data_dir)
    new, old = dest.with_name(FOLDER + ".new"), dest.with_name(FOLDER + ".old")
    for d in (new, old):
        shutil.rmtree(d, ignore_errors=True)
    new.mkdir(parents=True)
    shutil.copyfile(run_dir / "report.html", new / "report.html")
    for name in DOWNLOADS:
        if (run_dir / name).is_file():
            shutil.copyfile(run_dir / name, new / name)
    about = {"target": target, "run_id": run_id, "published": time.strftime("%Y-%m-%d", time.gmtime())}
    (new / "about.json").write_text(json.dumps(about))
    if dest.exists():
        dest.rename(old)
    new.rename(dest)
    shutil.rmtree(old, ignore_errors=True)
    return dest


_page_cache: dict[str, tuple[float, bytes]] = {}


def page(data_dir: Path) -> bytes:
    """The sample page as served: the report with the banner on top (cached until the sample changes)."""
    path = folder(data_dir) / "report.html"
    mtime = path.stat().st_mtime
    hit = _page_cache.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    body = with_banner(path.read_text(encoding="utf-8")).encode()
    _page_cache[str(path)] = (mtime, body)
    return body


def remove(data_dir: Path) -> bool:
    dest = folder(data_dir)
    if not dest.exists():
        return False
    shutil.rmtree(dest)
    return True


__all__ = ["DOWNLOADS", "SHARED_BANNER", "folder", "info", "page", "publish", "remove", "with_banner"]


def excerpts(data_dir: Path) -> list[dict[str, str]]:
    return preview(data_dir)["excerpts"]


def preview(data_dir: Path) -> dict:
    """Only preview material already visible in the administrator's published copy."""
    from lxml import html

    if not info(data_dir):
        return {"excerpts": [], "sources": {}}
    try:
        doc = html.fromstring(page(data_dir), parser=html.HTMLParser(encoding="utf-8", no_network=True))
    except (OSError, ValueError):
        return {"excerpts": [], "sources": {}}
    rows = []
    for row in doc.xpath('//tr[@class="fact-row"]'):
        claim = "".join(row.xpath("./td[2]/text()")).strip()
        quote = "".join(row.xpath(".//blockquote/text()")).strip()
        source = "".join(row.xpath("./td[4]/a[1]/text()")).strip()
        anchor = row.get("id", "")
        if (not claim or len(claim) > 125 or not quote or len(quote) > 190 or "..." in quote
                or not source or not re.fullmatch(r"[a-zA-Z0-9_-]+", anchor)):
            continue
        rows.append({"claim": claim, "quote": quote, "source": source, "anchor": anchor})
        if len(rows) == 3:
            break
    categories = Counter(label.strip() for label in doc.xpath('//section[@id="sources"]//tbody/tr/td[2]/text()')
                         if label.strip())
    result = {"excerpts": rows, "sources": dict(categories.most_common())}
    # Keep a recommendation together with the supported fact it actually cites.
    facts = {row.get("id"): row for row in doc.xpath(
        '//tr[@class="fact-row"][td[3]/span[contains(@class, "st-supported")]]')}
    for action in doc.xpath('//section[@id="recommendations"]//div[@class="action"]'):
        title = action.xpath('string(./strong)').strip()
        step = action.xpath('string(./span[@class="sub"][starts-with(., "First step: ")])').removeprefix("First step: ").strip()
        if not title or not step or len(title) > 120 or len(step) > 200:
            continue
        for href in action.xpath('./sup/a[@class="cite"]/@href'):
            if not re.fullmatch(r"#[a-zA-Z0-9_-]+", href) or href[1:] not in facts:
                continue
            fact = facts[href[1:]]
            claim = fact.xpath("string(./td[2]/text()[1])").strip()
            source = fact.xpath("string(./td[4]/a[1])").strip()
            if claim and len(claim) <= 160 and source:
                result["action"] = {"title": title, "step": step, "claim": claim, "source": source, "anchor": href[1:]}
                break
        if "action" in result:
            break
    rivals = []
    for row in doc.xpath('//section[@id="landscape"]//tbody/tr'):
        name = row.xpath("string(./td[1]//strong)").strip()
        kind = row.xpath("string(./td[2])").strip()
        if name and kind in {"Direct", "Indirect"}:
            rivals.append({"name": name, "kind": kind})
    if rivals:
        result["rivals"] = rivals
    # Keep the published column order and labels, without citation numbers or icons.
    tables = doc.xpath('//section[@id="features"]//table[@class="matrix"]')
    if tables:
        companies = [cell.text_content().strip() for cell in tables[0].xpath("./thead/tr/th")[1:]]
        features = []
        for row in tables[0].xpath("./tbody/tr"):
            name = row.xpath("string(./th)").strip()
            labels = [cell.xpath("string(./span[1]/text()[normalize-space()])").strip()
                      for cell in row.xpath("./td")]
            if name and len(labels) == len(companies) and all(labels):
                features.append({"name": name, "labels": labels})
            if len(features) == 3:
                break
        if features and len(companies) >= 2 and all(companies):
            result["comparison"] = {"companies": companies, "features": features}
    return result
