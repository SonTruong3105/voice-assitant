import asyncio

from app.core.providers.tools.unified.register import Action
from app.music import MusicError


def test_browser_conversion_failure_reports_music_error(monkeypatch):
    from app.core.providers.tools.unified.register import all_function_registry

    registered_tool = all_function_registry.pop("play_music", None)
    from app.core.providers.tools import music as music_tool
    events = []

    class Connection:
        async def _send_callback(self, event):
            events.append(event)

    class Cache:
        def get(self, _video_id):
            return None

    async def fail_conversion(_audio):
        raise MusicError("FFmpeg conversion failed.")

    monkeypatch.setattr(music_tool, "get_connection", lambda: Connection())
    monkeypatch.setattr(music_tool, "get_cache", lambda: Cache())
    monkeypatch.setattr(music_tool, "search_youtube", lambda _query: asyncio.sleep(0, result="abcdefghijk"))
    monkeypatch.setattr(music_tool, "resolve_ogg", lambda _video_id: asyncio.sleep(0, result=b"OggS-audio"))
    monkeypatch.setattr("app.music.ogg_to_browser_mp3", fail_conversion)

    try:
        result = asyncio.run(music_tool.play_music("Song"))
        assert result.action == Action.ERROR
        assert result.result == "FFmpeg conversion failed."
        assert [event["stage"] for event in events] == ["searching", "downloading", "error"]
    finally:
        if registered_tool is None:
            all_function_registry.pop("play_music", None)
        else:
            all_function_registry["play_music"] = registered_tool
