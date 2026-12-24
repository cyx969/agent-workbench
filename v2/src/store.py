"""SQLite 持久化层：任务状态快照 + 长期会话记忆。

与 v1 的分工：
- v1 ConversationMemory 负责进程内短期滑动窗口（最近 6 轮）
- 本模块负责跨进程持久化：全量对话历史 + 每次任务的状态快照
- 冷启动时可从 messages 表回灌 v1 ConversationMemory，实现「短期窗口 + 长期记忆」
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStore:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else ROOT / "data" / "state.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    user_input TEXT NOT NULL,
                    intent TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'running',
                    step_count INTEGER NOT NULL DEFAULT 0,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_session
                    ON tasks(session_id, updated_at DESC);

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    ts TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session
                    ON messages(session_id, id);

                CREATE TABLE IF NOT EXISTS async_tasks (
                    task_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    session_id TEXT NOT NULL,
                    question TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 2,
                    timeout_s REAL NOT NULL DEFAULT 15.0,
                    result_json TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_async_tasks_status
                    ON async_tasks(status, updated_at DESC);
                """
            )

    def save_task(self, state: dict[str, Any]) -> None:
        now = _now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    task_id, session_id, user_input, intent, status,
                    step_count, state_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    intent=excluded.intent,
                    status=excluded.status,
                    step_count=excluded.step_count,
                    state_json=excluded.state_json,
                    updated_at=excluded.updated_at
                """,
                (
                    state["task_id"],
                    state["session_id"],
                    state["user_input"],
                    state.get("intent", ""),
                    state.get("status", "running"),
                    state.get("step_count", 0),
                    json.dumps(state, ensure_ascii=False),
                    now,
                    now,
                ),
            )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if not row:
            return None
        return {
            "task_id": row["task_id"],
            "session_id": row["session_id"],
            "status": row["status"],
            "state": json.loads(row["state_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT task_id, session_id, user_input, intent, status,
                       step_count, created_at, updated_at
                FROM tasks ORDER BY updated_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def append_message(self, session_id: str, role: str, content: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO messages (session_id, role, content, ts) VALUES (?, ?, ?, ?)",
                (session_id, role, content, _now()),
            )

    def get_messages(self, session_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT role, content, ts FROM messages WHERE session_id = ? ORDER BY id"
        params: tuple[Any, ...] = (session_id,)
        if limit:
            sql += " DESC LIMIT ?"
            params = (session_id, limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        result = [dict(r) for r in rows]
        return list(reversed(result)) if limit else result

    # ---- 异步任务与幂等键 ----

    def create_async_task(
        self,
        task_id: str,
        idempotency_key: str,
        session_id: str,
        question: str,
        max_retries: int = 2,
        timeout_s: float = 15.0,
    ) -> tuple[dict[str, Any] | None, bool]:
        """原子幂等写入：依赖 idempotency_key UNIQUE，返回 (任务行, 是否新建)。"""
        now = _now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO async_tasks (
                    task_id, idempotency_key, session_id, question, status,
                    attempts, max_retries, timeout_s, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?)
                """,
                (task_id, idempotency_key, session_id, question, max_retries, timeout_s, now, now),
            )
            created = cur.rowcount == 1
            key = task_id if created else idempotency_key
        row = self.get_async_task_by_key(key) if not created else self.get_async_task(task_id)
        return row, created

    def get_async_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM async_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._decode_async(row)

    def get_async_task_by_key(self, idempotency_key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM async_tasks WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
        return self._decode_async(row)

    def list_async_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM async_tasks ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._decode_async(r) for r in rows if r is not None]

    def update_async_task(self, task_id: str, **fields: Any) -> None:
        if not fields:
            return
        if "result" in fields:
            fields["result_json"] = json.dumps(fields.pop("result"), ensure_ascii=False)
        fields["updated_at"] = _now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE async_tasks SET {cols} WHERE task_id = ?",
                (*fields.values(), task_id),
            )

    @staticmethod
    def _decode_async(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        raw = d.pop("result_json", None)
        d["result"] = json.loads(raw) if raw else None
        return d
