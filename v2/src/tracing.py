"""可观测层：Langfuse trace + JSONL 兜底。

设计原则：
- 默认走 JSONL 本地追踪（reports/traces_v2.jsonl），零外部依赖、离线可复现；
- 配置了 LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY 时自动启用 Langfuse 上报，
  根 span 为 agent.task，每次工具调用为子 span（tool.*），含意图、轨迹、反思与延迟；
- Langfuse 初始化或上报失败时降级到 JSONL，不影响主链路。

Langfuse 5.x 的 trace_id 必须是 32 位小写十六进制，因此将任意 task_id 做确定性哈希映射。
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def to_langfuse_trace_id(task_id: str) -> str:
    """把任意 task_id 映射成 Langfuse 要求的 32 位小写 hex trace_id。"""
    return hashlib.md5(task_id.encode("utf-8")).hexdigest()


class TraceCollector:
    def __init__(
        self,
        log_dir: str | Path | None = None,
        client: Any = None,
        client_error: str | None = None,
    ):
        self.log_path = Path(log_dir or ROOT / "reports") / "traces_v2.jsonl"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._client: Any = None
        self._client_error: str | None = client_error

        if client is not None:
            self._client = client
        else:
            pk = os.getenv("LANGFUSE_PUBLIC_KEY")
            sk = os.getenv("LANGFUSE_SECRET_KEY")
            if pk and sk:
                try:
                    from langfuse import Langfuse
                    from langfuse.types import TraceContext  # noqa: F401 - 验证 SDK 可用

                    self._client = Langfuse(
                        public_key=pk,
                        secret_key=sk,
                        host=os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com"),
                        release="2.0.0-dev",
                    )
                except Exception as exc:  # 依赖缺失 / 配置异常时降级
                    self._client = None
                    self._client_error = f"{type(exc).__name__}: {exc}"

    @property
    def backend(self) -> str:
        if self._client is not None:
            return "langfuse+jsonl"
        return "jsonl"

    @property
    def client_error(self) -> str | None:
        return self._client_error

    def _write(self, event: dict[str, Any]) -> None:
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def trace(self, task_id: str, question: str, session_id: str) -> "TraceHandle":
        """开启一次任务追踪；返回句柄供记录工具 span 与结束状态。"""
        trace_id = to_langfuse_trace_id(task_id)
        root = None
        if self._client is not None:
            try:
                from langfuse.types import TraceContext

                root = self._client.start_observation(
                    name="agent.task",
                    as_type="agent",
                    trace_context=TraceContext(trace_id=trace_id),
                    input={"question": question, "session_id": session_id},
                    metadata={"task_id": task_id, "version": "v2"},
                )
            except Exception as exc:
                self._client = None
                self._client_error = f"{type(exc).__name__}: {exc}"
                root = None

        self._write(
            {
                "event": "task.start",
                "ts": _now(),
                "task_id": task_id,
                "trace_id": trace_id,
                "session_id": session_id,
                "user_input": question,
                "backend": self.backend,
            }
        )
        return TraceHandle(self, task_id, trace_id, root)

    def flush(self) -> None:
        if self._client is not None:
            try:
                self._client.flush()
            except Exception as exc:
                self._client_error = f"flush failed: {type(exc).__name__}: {exc}"


class TraceHandle:
    def __init__(self, collector: TraceCollector, task_id: str, trace_id: str, root: Any):
        self.collector = collector
        self.task_id = task_id
        self.trace_id = trace_id
        self.root = root

    def tool_span(
        self,
        tool: str,
        arguments: dict[str, Any],
        ok: bool,
        observation: str,
        source: str = "local",
    ) -> None:
        self.collector._write(
            {
                "event": "tool.span",
                "ts": _now(),
                "task_id": self.task_id,
                "trace_id": self.trace_id,
                "tool": tool,
                "source": source,
                "arguments": arguments,
                "ok": ok,
                "observation": observation[:300],
            }
        )
        if self.root is not None:
            try:
                span = self.root.start_observation(
                    name=f"tool.{tool}",
                    as_type="tool",
                    input=arguments,
                    metadata={"ok": ok, "source": source},
                    level="DEFAULT" if ok else "ERROR",
                )
                span.update(output={"observation": observation[:300]})
                span.end()
            except Exception as exc:
                self.collector._client = None
                self.collector._client_error = f"{type(exc).__name__}: {exc}"
                self.root = None

    def finish(
        self,
        intent: str,
        status: str,
        answer: str,
        step_count: int,
        reflections: list[str],
        latency_ms: float,
    ) -> None:
        self.collector._write(
            {
                "event": "task.end",
                "ts": _now(),
                "task_id": self.task_id,
                "trace_id": self.trace_id,
                "intent": intent,
                "status": status,
                "answer_len": len(answer),
                "step_count": step_count,
                "reflections": reflections,
                "latency_ms": latency_ms,
            }
        )
        if self.root is not None:
            try:
                self.root.update(
                    output={"answer": answer[:500], "status": status},
                    metadata={
                        "intent": intent,
                        "step_count": step_count,
                        "reflections": reflections,
                        "latency_ms": latency_ms,
                    },
                    level="DEFAULT" if status == "success" else "ERROR",
                )
                self.root.end()
            except Exception as exc:
                self.collector._client = None
                self.collector._client_error = f"{type(exc).__name__}: {exc}"
                self.root = None
