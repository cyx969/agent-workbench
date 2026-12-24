"""MCP Server：把 v1 ToolRegistry 中的规范检索工具按 MCP 协议对外暴露。

启动（stdio，供任意 MCP Client 接入）：
    python -m v2.mcp_server

暴露工具（复用 v1 真实实现，不复制业务逻辑）：
- search_specs(query): 按关键词检索水利工程运维规范条文
- get_clause(clause_id): 按条文编号精确获取条文全文
"""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from src.service import build_services


def build_mcp_server() -> FastMCP:
    """构造 MCP Server 实例（测试可直接在进程内连接，生产可 stdio 运行）。"""
    svc = build_services()
    tools = svc.agent.tools
    mcp = FastMCP("agent-workbench-specs")

    @mcp.tool(
        name="search_specs",
        description=tools._tools["search_specs"]["description"],
    )
    def search_specs(query: str) -> str:
        resp = tools.call("search_specs", query=query)
        return json.dumps(resp, ensure_ascii=False)

    @mcp.tool(
        name="get_clause",
        description=tools._tools["get_clause"]["description"],
    )
    def get_clause(clause_id: str) -> str:
        resp = tools.call("get_clause", clause_id=clause_id)
        return json.dumps(resp, ensure_ascii=False)

    return mcp


if __name__ == "__main__":
    build_mcp_server().run(transport="stdio")
