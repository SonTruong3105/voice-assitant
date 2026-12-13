"""ConnectionHandler — xử lý vòng đời 1 WebSocket, TTS song song."""
import asyncio
from datetime import datetime as _dt, timedelta as _td, timezone as _tz
import io
import json
import re
import time
from typing import Awaitable, Callable, Optional
import wave

from fastapi import WebSocket

from app.config import config
from app.core.logger import get_session_logger
from app.core.providers.base import ProviderRegistry
from app.core.providers.asr import zipformer  # noqa
from app.core.providers.intent import (
    FunctionCallIntentProvider,
    IntentLLMProvider,
    NoIntentProvider,
)
from app.core.providers.llm import ollama  # noqa
from app.core.providers.memory import local, none  # noqa
import app.core.providers.tools.plugins  # noqa: F401 — đăng ký tool
from app.core.providers.tools.registry import TOOLS_SCHEMA
from app.core.providers.tools.unified import (
    Action,
    ActionResponse,
    UnifiedToolHandler,
)
from app.core.providers.tts import edge, vieneu  # noqa
from app.core.routing.fast_track import (
    FAREWELL_RE as _FAREWELL_RE,
    WEEKDAYS_VI as _WEEKDAYS_VI,
    _norm,
    process_fast_track,
)
from app.core.routing.intent_filter import (
    build_tool_schema,
    looks_like_pure_chat,
)
from app.core.utils.audio import any_to_wav
from app.core.utils.audio_sync import AudioReorderer
from app.core.utils.dialogue import Dialogue, Message
from app.core.utils.text_utils import (
    clean_response as _clean_response,
    compact_tool_result as _compact_tool_result,
    extract_sentences,
    filter_chinese as _filter_chinese,
)
from app.core.utils.tts_cache import get_cache

_VN_TZ = _tz(_td(hours=7))

_TIME_QUERY_RE = re.compile(
    r"\b(?:mấy\s+giờ|giờ\s+rồi|bây\s+giờ\s+là\s+mấy\s+giờ|"
    r"thứ\s+mấy|ngày\s+mấy|hôm\s+nay\s+là\s+(?:thứ|ngày)|"
    r"ngày\s+mai\s+là\s+(?:thứ|ngày)|âm\s+lịch)\b",
    re.IGNORECASE,
)





def _validate_tool_arguments(schema: dict, arguments: dict) -> Optional[str]:
    """Validate the common JSON Schema constraints used by MCP tools."""
    if not isinstance(arguments, dict):
        return "arguments phải là object"
    if not isinstance(schema, dict):
        return None

    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    missing = [key for key in required if key not in arguments]
    if missing:
        return f"thiếu tham số bắt buộc: {', '.join(missing)}"
    if schema.get("additionalProperties") is False:
        unknown = [key for key in arguments if key not in properties]
        if unknown:
            return f"tham số không được hỗ trợ: {', '.join(unknown)}"

    expected_types = {
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "object": dict,
        "array": list,
    }
    for key, value in arguments.items():
        prop_schema = properties.get(key, {})
        expected = prop_schema.get("type") if isinstance(prop_schema, dict) else None
        if isinstance(expected, list):
            accepted = [expected_types[t] for t in expected if isinstance(t, str) and t in expected_types]
            py_type = tuple(
                cls for group in accepted
                for cls in (group if isinstance(group, tuple) else (group,))
            ) or None
        else:
            py_type = expected_types.get(expected) if isinstance(expected, str) else None
        if py_type and (not isinstance(value, py_type) or (expected == "integer" and isinstance(value, bool))):
            return f"tham số {key} phải có kiểu {expected}"
        if isinstance(prop_schema, dict):
            if "enum" in prop_schema and value not in prop_schema["enum"]:
                return f"tham số {key} không thuộc enum cho phép"
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if "minimum" in prop_schema and value < prop_schema["minimum"]:
                    return f"tham số {key} nhỏ hơn giới hạn"
                if "maximum" in prop_schema and value > prop_schema["maximum"]:
                    return f"tham số {key} lớn hơn giới hạn"
    return None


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

        intent_mode = config.intent_provider
        if intent_mode == "intent_llm":
            self.intent_provider = IntentLLMProvider(log=self.log)
        elif intent_mode == "nointent":
            self.intent_provider = NoIntentProvider()
        else:
            self.intent_provider = FunctionCallIntentProvider()

    def _init_local_providers(self):
        self.asr = ProviderRegistry.create_asr(
            config.asr_provider,
            config={
                "url": config.asr_url,
                "model": config.asr_model,
                "language": config.asr_language,
                "request_timeout": config.asr_request_timeout,
            },
            log=self.log,
        )

        self.llm = ProviderRegistry.create_llm(
            config.llm_provider,
            config={
                "url": config.llm_url,
                "model": config.llm_model,
                "temperature": config.llm_temperature,
                "num_predict": config.llm_num_predict,
                "max_tool_iterations": config.llm_max_tool_iterations,
                "request_timeout": config.llm_request_timeout,
                "think": config.llm_think,
                "num_ctx": config.llm_num_ctx,
                "num_batch": config.llm_num_batch,
                "keep_alive": config.llm_keep_alive,
            },
            tools_schema=TOOLS_SCHEMA,
            log=self.log,
        )

        self.tts = ProviderRegistry.create_tts(
            config.tts_provider,
            config={
                "voice": config.tts_voice,
                "rate": config.tts_rate,
                "volume": config.tts_volume,
                "request_timeout": config.tts_request_timeout,
                "max_retries": config.tts_max_retries,
                "url": config.tts_vieneu_url,
                "edge_voice": config.tts_edge_voice,
            },
            log=self.log,
        )

    async def _notify_tool_display(self, tool_name: str):
        """Gửi thông báo tool đang được gọi xuống client."""
        try:
            await self._send_callback({"type": "tool", "name": tool_name})
        except Exception as e:
            self.log.debug(f"Notify tool display lỗi: {e}")

    async def abort(self):
        self._closed = True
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
        self._captured["bot_mp3_parts"] = []

    async def notify_reminder(self, reminder: dict) -> None:
        if getattr(self, "_music_playing", False):
            stop_music = getattr(self, "stop_music", None)
            if stop_music is not None:
                await stop_music()
        text = reminder["text"]
        audio = await self.tts.synthesize(text)
        if not audio:
            raise RuntimeError("TTS empty")
        await self._send_callback({
            "type": "audio",
            "index": 1,
            "total": 1,
            "sentence": text,
            "reminder_id": reminder.get("reminder_id", reminder.get("id")),
            "data": audio,
        })
        await self._send_callback({"type": "tts_stop"})

    async def ack_reminder(self, reminder_id: str) -> None:
        from app.core.reminder_engine import get_engine
        await get_engine().ack(reminder_id)

    async def _emit_token(
        self,
        text: str,
        on_token: Optional[Callable[[str], Awaitable[None]]] = None,
    ):
        """Gửi token text xuống client và kích hoạt hook tách câu TTS nếu có."""
        if not text:
            return
        if on_token is not None:
            await on_token(text)
        await self._send_callback({"type": "token", "content": text})

    async def _summarize_tool_payload(
        self,
        messages: list,
        tool_name: str,
        tool_args: dict,
        result_text: str,
        on_token: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        """Cho LLM tóm tắt kết quả từ tool thiết bị/dữ liệu (Action.REQLLM) mà không truyền thêm tools."""
        call_id = "det_0"
        follow_messages = list(messages) + [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {"name": tool_name, "arguments": tool_args},
                }],
            },
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": _compact_tool_result(result_text, max_chars=800),
            },
            {
                "role": "system",
                "content": (
                    "Trả lời ngắn gọn 1-2 câu tiếng Việt tự nhiên chỉ dựa trên dữ liệu vừa nhận từ tool; "
                    "tuyệt đối không tự bịa thêm sự kiện hay số liệu ngoài kết quả tool, và không gọi thêm tool."
                ),
            },
        ]
        parts = []
        async for event in self.llm.response_with_functions(follow_messages, tools=[]):
            if event.get("type") == "token":
                tok = event.get("content", "")
                if tok:
                    parts.append(tok)
                    await self._emit_token(tok, on_token=on_token)
        return _clean_response("".join(parts).strip())

    async def handle_text(self, user_text: str) -> str:
        self.log.info(f"👤 User: {user_text}")
        self._end_sent = False
        self._close_after_end = False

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

        injected_context = None
        try:
            fast = await process_fast_track(
                user_text,
                self._quick_response,
                self.log,
            )
            if isinstance(fast, dict) and "__llm_context__" in fast:
                injected_context = fast["__llm_context__"]
            elif fast is not None:
                return fast
        except Exception as e:
            self.log.debug(f"fast_track lỗi (bỏ qua): {e}")

        self.dialogue.append_user(user_text)
        self._captured["bot_mp3_parts"] = []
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
        if injected_context:
            sys_prompt += (
                f"\n\n[DỮ LIỆU TRA CỨU]:\n{injected_context}\n"
                "Trả lời trực tiếp bằng 1-2 câu tiếng Việt tự nhiên, dễ nghe qua loa; không gọi thêm tool."
            )

        messages = self.dialogue.to_llm_messages(
            memory_str=None,
            system_prompt=sys_prompt,
            max_turns=min(6, max(4, config.llm_history_keep * 2)),
        )
        tools = [] if injected_context else build_tool_schema(
            user_text,
            device_id=getattr(self, "tool_device_id", self.device_id),
            log=self.log,
        )
        self._pipeline_task = asyncio.create_task(
            self._stream_llm_tts(messages, tools=tools, skip_intent=bool(injected_context))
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
            await self._send_error(f"Lỗi audio: {e}")
            return None
        return await self.handle_voice_wav(wav)

    async def handle_voice_wav(self, wav_bytes: bytes) -> Optional[str]:
        self._reset_turn_state(keep_user_wav=False)
        self._captured["user_wav"] = wav_bytes
        await self._send_callback({"type": "user_wav", "data": wav_bytes})
        await self._send_callback({"type": "status", "text": "Đang nghe..."})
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
            await self._send_error("Không nhận dạng được")
            return None

        await self._send_callback({"type": "stt", "text": user_text})
        return await self.handle_text(user_text)

    async def chat_with_tools(
        self,
        messages: list,
        tools: list,
        on_token: Optional[Callable[[str], Awaitable[None]]] = None,
        skip_intent: bool = False,
    ) -> str:
        """Run a bounded multi-step tool-calling loop (maximum eight LLM rounds)."""
        max_iter = min(8, max(1, int(config.llm_max_tool_iterations)))
        current_messages = list(messages)
        last_user = next(
            (m.get("content", "") for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        tools = tools or []

        if not skip_intent and not _TIME_QUERY_RE.search(last_user):
            if isinstance(self.intent_provider, IntentLLMProvider) and not looks_like_pure_chat(last_user):
                try:
                    intent_result = await self.intent_provider.detect_intent_full(self, last_user)
                    if intent_result and intent_result.intent and intent_result.tool:
                        selected = next(
                            (tool for tool in tools
                             if (tool.get("function") or {}).get("name") == intent_result.tool),
                            None,
                        )
                        if selected and not intent_result.needs_args:
                            action_resp = await self.tool_handler.execute(self, intent_result.tool, {})
                            if action_resp.action in (Action.RESPONSE, Action.RECORD):
                                response = _clean_response(str(action_resp.response or action_resp.result or ""))
                                await self._emit_token(response, on_token=on_token)
                                return response
                except Exception as e:
                    self.log.warning(f"⚠️ Intent lỗi (fallback chat): {e}")

        for iteration in range(max_iter):
            token_parts = []
            tool_calls = []
            pending_text = ""
            flushed = False
            async for event in self.llm.response_with_functions(current_messages, tools=tools):
                if not isinstance(event, dict):
                    continue
                if event.get("type") == "token":
                    token = event.get("content", "")
                    if not token:
                        continue
                    token_parts.append(token)
                    if not tool_calls:
                        pending_text += token
                        if flushed or len(pending_text) >= 300:
                            await self._emit_token(pending_text, on_token=on_token)
                            pending_text = ""
                            flushed = True
                elif event.get("type") == "tool_call":
                    tool_calls.append(event)
                    pending_text = ""

            if not tool_calls:
                if pending_text:
                    await self._emit_token(pending_text, on_token=on_token)
                return _clean_response("".join(token_parts).strip())

            assistant_calls = []
            normalized_calls = []
            for index, call in enumerate(tool_calls):
                call_id = call.get("id") or f"xiaozhi_{iteration}_{index}"
                name = call.get("name") or ""
                raw_args = call.get("arguments", {})
                parsed_args = raw_args
                parse_error = None
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args or "{}")
                    except (TypeError, ValueError) as exc:
                        parsed_args = {}
                        parse_error = f"arguments JSON không hợp lệ: {exc}"
                if not isinstance(parsed_args, dict):
                    parsed_args = {}
                    parse_error = parse_error or "arguments phải là object"

                tool_entry = next(
                    (tool for tool in tools
                     if isinstance(tool, dict)
                     and (tool.get("function") or {}).get("name") == name),
                    None,
                )
                schema = (tool_entry or {}).get("function", {})
                schema_error = parse_error
                if not schema_error and tool_entry is None:
                    schema_error = f"tool {name or '(không tên)'} không có trong danh sách được phép"
                if not schema_error:
                    schema_error = _validate_tool_arguments(schema.get("parameters", {}), parsed_args)
                normalized_calls.append((call_id, name, parsed_args, schema_error))
                assistant_calls.append({
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": raw_args if isinstance(raw_args, str) else parsed_args,
                    },
                })

            current_messages.append({"role": "assistant", "content": None, "tool_calls": assistant_calls})
            final_response = None
            for call_id, name, args, schema_error in normalized_calls:
                if not name:
                    result_text = "Tool call không có tên hợp lệ."
                    action_kind = Action.ERROR
                    action_response = None
                elif schema_error:
                    result_text = f"Arguments của tool {name} không hợp lệ: {schema_error}."
                    action_kind = Action.ERROR
                    action_response = None
                else:
                    self.log.info(f"Tool call [{call_id}]: {name}({args})")
                    action_resp = await self.tool_handler.execute(self, name, args)
                    result_text = str(action_resp.result or action_resp.response or "")
                    action_kind = action_resp.action
                    action_response = action_resp.response
                    if action_kind in (Action.RESPONSE, Action.RECORD):
                        final_response = _clean_response(str(action_response or result_text).strip())

                current_messages.append({
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": _compact_tool_result(result_text, max_chars=1000),
                })

            if final_response is not None and len(normalized_calls) == 1:
                if final_response:
                    await self._emit_token(final_response, on_token=on_token)
                return final_response

        self.log.warning(f"Vượt quá {max_iter} vòng tool calling (tối đa 8)")
        return "Mình chưa thể hoàn tất yêu cầu vì đã vượt quá số lần gọi công cụ cho phép."

    async def _stream_llm_tts(self, messages: list, tools=None, skip_intent: bool = False) -> str:
        """Pipeline LLM -> TTS song song kèm Audio Reorderer."""
        full_response = ""
        sentence_count = 0
        token_count = 0
        buffer = ""

        tts_queue: asyncio.Queue = asyncio.Queue(maxsize=20)
        stop_marker = object()
        num_workers = max(1, config.tts_workers)
        llm_timeout = max(10.0, float(config.llm_request_timeout))
        if any(
            (tool.get("function") or {}).get("name") == "play_music"
            for tool in (tools or [])
            if isinstance(tool, dict)
        ):
            llm_timeout = max(llm_timeout, 240.0)

        reorderer = AudioReorderer(self._send_callback, self.log)
        reorderer.start()
        await self._send_callback({"type": "tts_start"})

        async def tts_consumer(worker_id: int):
            while True:
                item = await tts_queue.get()
                if item is stop_marker:
                    break
                idx, sentence = item
                try:
                    t0 = time.perf_counter()
                    audio = await asyncio.wait_for(
                        self.tts.synthesize(sentence),
                        timeout=max(10.0, float(config.tts_request_timeout)),
                    )
                    elapsed = (time.perf_counter() - t0) * 1000
                    if audio:
                        await reorderer.push(idx, sentence, audio)
                        self.log.info(f"W{worker_id} cau #{idx} ({len(audio)}b, TTS={elapsed:.0f}ms)")
                    else:
                        await reorderer.skip(idx)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    await reorderer.skip(idx)

        async def on_token(tok: str):
            nonlocal sentence_count, buffer, token_count
            token_count += 1
            buffer += tok
            sents, buffer = extract_sentences(buffer)
            for s in sents:
                sentence_count += 1
                reorderer.total_ref["n"] = sentence_count
                try:
                    tts_queue.put_nowait((sentence_count, s))
                except asyncio.QueueFull:
                    await reorderer.skip(sentence_count)

        cancelled = False
        consumers = [asyncio.create_task(tts_consumer(i + 1)) for i in range(num_workers)]

        try:
            full_response = await asyncio.wait_for(
                self.chat_with_tools(messages, tools or [], on_token=on_token, skip_intent=skip_intent),
                timeout=llm_timeout,
            )
        except asyncio.TimeoutError:
            self.log.error(f"⏰ LLM timeout sau {llm_timeout}s")
            await self._send_error("AI đang quá chậm hoặc không phản hồi.")
        except asyncio.CancelledError:
            cancelled = True
            raise
        except Exception as e:
            self.log.exception(f"❌ LLM stream lỗi: {e}")
        finally:
            remainder = buffer.strip()
            if remainder and (len(remainder) >= config.min_sentence_len or sentence_count == 0):
                sentence_count += 1
                reorderer.total_ref["n"] = sentence_count
                try:
                    tts_queue.put_nowait((sentence_count, remainder))
                except asyncio.QueueFull:
                    await reorderer.skip(sentence_count)

            if cancelled:
                for c in consumers:
                    if not c.done():
                        c.cancel()
                await asyncio.gather(*consumers, return_exceptions=True)
                await reorderer.close(wait=False)
            else:
                for _ in range(num_workers):
                    try:
                        await asyncio.wait_for(tts_queue.put(stop_marker), timeout=5.0)
                    except Exception:
                        pass
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*consumers, return_exceptions=True),
                        timeout=max(10.0, float(config.tts_request_timeout) + 5.0),
                    )
                except asyncio.TimeoutError:
                    for c in consumers:
                        if not c.done():
                            c.cancel()
                    await asyncio.gather(*consumers, return_exceptions=True)
                await reorderer.close(wait=True)

            try:
                await self._send_callback({"type": "tts_stop"})
            except Exception as e:
                self.log.debug(f"Gửi tts_stop lỗi: {e}")


        self.log.info(f"✅ Xong: {token_count} tokens, {sentence_count} câu")
        return full_response

    async def _send_callback(self, payload: dict):
        if self._closed:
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
                self._captured["bot_mp3_parts"].append(payload["data"])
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
        """Trả lời text ngay, còn TTS chạy nền và được quản lý theo turn."""
        self.log.info(f"🤖 Quick response: {response!r}")

        self.dialogue.append_user(user_text)
        self.dialogue.append_assistant(response)
        self._captured["bot_mp3_parts"] = []

        try:
            await self._send_callback({"type": "token", "content": response})
        except Exception as e:
            self.log.warning(f"Quick token lỗi: {e}")

        max_quick_chars = max(120, int(getattr(config, "quick_tts_max_chars", 220)))
        tts_text = response[:max_quick_chars].rsplit(" ", 1)[0] if len(response) > max_quick_chars else response
        if len(response) > max_quick_chars and not tts_text.rstrip().endswith((".", "!", "?")):
            tts_text = tts_text.rstrip(",;:") + "."

        if self._quick_tts_task and not self._quick_tts_task.done():
            self._quick_tts_task.cancel()
            await asyncio.gather(self._quick_tts_task, return_exceptions=True)

        async def synthesize_quick_audio():
            cache = get_cache()
            audio = cache.get(tts_text, config.tts_voice)
            if audio is None:
                audio = await asyncio.wait_for(self.tts.synthesize(tts_text), timeout=15.0)
                if audio:
                    cache.put(tts_text, audio, config.tts_voice)
            if audio:
                CHUNK_SIZE = 400_000
                total = (len(audio) + CHUNK_SIZE - 1) // CHUNK_SIZE
                if total > 1:
                    self.log.warning(f"⚠️ Audio {len(audio)}b → {total} chunks")
                for i, start in enumerate(range(0, len(audio), CHUNK_SIZE), 1):
                    chunk = audio[start:start + CHUNK_SIZE]
                    await self._send_callback({
                        "type": "audio",
                        "index": i,
                        "total": total,
                        "sentence": tts_text if i == 1 else "",
                        "data": chunk,
                    })
                await self._send_callback({"type": "tts_stop"})
                self.log.info(f"🔊 Quick TTS: {len(audio)}b")
            else:
                self.log.warning("Quick TTS trả rỗng")

        self._quick_tts_task = asyncio.create_task(synthesize_quick_audio())
        self._background_tasks.add(self._quick_tts_task)
        self._quick_tts_task.add_done_callback(self._background_tasks.discard)
        return response

    async def wait_for_quick_audio(self):
        task = self._quick_tts_task
        if task and not task.done():
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as e:
                self.log.warning(f"Quick TTS lỗi: {e}")

    async def _send_error(self, message: str):
        await self._send_callback({"type": "error", "text": message})

    async def send_end(self):
        if self._end_sent:
            return
        self._end_sent = True

        await self._send_callback({"type": "end"})
        if self._close_after_end and hasattr(self.ws, "send_audio"):
            self._close_after_end = False
            # Closing the ESP32 audio socket returns firmware to wake-word idle.
            await self.ws.close()
            return
        await asyncio.sleep(0.5)
        if self._close_after_end:
            self._close_after_end = False
            await self._send_callback({"type": "listen", "state": "stop"})
            return

        await self._send_callback({
            "type": "listen",
            "state": "start",
            "mode": "auto",
        })

    def get_captured(self, key: str):
        if key == "bot_mp3":
            parts = self._captured.get("bot_mp3_parts") or []
            return b"".join(parts) if parts else None
        return self._captured.get(key)

    def load_history(self, history: list):
        """Load history từ DB vào dialogue."""
        for h in history:
            self.dialogue.put(Message(role=h["role"], content=h["content"]))

