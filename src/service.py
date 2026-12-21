"""服务装配：把配置、工具、记忆、守卫、Agent 组装成单例，CLI 与 API 共用。"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .agent import Agent
from .audit import AuditLogger
from .config import Settings, get_settings
from .guard import APIKeyGuard, RateLimitError, SlidingWindowLimiter
from .memory import ConversationMemory
from .tools import build_registry


@dataclass
class Services:
    settings: Settings
    agent: Agent
    memory: ConversationMemory
    audit: AuditLogger
    auth: APIKeyGuard
    limiter: SlidingWindowLimiter


def build_services(settings: Settings | None = None) -> Services:
    s = settings or get_settings()
    tools = build_registry(s.data_path, top_k=s.top_k)
    memory = ConversationMemory(window=s.memory_window)
    audit = AuditLogger(s.log_dir)
    agent = Agent(s, tools, memory, audit)
    return Services(
        settings=s,
        agent=agent,
        memory=memory,
        audit=audit,
        auth=APIKeyGuard(s.api_key),
        limiter=SlidingWindowLimiter(limit=s.rate_limit, window=60),
    )


def handle(svc: Services, question: str, session_id: str = "default",
           api_key: str | None = None, client_id: str = "local") -> dict:
    """统一入口：鉴权 -> 限流 -> Agent -> 计时。异常转成结构化响应。"""
    start = time.perf_counter()
    try:
        svc.auth.verify(api_key)
        svc.limiter.check(client_id)
        result = svc.agent.run(question, session_id)
        payload = result.to_dict()
        status = "ok"
    except Exception as exc:
        payload = {"answer": "", "intent": "", "error": f"{type(exc).__name__}: {exc}"}
        status = "error"
    payload["status"] = status
    payload["latency_ms"] = round((time.perf_counter() - start) * 1000, 2)
    return payload
