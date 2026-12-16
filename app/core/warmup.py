"""Model warmup and memory management routines."""
import asyncio
import os
import httpx
from loguru import logger

from app.config import config


async def warmup_llm():
    logger.info("🔥 Warmup LLM (Smart Router)...")
    llm_cfg = config.llm_config

    async def _warmup_one(name):
        if name not in llm_cfg:
            return
        pcfg = llm_cfg[name]
        if not pcfg or pcfg.get("type") == "openai_compatible":
            return

        model = pcfg.get("model", "unknown")
        url = pcfg.get("url", "http://localhost:11434/api/chat")

        sys_prompt = (config.system_prompt or "").replace(
            "{{current_time}}", "00:00 01/01/2026"
        )
        warmup_msgs = []
        if sys_prompt:
            warmup_msgs.append({"role": "system", "content": sys_prompt})
        warmup_msgs += [
            {"role": "user", "content": "Chào bạn"},
            {"role": "assistant", "content": "Dạ em đây!"},
            {"role": "user", "content": "Hôm nay thế nào"},
            {"role": "assistant", "content": "Mình ổn, cảm ơn bạn!"},
            {"role": "user", "content": "hehe"},
            {"role": "assistant", "content": "Hihi!"},
            {"role": "user", "content": "ok"},
            {"role": "assistant", "content": "Vâng ạ."},
            {"role": "user", "content": "Xin chào"},
        ]

        opts = {
            "num_predict": 1,
            "num_keep": int(pcfg.get("num_keep", 500)),
            "num_ctx": int(pcfg.get("num_ctx", 2048)),
        }
        if pcfg.get("num_batch") is not None:
            opts["num_batch"] = int(pcfg["num_batch"])
        if pcfg.get("num_keep") is not None:
            opts["num_keep"] = int(pcfg["num_keep"])
        if pcfg.get("num_gpu") is not None:
            opts["num_gpu"] = int(pcfg["num_gpu"])

        try:
            async with httpx.AsyncClient(timeout=180) as client:
                r = await client.post(
                    url,
                    json={
                        "model": model,
                        "messages": warmup_msgs,
                        "stream": False,
                        "keep_alive": pcfg.get("keep_alive", -1),
                        "options": opts,
                    },
                )
                if r.status_code == 404:
                    logger.warning(f"⚠️ Model '{model}' chưa pull (404)")
                    return
                r.raise_for_status()
            logger.info(
                f"✅ Warmup OK: {name} ({model}) — "
                f"prompt preloaded (sys={len(sys_prompt)}b, num_keep={opts['num_keep']})"
            )
        except Exception as e:
            logger.warning(f"⚠️ Warmup {name} lỗi: {e}")

    await asyncio.gather(
        _warmup_one("ollama_chat"),
        return_exceptions=True
    )


async def warmup_tts():
    logger.info(f"🔥 Warmup TTS ({config.tts_provider})...")
    try:
        from app.core.providers.base import ProviderRegistry
        from app.core.providers.tts import edge, vieneu  # noqa
        tts = ProviderRegistry.create_tts(
            config.tts_provider,
            config={
                "voice": config.tts_voice,
                "rate": config.tts_rate,
                "volume": config.tts_volume,
                "request_timeout": config.tts_request_timeout,
                "max_retries": 1,
                "url": config.tts_vieneu_url,
            },
        )
        await tts.synthesize("Xin chào")
        logger.info("✅ TTS warmup OK")
    except Exception as e:
        logger.warning(f"⚠️ TTS warmup lỗi: {e}")


def _make_silent_wav(duration_sec: float = 0.2, sample_rate: int = 16000) -> bytes:
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x00\x00" * int(sample_rate * duration_sec))
    return buffer.getvalue()


async def warmup_asr():
    logger.info("🔥 Warmup ASR...")
    try:
        if os.path.exists("test.wav"):
            with open("test.wav", "rb") as f:
                audio_bytes = f.read()
        else:
            audio_bytes = _make_silent_wav()
            logger.info("Không có test.wav, dùng mẫu WAV im lặng để warmup ASR")
        from app.core.providers.base import ProviderRegistry
        from app.core.providers.asr import zipformer  # noqa
        asr = ProviderRegistry.create_asr(
            config.asr_provider,
            config={
                "url": config.asr_url,
                "model": config.asr_model,
                "language": config.asr_language,
                "request_timeout": config.asr_request_timeout,
            },
        )
        text = await asr.transcribe(audio_bytes)
        logger.info(f"✅ ASR warmup OK (text={text!r})")
    except Exception as e:
        logger.warning(f"⚠️ ASR warmup lỗi: {e}")