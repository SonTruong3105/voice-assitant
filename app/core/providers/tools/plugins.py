"""
Plugin wrappers — đăng ký các server-side tools qua @register_function.
"""
from __future__ import annotations

from app.config import config
from app.core.providers.tools.unified.register import (
    Action,
    ActionResponse,
    register_function,
)


def _register_if_enabled(module: str, **tool_config):
    def decorator(func):
        if module in config.enabled_modules:
            func._tool_module = module
            return register_function(**tool_config)(func)
        return func
    return decorator


# ═══════════════ WEATHER ═══════════════
@_register_if_enabled("builtin",
    name="get_weather",
    description="Tra thời tiết hiện tại của một thành phố.",
    parameters={
        "city": {"type": "string", "description": "Tên thành phố", "required": True},
    },
)
async def get_weather(city: str) -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_get_weather
    text = await _tool_get_weather(city)
    return ActionResponse(Action.RESPONSE, result=text, response=text)


@_register_if_enabled("builtin",
    name="get_forecast",
    description="Dự báo thời tiết 1-7 ngày cho thành phố.",
    parameters={
        "city": {"type": "string", "description": "Tên thành phố", "required": True},
        "days": {"type": "integer", "description": "Số ngày (1-7)"},
    },
)
async def get_forecast(city: str, days: int = 3) -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_get_forecast
    try:
        days = int(days)
    except (ValueError, TypeError):
        days = 3
    days = max(1, min(7, days))
    text = await _tool_get_forecast(city, days)
    return ActionResponse(Action.RESPONSE, result=text, response=text)


# ═══════════════ TIME / DATE ═══════════════
@_register_if_enabled("builtin",
    name="get_current_time",
    description="Lấy ngày giờ hiện tại.",
    parameters={},
)
async def get_current_time() -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_get_current_time
    text = await _tool_get_current_time()
    return ActionResponse(Action.RESPONSE, result=text, response=text)


@_register_if_enabled("builtin",
    name="get_weekday",
    description="Tra thứ trong tuần của một ngày. Ví dụ: 'ngày mai', '17/9/2026'.",
    parameters={
        "date": {"type": "string", "description": "Ngày cần tra", "required": True},
    },
)
async def get_weekday(date: str) -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_get_weekday
    text = await _tool_get_weekday(date)
    return ActionResponse(Action.RESPONSE, result=text, response=text)


@_register_if_enabled("builtin",
    name="days_between",
    description="Tính số ngày giữa hai ngày.",
    parameters={
        "date1": {"type": "string", "description": "Ngày bắt đầu", "required": True},
        "date2": {"type": "string", "description": "Ngày kết thúc", "required": True},
    },
)
async def days_between(date1: str, date2: str) -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_days_between
    text = await _tool_days_between(date1, date2)
    return ActionResponse(Action.RESPONSE, result=text, response=text)


@_register_if_enabled("builtin",
    name="get_lunar",
    description="Tra ngày âm lịch.",
    parameters={
        "date": {"type": "string", "description": "Ngày dương lịch (mặc định hôm nay)"},
    },
)
async def get_lunar(date: str = "hôm nay") -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_get_lunar
    text = await _tool_get_lunar(date)
    return ActionResponse(Action.REQLLM, result=text)


# ═══════════════ CALCULATE ═══════════════
@_register_if_enabled("builtin",
    name="calculate",
    description="Tính toán biểu thức số học. Ví dụ: '2+3*4'.",
    parameters={
        "expression": {"type": "string", "description": "Biểu thức", "required": True},
    },
)
async def calculate(expression: str) -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_calculate
    text = await _tool_calculate(expression)
    return ActionResponse(Action.REQLLM, result=text)


# ═══════════════ SENSOR ═══════════════
@_register_if_enabled("builtin",
    name="web_search",
    description="Tìm kiếm thông tin trên web: giá vàng, chứng khoán, tỷ số, sự kiện mới.",
    parameters={
        "query": {"type": "string", "description": "Câu truy vấn", "required": True},
    },
)
async def web_search(query: str) -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_web_search
    text = await _tool_web_search(query)
    return ActionResponse(Action.REQLLM, result=text)


@_register_if_enabled("builtin",
    name="get_news",
    description="Lấy tin tức mới nhất từ báo Việt Nam.",
    parameters={
        "category": {"type": "string", "description": "vnexpress, tuoitre, thanhnien, dantri"},
        "topic": {"type": "string", "description": "bong-da, the-thao, kinh-doanh, cong-nghe, giai-tri, the-gioi, phap-luat, suc-khoe, giao-duc"},
        "limit": {"type": "integer", "description": "Số tin (1-10)"},
    },
)
async def get_news(
    category: str = "vnexpress", topic: str = "", limit: int = 5
) -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_get_news
    text = await _tool_get_news(query="", category=category, limit=limit, topic=topic)
    return ActionResponse(Action.REQLLM, result=text)


@_register_if_enabled("builtin",
    name="get_exchange_rate",
    description="Tra tỷ giá ngoại tệ so với VND.",
    parameters={
        "currency": {"type": "string", "description": "Mã ngoại tệ", "required": True},
        "target": {"type": "string", "description": "Mặc định VND"},
    },
)
async def get_exchange_rate(currency: str, target: str = "VND") -> ActionResponse:
    from app.core.providers.tools.builtin import _tool_get_exchange_rate
    text = await _tool_get_exchange_rate(currency, target)
    return ActionResponse(Action.REQLLM, result=text)


# ═══════════════ DIRECT ANSWER (bắt buộc cho schema cũ) ═══════════════
@register_function(
    name="direct_answer",
    description=(
        "Khi yêu cầu của user KHÔNG khớp với bất kỳ tool nào ở trên, "
        "dùng tool này để trả lời trực tiếp. KHÔNG gọi tool thật nếu không chắc."
    ),
    parameters={
        "response": {
            "type": "string",
            "description": "Nội dung trả lời đầy đủ cho user",
            "required": True,
        },
    },
)
async def direct_answer(response: str) -> ActionResponse:
    """
    Trả lời trực tiếp, bỏ qua LLM lần 2.
    Action.RESPONSE khiến chat_with_tools() gửi response và return ngay.
    """
    return ActionResponse(Action.RESPONSE, response=response, result=response)


# ═══════════════════════════════════════════════════════════════
