"""v2 LangGraph 编排：显式状态 + 条件边 + checkpoint + 步数预算 + 失败归因。

复用 v1 组件（不复制业务实现）：
- src.service.build_services：装配 Settings / ToolRegistry / ConversationMemory / AuditLogger / Agent
- src.agent.Agent.recognize / _plan / _compose：意图识别、规则规划、回答合成
- src.tools.ToolRegistry.call：工具调用与异常隔离
- src.memory.ConversationMemory、src.audit.AuditLogger：会话记忆与 JSONL 审计

v2 新增的只是 Harness 层：StateGraph 状态机、条件路由、checkpoint、轨迹归因、预算边界。
"""

from __future__ import annotations

import time
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from src.agent import Agent, Step
from src.service import Services, build_services

from .policy import decide_policy
from .state import AgentState
from .store import SQLiteStore
from .tracing import TraceCollector


def _resolve_args(arguments: dict[str, Any], prev_result: dict[str, Any]) -> dict[str, Any]:
    """解析 {{prev.field}} 形式的上一步结果注入（与 v1 语义一致）。"""
    return {
        k: (
            prev_result.get(v.strip("{}").split(".")[-1])
            if isinstance(v, str) and v.startswith("{{")
            else v
        )
        for k, v in arguments.items()
    }


def _steps_from_state(state: AgentState) -> list[Step]:
    """AgentState -> v1 Step 列表，使 v1 的 _compose 可直接复用。"""
    steps: list[Step] = []
    for call, res in zip(state["tool_calls"], state["tool_results"]):
        steps.append(
            Step(
                thought=call["thought"],
                tool=call["tool"],
                arguments=call["arguments"],
                observation=res["observation"],
            )
        )
    return steps


def build_graph(
    svc: Services,
    store: SQLiteStore | None = None,
    checkpointer=None,
    mcp_client=None,
):
    """构造带 checkpoint、可选 SQLite 持久化与 MCP Client 的 LangGraph 状态机。"""
    agent: Agent = svc.agent
    if checkpointer is None:
        checkpointer = MemorySaver()
    mcp_tools = set(mcp_client.tool_names()) if mcp_client is not None else set()

    def planner(state: AgentState) -> dict[str, Any]:
        # Harness 策略层优先：编号白名单 / 越界拒答 / 歧义澄清
        decision = decide_policy(state["user_input"], svc.settings.data_path)
        if decision is not None:
            plan = [
                {"thought": s.thought, "tool": s.tool, "arguments": s.arguments}
                for s in decision.plan
            ]
            return {
                "intent": decision.intent,
                "plan": plan,
                "policy_answer": decision.answer,
                "reflections": state["reflections"] + [decision.reason],
                "status": "running",
            }
        intent = agent.recognize(state["user_input"])
        steps = agent._plan(state["user_input"], intent)
        plan = [
            {"thought": s.thought, "tool": s.tool, "arguments": s.arguments}
            for s in steps
        ]
        return {"intent": intent, "plan": plan, "policy_answer": None, "status": "running"}

    def route_after_plan(state: AgentState) -> str:
        idx = state["step_count"]
        if idx >= len(state["plan"]) or state["plan"][idx]["tool"] is None:
            return "compose"
        if idx >= state["max_steps"]:
            return "budget_exceeded"
        return "tool_node"

    def tool_node(state: AgentState) -> dict[str, Any]:
        idx = state["step_count"]
        step = state["plan"][idx]
        results = state["tool_results"]
        last_result = results[-1]["result"] if results else None
        prev_result = last_result if isinstance(last_result, dict) else {}
        args = _resolve_args(step["arguments"], prev_result)

        source = "mcp" if step["tool"] in mcp_tools else "local"
        resp = mcp_client.call(step["tool"], **args) if source == "mcp" else svc.agent.tools.call(step["tool"], **args)
        if resp["ok"]:
            result = resp["result"]
            observation = str(result)[:300]
            evidence = (
                result.get("hits", [])
                if step["tool"] == "search_specs" and isinstance(result, dict)
                else []
            )
        else:
            result = None
            observation = f"调用失败：{resp['error']}"
            evidence = []

        return {
            "tool_calls": state["tool_calls"]
            + [{"thought": step["thought"], "tool": step["tool"], "arguments": args, "source": source}],
            "tool_results": state["tool_results"]
            + [
                {
                    "ok": resp["ok"],
                    "result": result,
                    "observation": observation,
                    "error": resp.get("error"),
                    "source": source,
                }
            ],
            "rag_evidence": state["rag_evidence"] + evidence,
            "step_count": idx + 1,
        }

    def route_after_tool(state: AgentState) -> str:
        if not state["tool_results"][-1]["ok"]:
            return "reflect"
        if state["step_count"] >= len(state["plan"]):
            return "compose"
        if state["step_count"] >= state["max_steps"]:
            return "budget_exceeded"
        return "tool_node"

    def reflect(state: AgentState) -> dict[str, Any]:
        """轨迹归因：把失败步骤写进 state.reflections，供评测与调试。"""
        last = state["tool_results"][-1]
        reason = f"step {state['step_count']} 工具调用失败：{last['error']}"
        return {"reflections": state["reflections"] + [reason]}

    def compose(state: AgentState) -> dict[str, Any]:
        # 策略层直接回答（澄清/拒答），零工具调用
        if state.get("policy_answer"):
            answer = state["policy_answer"]
        # 失败轨迹不做成功合成，给出可解释的中断说明
        elif state["tool_results"] and not state["tool_results"][-1]["ok"]:
            answer = f"执行中断：{state['reflections'][-1]}"
        elif state["intent"] == "search_specs":
            # 从显式 state 取检索证据，避免依赖 v1 Agent 实例上的 _last_hits 可变属性
            hits = state["rag_evidence"]
            if not hits:
                answer = "本库未收录该问题，请补充规范条文后重试。"
            else:
                lines = [
                    f"{i}. [{h['clause_id']}] {h['title']}：{h['content']}"
                    for i, h in enumerate(hits, 1)
                ]
                answer = "已检索规范库，相关条文如下：\n" + "\n".join(lines) + "\n请以条文编号为准执行处置。"
        else:
            answer = agent._compose(state["user_input"], state["intent"], _steps_from_state(state))

        svc.memory.add(state["session_id"], "user", state["user_input"])
        svc.memory.add(state["session_id"], "assistant", answer)
        if store is not None:
            store.append_message(state["session_id"], "user", state["user_input"])
            store.append_message(state["session_id"], "assistant", answer)
            store.save_task(state)
        svc.audit.log(
            {
                "request_id": state["task_id"],
                "session_id": state["session_id"],
                "question": state["user_input"],
                "intent": state["intent"],
                "tools": [c["tool"] for c in state["tool_calls"]],
                "steps": state["step_count"],
                "answer_len": len(answer),
                "version": "v2",
            }
        )
        return {"final_answer": answer, "status": "success"}

    def budget_exceeded(state: AgentState) -> dict[str, Any]:
        if store is not None:
            store.save_task(state)
        return {
            "final_answer": f"已超出步数预算（max_steps={state['max_steps']}），终止执行。",
            "reflections": state["reflections"] + ["step budget exceeded"],
            "status": "failed",
        }

    builder = StateGraph(AgentState)
    builder.add_node("planner", planner)
    builder.add_node("tool_node", tool_node)
    builder.add_node("reflect", reflect)
    builder.add_node("compose", compose)
    builder.add_node("budget_exceeded", budget_exceeded)

    builder.set_entry_point("planner")
    builder.add_conditional_edges(
        "planner",
        route_after_plan,
        {"tool_node": "tool_node", "compose": "compose", "budget_exceeded": "budget_exceeded"},
    )
    builder.add_conditional_edges(
        "tool_node",
        route_after_tool,
        {
            "tool_node": "tool_node",
            "reflect": "reflect",
            "compose": "compose",
            "budget_exceeded": "budget_exceeded",
        },
    )
    builder.add_edge("reflect", "compose")
    builder.add_edge("compose", END)
    builder.add_edge("budget_exceeded", END)
    return builder.compile(checkpointer=checkpointer)


def run_task(
    svc: Services,
    graph,
    question: str,
    session_id: str = "default",
    task_id: str | None = None,
    store: SQLiteStore | None = None,
    hydrate_memory: bool = True,
    tracer: TraceCollector | None = None,
) -> dict[str, Any]:
    """执行一次任务，返回可观测结果；checkpoint 以 task_id 为 thread_id。"""
    request_id = svc.audit.new_request_id()
    tid = task_id or request_id
    start = time.perf_counter()
    handle = tracer.trace(tid, question, session_id) if tracer is not None else None

    # 冷启动回灌：进程内短期记忆为空时，从 SQLite 长期记忆恢复最近 window 轮
    if store is not None and hydrate_memory and not svc.memory.turns(session_id):
        limit = svc.settings.memory_window * 2
        for turn in store.get_messages(session_id, limit=limit):
            svc.memory.add(session_id, turn["role"], turn["content"])
    initial: AgentState = {
        "task_id": tid,
        "session_id": session_id,
        "user_input": question,
        "intent": "",
        "plan": [],
        "policy_answer": None,
        "messages": [],
        "tool_calls": [],
        "tool_results": [],
        "rag_evidence": [],
        "memory": {},
        "reflections": [],
        "step_count": 0,
        "max_steps": svc.settings.max_tool_steps,
        "token_budget": 8000,
        "final_answer": None,
        "status": "running",
    }
    config = {"configurable": {"thread_id": tid}}
    try:
        graph.invoke(initial, config=config)
        final = graph.get_state(config).values
        result = {
            "task_id": tid,
            "status": final["status"],
            "answer": final["final_answer"] or "",
            "intent": final["intent"],
            "trace": final["tool_calls"],
            "tool_results": final["tool_results"],
            "rag_evidence": final["rag_evidence"],
            "reflections": final["reflections"],
            "step_count": final["step_count"],
            "latency_ms": round((time.perf_counter() - start) * 1000, 2),
        }
    except Exception as exc:
        if handle is not None:
            handle.finish(
                intent="",
                status="failed",
                answer="",
                step_count=0,
                reflections=[f"{type(exc).__name__}: {exc}"],
                latency_ms=round((time.perf_counter() - start) * 1000, 2),
            )
        raise

    if store is not None:
        store.save_task(final)
    if handle is not None:
        for call, res in zip(result["trace"], result["tool_results"]):
            handle.tool_span(
                tool=call["tool"],
                arguments=call["arguments"],
                ok=res["ok"],
                observation=res["observation"],
                source=call.get("source", "local"),
            )
        handle.finish(
            intent=result["intent"],
            status=result["status"],
            answer=result["answer"],
            step_count=result["step_count"],
            reflections=result["reflections"],
            latency_ms=result["latency_ms"],
        )
    return result


def default_services() -> tuple[Services, Any]:
    """便捷入口：返回 (v1 装配好的服务, v2 编译好的图)，默认启用 SQLite 持久化。"""
    svc = build_services()
    return svc, build_graph(svc, store=SQLiteStore())
