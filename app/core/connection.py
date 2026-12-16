"""ConnectionHandler — xử lý vòng đời 1 WebSocket, TTS song song."""
import asyncio
from datetime import datetime as _dt, timedelta as _td, timezone as _tz
import io
import re
import time
from typing import Awaitable, Callable, Optional
import wave

from fastapi import WebSocket

import app.config as _config_module
from app.config import config
from app.core import tool_loop, tts_streamer
from app.core.tool_loop import _validate_tool_arguments  # noqa: F401 — tương thích cũ
from app.core.logger import get_session_logger
from app.core.providers.base import ProviderRegistry
from app.core.providers.asr import zipformer  # noqa
from app.core.providers.llm import ollama  # noqa
from app.core.providers.memory import local, none  # noqa
import app.core.providers.tools.plugins  # noqa: F401 — đăng ký tool
from app.core.providers.tools.unified import UnifiedToolHandler
from app.core.providers.tts import edge, vieneu  # noqa
from app.core.routing.intent_filter import build_tool_schema
from app.core.utils.audio import any_to_wav
from app.core.utils.dialogue import Dialogue, Message
from app.core.utils.text_utils import (
    clean_response as _clean_response,
    filter_chinese as _filter_chinese,
)

_VN_TZ = _tz(_td(hours=7))

_FAREWELL_RE = re.compile(
    r"^\s*(?:(?:tạm\s+biệt|chào\s+nhé|hẹn\s+gặp\s+lại|ngủ\s+ngon|"
    r"goodbye|bye)(?:\s+(?:bạn|nhé|nha|em))*[.!\s]*)$",
    re.IGNORECASE,
)

_WEEKDAYS_VI = [
    "Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm",
    "Thứ Sáu", "Thứ Bảy", "Chủ Nhật",
]


def _norm(text: str) -> str:
    t = text.strip().lower()
    t = re.sub(r"[.!?,;:…]+", "", t)
    t = re.sub(r"\s+", " ", t)
    return t



class ConnectionHandler:
    def __init__(self, ws: WebSocket, session_id: int, device_id: str):
        self.ws = ws
        self.session_id = session_id
        self.device_id = device_id
        self.tool_device_id = device_id
        self.log = get_session_logger(session_id, device_id)

        self.dialogue = Dialogue()
        self._init_providers()

        self._pipeline_task: Optional[asyncio.Task] = None
        self._background_tasks: set[asyncio.Task] = set()
        self._quick_tts_task: Optional[asyncio.Task] = None
        self._closed = False
        self._aborted = False
        self._pending_calendar = None
        self._pending_music = None

        self._reset_turn_state()

    def _reset_turn_state(self, keep_user_wav: bool = False):
        user_wav = self._captured.get("user_wav") if keep_user_wav else None
        self._captured = {
            "user_wav": user_wav,
            "bot_mp3_parts": [],
        }
        self._end_sent = False
        self._close_after_end = False
        self._aborted = False

    @property
    def transport(self):
        """Alias tương thích — transport được lưu ở ``self.ws``."""
        return self.ws

    async def _stop_audio(self):
        # Base no-op. ESP32ConnectionHandler override.
        pass

    def _init_providers(self):
        from app.core.runtime import get_runtime
        runtime = get_runtime()

        if runtime is not None:
            self.asr = runtime.asr
            self.llm = runtime.llm
            self.tts = runtime.tts
            self.tool_handler = runtime.tool_handler
        else:
            self._init_local_providers()
            self.tool_handler = UnifiedToolHandler(log=self.log)

        self.tool_handler.set_display_callback(self._notify_tool_display)

        self.memory = ProviderRegistry.create_memory(
            config.memory_provider,
            config={"max_turns": config.memory_max_turns},
            log=self.log,
        )

    def _init_local_providers(self):
        from app.core.runtime import create_providers
        self.asr, self.llm, self.tts = create_providers(log=self.log)

    async def _notify_tool_display(self, tool_name: str):
        """Gửi thông báo tool đang được gọi xuống client."""
        try:
            await self.send_event({"type": "tool", "name": tool_name})
        except Exception as e:
            self.log.debug(f"Notify tool display lỗi: {e}")

    async def abort(self):
        self._aborted = True
        for task in tuple(self._background_tasks):
            if not task.done():
                task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)
        self._background_tasks.clear()

        task = self._pipeline_task
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._pipeline_task = None
        self.reset_audio_capture()

    async def notify_reminder(self, reminder: dict) -> None:
        if getattr(self, "_music_playing", False):
            stop_music = getattr(self, "stop_music", None)
            if stop_music is not None:
                await stop_music()
        text = reminder["text"]
        audio = await self.tts.synthesize(text)
        if not audio:
            raise RuntimeError("TTS empty")
        await self.send_event({
            "type": "audio",
            "index": 1,
            "total": 1,
            "sentence": text,
            "reminder_id": reminder.get("reminder_id", reminder.get("id")),
            "data": audio,
        })
        await self.send_event({"type": "tts_stop"})

    async def ack_reminder(self, reminder_id: str) -> None:
        from app.core.reminder_engine import get_engine
        await get_engine().ack(reminder_id)

    async def emit_token(
        self,
        text: str,
        on_token: Optional[Callable[[str], Awaitable[None]]] = None,
    ):
        """Gửi token text xuống client và kích hoạt hook tách câu TTS nếu có."""
        if not text:
            return
        if on_token is not None:
            await on_token(text)
        await self.send_event({"type": "token", "content": text})

    _emit_token = emit_token

    async def handle_text(self, user_text: str) -> str:
        self.log.info(f"👤 User: {user_text}")
        self._end_sent = False
        self._close_after_end = False
        self._aborted = False

        pending_calendar = self._pending_calendar
        if pending_calendar and "calendar" in config.enabled_modules:
            normalized = " ".join(user_text.strip().lower().split()).strip(".!? ")
            if normalized in {"xác nhận", "đồng ý", "đồng ý nhé", "có", "ừ", "vâng", "ok", "okay"}:
                from app.core.providers.tools.calendar import execute_pending
                response = await execute_pending(self, pending_calendar.get("token"))
                return await self._quick_response(user_text, response)
            if normalized in {"hủy", "huỷ", "không", "thôi", "bỏ qua", "không cần"}:
                self._pending_calendar = None
                return await self._quick_response(user_text, "Ừ, mình hủy đề xuất lịch này nhé.")
            self._pending_calendar = None

        if _FAREWELL_RE.fullmatch(_norm(user_text)):
            self._close_after_end = True
            reply = "Tạm biệt bạn nhé. Mình dừng lắng nghe đây, cần gì cứ gọi mình nha."
            return await self._quick_response(user_text, reply)

        self.dialogue.append_user(user_text)
        self.reset_audio_capture()
        now = _dt.now(_VN_TZ)
        weekday_vi = _WEEKDAYS_VI[now.weekday()]
        sys_prompt = (
            f"{config.system_prompt}\n"
            "Nhịp điệu hội thoại: Nói tự nhiên, nhẹ nhàng, thân thiện như người bạn; thường 1-2 câu ngắn, "
            "không rập khuôn đầu câu. Khi người dùng chia sẻ cảm xúc, đồng cảm ngắn gọn trước khi gợi ý tiếp; "
            "chỉ gọi tool khi có ý định rõ ràng và không suy đoán khi thiếu ngữ cảnh.\n"
            "QUY TẮC TOOL: Mọi yêu cầu có ý định truy vấn thời gian/thời tiết, điều khiển thiết bị, "
            "đọc cảm biến, tra cứu hay thao tác dữ liệu đều phải tạo tool_call mới ngay trên lượt hiện tại. "
            "Không được trả lời trực tiếp hoặc khẳng định kết quả đã thực hiện bằng trí nhớ/lịch sử cũ. "
            "Câu lặp lại cùng nội dung hoặc cùng hành động vẫn phải gọi lại tool; không tái sử dụng kết quả cũ.\n"
            f"[Thời gian hiện tại (UTC+7): {now.strftime('%H:%M')} {weekday_vi}, ngày {now.strftime('%Y-%m-%d')}]"
        )

        messages = self.dialogue.to_llm_messages(
            memory_str=None,
            system_prompt=sys_prompt,
            max_turns=min(6, max(4, config.llm_history_keep * 2)),
        )
        tools = build_tool_schema(
            user_text,
            device_id=getattr(self, "tool_device_id", self.device_id),
            log=self.log,
        )
        self._pipeline_task = asyncio.create_task(
            self._stream_llm_tts(messages, tools=tools)
        )
        try:
            full_response = await self._pipeline_task
        except asyncio.CancelledError:
            self.log.info("⏹️ Pipeline bị cancel")
            raise
        finally:
            self._pipeline_task = None

        full_response = _clean_response(full_response)
        flush_music = getattr(self, "flush_pending_music", None)
        if flush_music is not None and self._pending_music:
            await flush_music()
        self.dialogue.append_assistant(full_response)
        await self.memory.save(str(self.session_id), [
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": full_response},
        ])
        return full_response

    async def handle_voice(self, audio_bytes: bytes) -> Optional[str]:
        try:
            wav = await any_to_wav(audio_bytes, sample_rate=config.sample_rate)
            self.log.info(f"🎵 Audio: {len(audio_bytes)} → WAV {len(wav)}b")
        except Exception as e:
            self.log.error(f"❌ Convert audio lỗi: {e}")
            await self.send_error(f"Lỗi audio: {e}")
            return None
        return await self.handle_voice_wav(wav)

    async def handle_voice_wav(self, wav_bytes: bytes) -> Optional[str]:
        self._reset_turn_state(keep_user_wav=False)
        self._captured["user_wav"] = wav_bytes
        await self.send_event({"type": "user_wav", "data": wav_bytes})
        await self.send_event({"type": "status", "text": "Đang nghe..."})
        from app.core.utils.audio_metrics import summarize_pcm16_mono

        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
                pcm = wav_file.readframes(wav_file.getnframes())
                sample_rate = wav_file.getframerate()
            audio_metrics = summarize_pcm16_mono(pcm, sample_rate)
            self.log.info(f"🎚️ ASR input metrics: {audio_metrics}")
            if isinstance(audio_metrics, dict) and audio_metrics.get("peak_dbfs", 0.0) < -24.0:
                self.log.info("🔇 Bỏ qua audio mức tín hiệu quá nhỏ (nhiễu nền/echo)")
                return None
        except Exception:
            self.log.debug("ASR input metrics unavailable (invalid WAV header)")

        t0 = time.perf_counter()
        user_text = await self.asr.transcribe(wav_bytes)
        elapsed = (time.perf_counter() - t0) * 1000
        if user_text:
            self.log.info(f"📝 ASR [{elapsed:.0f}ms]: '{user_text}'")
        else:
            self.log.warning(f"📝 ASR empty [{elapsed:.0f}ms]")

        if not user_text:
            await self.send_error("Không nhận dạng được")
            return None

        await self.send_event({"type": "stt", "text": user_text})
        await self.handle_text(user_text)
        # Trả về câu người dùng để route lưu DB ghép đúng user/assistant.
        return user_text

    async def chat_with_tools(
        self,
        messages: list,
        tools: list,
        on_token: Optional[Callable[[str], Awaitable[None]]] = None,
        skip_intent: bool = False,
    ) -> str:
        cfg = config if config is not _config_module.config else None
        return await tool_loop.chat_with_tools(
            self, messages, tools, on_token=on_token, skip_intent=skip_intent, cfg=cfg
        )

    async def _stream_llm_tts(self, messages: list, tools=None, skip_intent: bool = False) -> str:
        cfg = config if config is not _config_module.config else None
        return await tts_streamer.stream_llm_tts(
            self, messages, tools=tools, skip_intent=skip_intent, cfg=cfg
        )

    async def send_event(self, payload: dict):
        """Public API: gửi một event xuống transport hiện tại."""
        await self._send_callback(payload)

    async def send_error(self, message: str):
        """Public API: gửi thông báo lỗi xuống client."""
        await self.send_event({"type": "error", "text": message})

    async def _send_callback(self, payload: dict):
        if self._closed or self._aborted:
            return
        try:
            ptype = payload.get("type")
            if ptype == "token":
                content = payload.get("content")
                if content and isinstance(content, str):
                    filtered = _filter_chinese(content)
                    if filtered != content:
                        payload = dict(payload, content=filtered)

            if ptype == "audio":
                self.append_captured_audio(payload["data"])
                meta = {
                    "type": "audio_meta",
                    "index": payload.get("index", 0),
                    "size": len(payload["data"]),
                    "sentence": payload.get("sentence", ""),
                    **({"reminder_id": payload["reminder_id"]} if payload.get("reminder_id") else {}),
                }
                await asyncio.wait_for(self.ws.send_json(meta), timeout=10.0)
                await asyncio.wait_for(self.ws.send_bytes(payload["data"]), timeout=10.0)
            elif ptype == "user_wav":
                pass
            else:
                await asyncio.wait_for(self.ws.send_json(payload), timeout=10.0)
        except asyncio.TimeoutError:
            self._closed = True
            self.log.error("WebSocket send timeout sau 10s")
        except Exception as e:
            self.log.warning(f"⚠️ send_callback: {e}")

    async def _quick_response(self, user_text: str, response: str) -> str:
        cfg = config if config is not _config_module.config else None
        return await tts_streamer.quick_response(self, user_text, response, cfg=cfg)

    async def wait_for_quick_audio(self):
        task = self._quick_tts_task
        if task and not task.done():
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                self.log.warning(f"Quick TTS lỗi: {e}")

    async def send_end(self):
        if self._end_sent:
            return
        self._end_sent = True

        await self.send_event({"type": "end"})
        if self._close_after_end and hasattr(self.ws, "send_audio"):
            self._close_after_end = False
            # Closing the ESP32 audio socket returns firmware to wake-word idle.
            await self.ws.close()
            return
        await asyncio.sleep(0.5)
        if self._close_after_end:
            self._close_after_end = False
            await self.send_event({"type": "listen", "state": "stop"})
            return

        await self.send_event({
            "type": "listen",
            "state": "start",
            "mode": "auto",
        })

    def append_captured_audio(self, audio_bytes: bytes):
        """Ghi thêm một chunk audio TTS của bot cho lượt hiện tại."""
        self._captured.setdefault("bot_mp3_parts", []).append(audio_bytes)

    def get_captured_audio(self, key: str = "bot_mp3"):
        return self.get_captured(key)

    def reset_audio_capture(self):
        self._captured["bot_mp3_parts"] = []

    def should_close_after_end(self, consume: bool = False) -> bool:
        if not self._close_after_end:
            return False
        if consume:
            self._close_after_end = False
        return True

    def get_captured(self, key: str):
        if key == "bot_mp3":
            parts = self._captured.get("bot_mp3_parts") or []
            return b"".join(parts) if parts else None
        return self._captured.get(key)

    def load_history(self, history: list):
        """Load history từ DB vào dialogue."""
        for h in history:
            self.dialogue.put(Message(role=h["role"], content=h["content"]))

