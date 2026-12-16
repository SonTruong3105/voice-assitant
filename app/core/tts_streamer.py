"""Streaming LLM -> TTS pipeline and quick background TTS responses."""
import asyncio
import time

from app.config import config
from app.core.utils.audio_sync import AudioReorderer
from app.core.utils.text_utils import extract_sentences
from app.core.utils.tts_cache import get_cache


async def stream_llm_tts(
    conn,
    messages: list,
    tools=None,
    skip_intent: bool = False,
    cfg=None,
) -> str:
    """Pipeline LLM -> TTS song song kèm Audio Reorderer."""
    active_config = cfg if cfg is not None else config
    full_response = ""
    sentence_count = 0
    token_count = 0
    buffer = ""

    tts_queue: asyncio.Queue = asyncio.Queue(maxsize=20)
    stop_marker = object()
    num_workers = max(1, active_config.tts_workers)
    llm_timeout = max(10.0, float(active_config.llm_request_timeout))
    if any(
        (tool.get("function") or {}).get("name") == "play_music"
        for tool in (tools or [])
        if isinstance(tool, dict)
    ):
        llm_timeout = max(llm_timeout, 240.0)

    reorderer = AudioReorderer(conn.send_event, conn.log)
    reorderer.start()
    await conn.send_event({"type": "tts_start"})

    async def tts_consumer(worker_id: int):
        while True:
            item = await tts_queue.get()
            if item is stop_marker:
                break
            idx, sentence = item
            try:
                t0 = time.perf_counter()
                audio = await asyncio.wait_for(
                    conn.tts.synthesize(sentence),
                    timeout=max(10.0, float(active_config.tts_request_timeout)),
                )
                elapsed = (time.perf_counter() - t0) * 1000
                if audio:
                    await reorderer.push(idx, sentence, audio)
                    conn.log.info(f"W{worker_id} cau #{idx} ({len(audio)}b, TTS={elapsed:.0f}ms)")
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
            conn.chat_with_tools(messages, tools or [], on_token=on_token, skip_intent=skip_intent),
            timeout=llm_timeout,
        )
    except asyncio.TimeoutError:
        conn.log.error(f"⏰ LLM timeout sau {llm_timeout}s")
        await conn.send_error("AI đang quá chậm hoặc không phản hồi.")
    except asyncio.CancelledError:
        cancelled = True
        raise
    except Exception as e:
        conn.log.exception(f"❌ LLM stream lỗi: {e}")
    finally:
        remainder = buffer.strip()
        if remainder and (len(remainder) >= active_config.min_sentence_len or sentence_count == 0):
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
                    timeout=max(10.0, float(active_config.tts_request_timeout) + 5.0),
                )
            except asyncio.TimeoutError:
                for c in consumers:
                    if not c.done():
                        c.cancel()
                await asyncio.gather(*consumers, return_exceptions=True)
            await reorderer.close(wait=True)

        try:
            await conn.send_event({"type": "tts_stop"})
        except Exception as e:
            conn.log.debug(f"Gửi tts_stop lỗi: {e}")

    conn.log.info(f"✅ Xong: {token_count} tokens, {sentence_count} câu")
    return full_response


async def quick_response(conn, user_text: str, response: str, cfg=None) -> str:
    """Trả lời text ngay, còn TTS chạy nền và được quản lý theo turn."""
    active_config = cfg if cfg is not None else config
    conn.log.info(f"🤖 Quick response: {response!r}")

    conn.dialogue.append_user(user_text)
    conn.dialogue.append_assistant(response)
    conn.reset_audio_capture()

    try:
        await conn.send_event({"type": "token", "content": response})
    except Exception as e:
        conn.log.warning(f"Quick token lỗi: {e}")

    max_quick_chars = max(120, int(getattr(active_config, "quick_tts_max_chars", 220)))
    tts_text = response[:max_quick_chars].rsplit(" ", 1)[0] if len(response) > max_quick_chars else response
    if len(response) > max_quick_chars and not tts_text.rstrip().endswith((".", "!", "?")):
        tts_text = tts_text.rstrip(",;:") + "."

    if conn._quick_tts_task and not conn._quick_tts_task.done():
        conn._quick_tts_task.cancel()
        await asyncio.gather(conn._quick_tts_task, return_exceptions=True)

    async def synthesize_quick_audio():
        cache = get_cache()
        audio = cache.get(tts_text, active_config.tts_voice)
        if audio is None:
            audio = await asyncio.wait_for(conn.tts.synthesize(tts_text), timeout=15.0)
            if audio:
                cache.put(tts_text, audio, active_config.tts_voice)
        if audio:
            CHUNK_SIZE = 400_000
            total = (len(audio) + CHUNK_SIZE - 1) // CHUNK_SIZE
            if total > 1:
                conn.log.warning(f"⚠️ Audio {len(audio)}b → {total} chunks")
            for i, start in enumerate(range(0, len(audio), CHUNK_SIZE), 1):
                chunk = audio[start:start + CHUNK_SIZE]
                await conn.send_event({
                    "type": "audio",
                    "index": i,
                    "total": total,
                    "sentence": tts_text if i == 1 else "",
                    "data": chunk,
                })
            await conn.send_event({"type": "tts_stop"})
            conn.log.info(f"🔊 Quick TTS: {len(audio)}b")
        else:
            conn.log.warning("Quick TTS trả rỗng")

    conn._quick_tts_task = asyncio.create_task(synthesize_quick_audio())
    conn._background_tasks.add(conn._quick_tts_task)
    conn._quick_tts_task.add_done_callback(conn._background_tasks.discard)
    return response


# Backward-compatible names matching the original ConnectionHandler methods.
_stream_llm_tts = stream_llm_tts
_quick_response = quick_response

