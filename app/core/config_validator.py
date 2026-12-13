"""Startup config validator — fail-fast thay vì crash giữa chừng.

Học từ AI Chatbot (create_app validation).
"""
from __future__ import annotations

import os
from pathlib import Path

from loguru import logger

__all__ = ["validate", "validate_or_warn"]


def validate() -> list[str]:
    """Trả về danh sách warning (rỗng = OK)."""
    warnings: list[str] = []

    try:
        from app.config import config
    except Exception as e:
        return [f"Không load được config: {e}"]

    # ─── Server ──────────────────────────────────────────────────
    if not (1 <= config.port <= 65535):
        warnings.append(f"server.port={config.port} ngoài khoảng 1-65535")

    # ─── Auth ────────────────────────────────────────────────────
    if config.auth_enabled:
        devices_file = Path("data/devices.json")
        if not devices_file.exists():
            warnings.append(
                f"auth.enabled=true nhưng {devices_file} không tồn tại — "
                f"mọi ESP32 sẽ bị từ chối"
            )

    # ─── LLM ─────────────────────────────────────────────────────
    if not config.llm_url:
        warnings.append("LLM url rỗng")
    if not config.llm_model:
        warnings.append("LLM model rỗng")

    # ─── Server MCP ───────────────────────────────────────────────
    mcp_servers = config._get("mcp_servers", default=[])
    if not isinstance(mcp_servers, list):
        warnings.append("mcp_servers phải là danh sách")
    else:
        mcp_names = set()
        for index, server in enumerate(mcp_servers):
            if not isinstance(server, dict):
                warnings.append(f"mcp_servers[{index}] phải là object")
                continue
            if not server.get("enabled", True):
                continue
            name = str(server.get("name", "")).strip()
            transport = str(server.get("transport", "")).strip().lower()
            if not name:
                warnings.append(f"mcp_servers[{index}] thiếu name")
            elif name in mcp_names:
                warnings.append(f"MCP server name bị trùng: {name}")
            else:
                mcp_names.add(name)
            if transport == "stdio" and not str(server.get("command", "")).strip():
                warnings.append(f"MCP server '{name or index}' thiếu command")
            elif transport == "stdio" and not isinstance(server.get("args", []), list):
                warnings.append(f"MCP server '{name or index}' args phải là danh sách")
            elif transport == "http" and not str(server.get("url", "")).strip():
                warnings.append(f"MCP server '{name or index}' thiếu url")
            elif transport not in {"stdio", "http"}:
                warnings.append(
                    f"MCP server '{name or index}' có transport không hợp lệ: {transport!r}"
                )
            try:
                timeout = float(server.get("timeout_seconds", 30.0))
                if timeout <= 0:
                    warnings.append(f"MCP server '{name or index}' timeout_seconds phải > 0")
            except (TypeError, ValueError):
                warnings.append(
                    f"MCP server '{name or index}' timeout_seconds phải là số"
                )

    # ─── TTS ─────────────────────────────────────────────────────
    provider = config.tts_provider
    if provider == "vieneu" and not config.tts_vieneu_url:
        warnings.append("TTS provider='vieneu' nhưng url rỗng")
    # ─── VAD ─────────────────────────────────────────────────────
    if config.vad_provider == "silero":
        md = config.vad_model_dir
        expected = Path(md) / "silero_vad.onnx"
        if not expected.exists():
            warnings.append(f"Silero VAD model không tồn tại: {expected}")

    # ─── Database ────────────────────────────────────────────────
    db_dir = Path(config.db_path).parent
    if not db_dir.exists():
        try:
            if not os.access(db_dir.parent, os.W_OK):
                warnings.append(f"Không có quyền ghi vào {db_dir.parent}")
        except Exception:
            pass

    return warnings


def validate_or_warn() -> int:
    """Chạy validate, log warning, trả về số warning."""
    warnings = validate()
    if not warnings:
        logger.info("✅ Config hợp lệ")
        return 0

    logger.warning(f"⚠️ Config có {len(warnings)} vấn đề tiềm ẩn:")
    for w in warnings:
        logger.warning(f"   • {w}")
    return len(warnings)


if __name__ == "__main__":
    validate_or_warn()