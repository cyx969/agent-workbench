"""LangGraph 状态定义（v2 骨架）。"""
from typing import TypedDict


class AgentState(TypedDict):
    task_id: str
    user_input: str
    plan: list[str]
    messages: list[dict]
    tool_calls: list[dict]
    tool_results: list[dict]
    rag_evidence: list[dict]
    memory: dict
    reflections: list[str]
    step_count: int
    token_budget: int
    final_answer: str | None
    status: str  # running | waiting_confirm | success | failed
