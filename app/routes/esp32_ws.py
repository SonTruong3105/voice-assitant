"""WebSocket endpoint cho ESP32 — 1 luồng hợp nhất thoại + MCP + trạng thái/cảm biến."""
import asyncio, io, json, time, wave, uuid
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.config import config
from app.core.esp32_connection import ESP32ConnectionHandler
from app.core.protocols import WebSocketTransport
from app.core.protocols.binary import unwrap_opus_frame
from app.core.logger import get_session_logger
from app.core.utils.opus_codec import OpusCodec
from app.database import AsyncSessionLocal
from app.repositories import chat as chat_service
from app.core.providers.tools.device_mcp_manager import get_device_mcp_manager
from app.core.device_auth import verify_device_token
from app.core.device_hub import get_device_hub

router = APIRouter()
_wake_greeted_devices: set[str] = set()


def _make_vad():
    vad_cfg = config.vad_config
    if config.vad_provider == "silero":
        from app.core.providers.vad.silero import SileroVAD
        model_dir = vad_cfg.get("model_dir", "models/snakers4_silero-vad")
        return SileroVAD(
            model_path=f"{model_dir}/silero_vad.onnx", sample_rate=16000,
            threshold=vad_cfg.get("threshold", 0.5),
            threshold_low=vad_cfg.get("threshold_low", 0.2),
            silence_duration_ms=vad_cfg.get("silence_duration_ms", 700),
            min_speech_duration_ms=vad_cfg.get("min_speech_duration_ms", 300),
        )
    from app.core.providers.vad.energy import EnergyVAD
    return EnergyVAD(
        sample_rate=16000, frame_duration_ms=config.frame_duration,
        silence_duration_ms=vad_cfg.get("silence_duration_ms", 700),
        min_speech_duration_ms=vad_cfg.get("min_speech_duration_ms", 300),
        energy_margin_db=vad_cfg.get("energy_margin_db", 6.0),
        initial_threshold=vad_cfg.get("initial_threshold", 500.0),
        hangover_ms=vad_cfg.get("hangover_ms", 200),
        pre_speech_ms=vad_cfg.get("pre_speech_ms", 200),
        post_speech_ms=vad_cfg.get("post_speech_ms", 300),
    )


def _pcm_to_wav(pcm, sample_rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


async def _enqueue_vad_audio(audio_queue, pcm, source, handler, log):
    if not pcm:
        return True
    try:
        audio_queue.put_nowait((pcm, source))
        log.info(f"🎙️ Queued voice segment | source={source} | pending={audio_queue.qsize()}")
        return True
    except asyncio.QueueFull:
        log.warning(f"⚠️ Voice queue full; dropping completed segment | source={source}")
        if handler is not None:
            await handler._send_error("Đang xử lý lượt trước, vui lòng nói lại sau một chút.")
        return False


async def _audio_turn_worker(audio_queue, process_segment, log):
    while True:
        item = await audio_queue.get()
        try:
            if item is None:
                return
            pcm, source = item
            log.info(f"🎙️ Processing queued voice segment | source={source}")
            await process_segment(pcm, source)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception(f"❌ Voice queue worker error: {exc}")
        finally:
            audio_queue.task_done()


async def _respond_wake_word(handler, log):
    """Play the configured acknowledgement once per device/server lifetime."""
    device_id = handler.device_id
    if device_id in _wake_greeted_devices:
        return

    reply = config._get("wake_word", "iconic_response", default="Dạ em đây!")
    try:
        audio = await handler.tts.synthesize(reply)
        if not audio:
            return
        await handler._send_callback({
            "type": "audio", "index": 1, "total": 1,
            "sentence": reply, "data": audio,
        })
        await handler._send_callback({"type": "tts_stop"})
        _wake_greeted_devices.add(device_id)
    except Exception as e:
        log.warning(f"Wake TTS lỗi: {e}")


async def _bootstrap_device_mcp(device_id: str):
    try:
        await asyncio.sleep(0.5)
        await get_device_mcp_manager().discover_tools(device_id)
    except asyncio.CancelledError:
        raise
    except Exception:
        pass


@router.websocket("/xiaozhi/v1/")
async def esp32_ws(ws: WebSocket):
    await ws.accept()
    device_id = ws.headers.get("Device-Id", "esp32-unknown")
    client_id = ws.headers.get("Client-Id", "")
    try:
        protocol_version = int(ws.headers.get("Protocol-Version", "1") or 1)
    except (TypeError, ValueError):
        protocol_version = 1
    log = get_session_logger(None, device_id)

    if config._get("server", "auth", "enabled", default=False):
        token = ws.headers.get("Device-Token", "")
        if not token:
            auth_header = ws.headers.get("Authorization", "")
            token = auth_header[7:] if auth_header.lower().startswith("bearer ") else auth_header
        if not verify_device_token(device_id, token):
            log.warning(f"🚫 Auth fail: {device_id}")
            await ws.send_json({"type": "error", "text": "unauthorized"})
            await ws.close(code=1008)
            return

    log.info(f"🔌 ESP32 kết nối | device={device_id} | client={client_id or '-'} | proto=v{protocol_version}")
    hub = get_device_hub()
    session_id = None
    handler: Optional[ESP32ConnectionHandler] = None
    transport: Optional[WebSocketTransport] = None
    opus = OpusCodec(sample_rate=16000, channels=1)
    vad = _make_vad()
    process_task: Optional[asyncio.Task] = None
    bootstrap_task: Optional[asyncio.Task] = None
    audio_queue: asyncio.Queue = asyncio.Queue(maxsize=2)
    audio_worker_task: Optional[asyncio.Task] = None
    listen_mode = "auto"
    debug_pcm_buffer = bytearray()
    save_debug = config._get("debug", "save_audio", default=False)

    try:
        raw = await ws.receive_text()
        hello = json.loads(raw)
        if hello.get("type") != "hello":
            await ws.close(code=1002)
            return
        hello_device_id = hello.get("device_id") or hello.get("deviceId")
        if config.auth_enabled and hello_device_id and hello_device_id != device_id:
            log.warning(f"🚫 Device identity mismatch: header={device_id}, hello={hello_device_id}")
            await ws.close(code=1008)
            return
        device_id = ws.headers.get("Device-Id") or hello_device_id or device_id
        try:
            device_version = int(hello.get("version", protocol_version) or 1) or 1
        except (TypeError, ValueError):
            device_version = protocol_version

        async with AsyncSessionLocal() as db:
            await chat_service.get_or_create_device(db, device_id, "esp32")
            session, is_new = await chat_service.resume_or_create_session(db, device_id, None)
            session_id = session.id

        log = get_session_logger(session_id, device_id)
        log.info(f"📝 Session #{session_id} ({'mới' if is_new else 'tiếp tục'})")

        await ws.send_json({
            "type": "hello", "version": device_version, "session_id": str(session_id),
            "transport": "websocket",
            "audio_params": {"format": "opus", "sample_rate": config.sample_rate,
                             "channels": 1, "frame_duration": 60}})

        transport = WebSocketTransport(ws, binary_version=device_version)
        handler = ESP32ConnectionHandler(transport, session_id, device_id)

        async def process_voice_segment(pcm: bytes, source: str):
            nonlocal process_task
            log.info(f"🎙️ Processing queued voice segment | source={source}")
            process_task = asyncio.create_task(
                _process_vad_audio(handler, session_id, log, pcm),
            )
            try:
                await process_task
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise
                log.info("⏹️ Voice turn aborted; queue worker continues")
            finally:
                process_task = None

        audio_worker_task = asyncio.create_task(
            _audio_turn_worker(
                audio_queue,
                process_voice_segment,
                log,
            ),
        )
        hub.register_esp32(device_id, handler)
        hub.register_active_device(device_id)

        mcp_manager = get_device_mcp_manager()
        mcp_manager.attach(device_id, transport, channel="audio")
        bootstrap_task = asyncio.create_task(_bootstrap_device_mcp(device_id))

        while True:
            message = await ws.receive()
            if message.get("type") == "websocket.disconnect":
                if save_debug and debug_pcm_buffer:
                    Path("data/audio_test").mkdir(parents=True, exist_ok=True)
                    fn = str(Path("data/audio_test") /
                             f"debug_{device_id.replace(':', '-')}_{int(time.time())}.wav")
                    with wave.open(fn, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(16000)
                        wf.writeframes(debug_pcm_buffer)
                while not audio_queue.empty():
                    try:
                        audio_queue.get_nowait()
                        audio_queue.task_done()
                    except asyncio.QueueEmpty:
                        break
                if process_task and not process_task.done():
                    process_task.cancel()
                if audio_worker_task and not audio_worker_task.done():
                    audio_worker_task.cancel()
                break

            if "text" in message and message["text"]:
                try:
                    data = json.loads(message["text"])
                except json.JSONDecodeError:
                    continue
                msg_type = data.get("type")

                if msg_type == "ping":
                    await transport.send_json({"type": "pong"})
                    continue
                if msg_type == "ack":
                    reminder_id = data.get("reminder_id", "")
                    if reminder_id:
                        await handler.ack_reminder(reminder_id)
                    continue
                if msg_type == "listen":
                    listen_mode = (data.get("mode") or "auto").lower()
                    listen_state = (data.get("state") or "").lower()
                    if listen_state == "detect":
                        vad.reset()
                        if config._get("wake_word", "enabled", default=False):
                            await _respond_wake_word(handler, log)
                            vad.reset()
                    elif listen_state == "start":
                        vad.reset()

                elif msg_type == "abort":
                    while not audio_queue.empty():
                        try:
                            audio_queue.get_nowait()
                            audio_queue.task_done()
                        except asyncio.QueueEmpty:
                            break
                    if process_task and not process_task.done():
                        process_task.cancel()
                    await handler.abort()
                    vad.reset()

                elif msg_type == "mcp":
                    payload = data.get("payload", {})
                    if not isinstance(payload, dict):
                        continue
                    method = payload.get("method")
                    req_id = payload.get("id")
                    if "result" in payload or "error" in payload:
                        mcp_manager.handle_mcp_message(device_id, payload)
                        result = payload.get("result")
                        if isinstance(result, dict) and result.get("tools") is not None:
                            await mcp_manager.register_device_tools(
                                device_id, result["tools"]
                            )
                    elif method == "initialize":
                        await transport.send_json({"type": "mcp", "payload": {
                            "jsonrpc": "2.0", "id": req_id, "result": {
                                "protocolVersion": "2024-11-05",
                                "capabilities": {"tools": {}},
                                "serverInfo": {"name": "xiaozhi-ce", "version": "2.0.0"}}}})
                    elif method == "tools/list":
                        tl = payload.get("params", {}).get("tools") or payload.get("result", {}).get("tools", [])
                        if tl:
                            await mcp_manager.register_device_tools(device_id, tl)
                        await transport.send_json({"type": "mcp", "payload": {
                            "jsonrpc": "2.0", "id": req_id,
                            "result": {"tools": tl}}})
                    elif method == "notifications/initialized":
                        pass
                    else:
                        mcp_manager.handle_mcp_message(device_id, payload)

                elif msg_type == "end" and listen_mode == "manual":
                    if vad.has_speech():
                        pcm = vad.get_audio()
                        vad.reset()
                        await _enqueue_vad_audio(audio_queue, pcm, "manual-end", handler, log)

            elif "bytes" in message and message["bytes"]:
                opus_frame = unwrap_opus_frame(message["bytes"], device_version)
                if not opus_frame:
                    log.warning(f"⚠️ Binary frame v{device_version} không hợp lệ")
                    continue
                try:
                    pcm = opus.decode(opus_frame)
                except Exception as e:
                    log.warning(f"⚠️ Opus/Denoiser lỗi: {e}")
                    continue

                if save_debug:
                    debug_pcm_buffer.extend(pcm)
                    if len(debug_pcm_buffer) >= 16000 * 2 * 5:
                        Path("data/audio_test").mkdir(parents=True, exist_ok=True)
                        fn = str(Path("data/audio_test") /
                                 f"debug_{device_id.replace(':', '-')}_{int(time.time())}.wav")
                        with wave.open(fn, "wb") as wf:
                            wf.setnchannels(1)
                            wf.setsampwidth(2)
                            wf.setframerate(16000)
                            wf.writeframes(debug_pcm_buffer)
                        debug_pcm_buffer = bytearray()

                if vad.push(pcm):
                    log.info(f"🎯 VAD end | {vad.get_stats()}")
                    pcm_data = vad.get_audio()
                    vad.reset()
                    await _enqueue_vad_audio(audio_queue, pcm_data, "vad-end", handler, log)

    except WebSocketDisconnect:
        log.info("🔌 ESP32 ngắt")
    except Exception as e:
        log.exception(f"❌ ESP32 WS lỗi: {e}")
    finally:
        if transport is not None:
            transport._connected = False
        for t in (process_task, audio_worker_task, bootstrap_task):
            if t and not t.done():
                t.cancel()
        pending_tasks = [t for t in (process_task, audio_worker_task, bootstrap_task) if t is not None]
        if pending_tasks:
            await asyncio.gather(*pending_tasks, return_exceptions=True)
        if handler is not None:
            try:
                await handler.abort()
            except Exception:
                pass
        hub.unregister_esp32(device_id, handler)
        hub.unregister_active_device(device_id)
        try:
            get_device_mcp_manager().detach(device_id, channel="audio", transport=transport)
        except Exception:
            pass
        if session_id is not None:
            try:
                async with AsyncSessionLocal() as db:
                    await chat_service.close_session(db, session_id)
            except Exception:
                pass
        log.info(f"🔌 Session #{session_id} đóng")


async def _process_vad_audio(handler, session_id, log, pcm):
    try:
        t0 = time.perf_counter()
        wav = _pcm_to_wav(pcm)
        turn_id = uuid.uuid4().hex[:8]
        user_text = await handler.handle_voice_wav(wav)
        log.info(f"✅ Pipeline [{(time.perf_counter()-t0)*1000:.0f}ms] | user='{user_text}'")
        if user_text:
            await handler.wait_for_quick_audio()
            try:
                async with AsyncSessionLocal() as db:
                    await chat_service.save_message(
                        db, session_id, "user", user_text,
                        audio_bytes=handler.get_captured("user_wav"), audio_ext="wav", turn_id=turn_id)
                    bot_msg = handler.dialogue.last_assistant()
                    if bot_msg and bot_msg.content:
                        await chat_service.save_message(
                            db, session_id, "assistant",
                            bot_msg.content,
                            audio_bytes=handler.get_captured("bot_mp3"), audio_ext="mp3", turn_id=turn_id)
                        handler._captured["bot_mp3_parts"] = []
            except Exception as e:
                log.warning(f"⚠️ Lưu audio DB: {e}")
            if handler._close_after_end:
                handler._close_after_end = False
                await handler._send_callback({"type": "goodbye"})
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.exception(f"❌ Xử lý VAD lỗi: {e}")