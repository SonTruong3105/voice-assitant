"""HTTP multipart ASR provider for the Zipformer service."""
import os

import httpx

from app.core.providers.base import ASRProviderBase, ProviderRegistry

_asr_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    global _asr_client
    if _asr_client is None or _asr_client.is_closed:
        _asr_client = httpx.AsyncClient(
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )
    return _asr_client


async def close_asr_client() -> None:
    global _asr_client
    client, _asr_client = _asr_client, None
    if client is not None and not client.is_closed:
        await client.aclose()


class ZipformerASRProvider(ASRProviderBase):
    async def transcribe(self, audio_bytes: bytes, language: str = None) -> str:
        url = self.config.get("url")
        if not url:
            self.log.error("Thiếu cấu hình 'url' cho ASR provider")
            return ""

        timeout = float(self.config.get("request_timeout", 60.0))
        data = {}
        lang = language or self.config.get("language", "vi")
        if lang:
            data["language"] = lang
        model = self.config.get("model")
        if model:
            data["model"] = model

        headers = {}
        custom_headers = self.config.get("headers")
        if isinstance(custom_headers, dict):
            headers.update({str(key): str(value) for key, value in custom_headers.items()})
        api_key = self.config.get("api_key")
        if not api_key and self.config.get("api_key_env"):
            api_key = os.getenv(self.config["api_key_env"], "")
        if api_key:
            headers.setdefault("Authorization", f"Bearer {api_key}")

        try:
            response = await _get_client().post(
                url,
                files={"file": ("audio.wav", audio_bytes, "audio/wav")},
                data=data,
                headers=headers or None,
                timeout=httpx.Timeout(timeout),
            )
            response.raise_for_status()
            body = response.json()
            text = body.get("text", "") if isinstance(body, dict) else ""
            if not isinstance(text, str):
                self.log.error("ASR trả trường 'text' không đúng định dạng")
                return ""
            return text.strip()
        except httpx.ConnectError:
            self.log.error(f"Không kết nối được ASR server ({url})")
        except httpx.TimeoutException:
            self.log.error(f"ASR timeout sau {timeout}s")
        except httpx.HTTPStatusError as exc:
            self.log.error(f"ASR HTTP {exc.response.status_code}: {exc.response.text[:200]}")
        except (ValueError, httpx.RequestError) as exc:
            self.log.error(f"ASR lỗi: {type(exc).__name__}: {exc}")
        return ""


ProviderRegistry.register_asr("zipformer", ZipformerASRProvider)
