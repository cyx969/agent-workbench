"""v2 MCP Server/CClient 接入实测：memory 与 stdio 双传输 + LangGraph 混合路由。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.service import build_services
from v2.src.app import app
from v2.src.graph import build_graph, run_task
from v2.src.mcp_client import MCPToolClient


def test_mcp_server_exposes_v1_spec_tools():
    client = MCPToolClient(mode="memory")
    try:
        tools = client.list_tools()
        assert set(client.tool_names()) == {"get_clause", "search_specs"}
        assert all(t["inputSchema"]["type"] == "object" for t in tools)

        r = client.call("get_clause", clause_id="BP-01")
        assert r["ok"] is True
        assert r["result"]["clause_id"] == "BP-01"

        r2 = client.call("search_specs", query="裂缝宽度 0.3mm 怎么处理")
        assert r2["ok"] is True
        assert r2["result"]["hits"][0]["clause_id"] == "GC-01"

        bad = client.call("not_exist")
        assert bad["ok"] is False and "MCP 未暴露工具" in bad["error"]
    finally:
        client.close()


def test_mcp_stdio_subprocess():
    client = MCPToolClient(mode="stdio")
    try:
        assert set(client.tool_names()) == {"get_clause", "search_specs"}
        r = client.call("get_clause", clause_id="YW-01")
        assert r["ok"] is True
        assert "本库未收录" in r["result"]["content"]
    finally:
        client.close()


def test_graph_mixed_mcp_and_local_routing():
    svc = build_services()
    client = MCPToolClient(mode="memory")
    try:
        graph = build_graph(svc, mcp_client=client)
        r = run_task(svc, graph, "GC-01 条文内容是什么", session_id="mcp-1")
        assert r["status"] == "success"
        assert [c["tool"] for c in r["trace"]] == ["get_clause"]
        assert r["trace"][0]["source"] == "mcp"
        assert "GC-01" in r["answer"]

        r2 = run_task(svc, graph, "裂缝宽度 0.3mm 怎么处理？", session_id="mcp-2")
        assert r2["trace"][0]["source"] == "mcp"
        assert "GC-01" in r2["answer"]

        # 未封装为 MCP 的工具仍走本地 v1 ToolRegistry
        r3 = run_task(svc, graph, "在 3 号闸门裂缝 0.6mm，报修", session_id="mcp-3")
        assert [c["tool"] for c in r3["trace"]] == ["check_severity", "create_ticket"]
        assert all(c["source"] == "local" for c in r3["trace"])
    finally:
        client.close()


def test_fastapi_mcp_endpoints():
    c = TestClient(app)
    h = {"X-API-Key": "local-dev-key"}

    tools = c.get("/v2/mcp/tools")
    assert tools.status_code == 200
    body = tools.json()
    assert body["mode"] in ("memory", "stdio", "off")
    if body["mode"] != "off":
        assert set(body["tools"][0].keys()) >= {"name", "description", "inputSchema"}

    health = c.get("/v2/health").json()
    assert "mcp" in health

    r = c.post("/v2/task", json={"question": "SL-02 条文内容是什么", "session_id": "http-mcp"}, headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["intent"] == "get_clause"
    assert body["trace"][0]["source"] == "mcp"

    events = c.get("/v2/traces?n=10").json()["events"]
    assert any(e["event"] == "tool.span" and e.get("source") == "mcp" for e in events)


def test_eval_parity_over_mcp():
    from v2.eval.run import evaluate

    local = evaluate("all")
    over_mcp = evaluate("all", mcp_mode="memory")
    assert local["tool_transport"] == "local"
    assert over_mcp["tool_transport"] == "memory"
    assert local["pass_rate"] == over_mcp["pass_rate"] == 1.0
    assert [r["case_id"] for r in local["failures"]] == [r["case_id"] for r in over_mcp["failures"]]
