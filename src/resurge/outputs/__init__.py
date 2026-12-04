"""Design & Communications department: every deliverable rendered from a ``ResearchReport``.

``publish_all`` builds the requested formats into one directory. Each builder
runs in isolation: a failure is logged and recorded as ``"<fmt>_error"`` while
the remaining formats are still produced. Builder modules are imported lazily,
so importing this package is cheap and a missing optional dependency only
affects its own format.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from resurge.schemas import ResearchReport

log = logging.getLogger(__name__)

ALL_FORMATS: tuple[str, ...] = ("charts", "html", "pdf", "pptx", "json", "ask")
DEFAULT_FORMATS: frozenset[str] = frozenset(ALL_FORMATS)
_NEEDS_CHARTS = {"charts", "html", "pdf", "pptx"}

FILE_NAMES: dict[str, str] = {
    "html": "report.html",
    "ask": "ask.html",
    "pdf": "report.pdf",
    "pptx": "report.pptx",
}


def build_charts(report: ResearchReport, out_dir: Path) -> dict[str, Path]:
    """Render every supported chart as ``<out_dir>/<name>.png``."""
    from resurge.outputs.charts import build_charts as impl

    return impl(report, out_dir)


def build_pptx(report: ResearchReport, path: Path, charts: Mapping[str, Path | str] | None = None) -> Path:
    """Write the 16:9 consulting-style deck."""
    from resurge.outputs.pptx_builder import build_pptx as impl

    return impl(report, path, charts)


def build_pdf(report: ResearchReport, path: Path, charts: Mapping[str, Path | str] | None = None) -> Path:
    """The complete report as one PDF, with charts, contents and citations linked to the evidence."""
    from resurge.outputs.pdf_report import build_pdf as impl

    return impl(report, path, charts)


def build_html(report: ResearchReport, path: Path, charts: Mapping[str, Path | str] | None = None) -> Path:
    """Write the report: one self-contained HTML page."""
    from resurge.outputs.html_report import build_html as impl

    return impl(report, path, charts)


def build_ask(report: ResearchReport, path: Path) -> Path:
    """Write the "Ask the research" chat page."""
    from resurge.outputs.ask_page import build_ask as impl

    return impl(report, path)


def export_json(report: ResearchReport, out_dir: Path) -> dict[str, Path]:
    """Write ``report.json`` (the full report, reloadable with ``ResearchReport.model_validate_json``)."""
    from resurge.outputs.json_export import export_json as impl

    return impl(report, out_dir)


def _normalise(formats: Iterable[str] | None) -> tuple[list[str], list[str]]:
    """(known formats in canonical order, unknown names)."""
    wanted = set(DEFAULT_FORMATS) if formats is None else {str(f).strip().lower() for f in formats}
    aliases = {"ppt": "pptx"}
    wanted = {aliases.get(f, f) for f in wanted if f}
    return [f for f in ALL_FORMATS if f in wanted], sorted(wanted - set(ALL_FORMATS))


def publish_all(
    report: ResearchReport, out_dir: Path, formats: set[str] | None = None
) -> dict[str, Path | str]:
    """Build the requested deliverables into ``out_dir``.

    ``formats`` ⊆ ``ALL_FORMATS``; ``None`` means everything.
    Returns ``{format: path_or_url}``; a failed builder is logged and reported
    as ``{"<fmt>_error": "<message>"}`` without stopping the rest.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    selected, unknown = _normalise(formats)
    results: dict[str, Path | str] = {}
    for name in unknown:
        log.warning("Unknown output format %r ignored (expected one of %s)", name, ", ".join(ALL_FORMATS))
        results[f"{name}_error"] = f"unknown format {name!r}"

    charts: dict[str, Path] = {}

    def run(fmt: str, action: Callable[[], None]) -> None:
        try:
            action()
        except Exception as exc:  # isolate every builder
            log.warning("Building %s failed: %s", fmt, exc, exc_info=log.isEnabledFor(logging.DEBUG))
            results[f"{fmt}_error"] = f"{type(exc).__name__}: {exc}"

    if _NEEDS_CHARTS & set(selected):

        def make_charts() -> None:
            charts.update(build_charts(report, out / "charts"))
            if "charts" in selected:
                results["charts"] = out / "charts"

        run("charts", make_charts)

    def make_json() -> None:
        results["json"] = export_json(report, out)["json"]

    file_builders: dict[str, Callable[[Path], Path]] = {
        "html": lambda path: build_html(report, path, charts),
        "ask": lambda path: build_ask(report, path),
        "pdf": lambda path: build_pdf(report, path, charts),
        "pptx": lambda path: build_pptx(report, path, charts),
    }

    def make_file(fmt: str) -> Callable[[], None]:
        def action() -> None:
            results[fmt] = file_builders[fmt](out / FILE_NAMES[fmt])

        return action

    for fmt in ("json", "html", "ask", "pdf", "pptx"):
        if fmt in selected:
            run(fmt, make_json if fmt == "json" else make_file(fmt))

    return results


__all__ = [
    "ALL_FORMATS",
    "DEFAULT_FORMATS",
    "build_charts",
    "build_pdf",
    "build_ask",
    "build_html",
    "build_pptx",
    "export_json",
    "publish_all",
]
