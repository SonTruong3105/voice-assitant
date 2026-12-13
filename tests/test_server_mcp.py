import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from app.core.providers.tools import executors, registry


class _PageParams:
    def __init__(self, cursor=None):
        self.cursor = cursor


class _FakeSession:
    def __init__(self):
        self.list_cursors = []
        self.called_tool = None
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        self.closed = True

    async def initialize(self):
        return None

    async def list_tools(self, params=None):
        cursor = params.cursor if params else None
        self.list_cursors.append(cursor)
        if cursor is None:
            return SimpleNamespace(
                tools=[SimpleNamespace(
                    name="lookup_patient",
                    description="Find a patient",
                    input_schema={"type": "object", "properties": {"id": {"type": "string"}}},
                )],
                next_cursor="next",
            )
        return SimpleNamespace(
            tools=[SimpleNamespace(
                name="update_status",
                description="Update patient status",
                input_schema={"type": "object", "properties": {}},
            )],
            next_cursor=None,
        )

    async def call_tool(self, name, arguments, read_timeout_seconds=None):
        self.called_tool = (name, arguments, read_timeout_seconds)
        return SimpleNamespace(
            content=[SimpleNamespace(text="patient found")],
            is_error=False,
        )


@pytest.mark.parametrize("transport", ["stdio", "http"])
def test_server_mcp_initializes_lists_pages_and_dispatches(monkeypatch, transport):
    async def run():
        session = _FakeSession()
        transport_closed = []

        @asynccontextmanager
        async def fake_transport(*_args, **_kwargs):
            yield (object(), object(), None)
            transport_closed.append(True)

        monkeypatch.setattr(executors, "HAS_MCP", True)
        monkeypatch.setattr(executors, "ClientSession", lambda *_args: session)
        monkeypatch.setattr(executors, "PaginatedRequestParams", _PageParams)
        monkeypatch.setattr(
            executors,
            "StdioServerParameters",
            lambda **kwargs: SimpleNamespace(**kwargs),
        )
        monkeypatch.setattr(executors, "stdio_client", fake_transport)
        monkeypatch.setattr(executors, "streamable_http_client", fake_transport)

        server = {"name": "nurse_robot", "transport": transport}
        server["command" if transport == "stdio" else "url"] = (
            "python" if transport == "stdio" else "http://127.0.0.1:8001/mcp"
        )
        monkeypatch.setattr(
            executors,
            "config",
            SimpleNamespace(_get=lambda *_args, **_kwargs: [server]),
        )

        executor = executors.ServerMCPExecutor()
        assert await executor.initialize() == 2
        assert session.list_cursors == [None, "next"]
        schemas = executor.get_tool_schemas()
        assert schemas[0]["function"]["name"] == "mcp_nurse_robot_lookup_patient"

        monkeypatch.setattr(registry, "get_server_mcp_executor", lambda: executor)
        registered = registry.tools_for_query("find a patient")
        assert "mcp_nurse_robot_lookup_patient" in {
            tool["function"]["name"] for tool in registered
        }

        result = await executor.execute(
            None,
            "mcp_nurse_robot_lookup_patient",
            {"id": "p-1"},
        )
        assert result.result == "patient found"
        assert session.called_tool == ("lookup_patient", {"id": "p-1"}, 30.0)

        await executor.close()
        assert session.closed
        assert transport_closed == [True]

    asyncio.run(run())


def test_device_mcp_executor_uses_linked_tool_device_id(monkeypatch):
    async def run():
        calls = []

        class FakeManager:
            async def call_tool(self, device_id, name, arguments):
                calls.append((device_id, name, arguments))
                return SimpleNamespace(result="ok")

        monkeypatch.setattr(
            executors,
            "get_device_mcp_manager",
            lambda: FakeManager(),
        )
        handler = SimpleNamespace(
            device_id="web-session",
            tool_device_id="linked-esp32",
        )

        await executors.DeviceMCPExecutor().execute(handler, "check_status", {})

        assert calls == [("linked-esp32", "check_status", {})]

    asyncio.run(run())
