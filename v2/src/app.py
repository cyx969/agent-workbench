"""v2 FastAPI 入口：/v2/task、/v2/task/{id}、/v2/eval、/v2/health、/v2/tools、/v2/logs。

启动：python -m v2.src.app   默认 http://127.0.0.1:5003
鉴权/限流/记忆/审计/工具全部复用仓库根目录的 v1 组件。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query

from src.guard import AuthError, RateLimitError
from src.service import build_services

from .graph import build_graph, run_task

svc = build_services()
graph = build_graph(svc)
app = FastAPI(title="agent-workbench v2", version="2.0.0-dev")

CASES_PATH = Path(__file__).resolve().parents[1] / "eval" / "cases.jsonl"


def _guard(api_key: str | None, client_id: str) -> None:
    try:
        svc.auth.verify(api_key)
        svc.limiter.check(client_id)
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except RateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@app.get("/v2/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": "2.0.0-dev",
        "engine": "langgraph",
        "checkpointer": "MemorySaver",
        "tools": svc.agent.tools.names(),
    }


@app.get("/v2/tools")
def tools() -> dict[str, Any]:
    return {"tools": svc.agent.tools.schemas()}


@app.post("/v2/task")
def task(
    body: dict[str, Any],
    x_api_key: str | None = Header(default=None),
    client_id: str = Query(default="local"),
) -> dict[str, Any]:
    _guard(x_api_key, client_id)
    question = body.get("question", "")
    if not question:
        raise HTTPException(status_code=400, detail="question 不能为空")
    return run_task(
        svc,
        graph,
        question=question,
        session_id=body.get("session_id", "default"),
        task_id=body.get("task_id"),
    )


@app.get("/v2/task/{task_id}")
def task_state(task_id: str) -> dict[str, Any]:
    config = {"configurable": {"thread_id": task_id}}
    snapshot = graph.get_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=404, detail=f"未找到任务 {task_id}")
    return {"task_id": task_id, "status": snapshot.values["status"], "state": snapshot.values}


@app.post("/v2/eval")
def evaluate_v2() -> dict[str, Any]:
    """跑 v2/eval/cases.jsonl 中从 v1 迁移的 8 条 baseline，输出 intent/tool 准确率。"""
    cases = [
        json.loads(line)
        for line in CASES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and json.loads(line)["case_id"].startswith("v1-")
    ]
    rows = []
    for c in cases:
        result = run_task(svc, graph, c["user_input"], session_id=f"eval-{c['case_id']}")
        actual_tools = [t["tool"] for t in result["trace"]]
        expected_tools = c["expected_tools"]
        intent_ok = result["intent"] == c["expected_intent"]
        tool_ok = set(expected_tools).issubset(set(actual_tools)) if expected_tools else not actual_tools
        rows.append(
            {
                "case_id": c["case_id"],
                "question": c["user_input"],
                "expected_intent": c["expected_intent"],
                "pred_intent": result["intent"],
                "expected_tools": expected_tools,
                "pred_tools": actual_tools,
                "intent_ok": intent_ok,
                "tool_ok": tool_ok,
                "reflections": result["reflections"],
            }
        )
    n = len(rows)
    return {
        "total": n,
        "intent_accuracy": sum(r["intent_ok"] for r in rows) / n if n else 0.0,
        "tool_accuracy": sum(r["tool_ok"] for r in rows) / n if n else 0.0,
        "rows": rows,
    }


@app.get("/v2/logs")
def logs(n: int = Query(default=10, ge=1, le=100)) -> dict[str, Any]:
    return {"logs": svc.audit.tail(n)}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("V2_PORT", "5003")))
