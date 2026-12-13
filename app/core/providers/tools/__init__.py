"""Tools package — unified framework + plugins."""
from app.core.providers.tools.unified import (
    Action,
    ActionResponse,
    ToolType,
    FunctionRegistry,
    UnifiedToolHandler,
    register_function,
)
import app.core.providers.tools.plugins  # noqa: F401 — đăng ký tool

from app.config import config as _config

if "lamp" in _config.enabled_modules:
    import app.core.providers.tools.lamp  # noqa: F401
if "scenes" in _config.enabled_modules:
    import app.core.providers.tools.scene_plugins  # noqa: F401
if "calendar" in _config.enabled_modules:
    import app.core.providers.tools.calendar  # noqa: F401
if "music" in _config.enabled_modules:
    import app.core.providers.tools.music  # noqa: F401

__all__ = [
    "Action",
    "ActionResponse",
    "ToolType",
    "FunctionRegistry",
    "UnifiedToolHandler",
    "register_function",
]
