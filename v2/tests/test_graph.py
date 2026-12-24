"""v2 Harness 实测：图编排、状态/预算边界、checkpoint、FastAPI 端点。"""

from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from src.service import build_services
from v2.src.app import app
from v2.src.graph import build_graph, default_services, run_task


def test_single_tool_and_trace():
    svc, graph = default_services()
    r = run_task(svc, graph, "裂缝宽度 0.3mm 怎么处理？", session_id="t1")
    assert r["status"] == "success"
    assert r["intent"] == "search_specs"
    assert r["step_count"] == 1
    assert r["trace"][0]["tool"] == "search_specs"
    assert r["rag_evidence"], "检索证据应写入显式 state"
    assert "GC-01" in r["answer"]


def test_multi_step_with_prev_injection():
    svc, graph = default_services()
    r = run_task(svc, graph, "在 3 号闸门裂缝 0.6mm，报修", session_id="t2")
    assert r["status"] == "success"
    assert [t["tool"] for t in r["trace"]] == ["check_severity", "create_ticket"]
    assert r["trace"][1]["arguments"]["level"] == "严重"
    assert "WO-" in r["answer"]


def test_chitchat_no_tool():
    svc, graph = default_services()
    r = run_task(svc, graph, "你好", session_id="t3")
    assert r["status"] == "success"
    assert r["intent"] == "chitchat"
    assert r["trace"] == []


def test_checkpoint_state_recoverable():
    svc, graph = default_services()
    r = run_task(svc, graph, "GC-01 条文内容是什么", task_id="task-fixed-001")
    snapshot = graph.get_state({"configurable": {"thread_id": "task-fixed-001"}})
    assert snapshot.values["status"] == "success"
    assert snapshot.values["task_id"] == "task-fixed-001"
    assert r["trace"][0]["tool"] == "get_clause"


def test_step_budget_boundary():
    svc = build_services()
    svc = replace(svc, settings=replace(svc.settings, max_tool_steps=1))
    graph = build_graph(svc)
    r = run_task(svc, graph, "在 3 号闸门裂缝 0.6mm，报修", session_id="t4")
    assert r["status"] == "failed"
    assert r["step_count"] == 1
    assert "步数预算" in r["answer"]


def test_fastapi_endpoints():
    c = TestClient(app)
    h = {"X-API-Key": "local-dev-key"}

    assert c.get("/v2/health").json()["engine"] == "langgraph"
    assert len(c.get("/v2/tools").json()["tools"]) == 6
    assert c.post("/v2/task", json={"question": "你好"}).status_code == 401

    r = c.post(
        "/v2/task",
        json={"question": "裂缝宽度 0.3mm 怎么处理？", "session_id": "api-t1"},
        headers=h,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "success" and body["intent"] == "search_specs"

    st = c.get(f"/v2/task/{body['task_id']}")
    assert st.status_code == 200
    assert st.json()["state"]["status"] == "success"

    ev = c.post("/v2/eval")
    assert ev.status_code == 200
    res = ev.json()
    assert res["total"] == 8
    assert res["intent_accuracy"] == 1.0
    assert res["tool_accuracy"] == 1.0

    logs = c.get("/v2/logs?n=3")
    assert logs.status_code == 200
    assert len(logs.json()["logs"]) <= 3
