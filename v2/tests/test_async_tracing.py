"""v2 异步幂等 + Langfuse/JSONL 追踪实测。"""

from __future__ import annotations

import json
import time
import uuid

from fastapi.testclient import TestClient

from v2.src.app import app
from v2.src.async_tasks import AsyncTaskManager
from v2.src.store import SQLiteStore
from v2.src.tracing import TraceCollector, to_langfuse_trace_id


def _wait_done(mgr: AsyncTaskManager, task_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = mgr.get(task_id)
        if row and row["status"] in ("success", "failed"):
            return row
        time.sleep(0.02)
    raise AssertionError(f"异步任务 {task_id} 未在 {timeout}s 内完成")


def test_async_idempotency_replays_without_duplicate_execution(tmp_path):
    mgr = AsyncTaskManager(SQLiteStore(tmp_path / "state.db"), timeout_s=2.0)
    calls = []

    def runner():
        calls.append(1)
        return {"answer": "ok", "step_count": 1}

    key = "idem-key-001"
    first = mgr.submit("裂缝 0.3mm 怎么处理？", key, runner=runner)
    second = mgr.submit("裂缝 0.3mm 怎么处理？", key, runner=runner)
    assert first["replayed"] is False
    assert second["replayed"] is True
    assert second["task_id"] == first["task_id"]

    row = _wait_done(mgr, first["task_id"])
    assert row["status"] == "success"
    assert row["result"] == {"answer": "ok", "step_count": 1}
    assert row["attempts"] == 1
    assert len(calls) == 1, "幂等键必须阻止重复执行"
    assert mgr.get_by_key(key)["task_id"] == first["task_id"]
    mgr.shutdown(wait=True)


def test_async_timeout_and_retry(tmp_path):
    mgr = AsyncTaskManager(
        SQLiteStore(tmp_path / "state.db"),
        timeout_s=0.05,
        max_retries=1,
        retry_backoff_s=0.01,
    )
    calls = []

    def flaky_runner():
        calls.append(1)
        if len(calls) == 1:
            time.sleep(0.3)  # 首次超时
        return {"answer": "recovered"}

    row = mgr.submit("慢任务", "flaky-key", runner=flaky_runner)
    done = _wait_done(mgr, row["task_id"])
    assert done["status"] == "success"
    assert done["attempts"] == 2
    assert done["result"] == {"answer": "recovered"}
    mgr.shutdown(wait=True)


def test_async_terminal_failure_on_persistent_timeout(tmp_path):
    mgr = AsyncTaskManager(
        SQLiteStore(tmp_path / "state.db"),
        timeout_s=0.03,
        max_retries=0,
    )
    row = mgr.submit("一直超时", "timeout-key", runner=lambda: time.sleep(0.2))
    done = _wait_done(mgr, row["task_id"])
    assert done["status"] == "failed"
    assert "TimeoutError" in done["error"]
    assert done["attempts"] == 1
    mgr.shutdown(wait=True)


class _FakeSpan:
    def __init__(self):
        self.events = []

    def start_observation(self, **kwargs):
        self.events.append(("child", kwargs))
        return _FakeSpan()

    def update(self, **kwargs):
        self.events.append(("update", kwargs))

    def end(self):
        self.events.append(("end", {}))


class _FakeLangfuseClient:
    def __init__(self):
        self.roots = []

    def start_observation(self, **kwargs):
        span = _FakeSpan()
        self.roots.append((kwargs, span))
        return span

    def flush(self):
        pass


def test_trace_collector_jsonl_and_langfuse_fallback(tmp_path):
    collector = TraceCollector(log_dir=tmp_path)
    assert collector.backend == "jsonl"
    h = collector.trace("task-abc", "裂缝怎么处理", "s1")
    assert len(to_langfuse_trace_id("task-abc")) == 32
    h.tool_span("search_specs", {"query": "裂缝"}, True, "命中 GC-01")
    h.finish("search_specs", "success", "已检索", 1, [], 3.2)
    lines = collector.log_path.read_text(encoding="utf-8").splitlines()
    events = [json.loads(x) for x in lines]
    assert [e["event"] for e in events] == ["task.start", "tool.span", "task.end"]
    assert events[0]["trace_id"] == to_langfuse_trace_id("task-abc")
    assert events[1]["tool"] == "search_specs" and events[1]["ok"] is True

    # 注入 Langfuse 客户端：根 agent span + 子 tool span 均被记录
    fake = _FakeLangfuseClient()
    collector2 = TraceCollector(log_dir=tmp_path, client=fake)
    assert collector2.backend == "langfuse+jsonl"
    h2 = collector2.trace("task-xyz", "BP-01 怎么判定的", "s2")
    h2.tool_span("get_clause", {"clause_id": "BP-01"}, True, "钢筋外露")
    h2.finish("get_clause", "success", "钢筋外露", 1, [], 2.0)
    collector2.flush()
    assert len(fake.roots) == 1
    assert fake.roots[0][0]["name"] == "agent.task"
    assert any(e[0] == "child" and e[1]["name"] == "tool.get_clause" for e in fake.roots[0][1].events)

    # 客户端异常时降级到 JSONL，不抛出
    class _BrokenClient:
        def start_observation(self, **kwargs):
            raise RuntimeError("langfuse down")

    collector3 = TraceCollector(log_dir=tmp_path, client=_BrokenClient())
    h3 = collector3.trace("task-broken", "你好", "s3")
    h3.finish("chitchat", "success", "你好", 0, [], 1.0)
    assert collector3.backend == "jsonl"
    assert "RuntimeError" in (collector3.client_error or "")


def test_fastapi_async_and_trace_endpoints():
    c = TestClient(app)
    h = {"X-API-Key": "local-dev-key"}
    key = "http-idem-" + uuid.uuid4().hex[:10]

    r1 = c.post(
        "/v2/task/async",
        json={"question": "裂缝宽度 0.3mm 怎么处理？", "session_id": "http-async"},
        headers={**h, "Idempotency-Key": key},
    )
    assert r1.status_code == 202
    body1 = r1.json()
    assert body1["replayed"] is False

    r2 = c.post(
        "/v2/task/async",
        json={"question": "裂缝宽度 0.3mm 怎么处理？", "session_id": "http-async"},
        headers={**h, "Idempotency-Key": key},
    )
    assert r2.status_code == 200
    assert r2.json()["replayed"] is True
    assert r2.json()["task_id"] == body1["task_id"]

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        st = c.get(f"/v2/task/async/{body1['task_id']}").json()
        if st["status"] in ("success", "failed"):
            break
        time.sleep(0.02)
    assert st["status"] == "success"
    assert st["result"]["intent"] == "search_specs"
    assert "GC-01" in st["result"]["answer"]

    assert c.get("/v2/tasks/async?limit=5").status_code == 200
    traces = c.get("/v2/traces?n=10").json()
    assert traces["backend"] in ("jsonl", "langfuse+jsonl")
    assert any(e["event"] == "task.end" and e["task_id"] == body1["task_id"] for e in traces["events"])
    health = c.get("/v2/health").json()
    assert "tracing" in health and "async_pool" in health
