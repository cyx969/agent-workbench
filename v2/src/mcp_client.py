"""MCP Client：以标准 MCP 协议连接 Server，供 v2 Harness 调用工具。

支持两种传输：
- memory：进程内 MCP 协议会话（create_connected_server_and_client_session），零子进程，适合服务内嵌与测试
- stdio：子进程运行 `python -m v2.mcp_server`，真实跨进程 MCP 协议，适合部署与外接客户端

同步接口由独立事件循环线程驱动；会话生命周期由单一 owner 协程持有，
避免 anyio 取消作用域跨任务退出问题。MCP 不可用时调用方自动回退本地 v1 ToolRegistry。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

ROOT = Path(__file__).resolve().parents[2]


class MCPToolClient:
    def __init__(self, mode: str = "memory", server: Any = None, timeout_s: float = 10.0):
        if mode not in ("memory", "stdio"):
            raise ValueError(f"不支持的 MCP 模式: {mode}")
        self.mode = mode
        self._server = server
        self.timeout_s = timeout_s
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._session: ClientSession | None = None
        self._tool_schemas: list[dict[str, Any]] = []
        self._stop: asyncio.Event | None = None
        self._closed = False

        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="mcp-client-loop")
        self._thread.start()
        if not self._ready.wait(timeout=timeout_s):
            self.close()
            raise TimeoutError(f"MCP ({mode}) 会话初始化超时")
        if self._error is not None:
            err = self._error
            self.close()
            raise RuntimeError(f"MCP ({mode}) 会话初始化失败: {err}")

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._owner())
        finally:
            pending = asyncio.all_tasks(self._loop)
            for t in pending:
                t.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))

    async def _owner(self) -> None:
        self._stop = asyncio.Event()
        try:
            async with AsyncExitStack() as stack:
                if self.mode == "stdio":
                    params = StdioServerParameters(
                        command=sys.executable,
                        args=["-m", "v2.mcp_server"],
                        cwd=str(ROOT),
                        env=os.environ.copy(),
                    )
                    read, write = await stack.enter_async_context(stdio_client(params))
                    session = await stack.enter_async_context(ClientSession(read, write))
                else:
                    if self._server is None:
                        from v2.mcp_server import build_mcp_server

                        self._server = build_mcp_server()
                    session = await stack.enter_async_context(
                        create_connected_server_and_client_session(self._server)
                    )
                await session.initialize()
                listed = await session.list_tools()
                self._tool_schemas = [
                    {
                        "name": t.name,
                        "description": t.description,
                        "inputSchema": t.inputSchema,
                    }
                    for t in listed.tools
                ]
                self._session = session
                self._ready.set()
                await self._stop.wait()
        except BaseException as exc:
            self._error = exc
            self._ready.set()

    def _submit(self, coro: Any) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=self.timeout_s)

    def tool_names(self) -> list[str]:
        return [t["name"] for t in self._tool_schemas]

    def list_tools(self) -> list[dict[str, Any]]:
        return list(self._tool_schemas)

    def call(self, name: str, **kwargs: Any) -> dict[str, Any]:
        """按 MCP 协议调用工具，返回与 v1 ToolRegistry.call 一致的结构。"""
        if self._session is None:
            return {"ok": False, "tool": name, "error": "MCP session 未建立"}
        if name not in self.tool_names():
            return {"ok": False, "tool": name, "error": f"MCP 未暴露工具: {name}"}

        async def _call() -> dict[str, Any]:
            assert self._session is not None
            resp = await self._session.call_tool(name, arguments=kwargs)
            text = "".join(getattr(c, "text", "") for c in resp.content)
            if resp.isError:
                return {"ok": False, "tool": name, "error": text or "MCP tool error"}
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                return {"ok": True, "tool": name, "result": text}
            if isinstance(payload, dict) and "ok" in payload:
                return payload
            return {"ok": True, "tool": name, "result": payload}

        try:
            return self._submit(_call())
        except Exception as exc:
            return {"ok": False, "tool": name, "error": f"{type(exc).__name__}: {exc}"}

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(timeout=self.timeout_s)
        self._loop.close()
