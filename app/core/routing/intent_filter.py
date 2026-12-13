from __future__ import annotations

import re
from typing import Optional

from app.core.providers.tools.registry import _limit_tool_schemas, tools_for_query

PURE_CHAT_HINTS = re.compile(
    r"^(?:xin\s+chào(?:\s+(?:bạn|em|anh|chị))?|"
    r"chào(?:\s+(?:bạn|em|anh|chị|buổi\s+sáng|buổi\s+trưa|"
    r"buổi\s+chiều|buổi\s+tối|cả\s+nhà|mọi\s+người))?|"
    r"hello|hi|hey|hế\s+lô|hê\s+lô|alo|good\s+morning|good\s+evening|"
    r"cảm\s+ơn|thanks|thank\s+you|tạm\s+biệt|bye|goodbye)$",
    re.IGNORECASE,
)

_GENERIC_GREETING = re.compile(
    r"^(?:xin\s+chào|chào|hello|hi|hey|hế\s+lô|hê\s+lô|alo)\s+(.+)$",
    re.IGNORECASE,
)


def looks_like_pure_chat(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", (text or "").strip().strip(".,!?;:…")).lower()
    words = normalized.split()
    if not 1 <= len(words) <= 3:
        return False
    if PURE_CHAT_HINTS.fullmatch(normalized):
        return True

    match = _GENERIC_GREETING.fullmatch(normalized)
    if match:
        try:
            from app.config import config
            assistant_name = config.assistant_name.strip().lower()
        except (ImportError, AttributeError):
            assistant_name = "trợ lý"
        return bool(assistant_name and match.group(1).strip() == assistant_name)
    return False


def build_tool_schema(
    query: str = "",
    domain: str = "chat",
    device_id: Optional[str] = None,
    log=None,
) -> list:
    """Return relevant server tools and tools exposed by device/server MCP."""
    if domain == "chat" and looks_like_pure_chat(query):
        if log:
            log.info("Tools disabled for short social chat")
        return []

    tools = _limit_tool_schemas(
        tools_for_query(query, device_id=device_id),
        query,
    )
    if log:
        log.info(f"Tools ({len(tools)}): {[tool['function']['name'] for tool in tools]}")
    return tools
