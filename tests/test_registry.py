import pytest

from app.core.providers.tools import registry


def _tool(name: str, description: str = "") -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {}},
        },
    }


@pytest.fixture(autouse=True)
def _reset_retriever(monkeypatch):
    monkeypatch.setattr(registry, "_load_fastembed_backend", lambda: None)
    registry._reset_retriever()
    yield
    registry._reset_retriever()


def test_limit_tool_schemas_bypasses_retriever_when_total_at_most_15(monkeypatch):
    retriever_calls = []

    def _fail_get_retriever():
        retriever_calls.append(True)
        raise AssertionError("Không được nạp retriever khi số tool <= 15")

    monkeypatch.setattr(registry, "_get_retriever", _fail_get_retriever)
    tools = [
        _tool(f"mcp_home_tool_{index}", "Công cụ nhà thông minh")
        for index in range(14)
    ]
    tools.append(_tool("direct_answer", "Trả lời trực tiếp"))

    selected = registry._limit_tool_schemas(tools, "bật đèn phòng khách")

    assert selected is tools
    assert len(selected) == 15
    assert retriever_calls == []


def test_limit_tool_schemas_keeps_direct_answer_and_picks_top_15(monkeypatch):
    monkeypatch.setattr(registry, "_load_fastembed_backend", lambda: None)
    tools = [
        _tool("control_light", "Bật tắt đèn chiếu sáng trong phòng khách"),
        *[
            _tool(
                f"mcp_home_tool_{index}",
                f"Công cụ nhà thông minh số {index}",
            )
            for index in range(19)
        ],
        _tool("direct_answer", "Trả lời trực tiếp"),
    ]

    selected = registry._limit_tool_schemas(tools, "bật đèn phòng khách")
    names = [tool["function"]["name"] for tool in selected]

    assert len(selected) == 15
    assert "direct_answer" in names
    assert "control_light" in names
    assert "mcp_home_tool_18" not in names


def test_multi_intent_query_retrieves_tools_from_each_clause(monkeypatch):
    monkeypatch.setattr(registry, "_load_fastembed_backend", lambda: None)
    tools = [
        _tool("control_light", "Bật tắt đèn chiếu sáng trong phòng khách"),
        _tool("check_battery", "Kiểm tra phần trăm pin còn lại của robot"),
        *[
            _tool(f"mcp_home_tool_{index}", f"Công cụ nhà thông minh số {index}")
            for index in range(16)
        ],
        _tool("direct_answer", "Trả lời trực tiếp"),
    ]

    selected = registry._limit_tool_schemas(
        tools,
        "Bật đèn phòng khách rồi kiểm tra pin robot giúp mình",
    )
    names = [tool["function"]["name"] for tool in selected]

    assert len(selected) == 15
    assert "control_light" in names
    assert "check_battery" in names
    assert "direct_answer" in names


def test_bm25_fallback_caches_index_for_same_tool_list():
    retriever = registry.SemanticToolRetriever()
    tools = [
        _tool("control_light", "Bật tắt đèn chiếu sáng trong phòng khách"),
        _tool("read_temp", "Đo nhiệt độ phòng bệnh"),
        _tool("deliver_water", "Giao nước uống tới phòng bệnh"),
    ]

    first_scores = retriever.rank(tools, "bật đèn phòng khách")
    cached_index = next(iter(retriever._bm25_indexes.values()))
    second_scores = retriever.rank(tools, "bật đèn phòng khách")

    assert first_scores == second_scores
    assert first_scores[0] > first_scores[1]
    assert first_scores[0] > first_scores[2]
    assert len(retriever._bm25_indexes) == 1
    assert next(iter(retriever._bm25_indexes.values())) is cached_index
