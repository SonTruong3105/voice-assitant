from app.core.routing import intent_filter


def _tool(name, description=""):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {}},
        },
    }


def test_all_tools_are_returned_when_total_is_at_most_15(monkeypatch):
    tools = [
        _tool(
            f"mcp_home_tool_{index}",
            "Điều khiển đèn phòng khách" if index == 13 else "Công cụ nhà thông minh",
        )
        for index in range(14)
    ]
    tools.append(_tool("direct_answer", "Trả lời trực tiếp"))
    monkeypatch.setattr(intent_filter, "tools_for_query", lambda *_args, **_kwargs: tools)

    selected = intent_filter.build_tool_schema(
        "bật đèn phòng khách",
        device_id="esp32-linked",
    )
    names = {tool["function"]["name"] for tool in selected}

    assert len(selected) == 15
    assert "mcp_home_tool_13" in names
    assert "direct_answer" in names
