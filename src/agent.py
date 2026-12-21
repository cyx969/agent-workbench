"""Agent 主循环：意图识别 -> 工具规划 -> 逐步执行 -> 轨迹记录 -> 汇总回答。

不依赖大模型：用规则路由模拟 Function Calling 的“模型决定调用哪个工具”，
把 Agent 的核心机制（规划/执行/观察/反思）完整暴露出来，便于面试讲解与评测。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .audit import AuditLogger
from .config import Settings
from .guard import RateLimitError
from .memory import ConversationMemory
from .tools import ToolRegistry, parse_args


@dataclass
class Step:
    thought: str
    tool: str | None
    arguments: dict[str, Any] = field(default_factory=dict)
    observation: str = ""


@dataclass
class AgentResult:
    answer: str
    intent: str
    session_id: str
    request_id: str
    steps: list[Step]
    latency_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "answer": self.answer,
            "intent": self.intent,
            "session_id": self.session_id,
            "request_id": self.request_id,
            "latency_ms": round(self.latency_ms, 2),
            "trace": [
                {
                    "thought": s.thought,
                    "tool": s.tool,
                    "arguments": s.arguments,
                    "observation": s.observation,
                }
                for s in self.steps
            ],
        }


class Agent:
    INTENT_RULES = [
        ("create_ticket", r"报修|创建工单|建工单|派单|上报(病害|问题)"),
        ("get_ticket", r"工单.{0,8}(状态|进度|查)|查.{0,4}工单|WO-\d{8}-\d{4}"),
        ("check_severity", r"严重(程度|等级|吗|么)|分级|判定|严不严重"),
        ("current_time", r"现在(几|什么)点|当前时间|现在时间|utc"),
        ("get_clause", r"[A-Z]{2}-\d{2}"),
        ("search_specs", r"怎么|如何|处理|处置|标准|规范|规定|要求|频率|多久|什么(情况|程度|条件)|防腐|锈蚀|渗漏|裂缝|剥落|析碱|检索|查"),
    ]

    def __init__(self, settings: Settings, tools: ToolRegistry, memory: ConversationMemory, audit: AuditLogger):
        self.settings = settings
        self.tools = tools
        self.memory = memory
        self.audit = audit

    def recognize(self, query: str) -> str:
        for intent, pattern in self.INTENT_RULES:
            if re.search(pattern, query, re.IGNORECASE):
                return intent
        return "chitchat"

    def _disease_and_value(self, query: str) -> tuple[str, float]:
        disease_m = re.search(r"(裂缝|渗漏|剥落|锈蚀|析碱)", query)
        disease = disease_m.group(1) if disease_m else "未指明病害"
        value_m = re.search(r"(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米)?", query)
        value = float(value_m.group(1)) if value_m else 0.0
        if re.search(r"cm|厘米", query, re.IGNORECASE):
            value *= 10
        return disease, value

    def _plan(self, query: str, intent: str) -> list[Step]:
        """规则式规划：决定调用哪些工具、传什么参数。"""
        ctx = self.memory.context(query) if False else ""  # 预留：多轮上下文注入点
        if intent == "create_ticket":
            disease, value = self._disease_and_value(query)
            location_m = re.search(r"(?:在|位于|位置[:：]?)\s*([^\s，。,；;]{2,20})", query)
            location = location_m.group(1) if location_m else "未指明位置"
            return [
                Step("用户要上报病害，先判定严重等级以便工单分级", "check_severity", {"disease": disease, "value": value}),
                Step("拿到等级后创建工单", "create_ticket", {"disease": disease, "location": location, "level": "{{prev.level}}"}),
            ]
        if intent == "get_ticket":
            m = re.search(r"(WO-\d{8}-\d{4})", query)
            return [Step("查询工单状态", "get_ticket", {"ticket_id": m.group(1) if m else "unknown"})]
        if intent == "check_severity":
            disease, value = self._disease_and_value(query)
            return [Step("按测量值与病害类型判定等级", "check_severity", {"disease": disease, "value": value})]
        if intent == "current_time":
            return [Step("调用系统时间工具", "current_time", {})]
        if intent == "get_clause":
            m = re.search(r"([A-Z]{2}-\d{2})", query, re.IGNORECASE)
            return [Step("按编号精确取条文", "get_clause", {"clause_id": m.group(1).upper() if m else ""})]
        if intent == "search_specs":
            return [Step("检索规范库，取回带编号的条文", "search_specs", {"query": query})]
        return [Step("普通对话，无需调用工具", None, {})]

    def run(self, query: str, session_id: str = "default") -> AgentResult:
        request_id = self.audit.new_request_id()
        intent = self.recognize(query)
        self.memory.add(session_id, "user", query)
        steps = self._plan(query, intent)[: self.settings.max_tool_steps]

        prev_result: dict[str, Any] = {}
        self._last_hits: list[dict[str, Any]] = []
        for step in steps:
            if step.tool is None:
                step.observation = "无需工具"
                continue
            # 支持上一步结果注入（如工单等级）
            args = {
                k: (prev_result.get(v.strip("{}").split(".")[-1]) if isinstance(v, str) and v.startswith("{{") else v)
                for k, v in step.arguments.items()
            }
            step.arguments = args
            resp = self.tools.call(step.tool, **args)
            if resp["ok"]:
                prev_result = resp["result"] if isinstance(resp["result"], dict) else {}
                if step.tool == "search_specs" and isinstance(resp["result"], dict):
                    self._last_hits = resp["result"].get("hits", [])
                step.observation = str(resp["result"])[:300]
            else:
                step.observation = f"调用失败：{resp['error']}"

        answer = self._compose(query, intent, steps)
        self.memory.add(session_id, "assistant", answer)

        record = {
            "request_id": request_id,
            "session_id": session_id,
            "question": query,
            "intent": intent,
            "tools": [s.tool for s in steps if s.tool],
            "steps": len(steps),
            "answer_len": len(answer),
        }
        self.audit.log(record)

        return AgentResult(
            answer=answer,
            intent=intent,
            session_id=session_id,
            request_id=request_id,
            steps=steps,
            latency_ms=0.0,
        )

    def _compose(self, query: str, intent: str, steps: list[Step]) -> str:
        if intent == "chitchat":
            return "我是水利工程运维助手，可以帮你查规范、判病害等级、建工单。试着问：裂缝宽度 0.3mm 怎么处理？"
        last = steps[-1]
        if intent == "search_specs" and last.tool == "search_specs":
            # 从工具的原始返回里取结构化 hits，避免直接打印 dict 字符串
            hits = self._last_hits
            if not hits:
                return "本库未收录该问题，请补充规范条文后重试。"
            lines = [
                f"{i}. [{h['clause_id']}] {h['title']}：{h['content']}"
                for i, h in enumerate(hits, 1)
            ]
            return "已检索规范库，相关条文如下：\n" + "\n".join(lines) + "\n请以条文编号为准执行处置。"
        if intent == "create_ticket":
            ticket = next((s.observation for s in steps if s.tool == "create_ticket"), "")
            level = next((s.observation for s in steps if s.tool == "check_severity"), "")
            return f"已完成上报。\n{level}\n工单：{ticket}"
        if intent in ("check_severity", "get_ticket", "get_clause", "current_time"):
            return last.observation or "未获得结果"
        return last.observation or "未获得结果"
