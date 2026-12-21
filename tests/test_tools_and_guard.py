"""工具层与守卫层测试。"""

import pytest

from src.config import ROOT
from src.guard import APIKeyGuard, AuthError, RateLimitError, SlidingWindowLimiter
from src.tools import build_registry


@pytest.fixture(scope="module")
def registry():
    return build_registry(ROOT / "data" / "ops_specs.md", top_k=3)


def test_tool_registry_names(registry):
    names = registry.names()
    assert "search_specs" in names
    assert "create_ticket" in names
    assert names == sorted(names)


def test_search_specs_hits(registry):
    r = registry.call("search_specs", query="渗漏")
    assert r["ok"]
    assert r["result"]["count"] >= 1
    assert all("clause_id" in h for h in r["result"]["hits"])


def test_unknown_tool(registry):
    r = registry.call("not_exist")
    assert not r["ok"]
    assert "available" in r


def test_check_severity_levels(registry):
    assert registry.call("check_severity", disease="裂缝", value=0.1)["result"]["level"] == "一般"
    assert registry.call("check_severity", disease="裂缝", value=0.4)["result"]["level"] == "较重"
    assert registry.call("check_severity", disease="裂缝", value=0.8)["result"]["level"] == "严重"


def test_check_severity_invalid(registry):
    r = registry.call("check_severity", disease="裂缝", value=-1)
    assert not r["ok"] and "error" in r


def test_tool_schema_export(registry):
    schemas = registry.schemas()
    assert schemas[0]["type"] == "function"
    assert "parameters" in schemas[0]["function"]


def test_api_key_guard():
    guard = APIKeyGuard("secret")
    guard.verify("secret")
    with pytest.raises(AuthError):
        guard.verify("wrong")
    with pytest.raises(AuthError):
        guard.verify(None)


def test_rate_limiter():
    limiter = SlidingWindowLimiter(limit=2, window=60)
    assert limiter.allow("c1")
    assert limiter.allow("c1")
    assert not limiter.allow("c1")
    assert limiter.remaining("c1") == 0
    assert limiter.allow("c2")  # 不同 client 互不影响


def test_rate_limiter_invalid():
    with pytest.raises(ValueError):
        SlidingWindowLimiter(limit=0)
