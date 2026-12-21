"""Agent 主链路测试：意图识别、工具调用、轨迹、多轮记忆。"""

import pytest

from src.agent import Agent
from src.audit import AuditLogger
from src.config import Settings
from src.memory import ConversationMemory
from src.service import build_services, handle
from src.tools import build_registry


@pytest.fixture(scope="module")
def svc():
    return build_services()


@pytest.mark.parametrize("question,intent", [
    ("裂缝宽度 0.3mm 怎么处理？", "search_specs"),
    ("GC-01 条文内容是什么", "get_clause"),
    ("帮我判定裂缝 0.6mm 严重等级", "check_severity"),
    ("现在几点", "current_time"),
    ("查一下工单 WO-20261221-0001 的状态", "get_ticket"),
    ("你好", "chitchat"),
])
def test_intent_recognition(svc, question, intent):
    assert svc.agent.recognize(question) == intent


def test_search_specs_returns_clause(svc):
    r = svc.agent.run("裂缝宽度 0.3mm 怎么处理？", session_id="t-search")
    assert r.intent == "search_specs"
    assert "GC-01" in r.answer
    assert r.steps[0].tool == "search_specs"
    assert r.steps[0].observation


def test_trace_is_recorded(svc):
    r = svc.agent.run("现在几点", session_id="t-trace")
    d = r.to_dict()
    assert isinstance(d["trace"], list) and d["trace"]
    assert d["trace"][0]["tool"] == "current_time"
    assert d["request_id"]


def test_multi_turn_memory(svc):
    svc.memory.clear("t-multi")
    svc.agent.run("我的裂缝是 0.3mm", session_id="t-multi")
    svc.agent.run("那严重吗", session_id="t-multi")
    turns = svc.memory.turns("t-multi")
    assert len(turns) == 4
    assert turns[0].role == "user" and turns[-1].role == "assistant"


def test_create_ticket_flow(svc):
    r = svc.agent.run("在A渠段发现锈蚀，报修", session_id="t-ticket")
    assert r.intent == "create_ticket"
    assert any(s.tool == "create_ticket" for s in r.steps)
    assert "WO-" in r.answer
