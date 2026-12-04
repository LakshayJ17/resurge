"""MCP server + web dashboard smoke tests (no network)."""

from __future__ import annotations



async def test_mcp_server_exposes_tools():
    from resurge.mcp_server import build_server

    server = build_server()
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert {"research_competitors", "discover_competitors", "list_runs", "get_report_section",
            "get_battlecard", "search_knowledge_base"} <= names
    research = next(t for t in tools if t.name == "research_competitors")
    assert "target" in str(research.input_schema)


def test_resume_refuses_a_run_with_nothing_saved(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from resurge import cli
    from resurge.config import Settings

    monkeypatch.setattr(cli, "_settings", lambda *a, **k: Settings(home=tmp_path))
    res = CliRunner().invoke(cli.app, ["resume", "no-such-run"])
    assert res.exit_code == 1 and "No stopped run no-such-run" in res.output
