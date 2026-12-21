"""请求守卫：API Key 鉴权 + 滑动窗口限流（真实服务必备的边界能力）。"""

from __future__ import annotations

import time
from collections import defaultdict, deque


class AuthError(Exception):
    pass


class RateLimitError(Exception):
    pass


class APIKeyGuard:
    def __init__(self, api_key: str):
        self.api_key = api_key

    def verify(self, key: str | None) -> None:
        if key != self.api_key:
            raise AuthError("无效或缺失的 API Key")


class SlidingWindowLimiter:
    """按 client_id 限流：window 秒最多 limit 次。"""

    def __init__(self, limit: int = 60, window: int = 60):
        if limit < 1:
            raise ValueError("limit 必须 >= 1")
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_id: str) -> bool:
        now = time.time()
        q = self._hits[client_id]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True

    def check(self, client_id: str) -> None:
        if not self.allow(client_id):
            raise RateLimitError(f"请求过于频繁：{self.window}s 内最多 {self.limit} 次")

    def remaining(self, client_id: str) -> int:
        q = self._hits.get(client_id, deque())
        return max(0, self.limit - len(q))
