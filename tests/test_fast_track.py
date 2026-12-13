import asyncio

import pytest

from app.config import config
from app.core.routing.fast_track import process_fast_track


class _Log:
    def warning(self, *_args, **_kwargs):
        pass

    def debug(self, *_args, **_kwargs):
        pass


@pytest.fixture(autouse=True)
def enable_fast_track(monkeypatch):
    monkeypatch.setitem(config._data["pipeline"], "fast_track_enabled", True)


def test_natural_language_math_keyword_is_not_calculated():
    async def run():
        replies = []

        async def quick(_user, reply):
            replies.append(reply)
            return reply

        assert await process_fast_track("Tôi trừ tiền trong tài khoản", quick, _Log()) is None
        assert replies == []

    asyncio.run(run())


def test_time_and_weekday_fast_track_only_standalone_questions():
    async def run():
        replies = []

        async def quick(_user, reply):
            replies.append(reply)
            return reply

        assert await process_fast_track("Mấy giờ rồi?", quick, _Log())
        assert await process_fast_track("Hôm nay thứ mấy?", quick, _Log())
        assert await process_fast_track(
            "Tôi hỏi mấy giờ xe đến", quick, _Log()
        ) is None
        assert await process_fast_track(
            "Hôm nay thứ mấy mình đi làm?", quick, _Log()
        ) is None
        assert len(replies) == 2

    asyncio.run(run())


