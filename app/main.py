"""FastAPI app — Xiaozhi CE v2."""
import asyncio
import os
import sys
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from app.core.logger import setup_logging, cleanup_old_logs, shutdown_logging
setup_logging()

try:
    import app.core.error_sanitizer as _error_sanitizer
    _error_sanitizer.install()
    import app.core.config_validator as _config_validator
    _config_validator.validate_or_warn()
except Exception as _err:
    sys.stderr.write(f"⚠ Safety features install failed: {_err}\n")

from app.core.signal_handler import install as install_signal_handler
install_signal_handler()
from app.config import config
from app.database import init_db, AsyncSessionLocal
from app.repositories import chat as chat_repo
from app.routes import (
    web_ui as web,
    chat_ws,
    api as audio_api,
    esp32_ws,
    device_sync_ws,
)
from app.core.tunnel_service import TunnelService
from app.core.runtime import initialize_runtime, close_runtime
from app.core.warmup import (
    warmup_llm,
    warmup_tts,
    warmup_asr,
)

tunnel_service = TunnelService()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("🚀 Khởi động server...")
    logger.info(f"🔧 Event loop: {type(asyncio.get_running_loop()).__name__}")
    logger.info(
        f"📦 Source: {os.path.abspath(__file__)} | "
        f"Config: {os.path.abspath('config.yaml')}"
    )

    deleted_logs = cleanup_old_logs()
    if deleted_logs:
        logger.info(f"🧹 Xóa {deleted_logs} log cũ")

    await init_db()
    logger.info("✅ Database sẵn sàng")

    app.state.runtime = initialize_runtime(logger)
    try:
        mcp_tool_count = await app.state.runtime.tool_handler.initialize()
    except Exception:
        try:
            await close_runtime()
        except Exception as cleanup_error:
            logger.exception(f"Runtime cleanup after MCP startup failure: {cleanup_error}")
        app.state.runtime = None
        raise
    if mcp_tool_count:
        logger.info(f"✅ Server MCP sẵn sàng: {mcp_tool_count} tool")
    logger.info("✅ Shared providers sẵn sàng")

    scheduler = None
    if "scenes" in config.enabled_modules:
        from app.core.scheduler import get_scheduler
        scheduler = get_scheduler()
        if scheduler is None:
            logger.warning("Scheduler cảnh chưa khả dụng; cài APScheduler để bật lịch đèn.")
        elif not scheduler.running:
            scheduler.start()

    reminder_engine = None
    if "calendar" in config.enabled_modules:
        from app.core.reminder_engine import get_engine
        reminder_engine = get_engine()
        await reminder_engine.start()

    try:
        async with AsyncSessionLocal() as db:
            deleted = await chat_repo.cleanup_old_sessions(
                db, days=config.session_cleanup_days,
            )
            if deleted:
                logger.info(f"🧹 Xóa {deleted} session cũ")
    except Exception as e:
        logger.warning(f"⚠️ Cleanup session lỗi: {e}")

    try:
        await asyncio.wait_for(
            asyncio.gather(
                warmup_llm(), warmup_tts(), warmup_asr(),
                return_exceptions=True,
            ),
            timeout=120.0,
        )
    except asyncio.TimeoutError:
        logger.warning("⚠️ Warmup timeout 120s — bỏ qua")

    async def _start_tunnel_bg():
        try:
            tunnel_ok = await tunnel_service.start()
            if tunnel_ok:
                logger.info(f"🌐 Public URL: {tunnel_service.get_public_url()}")
            elif config.tunnel_enabled:
                logger.warning("⚠️ Tunnel không start được — server vẫn chạy local")
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.warning(f"⚠️ Tunnel start lỗi: {exc}")

    _tunnel_task = asyncio.create_task(_start_tunnel_bg())

    logger.info(f"🌐 Mở http://localhost:{config.port}/chat")
    yield

    # Hủy các background tasks khi tắt server (an toàn với None)
    for t in (_tunnel_task,):
        if t is not None:
            t.cancel()

    try:
        await tunnel_service.stop()
    except Exception as e:
        logger.warning(f"⚠️ Stop tunnel: {e}")

    if reminder_engine is not None:
        await reminder_engine.stop()

    if scheduler is not None and scheduler.running:
        scheduler.shutdown(wait=False)

    try:
        from app.core.providers.tts.vieneu import close_vieneu_client
        await close_vieneu_client()
    except Exception as e:
        logger.warning(f"⚠️ Stop TTS client lỗi: {e}")
    await close_runtime()
    app.state.runtime = None
    logger.info("👋 Server dừng")
    try:
        logger.complete()
    except Exception:
        pass
    shutdown_logging()


app = FastAPI(
    title="Robot Voice Server",
    description="Trợ lý giọng nói tiếng Việt với LLM qua HTTP",
    version=config.version,
    lifespan=lifespan,
)


@app.middleware("http")
async def request_metrics(request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - started
    logger.debug(
        f"HTTP {request.method} {request.url.path} "
        f"{response.status_code} {elapsed * 1000:.0f}ms"
    )
    return response


app.mount("/static", StaticFiles(directory="static"), name="static")
app.include_router(web.router)
app.include_router(chat_ws.router)
app.include_router(audio_api.router)
app.include_router(esp32_ws.router)
if "lamp" in config.enabled_modules or "scenes" in config.enabled_modules:
    app.include_router(device_sync_ws.router)
if "calendar" in config.enabled_modules:
    from app.routes import calendar as calendar_api
    app.include_router(calendar_api.router)


@app.get("/health")
async def health():
    """Health check cho LLM, ASR và TTS."""
    checks = {"status": "ok", "version": config.version}

    try:
        async with httpx.AsyncClient(timeout=2.0) as c:
            r = await c.get(config.llm_url.replace("/api/chat", "/api/tags"))
            checks["llm"] = "ok" if r.status_code == 200 else "down"
    except Exception:
        checks["llm"] = "down"

    try:
        asr_base = config.asr_url.rsplit("/v1/", 1)[0]
        async with httpx.AsyncClient(timeout=2.0) as c:
            r = await c.get(f"{asr_base}/health")
            checks["asr"] = "ok" if r.status_code == 200 else "down"
    except Exception:
        checks["asr"] = "down"

    try:
        async with httpx.AsyncClient(timeout=2.0) as c:
            r = await c.get(f"{config.tts_vieneu_url}/health")
            checks["tts"] = "ok" if r.status_code == 200 else "down"
    except Exception:
        checks["tts"] = "down"

    if any(v == "down" for v in checks.values()):
        checks["status"] = "degraded"
    return checks


@app.get("/")
async def root():
    return RedirectResponse(url="/chat")