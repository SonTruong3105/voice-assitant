import asyncio
from app.routes import web_ui as web


def test_log_route_rejects_path_components(monkeypatch):
    def should_not_read(*args, **kwargs):
        raise AssertionError("filesystem lookup should not happen")

    monkeypatch.setattr(web, "read_session_log", should_not_read)

    response = asyncio.run(web.api_log_content("../secret"))

    assert "error" in response


