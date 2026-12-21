"""工具层：装饰器注册 + 统一调用入口 + JSON Schema 导出（对齐 Function Calling 范式）。

工具全部离线实现，无外部 API；新增工具只需 @tool 装饰，Agent 与评测自动可见。
"""

from __future__ import annotations

import functools
import json
import re
from datetime import datetime, timezone
from typing import Any, Callable

from langchain_community.retrievers import TFIDFRetriever
from langchain_core.documents import Document

from .loader import load_specs


class ToolRegistry:
    """工具注册表：name -> (callable, description, parameters schema)。"""

    def __init__(self) -> None:
        self._tools: dict[str, dict[str, Any]] = {}

    def tool(self, name: str, description: str, parameters: dict[str, Any]):
        def deco(fn: Callable[..., Any]):
            self._tools[name] = {
                "fn": fn,
                "description": description,
                "parameters": parameters,
            }

            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                return fn(*args, **kwargs)

            return wrapper

        return deco

    def call(self, name: str, **kwargs: Any) -> dict[str, Any]:
        if name not in self._tools:
            return {"ok": False, "error": f"未知工具: {name}", "available": self.names()}
        try:
            result = self._tools[name]["fn"](**kwargs)
            return {"ok": True, "tool": name, "result": result}
        except Exception as exc:  # 工具异常不应击穿 Agent 主循环
            return {"ok": False, "tool": name, "error": f"{type(exc).__name__}: {exc}"}

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": meta["description"],
                    "parameters": meta["parameters"],
                },
            }
            for name, meta in sorted(self._tools.items())
        ]


def _build_retriever(data_path, top_k: int) -> TFIDFRetriever:
    docs: list[Document] = load_specs(data_path)
    if not docs:
        raise ValueError("规范库为空")
    texts = [f"{d.metadata['title']} {d.page_content}" for d in docs]
    return TFIDFRetriever.from_texts(
        texts,
        metadatas=[d.metadata for d in docs],
        tfidf_params={"analyzer": "char_wb", "ngram_range": (1, 3)},
        k=top_k,
    )


def build_registry(data_path, top_k: int = 3) -> ToolRegistry:
    """构造内置工具集。检索器在闭包内复用，避免每次调用重建 TF-IDF 矩阵。"""
    registry = ToolRegistry()
    retriever = _build_retriever(data_path, top_k)

    @registry.tool(
        name="search_specs",
        description="按关键词检索水利工程运维规范条文，返回带编号的条文与相似度。",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string", "description": "检索关键词"}},
            "required": ["query"],
        },
    )
    def search_specs(query: str) -> dict[str, Any]:
        docs = retriever.invoke(query)
        return {
            "hits": [
                {
                    "clause_id": d.metadata["clause_id"],
                    "title": d.metadata["title"],
                    "content": d.page_content[:180],
                }
                for d in docs
            ],
            "count": len(docs),
        }

    @registry.tool(
        name="get_clause",
        description="按条文编号精确获取一条运维规范全文。",
        parameters={
            "type": "object",
            "properties": {"clause_id": {"type": "string", "description": "如 GC-01"}},
            "required": ["clause_id"],
        },
    )
    def get_clause(clause_id: str) -> dict[str, Any]:
        for d in retriever.docs:  # type: ignore[attr-defined]
            if d.metadata["clause_id"].upper() == clause_id.upper():
                return {"clause_id": clause_id, "title": d.metadata["title"], "content": d.page_content}
        return {"clause_id": clause_id, "content": "未找到该编号条文"}

    @registry.tool(
        name="check_severity",
        description="根据病害描述与测量值判定严重等级（一般/较重/严重），用于工单分级。",
        parameters={
            "type": "object",
            "properties": {
                "disease": {"type": "string", "description": "病害类型，如裂缝、渗漏"},
                "value": {"type": "number", "description": "测量值，如裂缝宽度 mm"},
            },
            "required": ["disease", "value"],
        },
    )
    def check_severity(disease: str, value: float) -> dict[str, Any]:
        if value < 0:
            raise ValueError("测量值不能为负数")
        level = "严重" if value >= 0.5 else ("较重" if value >= 0.3 else "一般")
        return {"disease": disease, "value": value, "level": level, "rule": "≥0.5mm 严重；0.3-0.5mm 较重；<0.3mm 一般"}

    @registry.tool(
        name="create_ticket",
        description="创建运维工单，返回工单号与优先级（演示用，数据存在内存中）。",
        parameters={
            "type": "object",
            "properties": {
                "disease": {"type": "string", "description": "病害类型"},
                "location": {"type": "string", "description": "位置描述"},
                "level": {"type": "string", "description": "严重等级"},
            },
            "required": ["disease", "location", "level"],
        },
    )
    def create_ticket(disease: str, location: str, level: str) -> dict[str, Any]:
        seq = len(_TICKETS) + 1
        ticket_id = f"WO-{datetime.now(timezone.utc):%Y%m%d}-{seq:04d}"
        ticket = {
            "ticket_id": ticket_id,
            "disease": disease,
            "location": location,
            "level": level,
            "status": "待派单",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _TICKETS[ticket_id] = ticket
        return ticket

    @registry.tool(
        name="get_ticket",
        description="按工单号查询工单当前状态。",
        parameters={
            "type": "object",
            "properties": {"ticket_id": {"type": "string", "description": "如 WO-20261221-0001"}},
            "required": ["ticket_id"],
        },
    )
    def get_ticket(ticket_id: str) -> dict[str, Any]:
        return _TICKETS.get(ticket_id, {"ticket_id": ticket_id, "status": "不存在"})

    @registry.tool(
        name="current_time",
        description="获取当前 UTC 时间，用于工单时间戳与日志。",
        parameters={"type": "object", "properties": {}},
    )
    def current_time() -> dict[str, Any]:
        return {"utc": datetime.now(timezone.utc).isoformat()}

    return registry


_TICKETS: dict[str, dict[str, Any]] = {}


def parse_args(query: str, pattern: str, cast: Callable[[str], Any] = str) -> dict[str, Any] | None:
    """轻量参数解析：从自然语言抽取工具参数，供规则式 Router 使用。"""
    m = re.search(pattern, query)
    if not m:
        return None
    return {k: cast(v) if v is not None else "" for k, v in m.groupdict().items()}


def dump_schemas(registry: ToolRegistry) -> str:
    return json.dumps(registry.schemas(), ensure_ascii=False, indent=2)
