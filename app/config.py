"""Config loader với lazy loading — hỗ trợ selected_module pattern."""
import os
import re
from copy import deepcopy
import yaml
from pathlib import Path

# Load .env nếu có
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

_ENV_VAR_RE = re.compile(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}')


def _expand_env(value):
    if isinstance(value, str):
        def _repl(m):
            return os.environ.get(m.group(1), m.group(0))
        return _ENV_VAR_RE.sub(_repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _deep_merge(base: dict, override: dict) -> dict:
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


class Config:
    def __init__(self, path: str | None = None):
        config_path = (
            Path(path).resolve()
            if path
            else Path(__file__).resolve().parent.parent / "config.yaml"
        )
        with config_path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

        # Ưu tiên: CLI --profile (run.py ghi vào XIAOZHI_PROFILE) > env PROFILE
        # > config.yaml `profile` > DEFAULT_PROFILE (Docker mặc định smart_lamp).
        profile_from_yaml = raw.get("profile", "") if isinstance(raw, dict) else ""
        self.profile_name = (
            os.environ.get("XIAOZHI_PROFILE", "").strip()
            or os.environ.get("PROFILE", "").strip()
            or (str(profile_from_yaml).strip() if profile_from_yaml else "")
            or os.environ.get("DEFAULT_PROFILE", "").strip()
        )
        if self.profile_name:
            if not re.fullmatch(r"[A-Za-z0-9_-]+", self.profile_name):
                raise ValueError(f"Tên profile không hợp lệ: {self.profile_name!r}")
            profile_path = config_path.parent / "profiles" / f"{self.profile_name}.yaml"
            with profile_path.open("r", encoding="utf-8") as f:
                profile = yaml.safe_load(f) or {}
            if not isinstance(profile, dict):
                raise ValueError(f"Profile phải là YAML object: {profile_path}")
            raw = _deep_merge(raw, profile)

        self._data = _expand_env(raw)
        self._apply_environment_overrides()
        ollama_url = os.environ.get("OLLAMA_URL")
        hybrid = self._get("LLM", "hybrid")
        ollama_chat = hybrid.get("ollama_chat") if isinstance(hybrid, dict) else None
        if ollama_url and isinstance(ollama_chat, dict):
            ollama_chat["url"] = ollama_url

    def _apply_environment_overrides(self) -> None:
        for env_name, module, key in (
            ("ASR_URL", "ASR", "url"),
            ("TTS_URL", "TTS", "url"),
            ("TTS_VOICE", "TTS", "voice"),
        ):
            value = os.environ.get(env_name, "").strip()
            if not value:
                continue
            selected = self._get("selected_module", module)
            section = self._data.setdefault(module, {})
            if not isinstance(section, dict):
                section = {}
                self._data[module] = section
            if selected and isinstance(section.get(selected), dict):
                selected_config = section[selected]
            else:
                selected_config = self._data.setdefault(module.lower(), {})
                if not isinstance(selected_config, dict):
                    selected_config = {}
                    self._data[module.lower()] = selected_config
            selected_config[key] = value

        tunnel_enabled = os.environ.get("TUNNEL_ENABLED", "").strip().lower()
        if tunnel_enabled:
            tunnel = self._data.setdefault("tunnel", {})
            if isinstance(tunnel, dict):
                tunnel["enabled"] = tunnel_enabled in {"1", "true", "yes", "on"}

    def _get(self, *keys, default=None):
        node = self._data
        for k in keys:
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node

    def _selected(self, module: str) -> dict:
        """Trả về config dict của module được chọn."""
        # Hỗ trợ cả selected_module (mới) và flat (cũ)
        name = self._get("selected_module", module)
        if name:
            cfg = self._get(module, name, default={})
            if cfg:
                return cfg
        # Fallback: đọc flat key (vd: llm:, asr:)
        flat_name = module.lower()
        return self._get(flat_name, default={}) or {}

    # === SERVER ===
    @property
    def version(self) -> str:
        return self._get("server", "version", default="2.0.0")

    @property
    def host(self) -> str:
        return self._get("server", "host", default="0.0.0.0")

    @property
    def port(self) -> int:
        return self._get("server", "port", default=8000)

    @property
    def auth_enabled(self) -> bool:
        return self._get("server", "auth", "enabled", default=False)

    @property
    def enabled_modules(self) -> list[str]:
        modules = self._get("enabled_modules", default=["builtin"])
        if not isinstance(modules, list) or not all(
            isinstance(module, str) and module.strip() for module in modules
        ):
            raise ValueError("enabled_modules phải là danh sách tên module.")
        return list(dict.fromkeys(module.strip() for module in modules))

    # === SELECTED MODULES ===
    @property
    def vad_provider(self) -> str:
        return self._get("selected_module", "VAD", default="energy")

    @property
    def asr_provider(self) -> str:
        return self._get("selected_module", "ASR", default="zipformer")

    @property
    def llm_provider(self) -> str:
        return self._get("selected_module", "LLM", default="ollama")

    @property
    def tts_provider(self) -> str:
        return self._get("selected_module", "TTS", default="edge")

    @property
    def memory_provider(self) -> str:
        return self._get("selected_module", "Memory", default="local")

    # === VAD ===
    @property
    def vad_config(self) -> dict:
        return self._selected("VAD")

    @property
    def vad_silence_ms(self) -> int:
        return self.vad_config.get("silence_duration_ms",
                self.vad_config.get("min_silence_duration_ms", 700))

    @property
    def vad_min_speech_ms(self) -> int:
        return self.vad_config.get("min_speech_duration_ms", 300)

    @property
    def vad_energy_margin_db(self) -> float:
        return self.vad_config.get("energy_margin_db", 6.0)

    @property
    def vad_hangover_ms(self) -> int:
        return self.vad_config.get("hangover_ms", 200)

    @property
    def vad_pre_speech_ms(self) -> int:
        return self.vad_config.get("pre_speech_ms", 200)

    @property
    def vad_post_speech_ms(self) -> int:
        return self.vad_config.get("post_speech_ms", 300)

    @property
    def vad_threshold(self) -> float:
        return self.vad_config.get("threshold", 0.5)

    @property
    def vad_threshold_low(self) -> float:
        return self.vad_config.get("threshold_low", 0.2)

    @property
    def vad_frame_window_threshold(self) -> int:
        return self.vad_config.get("frame_window_threshold", 3)

    @property
    def vad_model_dir(self) -> str:
        return self.vad_config.get("model_dir", "models/snakers4_silero-vad")

    @property
    def vad_initial_threshold(self) -> float:
        return self.vad_config.get("initial_threshold", 500.0)

    # === LLM ===
    @property
    def llm_config(self) -> dict:
        return self._selected("LLM")

    def _llm_primary_config(self) -> dict:
        """Config của provider LLM đứng đầu priority (không gồm tham số hybrid)."""
        cfg = self.llm_config
        if not isinstance(cfg, dict):
            return {}
        priority = cfg.get("priority")
        if isinstance(priority, list):
            for name in priority:
                nested = cfg.get(name)
                if isinstance(nested, dict) and nested:
                    return nested
        for name in ("ollama_chat", "ollama_tools", "groq"):
            nested = cfg.get(name)
            if isinstance(nested, dict) and nested:
                return nested
        return cfg

    @property
    def llm_url(self) -> str:
        primary = self._llm_primary_config()
        return primary.get(
            "url",
            self.llm_config.get("url", "http://127.0.0.1:11434/api/chat"),
        )

    @property
    def llm_model(self) -> str:
        primary = self._llm_primary_config()
        return primary.get("model", self.llm_config.get("model", ""))

    @property
    def llm_temperature(self) -> float:
        return self._llm_primary_config().get(
            "temperature", self.llm_config.get("temperature", 0.7)
        )

    @property
    def llm_num_predict(self) -> int:
        return self._llm_primary_config().get(
            "num_predict", self.llm_config.get("num_predict", 512)
        )

    @property
    def llm_max_tool_iterations(self) -> int:
        return self.llm_config.get("max_tool_iterations", 8)

    @property
    def llm_request_timeout(self) -> float:
        return self._llm_primary_config().get(
            "request_timeout", self.llm_config.get("request_timeout", 120.0)
        )

    @property
    def llm_token_timeout(self) -> float:
        return self.llm_config.get("token_timeout", 60.0)

    @property
    def llm_history_keep(self) -> int:
        return self.llm_config.get("history_keep", 20)

    @property
    def llm_think(self) -> bool:
        # ✅ Qwen 3.5 có thinking — tắt mặc định
        return self._llm_primary_config().get(
            "think", self.llm_config.get("think", False)
        )

    @property
    def llm_num_ctx(self):
        return self._llm_primary_config().get(
            "num_ctx", self.llm_config.get("num_ctx")
        )

    @property
    def llm_num_batch(self):
        return self._llm_primary_config().get(
            "num_batch", self.llm_config.get("num_batch")
        )

    @property
    def llm_keep_alive(self):
        return self._llm_primary_config().get(
            "keep_alive", self.llm_config.get("keep_alive")
        )

    @property
    def system_prompt(self) -> str:
        return self.llm_config.get("system_prompt", "")

    @property
    def assistant_name(self) -> str:
        return str(self._get("assistant_name", default="trợ lý") or "trợ lý")

    @property
    def mcp_servers(self) -> list:
        servers = self._get("mcp_servers", default=[])
        return servers if isinstance(servers, list) else []

    # === ASR ===
    @property
    def asr_config(self) -> dict:
        return self._selected("ASR")

    @property
    def asr_url(self) -> str:
        return self.asr_config.get("url")

    @property
    def asr_model(self) -> str:
        return self.asr_config.get("model", "zipformer-vi-30m")

    @property
    def asr_language(self) -> str:
        return self.asr_config.get("language", "vi")

    @property
    def asr_request_timeout(self) -> float:
        return self.asr_config.get("request_timeout", 60.0)

    @property
    def asr_output_dir(self) -> str:
        return self.asr_config.get("output_dir", "tmp/")

    # === TTS ===
    @property
    def tts_config(self) -> dict:
        return self._selected("TTS")

    @property
    def tts_interface_type(self) -> str:
        return self.tts_config.get("interface_type", "non_stream")

    @property
    def tts_voice(self) -> str:
        return self.tts_config.get("voice", "vi-VN-HoaiMyNeural")

    @property
    def tts_rate(self) -> str:
        return self.tts_config.get("rate", "+0%")

    @property
    def tts_volume(self) -> str:
        return self.tts_config.get("volume", "+0%")

    @property
    def tts_request_timeout(self) -> float:
        return self.tts_config.get("request_timeout", 30.0)

    @property
    def tts_max_retries(self) -> int:
        return self.tts_config.get("max_retries", 3)

    @property
    def tts_vieneu_url(self) -> str:
        return self.tts_config.get("url", "http://localhost:11436")

    @property
    def tts_edge_voice(self) -> str:
        return self.tts_config.get("voice", "vi-VN-HoaiMyNeural")

    # === MEMORY ===
    @property
    def memory_config(self) -> dict:
        return self._selected("Memory")

    @property
    def memory_max_turns(self) -> int:
        return self.memory_config.get("max_turns", 20)

    # === AUDIO ===
    @property
    def sample_rate(self) -> int:
        return self._get("audio", "sample_rate", default=16000)

    @property
    def channels(self) -> int:
        return self._get("audio", "channels", default=1)

    @property
    def frame_duration(self) -> int:
        return self._get("audio", "frame_duration", default=60)

    @property
    def pre_buffer_count(self) -> int:
        return self._get("audio", "pre_buffer_count", default=3)

    @property
    def server_sample_rate(self) -> int:
        return self._get("audio", "server_sample_rate", default=24000)

    # === PIPELINE ===
    @property
    def min_sentence_len(self) -> int:
        return self._get("pipeline", "min_sentence_len", default=8)

    @property
    def max_buffer_len(self) -> int:
        return self._get("pipeline", "max_buffer_len", default=100)

    @property
    def tts_workers(self) -> int:
        return self._get("pipeline", "tts_workers", default=1)

    # === SEARCH ===
    @property
    def weather_timeout(self) -> float:
        return self._get("search", "weather_timeout", default=8.0)

    @property
    def search_max_results(self) -> int:
        return self._get("search", "max_results", default=5)

    # === TAVILY ===
    @property
    def tavily_api_key(self) -> str:
        return self._get("search", "tavily_api_key", default="")

    # === WIKIPEDIA ===
    @property
    def wiki_lang(self) -> str:
        return self._get("search", "wiki_lang", default="vi")

    # === TUNNEL ===
    @property
    def cloudflare_ws_url(self) -> str:
        return self._get("tunnel", "ws_url", default="")

    # === TUNNEL (Cloudflare) ===
    @property
    def tunnel_enabled(self) -> bool:
        return self._get("tunnel", "enabled", default=False)

    @property
    def tunnel_mode(self) -> str:
        return self._get("tunnel", "mode", default="named").lower()

    @property
    def tunnel_domain(self) -> str:
        return self._get("tunnel", "domain", default="")

    @property
    def tunnel_port(self) -> int:
        return int(self._get("tunnel", "port", default=self.port))

    @property
    def tunnel_config_path(self) -> str:
        return self._get("tunnel", "config_path", default="") or ""

    @property
    def tunnel_cloudflared_path(self) -> str:
        return self._get("tunnel", "cloudflared_path", default="") or ""

    @property
    def tunnel_auto_restart(self) -> bool:
        return self._get("tunnel", "auto_restart", default=True)

    @property
    def tunnel_restart_delay(self) -> float:
        return float(self._get("tunnel", "restart_delay_sec", default=5))

    @property
    def tunnel_max_restart(self) -> int:
        return int(self._get("tunnel", "max_restart_attempts", default=10))

    # === SESSION ===
    @property
    def session_resume_window_minutes(self) -> int:
        return self._get("session", "resume_window_minutes", default=30)

    @property
    def session_cleanup_days(self) -> int:
        return self._get("session", "cleanup_days", default=7)

    @property
    def session_max_idle_duration(self) -> int:
        return self._get("session", "max_idle_duration", default=300)

    # === LOGGING ===
    @property
    def log_level(self) -> str:
        return self._get("logging", "level", default="INFO")

    @property
    def log_dir(self) -> str:
        return self._get("logging", "log_dir", default="logs")

    @property
    def log_retention_days(self) -> int:
        return self._get("logging", "retention_days", default=7)

    @property
    def log_main_rotation_mb(self) -> int:
        return self._get("logging", "main_rotation_mb", default=10)

    @property
    def log_error_rotation_mb(self) -> int:
        return self._get("logging", "error_rotation_mb", default=5)

    # === DATABASE ===
    @property
    def db_path(self) -> str:
        return self._get("database", "path", default="data/xiaozhi.db")


_config = None


def get_config() -> Config:
    global _config
    if _config is None:
        _config = Config()
    return _config


class _ConfigProxy:
    def __getattr__(self, name):
        return getattr(get_config(), name)


config = _ConfigProxy()