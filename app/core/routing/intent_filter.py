from __future__ import annotations

from typing import Optional

from app.core.providers.tools.registry import _limit_tool_schemas, tools_for_query


def build_tool_schema(
    query: str = "",
    device_id: Optional[str] = None,
    log=None,
) -> list:
    """Return server/device tools; bypass retrieval when total tools <= 15."""
    tools = tools_for_query(query, device_id=device_id)
    tools = _limit_tool_schemas(tools, query)
    if log:
        log.info(f"Tools ({len(tools)}): {[tool['function']['name'] for tool in tools]}")
    return tools
