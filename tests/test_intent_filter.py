from app.core.routing import intent_filter
from app.core.routing.greeting import build_greeting, is_greeting


def _tool(name, description=""):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {}},
        },
    }


def test_pure_chat_shortcut_only_matches_short_social_phrases():
    assert intent_filter.looks_like_pure_chat("Chào bạn!")
    assert intent_filter.looks_like_pure_chat("cảm ơn")
    assert not intent_filter.looks_like_pure_chat("hi mở cửa")
    assert not intent_filter.looks_like_pure_chat("chào bạn, bật đèn phòng khách")
    assert not intent_filter.looks_like_pure_chat("kể chuyện")
    assert not intent_filter.looks_like_pure_chat("bạn là ai")


def test_greeting_uses_configured_assistant_name():
    assert is_greeting("chào robot", "robot")
    assert not is_greeting("chào robot, mở cửa", "robot")
    assert "robot" in build_greeting(
        "chào robot",
        assistant_name="robot",
    ).lower()
    assert is_greeting("chào trợ lý nhà thông minh", "trợ lý nhà thông minh")


def test_dynamic_mcp_tools_are_retained_and_top_k_is_bounded(monkeypatch):
    tools = [
        _tool(
            f"mcp_home_tool_{index}",
            "Điều khiển đèn phòng khách" if index == 17 else "Công cụ nhà thông minh",
        )
        for index in range(18)
    ]
    tools.append(_tool("direct_answer", "Trả lời trực tiếp"))
    monkeypatch.setattr(intent_filter, "tools_for_query", lambda *_args, **_kwargs: tools)

    selected = intent_filter.build_tool_schema(
        "bật đèn phòng khách",
        device_id="esp32-linked",
    )
    names = {tool["function"]["name"] for tool in selected}

    assert len(selected) == 15
    assert "mcp_home_tool_17" in names
    assert "direct_answer" in names
