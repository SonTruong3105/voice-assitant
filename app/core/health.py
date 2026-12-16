"""Health check helpers cho LLM, ASR và TTS."""
import os

import httpx

from app.config import config


def _ollama_tags_url(url: str) -> str:
    if not url:
        return ""
    if "/api/chat" in url:
        return url.replace("/api/chat", "/api/tags")
    base = url.rstrip("/")
    if base.endswith("/api"):
        return f"{base}/tags"
    if base.endswith("/v1"):
        base = base[:-3]
    return f"{base}/api/tags"


def _openai_models_url(base_url: str) -> str:
    if not base_url:
        return ""
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    if base.endswith("/models"):
        return base
    return f"{base}/models"


def _resolve_api_key(cfg: dict, provider: str) -> str:
    key = cfg.get("api_key")
    if isinstance(key, str) and key.startswith("${") and key.endswith("}"):
        key = os.environ.get(key[2:-1], "")
    env_name = cfg.get("api_key_env")
    if not key and env_name:
        key = os.environ.get(str(env_name), "")
    if not key:
        env_names = ["GROQ_API_KEY"] if provider == "groq" else ["OPENAI_API_KEY"]
        if provider != "groq":
            env_names.append("GROQ_API_KEY")
        else:
            env_names.append("OPENAI_API_KEY")
        for name in env_names:
            value = os.environ.get(name, "")
            if value:
                key = value
                break
    return key if isinstance(key, str) else ""


async def _http_ok(url: str, headers: dict | None = None) -> bool:
    if not url:
        return False
    try:
        async with httpx.AsyncClient(timeout=2.0) as c:
            if headers:
                r = await c.get(url, headers=headers)
            else:
                r = await c.get(url)
            return r.status_code == 200
    except Exception:
        return False


async def _probe_llm_backend(cfg: dict, name: str = "") -> bool:
    if not isinstance(cfg, dict) or not cfg:
        return False
    provider_type = str(cfg.get("type") or "").lower()
    if not provider_type:
        lower_name = name.lower()
        if "ollama" in lower_name:
            provider_type = "ollama"
        elif lower_name in {"groq", "openai", "openai_compatible"}:
            provider_type = "openai_compatible"

    if provider_type == "ollama":
        url = cfg.get("url") or cfg.get("base_url") or ""
        return await _http_ok(_ollama_tags_url(url))

    if provider_type in {"openai", "groq", "openai_compatible", "openai-compatible"}:
        base_url = cfg.get("base_url") or cfg.get("url") or ""
        api_key = _resolve_api_key(cfg, provider_type)
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
        return await _http_ok(_openai_models_url(base_url), headers=headers)

    url = cfg.get("url") or cfg.get("base_url") or ""
    return await _http_ok(url)


def _named_llm_config(provider: str) -> dict:
    cfg = getattr(config, "llm_config", None)
    if isinstance(cfg, dict) and cfg:
        if provider in {"hybrid", ""}:
            return cfg
        nested = cfg.get(provider)
        if isinstance(nested, dict) and nested:
            return nested
        if provider in {"openai_compatible", "openai-compatible"} and "groq" in cfg:
            groq_cfg = cfg.get("groq")
            if isinstance(groq_cfg, dict) and groq_cfg.get("type") == "openai_compatible":
                return groq_cfg
        if provider == "ollama":
            for name in ("ollama_chat", "ollama_tools"):
                nested = cfg.get(name)
                if isinstance(nested, dict) and nested:
                    return nested
        return cfg
    try:
        nested = config._get("LLM", provider, default={})
        if isinstance(nested, dict) and nested:
            return nested
    except Exception:
        pass
    try:
        hybrid = config._get("LLM", "hybrid", default={})
        if isinstance(hybrid, dict):
            nested = hybrid.get(provider)
            if isinstance(nested, dict):
                return nested
    except Exception:
        pass
    return {}


async def _check_llm_health() -> bool:
    provider = str(getattr(config, "llm_provider", "") or "").lower()

    if provider == "hybrid":
        cfg = _named_llm_config("hybrid")
        priority = cfg.get("priority")
        if not isinstance(priority, list) or not priority:
            priority = [
                name for name in ("ollama_chat", "ollama_tools", "groq")
                if isinstance(cfg.get(name), dict)
            ]
        configured = False
        for name in priority:
            backend_cfg = cfg.get(name)
            if not isinstance(backend_cfg, dict) or not backend_cfg:
                continue
            configured = True
            if await _probe_llm_backend(backend_cfg, str(name)):
                return True
        if configured:
            return False
        url = getattr(config, "llm_url", "")
        return await _http_ok(_ollama_tags_url(url))

    if provider in {"openai_compatible", "openai-compatible", "openai", "groq"}:
        cfg = _named_llm_config(provider)
        if not cfg:
            cfg = {
                "type": provider,
                "base_url": getattr(config, "llm_url", ""),
            }
        return await _probe_llm_backend(cfg, provider)

    # Mặc định Ollama (hoặc provider local dùng endpoint /api/tags).
    cfg = _named_llm_config(provider) if provider else {}
    if cfg and (cfg.get("url") or cfg.get("base_url")):
        if not cfg.get("type") and provider == "ollama":
            cfg = {**cfg, "type": "ollama"}
        return await _probe_llm_backend(cfg, provider)
    url = getattr(config, "llm_url", "")
    return await _http_ok(_ollama_tags_url(url))


async def _check_tts_health() -> bool:
    provider = str(getattr(config, "tts_provider", "") or "").lower()
    if provider == "edge":
        # Edge TTS là service đám mây, không có endpoint health cục bộ.
        return True
    if provider == "vieneu":
        base_url = str(getattr(config, "tts_vieneu_url", "") or "")
        if not base_url:
            return False
        return await _http_ok(f"{base_url.rstrip('/')}/health")
    cfg = getattr(config, "tts_config", None)
    base_url = ""
    if isinstance(cfg, dict):
        base_url = cfg.get("url") or cfg.get("base_url") or ""
    if base_url:
        return await _http_ok(f"{str(base_url).rstrip('/')}/health")
    return True


async def check_health() -> dict:
    """Health check cho LLM, ASR và TTS theo provider đang cấu hình."""
    checks = {"status": "ok", "version": config.version}

    try:
        checks["llm"] = "ok" if await _check_llm_health() else "down"
    except Exception:
        checks["llm"] = "down"

    try:
        asr_url = str(getattr(config, "asr_url", "") or "")
        if not asr_url:
            raise ValueError("missing asr_url")
        if "/v1/" in asr_url:
            asr_base = asr_url.rsplit("/v1/", 1)[0]
        else:
            asr_base = asr_url.rstrip("/")
        checks["asr"] = (
            "ok" if await _http_ok(f"{asr_base}/health") else "down"
        )
    except Exception:
        checks["asr"] = "down"

    try:
        checks["tts"] = "ok" if await _check_tts_health() else "down"
    except Exception:
        checks["tts"] = "down"

    if any(v == "down" for v in checks.values()):
        checks["status"] = "degraded"
    return checks


health_check = check_health
