"""LangGraph 状态定义（v2 骨架）。

与 v1 的衔接：v1 `src/agent.py` 的 Step / AgentResult 保存每步
thought / tool / arguments / observation，v2 的 tool_calls / tool_results /
messages 应作为其超集，并提供 Step -> AgentState 的兼容转换，避免两套轨迹结构并行。
"""
from typing import TypedDict


class AgentState(TypedDict):
    task_id: str
    session_id: str
    user_input: str
    intent: str
    plan: list[dict]
    policy_answer: str | None  # 策略层直接回答（澄清/拒答），为空则走常规执行与合成
    messages: list[dict]
    tool_calls: list[dict]
    tool_results: list[dict]
    rag_evidence: list[dict]
    memory: dict
    reflections: list[str]
    step_count: int
    max_steps: int
    token_budget: int
    final_answer: str | None
    status: str  # running | waiting_confirm | success | failed
