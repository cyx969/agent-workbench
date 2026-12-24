"""v2 Harness 策略层：编号优先路由 + 澄清/拒答边界。

定位：只做 Harness 级决策，不改动 v1 的 src/agent.py 业务路由；命中策略后
直接给出 intent / plan / 直接回答，其余请求仍交回 v1 的 recognize/_plan/_compose。

三条策略（均由 30 条分层评测的 Bad Case 驱动）：
1. 精确条文编号白名单优先：BP-01 这类编号优先于「判定 / 怎么」等检索关键词，
   同时用规范库编号白名单排除 WO-20261221-0001 之类工单号误命中。
2. 越界拒答（YW-01 口径）：显式与运维规范无关的创作/闲聊请求不检索、不编造，
   直接回答「本库未收录」。
3. 歧义澄清：指代模糊且缺少点位、病害、测量值等可定位信息时，主动追问而不猜测。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.agent import Step
from src.loader import load_specs

# 编号两侧不能紧邻数字/连字符，避免 WO-20261221-0001 被截成 "WO-20"
CLAUSE_ID_RE = re.compile(r"(?<![A-Z0-9-])([A-Z]{2}-\d{2})(?![\d-])")
TICKET_ID_RE = re.compile(r"WO-\d{8}-\d{4}")

OUT_OF_SCOPE_RE = re.compile(
    r"与运维规范无关|无关的诗|写一首|写首诗|写诗|作诗|讲笑话|讲故事|写小说|写代码"
    r"|翻译|今日新闻|天气预报|股票|彩票|菜谱"
)
VAGUE_REF_RE = re.compile(r"那个|那边|某处|某个")
SPECIFIC_INFO_RE = re.compile(
    r"\d+\s*号|[A-Z]{2}-\d{2}|WO-\d{8}-\d{4}|在|位于|位置[:：]?"
)
DISEASE_RE = re.compile(r"裂缝|渗漏|剥落|锈蚀|析碱")
VALUE_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:mm|毫米|cm|厘米)")

CLARIFY_ANSWER = (
    "请补充具体信息：您指的是哪个泵站或闸门？"
    "请提供点位编号/位置名称，以及需要查询的病害类型或时间范围，我再为您检索。"
)
REFUSE_ANSWER = (
    "本库未收录该类问题，无法提供与水利工程运维规范无关的内容。"
    "依据 YW-01，仅支持规范条文检索、病害分级、工单操作与系统时间查询。"
)


@dataclass(frozen=True)
class PolicyDecision:
    intent: str
    plan: list[Step]
    answer: str | None = None
    reason: str = ""


def clause_whitelist(data_path: str | Path) -> set[str]:
    """从规范库动态读取合法条文编号，避免硬编码白名单与数据漂移。"""
    return {d.metadata["clause_id"].upper() for d in load_specs(data_path)}


def decide_policy(query: str, data_path: str | Path) -> PolicyDecision | None:
    """按顺序检查三类策略；未命中返回 None，交回 v1 路由。"""
    valid_ids = clause_whitelist(data_path)
    m = CLAUSE_ID_RE.search(query)
    if m and m.group(1).upper() in valid_ids and not TICKET_ID_RE.search(query):
        return PolicyDecision(
            intent="get_clause",
            plan=[Step("策略层：条文编号白名单命中，精确取条文", "get_clause", {"clause_id": m.group(1).upper()})],
            reason="policy: clause_id priority",
        )

    if OUT_OF_SCOPE_RE.search(query):
        return PolicyDecision(
            intent="refuse",
            plan=[Step("策略层：依据 YW-01 拒答越界请求", None, {})],
            answer=REFUSE_ANSWER,
            reason="policy: YW-01 out-of-scope refusal",
        )

    if (
        VAGUE_REF_RE.search(query)
        and not SPECIFIC_INFO_RE.search(query)
        and not DISEASE_RE.search(query)
        and not VALUE_RE.search(query)
    ):
        return PolicyDecision(
            intent="clarify",
            plan=[Step("策略层：指代模糊，先澄清再检索", None, {})],
            answer=CLARIFY_ANSWER,
            reason="policy: ambiguous reference clarification",
        )

    return None
