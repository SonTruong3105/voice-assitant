"""Server-side lamp and sensor tools backed by the device MCP manager."""
from app.core.providers.tools.builtin import _send_mcp_command
from app.core.providers.tools.unified.register import (
    Action,
    ActionResponse,
    ToolType,
    register_function,
)


@register_function(
    name="get_sensor",
    description="Đọc dữ liệu cảm biến của thiết bị: nhiệt độ, độ ẩm, PM2.5, ánh sáng, hiện diện.",
    parameters={
        "sensor": {
            "type": "string",
            "description": "temperature, humidity, pm25, light_lux, presence, all",
        },
    },
)
async def get_sensor(sensor: str = "all") -> ActionResponse:
    aliases = {
        "độ ẩm": "humidity",
        "ẩm độ": "humidity",
        "nhiệt độ": "temperature",
        "nhiệt độ phòng": "temperature",
        "bụi mịn": "pm25",
        "pm2.5": "pm25",
        "ánh sáng": "light",
        "light_lux": "light",
        "lux": "light",
        "có người": "presence",
        "cảm biến": "all",
    }
    field = aliases.get(str(sensor).strip().lower(), str(sensor).strip().lower())
    if field not in {"temperature", "humidity", "pm25", "light", "presence", "all"}:
        field = "all"
    result = await _send_mcp_command(
        "self.get_environment", {"field": field}, timeout=3.0,
    )
    if not result["ok"]:
        return ActionResponse(Action.ERROR, result=str(result.get("error") or "Không đọc được cảm biến."))
    text = str(result.get("reply") or "Thiết bị không trả dữ liệu cảm biến.")
    return ActionResponse(Action.RESPONSE, result=text, response=text)


@register_function(
    name="get_air_quality",
    description="Đọc chất lượng không khí từ cảm biến PM2.5.",
    parameters={},
)
async def get_air_quality() -> ActionResponse:
    result = await _send_mcp_command(
        "self.get_environment", {"field": "pm25"}, timeout=3.0,
    )
    if not result["ok"]:
        return ActionResponse(Action.ERROR, result=str(result.get("error") or "Không đọc được PM2.5."))
    text = str(result.get("reply") or "Thiết bị không trả dữ liệu PM2.5.")
    return ActionResponse(Action.RESPONSE, result=text, response=text)


@register_function(
    name="lamp_turn_on",
    description="Bật đèn bàn.",
    parameters={},
    type=ToolType.WAIT,
)
async def lamp_turn_on() -> ActionResponse:
    return await _lamp_command("Lamp.TurnOn")


@register_function(
    name="lamp_turn_off",
    description="Tắt đèn bàn.",
    parameters={},
    type=ToolType.WAIT,
)
async def lamp_turn_off() -> ActionResponse:
    return await _lamp_command("Lamp.TurnOff")


@register_function(
    name="lamp_set_brightness",
    description="Đặt độ sáng đèn (0-100).",
    parameters={"brightness": {"type": "integer", "description": "0-100", "required": True}},
    type=ToolType.WAIT,
)
async def lamp_set_brightness(brightness: int) -> ActionResponse:
    try:
        value = max(0, min(100, int(brightness)))
    except (TypeError, ValueError, OverflowError):
        return ActionResponse(Action.ERROR, result="Độ sáng phải là số từ 0 đến 100.")
    return await _lamp_command("Lamp.SetBrightness", {"value": value})


@register_function(
    name="lamp_set_color_temp",
    description="Đặt nhiệt độ màu đèn từ 0 (ấm) đến 100 (lạnh).",
    parameters={"color_temp": {"type": "integer", "description": "0-100", "required": True}},
    type=ToolType.WAIT,
)
async def lamp_set_color_temp(color_temp: int) -> ActionResponse:
    try:
        value = max(0, min(100, int(color_temp)))
    except (TypeError, ValueError, OverflowError):
        return ActionResponse(Action.ERROR, result="Nhiệt độ màu phải là số từ 0 đến 100.")
    return await _lamp_command("Lamp.SetColorTemp", {"value": value})


async def _lamp_command(method: str, params: dict | None = None) -> ActionResponse:
    result = await _send_mcp_command(method, params, timeout=3.0)
    if not result["ok"]:
        return ActionResponse(Action.ERROR, result=str(result.get("error") or f"Không chạy được {method}."))
    text = str(result.get("reply") or "Thiết bị đã xác nhận lệnh.")
    return ActionResponse(Action.REQLLM, result=text)
