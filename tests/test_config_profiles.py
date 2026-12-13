from app.config import Config


BASE_CONFIG = """
selected_module:
  ASR: zipformer
  LLM: hybrid
  TTS: vieneu
ASR:
  zipformer:
    url: http://base-asr/v1/audio/transcriptions
    language: vi
TTS:
  vieneu:
    url: http://base-tts
    voice: base-voice
    rate: +0%
LLM:
  hybrid:
    system_prompt: base prompt
    nested:
      preserved: true
      replaced: base
mcp_servers:
  - name: base_server
    transport: http
    url: http://base-mcp
"""


def test_profile_deep_merge_and_environment_overrides(tmp_path, monkeypatch):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(BASE_CONFIG, encoding="utf-8")
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "nurse_robot.yaml").write_text(
        """
assistant_name: Nurse
LLM:
  hybrid:
    system_prompt: nurse prompt
    nested:
      replaced: profile
TTS:
  vieneu:
    voice: profile-voice
mcp_servers:
  - name: nurse_mcp
    transport: stdio
    enabled: false
    command: python
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("XIAOZHI_PROFILE", "nurse_robot")
    monkeypatch.setenv("ASR_URL", "http://remote-asr/transcribe")
    monkeypatch.setenv("TTS_URL", "http://remote-tts")
    monkeypatch.setenv("TTS_VOICE", "environment-voice")

    config = Config(str(config_path))

    assert config.profile_name == "nurse_robot"
    assert config.assistant_name == "Nurse"
    assert config.system_prompt == "nurse prompt"
    assert config.llm_config["nested"] == {"preserved": True, "replaced": "profile"}
    assert config.asr_url == "http://remote-asr/transcribe"
    assert config.tts_vieneu_url == "http://remote-tts"
    assert config.tts_voice == "environment-voice"
    assert [server["name"] for server in config.mcp_servers] == ["nurse_mcp"]


def test_profile_name_cannot_escape_profiles_directory(tmp_path, monkeypatch):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(BASE_CONFIG, encoding="utf-8")
    monkeypatch.setenv("XIAOZHI_PROFILE", "..")

    try:
        Config(str(config_path))
    except ValueError as exc:
        assert "profile" in str(exc).lower()
    else:
        raise AssertionError("Invalid profile name must be rejected")
