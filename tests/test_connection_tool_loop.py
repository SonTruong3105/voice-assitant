import asyncio
from types import SimpleNamespace

from app.core import connection as connection_module
from app.core.connection import ConnectionHandler
from app.core.providers.tools.unified import Action, ActionResponse


class _FakeLLM:
    def __init__(self):
        self.calls = 0

    async def response_with_functions(self, _messages, tools=None):
        self.calls += 1
        yield {
            "type": "tool_call",
            "id": f"call-{self.calls}",
            "name": "get_current_time",
            "arguments": {},
        }


class _FakeLog:
    def __getattr__(self, _name):
        return lambda *_args, **_kwargs: None


def test_tool_loop_is_capped_at_eight_rounds(monkeypatch):
    async def run():
        executed = []
        handler = ConnectionHandler.__new__(ConnectionHandler)
        handler.log = _FakeLog()
        handler.device_id = "test-device"
        handler.intent_provider = None
        handler._closed = False
        handler._closed = False
        handler.llm = _FakeLLM()

        async def send_callback(_payload):
            return None

        async def execute(_conn, name, arguments):
            executed.append((name, arguments))
            return ActionResponse(Action.REQLLM, result="ok")

        handler._send_callback = send_callback
        handler.tool_handler = SimpleNamespace(execute=execute)

        tools = [{
            "type": "function",
            "function": {
                "name": "get_current_time",
                "parameters": {"type": "object", "properties": {}},
            },
        }]
        result = await handler.chat_with_tools(
            [{"role": "user", "content": "what time is it?"}],
            tools,
            skip_intent=True,
        )
        return result, handler.llm.calls, executed

    monkeypatch.setattr(
        connection_module,
        "config",
        SimpleNamespace(llm_max_tool_iterations=99),
    )
    result, calls, executed = asyncio.run(run())
    assert calls == 8
    assert len(executed) == 8
    assert result.startswith("Mình chưa thể hoàn tất yêu cầu")


def test_repeated_weather_query_is_reexecuted_by_native_llm(monkeypatch):
    async def run():
        executed = []
        handler = ConnectionHandler.__new__(ConnectionHandler)
        handler.log = _FakeLog()
        handler.device_id = "test-device"
        handler.intent_provider = None
        handler._closed = False

        async def send_callback(_payload):
            return None

        handler._send_callback = send_callback

        class RepeatedToolLLM:
            def __init__(self):
                self.calls = 0

            async def response_with_functions(self, _messages, tools=None):
                self.calls += 1
                yield {
                    "type": "tool_call",
                    "id": f"weather-{self.calls}",
                    "name": "get_weather",
                    "arguments": {"city": "Đà Nẵng"},
                }

        handler.llm = RepeatedToolLLM()

        async def execute(_conn, name, arguments):
            executed.append((name, arguments))
            return ActionResponse(
                Action.RESPONSE,
                result="Đà Nẵng 30 độ, nắng nhẹ.",
                response="Đà Nẵng 30 độ, nắng nhẹ.",
            )

        handler.tool_handler = SimpleNamespace(execute=execute)

        tools = [{
            "type": "function",
            "function": {
                "name": "get_weather",
                "parameters": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                    "required": ["city"],
                },
            },
        }]
        first = await handler.chat_with_tools(
            [{"role": "user", "content": "Thời tiết tại Đà Nẵng hôm nay"}],
            tools,
            skip_intent=True,
        )
        second = await handler.chat_with_tools(
            [{"role": "user", "content": "Thời tiết tại Đà Nẵng hôm nay"},
             {"role": "assistant", "content": first},
             {"role": "user", "content": "Thời tiết tại Đà Nẵng hôm nay"}],
            tools,
            skip_intent=True,
        )
        return second, handler.llm.calls, executed

    monkeypatch.setattr(
        connection_module,
        "config",
        SimpleNamespace(llm_max_tool_iterations=8),
    )
    result, llm_calls, executed = asyncio.run(run())
    assert result == "Đà Nẵng 30 độ, nắng nhẹ."
    assert llm_calls == 2
    assert executed == [
        ("get_weather", {"city": "Đà Nẵng"}),
        ("get_weather", {"city": "Đà Nẵng"}),
    ]
