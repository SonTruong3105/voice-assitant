"""Tool wrappers for smart-light scenes and schedules."""
from app.core.providers.tools.unified.register import Action, ActionResponse, ToolType, register_function


@register_function(
    name="set_scene",
    description="Đổi chế độ đèn: đọc sách, ngủ, làm việc, thư giãn, tiệc, phim, báo thức, yên tĩnh.",
    parameters={"scene": {"type": "string", "description": "Tên chế độ", "required": True}},
    type=ToolType.WAIT,
)
async def set_scene(scene: str) -> ActionResponse:
    from app.core.providers.tools.scenes import _tool_set_scene
    result = await _tool_set_scene(scene)
    return ActionResponse(Action.REQLLM, result=result)


@register_function(
    name="set_schedule",
    description="Hẹn giờ bật/tắt đèn hoặc chuyển scene.",
    parameters={
        "time_str": {"type": "string", "description": "Giờ, ví dụ '7 giờ sáng'", "required": True},
        "action": {"type": "string", "description": "turn_on, turn_off, set_scene"},
        "scene": {"type": "string", "description": "Tên scene nếu action=set_scene"},
    },
    type=ToolType.WAIT,
)
async def set_schedule(time_str: str, action: str = "turn_on", scene: str = "") -> ActionResponse:
    from app.core.providers.tools.scenes import _tool_set_schedule
    result = await _tool_set_schedule(time_str, action, scene)
    return ActionResponse(Action.REQLLM, result=result)
