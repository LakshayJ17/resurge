"""The public sample report: a copy of one finished analysis that anyone can read at /sample without an account, so
visitors can see what Resurge makes before they sign up.

Chosen on the server with ``resurge sample RUN_ID`` (``resurge sample --off`` removes it). It is a copy, not a link
to the run: the sample stays the same even if the account that ran it is deleted.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

FOLDER = "sample"
FILES = ("report.html", "report.pdf", "report.pptx")
DOWNLOADS = ("report.pdf", "report.pptx")

# Shown at the top of the sample, so a visitor who lands on it from a search knows what it is and where to go next.
BANNER = """<style>.resurge-sample{background:#111827;color:#f9fafb;padding:10px 16px;text-align:center;
font:15px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif}.resurge-sample a{color:#93c5fd}
@media print{.resurge-sample{display:none}}</style>
<div class="resurge-sample">This is a sample report made by <a href="/">Resurge</a>, a free AI competitor analysis
tool. <a href="/signup">Make your own for free</a> &middot; Download it as a <a href="/sample/report.pdf">PDF</a> or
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


def with_banner(html: str) -> str:
    """The report page with the sample banner as the first thing in its body."""
    done, n = re.subn(r"(<body\b[^>]*>)", lambda m: m.group(1) + "\n" + BANNER, html, count=1, flags=re.IGNORECASE)
    return done if n else BANNER + html


def publish(data_dir: Path, run_dir: Path, target: str, run_id: str) -> Path:
    """Copy a finished run's report page, PDF and slides into the sample folder, replacing any earlier sample.
    The new copy is built beside the old one and swapped in, so /sample never serves half a sample."""
    run_dir = Path(run_dir)
    if not (run_dir / "report.html").is_file():
        raise FileNotFoundError(f"{run_dir} has no report.html (is the analysis finished?)")
    dest = folder(data_dir)
    new, old = dest.with_name(FOLDER + ".new"), dest.with_name(FOLDER + ".old")
    for d in (new, old):
        shutil.rmtree(d, ignore_errors=True)
    new.mkdir(parents=True)
    (new / "report.html").write_text(with_banner((run_dir / "report.html").read_text(encoding="utf-8")),
                                     encoding="utf-8")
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


def remove(data_dir: Path) -> bool:
    dest = folder(data_dir)
    if not dest.exists():
        return False
    shutil.rmtree(dest)
    return True


__all__ = ["DOWNLOADS", "folder", "info", "publish", "remove", "with_banner"]
