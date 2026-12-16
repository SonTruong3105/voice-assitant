"""Bounded multi-step tool-calling loop for a connection turn."""
import json
from typing import Awaitable, Callable, Optional

from app.config import config
from app.core.providers.tools.unified import Action
from app.core.utils.text_utils import (
    clean_response as _clean_response,
    compact_tool_result as _compact_tool_result,
)


def _validate_tool_arguments(schema: dict, arguments: dict) -> Optional[str]:
    """Validate the common JSON Schema constraints used by MCP tools."""
    if not isinstance(arguments, dict):
        return "arguments phải là object"
    if not isinstance(schema, dict):
        return None

    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    missing = [key for key in required if key not in arguments]
    if missing:
        return f"thiếu tham số bắt buộc: {', '.join(missing)}"
    if schema.get("additionalProperties") is False:
        unknown = [key for key in arguments if key not in properties]
        if unknown:
            return f"tham số không được hỗ trợ: {', '.join(unknown)}"

    expected_types = {
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "object": dict,
        "array": list,
    }
    for key, value in arguments.items():
        prop_schema = properties.get(key, {})
        expected = prop_schema.get("type") if isinstance(prop_schema, dict) else None
        if isinstance(expected, list):
            accepted = [expected_types[t] for t in expected if isinstance(t, str) and t in expected_types]
            py_type = tuple(
                cls for group in accepted
                for cls in (group if isinstance(group, tuple) else (group,))
            ) or None
        else:
            py_type = expected_types.get(expected) if isinstance(expected, str) else None
        if py_type and (not isinstance(value, py_type) or (expected == "integer" and isinstance(value, bool))):
            return f"tham số {key} phải có kiểu {expected}"
        if isinstance(prop_schema, dict):
            if "enum" in prop_schema and value not in prop_schema["enum"]:
                return f"tham số {key} không thuộc enum cho phép"
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if "minimum" in prop_schema and value < prop_schema["minimum"]:
                    return f"tham số {key} nhỏ hơn giới hạn"
                if "maximum" in prop_schema and value > prop_schema["maximum"]:
                    return f"tham số {key} lớn hơn giới hạn"
    return None


async def chat_with_tools(
    conn,
    messages: list,
    tools: list,
    on_token: Optional[Callable[[str], Awaitable[None]]] = None,
    skip_intent: bool = False,
    cfg=None,
) -> str:
    """Run a bounded multi-step tool-calling loop (maximum eight LLM rounds)."""
    active_config = cfg if cfg is not None else config
    max_iter = min(8, max(1, int(active_config.llm_max_tool_iterations)))
    current_messages = list(messages)
    tools = tools or []

    for iteration in range(max_iter):
        token_parts = []
        tool_calls = []
        pending_text = ""
        flushed = False
        async for event in conn.llm.response_with_functions(current_messages, tools=tools):
            if not isinstance(event, dict):
                continue
            if event.get("type") == "token":
                token = event.get("content", "")
                if not token:
                    continue
                token_parts.append(token)
                if not tool_calls:
                    pending_text += token
                    if flushed or len(pending_text) >= 300:
                        await conn.emit_token(pending_text, on_token=on_token)
                        pending_text = ""
                        flushed = True
            elif event.get("type") == "tool_call":
                tool_calls.append(event)
                pending_text = ""

        if not tool_calls:
            if pending_text:
                await conn.emit_token(pending_text, on_token=on_token)
            return _clean_response("".join(token_parts).strip())

        assistant_calls = []
        normalized_calls = []
        for index, call in enumerate(tool_calls):
            call_id = call.get("id") or f"xiaozhi_{iteration}_{index}"
            name = call.get("name") or ""
            raw_args = call.get("arguments", {})
            parsed_args = raw_args
            parse_error = None
            if isinstance(raw_args, str):
                try:
                    parsed_args = json.loads(raw_args or "{}")
                except (TypeError, ValueError) as exc:
                    parsed_args = {}
                    parse_error = f"arguments JSON không hợp lệ: {exc}"
            if not isinstance(parsed_args, dict):
                parsed_args = {}
                parse_error = parse_error or "arguments phải là object"

            tool_entry = next(
                (tool for tool in tools
                 if isinstance(tool, dict)
                 and (tool.get("function") or {}).get("name") == name),
                None,
            )
            schema = (tool_entry or {}).get("function", {})
            schema_error = parse_error
            if not schema_error and tool_entry is None:
                schema_error = f"tool {name or '(không tên)'} không có trong danh sách được phép"
            if not schema_error:
                schema_error = _validate_tool_arguments(schema.get("parameters", {}), parsed_args)
            normalized_calls.append((call_id, name, parsed_args, schema_error))
            assistant_calls.append({
                "id": call_id,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": raw_args if isinstance(raw_args, str) else parsed_args,
                },
            })

        current_messages.append({"role": "assistant", "content": None, "tool_calls": assistant_calls})
        final_response = None
        for call_id, name, args, schema_error in normalized_calls:
            if not name:
                result_text = "Tool call không có tên hợp lệ."
                action_kind = Action.ERROR
                action_response = None
            elif schema_error:
                result_text = f"Arguments của tool {name} không hợp lệ: {schema_error}."
                action_kind = Action.ERROR
                action_response = None
            else:
                conn.log.info(f"Tool call [{call_id}]: {name}({args})")
                action_resp = await conn.tool_handler.execute(conn, name, args)
                result_text = str(action_resp.result or action_resp.response or "")
                action_kind = action_resp.action
                action_response = action_resp.response
                if action_kind in (Action.RESPONSE, Action.RECORD):
                    final_response = _clean_response(str(action_response or result_text).strip())

            current_messages.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": _compact_tool_result(result_text, max_chars=1000),
            })

        if final_response is not None and len(normalized_calls) == 1:
            if final_response:
                await conn.emit_token(final_response, on_token=on_token)
            return final_response

    conn.log.warning(f"Vượt quá {max_iter} vòng tool calling (tối đa 8)")
    return "Mình chưa thể hoàn tất yêu cầu vì đã vượt quá số lần gọi công cụ cho phép."
