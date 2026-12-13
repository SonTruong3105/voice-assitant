import asyncio
from types import SimpleNamespace

from app.config import Config
from app.core.providers.tools import builtin, context, device_mcp_manager, registry


def test_profile_enabled_modules_are_loaded_from_yaml(tmp_path, monkeypatch):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("server: {}\n", encoding="utf-8")
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "nurse_robot.yaml").write_text(
        "enabled_modules:\n  - nurse_robot\n", encoding="utf-8",
    )
    monkeypatch.setenv("XIAOZHI_PROFILE", "nurse_robot")

    assert Config(str(config_path)).enabled_modules == ["nurse_robot"]


def test_disabled_builtin_tools_do_not_leak_into_profile_schema(monkeypatch):
    monkeypatch.setattr(registry.config, "enabled_modules", [])
    monkeypatch.setattr(registry, "get_device_mcp_schemas", lambda _device: [])
    monkeypatch.setattr(
        registry,
        "get_server_mcp_schemas",
        lambda: [{
            "type": "function",
            "function": {"name": "mcp_nurse_robot_lookup", "description": "lookup",
                         "parameters": {"type": "object", "properties": {}}},
        }],
    )

    names = {
        tool["function"]["name"]
        for tool in registry.tools_for_query("mưa ở Hà Nội", device_id="device-1")
    }

    assert names == {"mcp_nurse_robot_lookup", "direct_answer"}


def test_lamp_commands_use_the_connection_device_mcp_transport(monkeypatch):
    calls = []

    class FakeManager:
        async def call_tool(self, device_id, method, params, timeout):
            calls.append((device_id, method, params, timeout))
            return SimpleNamespace(action=1, result="OK")

    monkeypatch.setattr(device_mcp_manager, "get_device_mcp_manager", lambda: FakeManager())
    token = context.set_connection(SimpleNamespace(device_id="browser", tool_device_id="esp32-1"))
    try:
        result = asyncio.run(builtin._send_mcp_command("Lamp.TurnOn"))
    finally:
        context.reset_connection(token)

    assert result["ok"] is True
    assert calls == [("esp32-1", "Lamp.TurnOn", {}, 3.0)]
