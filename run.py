"""Start the local voice services and FastAPI server."""
import asyncio
import argparse
import os
import subprocess
import sys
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
        logger.info(f"{name} already running")
        return True
    if not PROJECT_PYTHON.exists() or not script.exists():
        logger.error(f"Cannot find Python or service script: {script}")
        return False

    logger.info(f"Starting {name}: {script.name}")
    try:
        subprocess.Popen(
            [str(PROJECT_PYTHON), str(script)],
            cwd=str(script.parent),
            env=os.environ.copy(),
        )
    except OSError as exc:
        logger.error(f"Failed to start {name}: {exc}")
        return False

    for elapsed in range(timeout):
        time.sleep(1)
        if service_is_ready(health_url):
            logger.info(f"{name} ready after {elapsed + 1}s")
            return True
    logger.warning(f"{name} did not become ready within {timeout}s")
    return False


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Robot Voice Server")
    parser.add_argument(
        "--profile",
        help="Profile YAML dưới profiles/ (cũng có thể đặt XIAOZHI_PROFILE)",
    )
    args = parser.parse_args(argv)
    if args.profile:
        os.environ["XIAOZHI_PROFILE"] = args.profile

    os.chdir(ROOT_DIR)
    from app.config import config

    logger.info(f"Robot Voice Server: {ROOT_DIR}")
    logger.info(f"Python: {PROJECT_PYTHON}")

    services = []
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
        reload=False,
        loop="asyncio",
        access_log=False,
        timeout_graceful_shutdown=10,
    )


if __name__ == "__main__":
    main()
