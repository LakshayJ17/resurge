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
