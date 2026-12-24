"""v2 FastAPI 入口：/v2/task、/v2/task/{id}、/v2/eval、/v2/health、/v2/tools、/v2/logs。

启动：python -m v2.src.app   默认 http://127.0.0.1:5003
鉴权/限流/记忆/审计/工具全部复用仓库根目录的 v1 组件。
"""

from __future__ import annotations

import os
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query

from src.guard import AuthError, RateLimitError
from src.service import build_services

from v2.eval.run import evaluate

from .graph import build_graph, run_task
from .store import SQLiteStore

svc = build_services()
store = SQLiteStore()
graph = build_graph(svc, store=store)
app = FastAPI(title="agent-workbench v2", version="2.0.0-dev")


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
        store=store,
    )


@app.get("/v2/task/{task_id}")
def task_state(task_id: str) -> dict[str, Any]:
    """优先读进程内 checkpoint，未命中则从 SQLite 恢复（跨进程/重启可用）。"""
    config = {"configurable": {"thread_id": task_id}}
    snapshot = graph.get_state(config)
    if snapshot.values:
        return {"task_id": task_id, "source": "checkpoint", "status": snapshot.values["status"], "state": snapshot.values}
    row = store.get_task(task_id)
    if row:
        return {"task_id": task_id, "source": "sqlite", "status": row["status"], "state": row["state"]}
    raise HTTPException(status_code=404, detail=f"未找到任务 {task_id}")


@app.get("/v2/tasks")
def list_tasks(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    return {"tasks": store.list_tasks(limit)}


@app.get("/v2/memory/{session_id}")
def session_memory(session_id: str, limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    return {"session_id": session_id, "messages": store.get_messages(session_id, limit=limit)}


@app.post("/v2/eval")
def evaluate_v2(layer: str = Query(default="all", pattern="^(all|baseline|v2)$")) -> dict[str, Any]:
    """跑 v2/eval/cases.jsonl 分层评测，返回分层指标与失败归因。"""
    return evaluate(layer)


@app.get("/v2/logs")
def logs(n: int = Query(default=10, ge=1, le=100)) -> dict[str, Any]:
    return {"logs": svc.audit.tail(n)}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("V2_PORT", "5003")))
