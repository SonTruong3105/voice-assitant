"""Chat service: repository operations + saving a complete conversation turn."""
from app.repositories.chat import (
    AUDIO_DIR,
    cleanup_old_sessions,
    cleanup_stale_sessions,
    close_session,
    create_session,
    delete_session,
    get_or_create_device,
    get_recent_sessions,
    get_session,
    get_session_history,
    get_session_messages,
    get_stats,
    list_devices,
    resume_or_create_session,
    save_message,
    touch_session,
)


async def save_turn(
    db,
    session_id: int,
    handler,
    user_text: str | None = None,
    assistant_text: str | None = None,
    turn_id: str | None = None,
    *,
    save_user: bool = True,
    save_assistant: bool = True,
    include_user_audio: bool = True,
    user_audio_ext: str = "wav",
):
    """Lưu user/assistant message kèm audio đã capture của một lượt hội thoại."""
    if save_user and user_text:
        user_audio = handler.get_captured_audio("user_wav") if include_user_audio else None
        await save_message(
            db, session_id, "user", user_text,
            audio_bytes=user_audio,
            audio_ext=user_audio_ext,
            turn_id=turn_id,
        )

    if save_assistant:
        content = assistant_text
        if content is None:
            bot_msg = handler.dialogue.last_assistant()
            content = bot_msg.content if bot_msg and bot_msg.content else None
        if content:
            await save_message(
                db, session_id, "assistant", content,
                audio_bytes=handler.get_captured_audio("bot_mp3"),
                audio_ext="mp3",
                turn_id=turn_id,
            )
        handler.reset_audio_capture()
