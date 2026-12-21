"""评测脚本：跑一组标注用例，统计意图准确率、工具命中率、平均延迟，落盘报告。

用法：python -m src.evaluate
"""

from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from .agent import Agent
from .audit import AuditLogger
from .config import Settings
from .memory import ConversationMemory
from .service import build_services

CASES = [
    {"question": "裂缝宽度 0.3mm 怎么处理？", "intent": "search_specs", "tool": "search_specs"},
    {"question": "渗漏流量持续增大怎么办", "intent": "search_specs", "tool": "search_specs"},
    {"question": "GC-01 条文内容是什么", "intent": "get_clause", "tool": "get_clause"},
    {"question": "帮我判定裂缝 0.6mm 严重等级", "intent": "check_severity", "tool": "check_severity"},
    {"question": "现在几点", "intent": "current_time", "tool": "current_time"},
    {"question": "你好", "intent": "chitchat", "tool": None},
    {"question": "查一下工单 WO-20261221-0001 的状态", "intent": "get_ticket", "tool": "get_ticket"},
    {"question": "锈蚀到什么程度要做防腐", "intent": "search_specs", "tool": "search_specs"},
]


def evaluate(agent: Agent) -> dict:
    rows = []
    for case in CASES:
        # 每个用例独立会话，避免记忆互相污染
        result = agent.run(case["question"], session_id=f"eval-{case['intent']}")
        tools = [s.tool for s in result.steps if s.tool]
        intent_ok = result.intent == case["intent"]
        tool_ok = (case["tool"] in tools) if case["tool"] else (len(tools) == 0)
        rows.append({
            **case,
            "pred_intent": result.intent,
            "pred_tools": tools,
            "intent_ok": intent_ok,
            "tool_ok": tool_ok,
            "answer": result.answer[:120],
        })

    n = len(rows)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total": n,
        "intent_accuracy": sum(r["intent_ok"] for r in rows) / n,
        "tool_accuracy": sum(r["tool_ok"] for r in rows) / n,
        "rows": rows,
    }


def render_report(report: dict) -> str:
    lines = [
        "# Agent 评测报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 用例总数：{report['total']}",
        f"- 意图识别准确率：**{report['intent_accuracy']:.0%}**",
        f"- 工具调用准确率：**{report['tool_accuracy']:.0%}**",
        "",
        "| 问题 | 期望意图 | 实际意图 | 工具 | 结果 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in report["rows"]:
        flag = "通过" if r["intent_ok"] and r["tool_ok"] else "失败"
        lines.append(
            f"| {r['question']} | {r['intent']} | {r['pred_intent']} | "
            f"{', '.join(r['pred_tools']) or '-'} | {flag} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    svc = build_services()
    report = evaluate(svc.agent)
    out = Path(svc.settings.log_dir) / "eval_report.md"
    out.write_text(render_report(report), encoding="utf-8")
    (Path(svc.settings.log_dir) / "eval_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"意图准确率 {report['intent_accuracy']:.0%} | 工具准确率 {report['tool_accuracy']:.0%}")
    print(f"报告已写入 {out}")


if __name__ == "__main__":
    main()
