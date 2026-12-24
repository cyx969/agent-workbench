"""v2 Harness 实测：图编排、状态/预算边界、checkpoint、FastAPI 端点。"""

from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from src.service import build_services
from v2.eval.run import evaluate, load_cases
from v2.src.app import app
from v2.src.graph import build_graph, default_services, run_task
from v2.src.store import SQLiteStore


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


def test_sqlite_persistence_and_cold_start(tmp_path):
    db = tmp_path / "state.db"
    svc1 = build_services()
    store1 = SQLiteStore(db)
    graph1 = build_graph(svc1, store=store1)
    r = run_task(
        svc1, graph1, "裂缝宽度 0.3mm 怎么处理？",
        session_id="persist-s1", task_id="persist-task-1", store=store1,
    )
    assert r["status"] == "success"

    # 模拟进程重启：新的服务/图/Store 实例，读同一份 SQLite
    svc2 = build_services()
    store2 = SQLiteStore(db)
    graph2 = build_graph(svc2, store=store2)
    row = store2.get_task("persist-task-1")
    assert row and row["state"]["status"] == "success"
    assert row["state"]["task_id"] == "persist-task-1"
    msgs = store2.get_messages("persist-s1")
    assert len(msgs) == 2 and msgs[0]["role"] == "user" and msgs[1]["role"] == "assistant"

    # 冷启动回灌：内存为空时从 SQLite 恢复短期窗口
    run_task(svc2, graph2, "GC-01 条文内容是什么", session_id="persist-s1", store=store2)
    assert len(svc2.memory.turns("persist-s1")) >= 3


def test_layered_eval_30_cases():
    assert len(load_cases("all")) == 30
    assert len(load_cases("baseline")) == 8
    assert len(load_cases("v2")) == 22
    report = evaluate("all")
    assert report["total"] == 30
    assert len(report["by_category"]) == 9
    assert report["pass_rate"] >= 0.85
    assert all(f["diagnosis"] for f in report["failures"])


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
    assert st.json()["source"] in ("checkpoint", "sqlite")

    assert c.get("/v2/tasks?limit=5").status_code == 200
    mem = c.get("/v2/memory/api-t1")
    assert mem.status_code == 200 and len(mem.json()["messages"]) >= 2

    ev = c.post("/v2/eval")
    assert ev.status_code == 200
    res = ev.json()
    assert res["total"] == 30
    assert res["pass_rate"] >= 0.85

    logs = c.get("/v2/logs?n=3")
    assert logs.status_code == 200
    assert len(logs.json()["logs"]) <= 3
