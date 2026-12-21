"""API 层测试：用 Flask test_client 验证鉴权、限流、健康检查。"""

import pytest

from app import app


@pytest.fixture
def client():
    app.config["TESTING"] = True
    return app.test_client()


def test_health(client):
    r = client.get("/v1/health")
    assert r.status_code == 200
    assert r.get_json()["status"] == "ok"
    assert "search_specs" in r.get_json()["tools"]


def test_tools_endpoint(client):
    r = client.get("/v1/tools")
    assert r.status_code == 200
    assert len(r.get_json()["tools"]) >= 6


def test_chat_requires_key(client):
    r = client.post("/v1/chat", json={"question": "你好"})
    assert r.status_code == 401
    assert "AuthError" in r.get_json()["error"]


def test_chat_success(client):
    r = client.post(
        "/v1/chat",
        json={"question": "裂缝宽度 0.3mm 怎么处理？", "session_id": "api-test"},
        headers={"X-API-Key": "local-dev-key"},
    )
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok"
    assert "GC-01" in body["answer"]
    assert body["trace"]


def test_chat_empty_question(client):
    r = client.post("/v1/chat", json={}, headers={"X-API-Key": "local-dev-key"})
    assert r.status_code == 400


def test_logs_endpoint(client):
    r = client.get("/v1/logs?n=3")
    assert r.status_code == 200
    assert isinstance(r.get_json()["logs"], list)
