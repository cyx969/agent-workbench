"""结构化日志：每次请求一行 JSONL，含意图、工具调用轨迹、耗时、结果。"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


class AuditLogger:
    def __init__(self, log_dir: Path):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.log_dir / "requests.jsonl"

    @staticmethod
    def new_request_id() -> str:
        return uuid.uuid4().hex[:12]

    def log(self, record: dict[str, Any]) -> dict[str, Any]:
        record.setdefault("request_id", self.new_request_id())
        record.setdefault("ts", datetime.now(timezone.utc).isoformat())
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def tail(self, n: int = 5) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [json.loads(x) for x in lines[-n:]]


def timed(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> tuple[Any, float]:
    """返回 (结果, 耗时毫秒)，用于性能观测。"""
    start = time.perf_counter()
    result = fn(*args, **kwargs)
    return result, (time.perf_counter() - start) * 1000
