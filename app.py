"""Flask API：/v1/chat、/v1/health、/v1/tools、/v1/logs。

启动：python app.py   默认 http://127.0.0.1:5002
鉴权：Header X-API-Key（默认 local-dev-key）
"""

from __future__ import annotations

import os

from flask import Flask, jsonify, request

from src.service import build_services, handle

app = Flask(__name__)
svc = build_services()


@app.get("/v1/health")
def health():
    return jsonify({"status": "ok", "tools": svc.agent.tools.names(), "version": "1.0.0"})


@app.get("/v1/tools")
def tools():
    return jsonify({"tools": svc.agent.tools.schemas()})


@app.post("/v1/chat")
def chat():
    data = request.get_json(silent=True) or {}
    question = data.get("question", "")
    session_id = data.get("session_id", "default")
    if not question:
        return jsonify({"status": "error", "error": "question 不能为空"}), 400
    result = handle(
        svc,
        question,
        session_id,
        api_key=request.headers.get("X-API-Key"),
        client_id=request.remote_addr or "unknown",
    )
    if result["status"] == "error":
        return jsonify(result), 401 if "AuthError" in result["error"] else 429
    return jsonify(result)


@app.get("/v1/logs")
def logs():
    n = min(int(request.args.get("n", 10)), 100)
    return jsonify({"logs": svc.audit.tail(n)})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5002")), debug=False)
