"""Tool executors for server plugins and device/server MCP tools."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
import re
import sys
from abc import ABC, abstractmethod
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict

from loguru import logger

from app.config import config
from app.core.providers.tools.unified.register import (
    Action,
    ActionResponse,
    all_function_registry,
)
from app.core.providers.tools.context import set_connection, reset_connection
from app.core.providers.tools.device_mcp_manager import (
    device_tool_prefix,
    get_device_mcp_manager,
)

try:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    from mcp.client.streamable_http import streamable_http_client
    from mcp.types import PaginatedRequestParams

    HAS_MCP = True
except ImportError:
    HAS_MCP = False


class ToolExecutor(ABC):
    """Interface implemented by tool executors."""

    @abstractmethod
    async def execute(
        self, conn: Any, tool_name: str, arguments: Dict[str, Any]
    ) -> Any:
        ...


class ServerPluginExecutor(ToolExecutor):
    async def execute(
        self, conn: Any, tool_name: str, arguments: Dict[str, Any]
    ) -> ActionResponse:
        item = all_function_registry.get(tool_name)
        if not item:
            return ActionResponse(
                Action.NOTFOUND,
                result=f"Không có tool '{tool_name}'.",
            )
        context_token = set_connection(conn)
        try:
            result = await item.func(**arguments)
            if isinstance(result, ActionResponse):
                return result
            return ActionResponse(Action.REQLLM, result=str(result))
        except TypeError as e:
            return ActionResponse(Action.ERROR, result=f"Tham số sai: {e}")
        except Exception as e:
            return ActionResponse(Action.ERROR, result=f"Lỗi: {e}")
        finally:
            reset_connection(context_token)


@dataclass(frozen=True)
class MCPToolBinding:
    name: str
    description: str
    input_schema: dict[str, Any]
    server_name: str
    original_name: str
    timeout_seconds: float


class ServerMCPExecutor(ToolExecutor):
    """Keeps configured MCP server sessions alive and exposes their tools."""

    def __init__(self):
        self._sessions: dict[str, Any] = {}
        self._stacks: dict[str, AsyncExitStack] = {}
        self._tools: dict[str, MCPToolBinding] = {}
        self._initialize_lock = asyncio.Lock()

    @staticmethod
    def _public_tool_name(server_name: str, tool_name: str) -> str:
        server_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", server_name).strip("_") or "server"
        tool_slug = re.sub(r"[^A-Za-z0-9_-]+", "_", tool_name).strip("_") or "tool"
        public_name = f"mcp_{server_slug}_{tool_slug}"
        if len(public_name) > 64:
            digest = hashlib.sha256(
                f"{server_name}:{tool_name}".encode("utf-8")
            ).hexdigest()[:8]
            public_name = f"{public_name[:55]}_{digest}"
        return public_name

    async def _list_tools(self, session: Any) -> list[Any]:
        tools = []
        cursor = None
        seen_cursors: set[str] = set()
        while True:
            params = PaginatedRequestParams(cursor=cursor) if cursor else None
            page = await session.list_tools(params=params)
            tools.extend(page.tools)
            cursor = page.next_cursor
            if not cursor:
                return tools
            if cursor in seen_cursors:
                raise RuntimeError("MCP server returned a repeated tools/list cursor")
            seen_cursors.add(cursor)

    async def _connect_server(self, server: dict[str, Any]) -> None:
        name = str(server.get("name", "")).strip()
        transport = str(server.get("transport", "")).strip().lower()
        if not name:
            raise ValueError("Mỗi mcp_servers entry cần có name.")
        if transport not in {"stdio", "http"}:
            raise ValueError(f"MCP server '{name}' có transport không hỗ trợ: {transport!r}")

        timeout = float(server.get("timeout_seconds", 30.0))
        stack = AsyncExitStack()
        await stack.__aenter__()
        try:
            if transport == "stdio":
                command = str(server.get("command", "")).strip()
                if not command:
                    raise ValueError(f"MCP server '{name}' thiếu command.")
                command_path = Path(command)
                if not command_path.is_absolute():
                    command_path = Path(server.get("cwd") or ".") / command_path
                if command_path.name.lower().startswith("python") and not command_path.exists():
                    logger.warning(
                        f"MCP server '{name}': command '{command}' không tồn tại, "
                        f"dùng sys.executable ({sys.executable})"
                    )
                    command = sys.executable
                args = server.get("args", [])
                if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
                    raise ValueError(f"MCP server '{name}' args phải là danh sách chuỗi.")
                env = server.get("env")
                if env is not None and (
                    not isinstance(env, dict)
                    or not all(isinstance(key, str) and isinstance(value, str) for key, value in env.items())
                ):
                    raise ValueError(f"MCP server '{name}' env phải là object chuỗi.")
                parameters = StdioServerParameters(
                    command=command,
                    args=args,
                    env=env,
                    cwd=server.get("cwd"),
                )
                streams = await stack.enter_async_context(stdio_client(parameters))
            else:
                url = str(server.get("url", "")).strip()
                if not url:
                    raise ValueError(f"MCP server '{name}' thiếu url.")
                streams = await stack.enter_async_context(streamable_http_client(url))

            session = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
            await asyncio.wait_for(session.initialize(), timeout=timeout)
            discovered = await asyncio.wait_for(self._list_tools(session), timeout=timeout)

            new_tools: dict[str, MCPToolBinding] = {}
            for tool in discovered:
                public_name = self._public_tool_name(name, tool.name)
                if public_name in self._tools or public_name in new_tools:
                    raise ValueError(f"Trùng tên MCP tool sau khi chuẩn hóa: {public_name}")
                input_schema = tool.input_schema
                if not isinstance(input_schema, dict):
                    input_schema = {"type": "object", "properties": {}}
                new_tools[public_name] = MCPToolBinding(
                    name=public_name,
                    description=tool.description or "",
                    input_schema=input_schema,
                    server_name=name,
                    original_name=tool.name,
                    timeout_seconds=timeout,
                )

            self._sessions[name] = session
            self._stacks[name] = stack
            self._tools.update(new_tools)
            logger.info(f"Server MCP '{name}': đăng ký {len(new_tools)} tool")
        except BaseException:
            try:
                await stack.aclose()
            except Exception as cleanup_error:
                logger.error(f"Lỗi cleanup MCP server '{name}': {cleanup_error}")
            raise

    async def initialize(self) -> int:
        async with self._initialize_lock:
            if self._sessions:
                return len(self._tools)
            configured_servers = config._get("mcp_servers", default=[])
            if not isinstance(configured_servers, list):
                raise ValueError("mcp_servers phải là danh sách.")
            if not all(isinstance(server, dict) for server in configured_servers):
                raise ValueError("Mọi phần tử trong mcp_servers phải là object.")
            servers = [
                server for server in configured_servers
                if server.get("enabled", True)
            ]
            if not servers:
                return 0
            if not HAS_MCP:
                raise RuntimeError(
                    "Có mcp_servers được bật nhưng MCP SDK chưa cài. Cài dependency 'mcp'."
                )

            names = [str(server.get("name", "")).strip() for server in servers]
            if len(names) != len(set(names)):
                raise ValueError("Tên MCP server trong mcp_servers phải là duy nhất.")
            try:
                for server in servers:
                    await self._connect_server(server)
            except BaseException as exc:
                if not isinstance(exc, asyncio.CancelledError):
                    logger.exception("Không thể khởi tạo các MCP server đã cấu hình")
                try:
                    await self.close()
                except Exception as cleanup_error:
                    logger.error(f"Lỗi cleanup sau khi MCP khởi tạo thất bại: {cleanup_error}")
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise RuntimeError(f"Không thể khởi tạo MCP server: {exc}") from exc
            return len(self._tools)

    async def close(self) -> None:
        errors = []
        for name, stack in reversed(list(self._stacks.items())):
            try:
                await stack.aclose()
            except Exception as exc:
                errors.append((name, exc))
                logger.exception(f"Lỗi đóng MCP server '{name}'")
        self._stacks.clear()
        self._sessions.clear()
        self._tools.clear()
        if errors:
            names = ", ".join(name for name, _ in errors)
            raise RuntimeError(f"Không đóng được MCP server: {names}") from errors[0][1]

    def get_tool(self, name: str) -> MCPToolBinding | None:
        return self._tools.get(name)

    def get_tool_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": item.name,
                    "description": item.description,
                    "parameters": deepcopy(item.input_schema),
                },
            }
            for item in self._tools.values()
        ]

    async def execute(
        self, _conn: Any, tool_name: str, arguments: Dict[str, Any]
    ) -> ActionResponse:
        binding = self._tools.get(tool_name)
        if binding is None:
            return ActionResponse(Action.NOTFOUND, result=f"Không có MCP tool '{tool_name}'.")
        session = self._sessions.get(binding.server_name)
        if session is None:
            return ActionResponse(
                Action.ERROR,
                result=f"MCP server '{binding.server_name}' chưa sẵn sàng.",
            )
        try:
            result = await session.call_tool(
                binding.original_name,
                arguments,
                read_timeout_seconds=binding.timeout_seconds,
            )
            text = "\n".join(
                item.text for item in result.content
                if getattr(item, "text", None)
            )
            if result.is_error:
                return ActionResponse(Action.ERROR, result=text or str(result))
            return ActionResponse(Action.REQLLM, result=text or str(result))
        except Exception as exc:
            logger.exception(f"MCP tool '{tool_name}' lỗi")
            return ActionResponse(Action.ERROR, result=f"Lỗi MCP tool '{tool_name}': {exc}")


_server_mcp_executor = ServerMCPExecutor()


def get_server_mcp_executor() -> ServerMCPExecutor:
    return _server_mcp_executor


class DeviceMCPExecutor(ToolExecutor):
    async def execute(
        self, conn: Any, tool_name: str, arguments: Dict[str, Any]
    ) -> ActionResponse:
        manager = get_device_mcp_manager()
        device_id = getattr(conn, "tool_device_id", None) or getattr(conn, "device_id", None)
        if not device_id:
            return ActionResponse(
                Action.ERROR, result="Không xác định được thiết bị.",
            )
        prefix = device_tool_prefix(device_id)
        actual_name = (
            tool_name[len(prefix):]
            if tool_name.startswith(prefix)
            else tool_name
        )
        return await manager.call_tool(device_id, actual_name, arguments)


class MCPEndpointExecutor(ToolExecutor):
    async def execute(
        self, conn: Any, tool_name: str, arguments: Dict[str, Any]
    ) -> ActionResponse:
        handler = getattr(conn, "mcp_endpoint_handler", None)
        if handler is None:
            return ActionResponse(
                Action.ERROR,
                result="Chưa cấu hình MCP endpoint.",
            )
        try:
            result = await handler.call_tool(tool_name, arguments)
            return ActionResponse(Action.REQLLM, result=str(result))
        except Exception as e:
            return ActionResponse(Action.ERROR, result=f"MCP endpoint lỗi: {e}")


__all__ = [
    "ToolExecutor",
    "ServerPluginExecutor",
    "ServerMCPExecutor",
    "MCPToolBinding",
    "get_server_mcp_executor",
    "DeviceMCPExecutor",
    "MCPEndpointExecutor",
]
