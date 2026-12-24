"""异步任务 + 幂等控制：后台执行 + SQLite 幂等键 + 超时 + 有限重试。

设计要点：
- 幂等键唯一索引由 SQLite 保证原子性（INSERT OR IGNORE），同一 key 重复提交
  直接回放已存在任务，不会重复起线程、不会重复执行 Agent；
- 调度池与执行池分离，使 future.result(timeout=...) 能真实触发超时边界；
- 仅对瞬时错误（TimeoutError / ConnectionError / OSError）做有限指数退避重试；
- 任务状态、尝试次数、结果与错误全部落 SQLite，服务重启后可查询。
"""

from __future__ import annotations

import concurrent.futures
import time
import uuid
from typing import Any, Callable

from .store import SQLiteStore

RETRYABLE_ERRORS = (TimeoutError, ConnectionError, OSError)


class AsyncTaskManager:
    def __init__(
        self,
        store: SQLiteStore,
        max_workers: int = 4,
        timeout_s: float = 15.0,
        max_retries: int = 2,
        retry_backoff_s: float = 0.05,
    ):
        self.store = store
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.retry_backoff_s = retry_backoff_s
        self._scheduler = concurrent.futures.ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="v2-async-sched"
        )
        self._runner = concurrent.futures.ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="v2-async-run"
        )

    def submit(
        self,
        question: str,
        idempotency_key: str,
        session_id: str = "default",
        runner: Callable[[], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """提交异步任务；相同 idempotency_key 返回既有任务（replayed=True）。"""
        if not question:
            raise ValueError("question 不能为空")
        if not idempotency_key:
            raise ValueError("idempotency_key 不能为空")
        if runner is None:
            raise ValueError("runner 不能为空")

        task_id = f"async-{uuid.uuid4().hex[:12]}"
        row, created = self.store.create_async_task(
            task_id=task_id,
            idempotency_key=idempotency_key,
            session_id=session_id,
            question=question,
            max_retries=self.max_retries,
            timeout_s=self.timeout_s,
        )
        if not created:
            assert row is not None
            return {**row, "replayed": True}
        assert row is not None
        self._scheduler.submit(self._execute, task_id, runner, self.timeout_s, self.max_retries)
        return {**row, "replayed": False}

    def _execute(
        self,
        task_id: str,
        runner: Callable[[], dict[str, Any]],
        timeout_s: float,
        max_retries: int,
    ) -> None:
        error = "未知错误"
        attempts = 0
        for attempt in range(1, max_retries + 2):
            attempts = attempt
            self.store.update_async_task(task_id, status="running", attempts=attempt, error=None)
            future = self._runner.submit(runner)
            try:
                result = future.result(timeout=timeout_s)
            except concurrent.futures.TimeoutError:
                future.cancel()
                error = f"TimeoutError: 任务超过 {timeout_s}s 未返回"
                retryable = True
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                retryable = isinstance(exc, RETRYABLE_ERRORS)
            else:
                self.store.update_async_task(
                    task_id, status="success", attempts=attempts, result=result, error=None
                )
                return

            if not retryable or attempt > max_retries:
                break
            time.sleep(min(self.retry_backoff_s * (2 ** (attempt - 1)), 1.0))
        self.store.update_async_task(task_id, status="failed", attempts=attempts, error=error)

    def get(self, task_id: str) -> dict[str, Any] | None:
        return self.store.get_async_task(task_id)

    def get_by_key(self, idempotency_key: str) -> dict[str, Any] | None:
        return self.store.get_async_task_by_key(idempotency_key)

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        return self.store.list_async_tasks(limit)

    def shutdown(self, wait: bool = False) -> None:
        self._scheduler.shutdown(wait=wait, cancel_futures=True)
        self._runner.shutdown(wait=wait, cancel_futures=True)
