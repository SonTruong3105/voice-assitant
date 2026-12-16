"""Start the local voice services and FastAPI server."""
import asyncio
import argparse
import atexit
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx
import uvicorn
from loguru import logger

ROOT_DIR = Path(__file__).resolve().parent
ASR_DIR = ROOT_DIR / "asr"
ASR_SCRIPT = ASR_DIR / "zipformer_server.py"
LOCAL_ASR_PORT = 11435
TTS_DIR = ROOT_DIR / "vieneu-server"
TTS_SCRIPT = TTS_DIR / "tiny_voca_server.py"
LOCAL_TTS_PORT = 11436

_managed_processes: list[tuple[str, subprocess.Popen]] = []
_managed_lock = threading.Lock()


def _spawn_options() -> dict:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def _terminate_process(name: str, proc: subprocess.Popen, grace_sec: float = 5.0) -> None:
    if proc.poll() is not None:
        return
    logger.info(f"Stopping {name} (pid={proc.pid})")
    try:
        if sys.platform != "win32":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except (ProcessLookupError, OSError):
        try:
            proc.terminate()
        except OSError:
            return

    try:
        proc.wait(timeout=grace_sec)
        return
    except subprocess.TimeoutExpired:
        pass

    logger.warning(f"{name} chưa dừng sau {grace_sec:.0f}s, buộc kill (pid={proc.pid})")
    try:
        if sys.platform != "win32":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


def stop_services() -> None:
    """Dừng các tiến trình ASR/TTS do run.py khởi động."""
    with _managed_lock:
        processes = list(_managed_processes)
        _managed_processes.clear()
    for name, proc in processes:
        _terminate_process(name, proc)


atexit.register(stop_services)


def venv_python(venv: Path) -> Path:
    executable = "python.exe" if sys.platform == "win32" else "python"
    subdirectory = "Scripts" if sys.platform == "win32" else "bin"
    return venv / subdirectory / executable


PROJECT_PYTHON = venv_python(ROOT_DIR / "venv")
if not PROJECT_PYTHON.exists():
    PROJECT_PYTHON = Path(sys.executable)


def service_is_ready(url: str) -> bool:
    try:
        response = httpx.get(url, timeout=2.0)
        return response.status_code == 200
    except httpx.RequestError:
        return False


def local_health_url(configured_url: str, expected_port: int) -> str | None:
    if not configured_url:
        return None
    try:
        parts = urlsplit(configured_url)
        if (
            parts.scheme != "http"
            or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parts.port != expected_port
        ):
            return None
    except ValueError:
        return None
    return f"http://{parts.netloc}/health"


def start_service(name: str, script: Path, health_url: str, timeout: int) -> bool:
    if service_is_ready(health_url):
        logger.info(f"{name} already running (external, will not be stopped on exit)")
        return True
    if not PROJECT_PYTHON.exists() or not script.exists():
        logger.error(f"Cannot find Python or service script: {script}")
        return False

    logger.info(f"Starting {name}: {script.name}")
    try:
        proc = subprocess.Popen(
            [str(PROJECT_PYTHON), str(script)],
            cwd=str(script.parent),
            env=os.environ.copy(),
            **_spawn_options(),
        )
    except OSError as exc:
        logger.error(f"Failed to start {name}: {exc}")
        return False

    with _managed_lock:
        _managed_processes.append((name, proc))

    for elapsed in range(timeout):
        if proc.poll() is not None:
            logger.error(f"{name} exited early (code={proc.returncode})")
            with _managed_lock:
                _managed_processes[:] = [
                    item for item in _managed_processes if item[1] is not proc
                ]
            return False
        time.sleep(1)
        if service_is_ready(health_url):
            logger.info(f"{name} ready after {elapsed + 1}s")
            return True

    logger.warning(f"{name} did not become ready within {timeout}s; stopping it")
    with _managed_lock:
        _managed_processes[:] = [
            item for item in _managed_processes if item[1] is not proc
        ]
    _terminate_process(name, proc)
    return False


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Robot Voice Server")
    parser.add_argument(
        "--profile",
        help="Profile YAML dưới profiles/ (cũng có thể đặt PROFILE/XIAOZHI_PROFILE)",
    )
    parser.add_argument(
        "--no-local-services",
        action="store_true",
        help="Không khởi động ASR/TTS local cùng server",
    )
    args = parser.parse_args(argv)
    if args.profile:
        os.environ["XIAOZHI_PROFILE"] = args.profile

    os.chdir(ROOT_DIR)
    from app.config import config

    logger.info(f"Robot Voice Server: {ROOT_DIR}")
    logger.info(f"Python: {PROJECT_PYTHON}")

    services = []
    if args.no_local_services:
        logger.info("--no-local-services: bỏ qua khởi động ASR/TTS local")
    else:
        if config.asr_provider == "zipformer":
            health_url = local_health_url(config.asr_url or "", LOCAL_ASR_PORT)
            if health_url:
                services.append(("Zipformer ASR", ASR_SCRIPT, health_url, 90))
            else:
                logger.info("ASR URL is remote or non-local; skipping local ASR startup")
        if config.tts_provider == "vieneu":
            health_url = local_health_url(config.tts_vieneu_url, LOCAL_TTS_PORT)
            if health_url:
                services.append(("Tiny-Voca-VI TTS", TTS_SCRIPT, health_url, 120))
            else:
                logger.info("TTS URL is remote or non-local; skipping local TTS startup")

    try:
        if services:
            with ThreadPoolExecutor(max_workers=len(services)) as pool:
                futures = [
                    pool.submit(start_service, name, script, health_url, timeout)
                    for name, script, health_url, timeout in services
                ]
                for future in futures:
                    future.result()

        logger.info(f"Starting FastAPI at http://{config.host}:{config.port}")
        uvicorn.run(
            "app.main:app",
            host=config.host,
            port=config.port,
            workers=1,
            reload=False,
            loop="asyncio",
            access_log=False,
            timeout_graceful_shutdown=10,
        )
    finally:
        stop_services()


if __name__ == "__main__":
    main()
