"""v2 FastAPI 入口：/v2/task、/v2/task/{id}、/v2/eval、/v2/health、/v2/tools、/v2/logs。

启动：python -m v2.src.app   默认 http://127.0.0.1:5003
鉴权/限流/记忆/审计/工具全部复用仓库根目录的 v1 组件。
"""

from __future__ import annotations

import json
import os
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from src.guard import AuthError, RateLimitError
from src.service import build_services

from v2.eval.run import evaluate

from .async_tasks import AsyncTaskManager
from .graph import build_graph, run_task
from .mcp_client import MCPToolClient
from .store import SQLiteStore
from .tracing import TraceCollector

svc = build_services()
store = SQLiteStore()
tracer = TraceCollector()
async_mgr = AsyncTaskManager(
    store,
    timeout_s=float(os.getenv("AGENT_ASYNC_TIMEOUT_S", "15")),
    max_retries=int(os.getenv("AGENT_ASYNC_MAX_RETRIES", "2")),
)

# MCP Client：memory（进程内 MCP 协议）/ stdio（独立子进程）/ off（仅本地 v1 工具）
MCP_MODE = os.getenv("MCP_MODE", "memory")
mcp_client = None
mcp_error = None
if MCP_MODE != "off":
    try:
        mcp_client = MCPToolClient(mode=MCP_MODE)
    except Exception as exc:
        mcp_error = f"{type(exc).__name__}: {exc}"

graph = build_graph(svc, store=store, mcp_client=mcp_client)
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
        "tracing": tracer.backend,
        "trace_client_error": tracer.client_error,
        "async_pool": "ThreadPoolExecutor + SQLite idempotency",
        "mcp": {
            "mode": MCP_MODE,
            "tools": mcp_client.tool_names() if mcp_client else [],
            "error": mcp_error,
        },
        "tools": svc.agent.tools.names(),
    }


@app.get("/v2/tools")
def tools() -> dict[str, Any]:
    return {"tools": svc.agent.tools.schemas()}


@app.get("/v2/mcp/tools")
def mcp_tools() -> dict[str, Any]:
    """查看通过 MCP 协议暴露/接入的工具及其 JSON Schema。"""
    return {
        "mode": MCP_MODE,
        "tools": mcp_client.list_tools() if mcp_client else [],
        "error": mcp_error,
    }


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
        tracer=tracer,
    )


@app.post("/v2/task/async")
def task_async(
    body: dict[str, Any],
    x_api_key: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None),
    client_id: str = Query(default="local"),
) -> JSONResponse:
    """提交异步任务；Idempotency-Key 相同则回放既有任务，不重复执行。"""
    _guard(x_api_key, client_id)
    question = body.get("question", "")
    if not question:
        raise HTTPException(status_code=400, detail="question 不能为空")
    key = idempotency_key or body.get("idempotency_key")
    if not key:
        raise HTTPException(status_code=400, detail="缺少 Idempotency-Key")
    session_id = body.get("session_id", "default")

    def runner() -> dict[str, Any]:
        return run_task(
            svc,
            graph,
            question=question,
            session_id=session_id,
            task_id=async_mgr.get_by_key(key)["task_id"],  # type: ignore[index]
            store=store,
            tracer=tracer,
        )

    row = async_mgr.submit(question, key, session_id=session_id, runner=runner)
    return JSONResponse(status_code=200 if row["replayed"] else 202, content=row)


@app.get("/v2/task/async/{task_id}")
def async_task_state(task_id: str) -> dict[str, Any]:
    row = async_mgr.get(task_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"未找到异步任务 {task_id}")
    return row


@app.get("/v2/tasks/async")
def list_async_tasks(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    return {"tasks": async_mgr.list(limit)}


@app.get("/v2/traces")
def traces(n: int = Query(default=10, ge=1, le=100)) -> dict[str, Any]:
    """读取 JSONL 兜底追踪事件，便于无 Langfuse 服务时本地核验。"""
    if not tracer.log_path.exists():
        return {"events": []}
    lines = tracer.log_path.read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines[-n:] if line.strip()]
    return {"backend": tracer.backend, "events": events}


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
