"""会话记忆：按 session_id 保存多轮对话，滑动窗口防止无限增长。"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable


@dataclass
class Turn:
    role: str  # user / assistant
    content: str
    ts: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict:
        return {"role": self.role, "content": self.content, "ts": self.ts}


class ConversationMemory:
    def __init__(self, window: int = 6):
        if window < 1:
            raise ValueError("window 必须 >= 1")
        self.window = window
        self._sessions: dict[str, deque[Turn]] = defaultdict(lambda: deque(maxlen=window * 2))

    def add(self, session_id: str, role: str, content: str) -> None:
        self._sessions[session_id].append(Turn(role=role, content=content))

    def turns(self, session_id: str) -> list[Turn]:
        return list(self._sessions.get(session_id, []))

    def context(self, session_id: str) -> str:
        """拼成给 Agent 的对话上下文（最近 window 轮）。"""
        turns = self.turns(session_id)[-self.window * 2 :]
        return "\n".join(f"{t.role}: {t.content}" for t in turns)

    def clear(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def active_sessions(self) -> Iterable[str]:
        return list(self._sessions.keys())
