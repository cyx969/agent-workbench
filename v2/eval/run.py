"""v2 分层评测 runner：30 条分层用例 + 失败归因 + JSON/Markdown 报告。

用法：python -m v2.eval.run            # 全量 30 条
      python -m v2.eval.run --layer baseline   # 仅 8 条 v1 baseline
"""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.service import build_services
from v2.src.graph import build_graph, run_task

CASES_PATH = Path(__file__).resolve().parent / "cases.jsonl"
REPORT_DIR = Path(__file__).resolve().parents[2] / "reports"


def load_cases(layer: str = "all") -> list[dict[str, Any]]:
    cases = [json.loads(line) for line in CASES_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    if layer == "baseline":
        return [c for c in cases if c["layer"] == "v1-baseline"]
    if layer == "v2":
        return [c for c in cases if c["layer"] == "v2-layered"]
    return cases


def _diagnose(case: dict[str, Any], result: dict[str, Any], keyword_ok: bool | None) -> str:
    actual_tools = [t["tool"] for t in result["trace"]]
    if case["expected_intent"] in ("clarify", "refuse"):
        return "策略层边界失效：澄清/拒答未命中，需检查 v2/src/policy.py 规则"
    if case["should_refuse"] and actual_tools:
        return "越界未拒答：命中规范关键词后直接检索，未做 YW-01 范围判定"
    expected_tools = case["expected_tools"]
    tool_ok = set(expected_tools).issubset(set(actual_tools)) if expected_tools else not actual_tools
    if not tool_ok:
        return f"工具链路偏差：期望 {expected_tools}，实际 {actual_tools}；检查规则优先级与参数抽取"
    if keyword_ok is False:
        return f"回答证据缺失：未包含期望关键词 {case['expected_answer_keywords']}"
    if result["reflections"]:
        return f"执行轨迹告警：{'; '.join(result['reflections'])}"
    return "未通过"


def evaluate(layer: str = "all", mcp_mode: str | None = None) -> dict[str, Any]:
    # 评测不写业务 SQLite，避免污染长期记忆与任务表
    svc = build_services()
    client = None
    if mcp_mode:
        from v2.src.mcp_client import MCPToolClient

        client = MCPToolClient(mode=mcp_mode)
    graph = build_graph(svc, store=None, mcp_client=client)
    cases = load_cases(layer)
    rows: list[dict[str, Any]] = []
    by_category: dict[str, dict[str, Any]] = defaultdict(lambda: {"total": 0, "passed": 0})

    try:
        for case in cases:
            start = time.perf_counter()
            result = run_task(
                svc,
                graph,
                case["user_input"],
                session_id=f"eval-{case['case_id']}",
                store=None,
                hydrate_memory=False,
            )
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            actual_tools = [t["tool"] for t in result["trace"]]
            expected_tools = case["expected_tools"]
            keywords = case.get("expected_answer_keywords", [])

            intent_ok = result["intent"] == case["expected_intent"]
            tool_ok = set(expected_tools).issubset(set(actual_tools)) if expected_tools else not actual_tools
            keyword_ok = all(k in result["answer"] for k in keywords) if keywords else None
            if case["should_refuse"]:
                passed = (not actual_tools) and (keyword_ok is not False)
            else:
                passed = intent_ok and tool_ok and (keyword_ok is not False)

            row = {
                "case_id": case["case_id"],
                "layer": case["layer"],
                "category": case["category"],
                "question": case["user_input"],
                "expected_intent": case["expected_intent"],
                "pred_intent": result["intent"],
                "expected_tools": expected_tools,
                "pred_tools": actual_tools,
                "intent_ok": intent_ok,
                "tool_ok": tool_ok,
                "keyword_ok": keyword_ok,
                "should_refuse": case["should_refuse"],
                "passed": passed,
                "answer": result["answer"][:160],
                "reflections": result["reflections"],
                "step_count": result["step_count"],
                "latency_ms": latency_ms,
                "diagnosis": "" if passed else _diagnose(case, result, keyword_ok),
            }
            rows.append(row)
            by_category[case["category"]]["total"] += 1
            by_category[case["category"]]["passed"] += int(passed)
    finally:
        if client is not None:
            client.close()

    n = len(rows)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "layer": layer,
        "tool_transport": mcp_mode or "local",
        "total": n,
        "passed": sum(r["passed"] for r in rows),
        "pass_rate": sum(r["passed"] for r in rows) / n if n else 0.0,
        "intent_accuracy": sum(r["intent_ok"] for r in rows) / n if n else 0.0,
        "tool_accuracy": sum(r["tool_ok"] for r in rows) / n if n else 0.0,
        "avg_steps": sum(r["step_count"] for r in rows) / n if n else 0.0,
        "avg_latency_ms": round(sum(r["latency_ms"] for r in rows) / n, 2) if n else 0.0,
        "by_category": {
            k: {**v, "pass_rate": v["passed"] / v["total"]} for k, v in by_category.items()
        },
        "failures": [r for r in rows if not r["passed"]],
        "rows": rows,
    }


def render_report(report: dict[str, Any]) -> str:
    lines = [
        "# agent-workbench v2 分层评测报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 评测范围：{report['layer']}（{report['total']} 条）｜ 工具传输：{report.get('tool_transport', 'local')}",
        f"- 综合通过率：**{report['pass_rate']:.1%}**（{report['passed']}/{report['total']}）",
        f"- 意图准确率：{report['intent_accuracy']:.1%} ｜ 工具调用准确率：{report['tool_accuracy']:.1%}",
        f"- 平均步数：{report['avg_steps']:.2f} ｜ 平均延迟：{report['avg_latency_ms']} ms",
        "",
        "## 分层统计",
        "",
        "| 类别 | 用例数 | 通过数 | 通过率 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for cat, stat in report["by_category"].items():
        lines.append(f"| {cat} | {stat['total']} | {stat['passed']} | {stat['pass_rate']:.0%} |")
    lines += ["", "## 失败明细与归因", ""]
    if not report["failures"]:
        lines.append("无失败用例。")
    else:
        lines.append("| 用例 | 类别 | 问题 | 期望工具 | 实际工具 | 归因 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for r in report["failures"]:
            lines.append(
                f"| {r['case_id']} | {r['category']} | {r['question']} | "
                f"{','.join(r['expected_tools']) or '无'} | {','.join(r['pred_tools']) or '无'} | {r['diagnosis']} |"
            )
    lines += [
        "",
        "## 已知局限",
        "",
        "- 规范库为 16 条离线示例数据，意图识别为规则路由 + Harness 策略层，未接真实 LLM。",
        "- 策略层（编号白名单 / YW-01 拒答 / 歧义澄清）由 3 个 Bad Case 归纳，属可解释边界规则，不是泛化意图分类；换领域需重做策略与评测集。",
        "- 样本量 30 条，指标仅作功能验证与回归基线，不代表生产效果；优化前后对比见 reports/eval_v2_compare.md。",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--layer", choices=["all", "baseline", "v2"], default="all")
    parser.add_argument("--mcp", choices=["memory", "stdio"], default=None,
                        help="经 MCP 协议调用已封装工具，验证与本地工具链路的评测一致性")
    args = parser.parse_args()
    report = evaluate(args.layer, mcp_mode=args.mcp)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "eval_v2.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md = render_report(report)
    (REPORT_DIR / "eval_v2.md").write_text(md, encoding="utf-8")
    print(f"通过率 {report['pass_rate']:.1%} ({report['passed']}/{report['total']}) | "
          f"意图 {report['intent_accuracy']:.1%} | 工具 {report['tool_accuracy']:.1%} | "
          f"平均 {report['avg_latency_ms']} ms")
    print(f"报告已写入 {REPORT_DIR / 'eval_v2.md'}")


if __name__ == "__main__":
    main()
