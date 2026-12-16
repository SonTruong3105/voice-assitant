FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEFAULT_PROFILE=smart_lamp \
    TUNNEL_ENABLED=false \
    HF_HOME=/app/models/fastembed \
    FASTEMBED_CACHE_PATH=/app/models/fastembed

WORKDIR /app

# Runtime/system dependencies:
# - ffmpeg: audio transcoding (Opus/WAV/MP3, music tool)
# - libopus0/libopus-dev: opuslib (Opus streaming for ESP32)
# - libsndfile1: soundfile (WAV/FLAC decoding in ASR)
# - libgomp1: OpenMP runtime for onnxruntime/sherpa-onnx
# - git: VCS dependency tiny-voca-vi
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libopus0 \
        libopus-dev \
        libsndfile1 \
        libgomp1 \
        git \
        procps \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies from the Linux requirements file.
# tiny-voca-vi only needs torch for training/export; tiny_voca_server.py imports
# only tiny_voca_vi.g2p, so install it with --no-deps to avoid pulling a multi-GB
# CUDA torch stack into this CPU-only image. numpy/soundfile are already installed.
COPY requirements-ubuntu.txt ./
RUN grep -vE '^[[:space:]]*tiny-voca-vi([[:space:]]|$)' requirements-ubuntu.txt \
        > /tmp/requirements-docker.txt \
    && pip install -r /tmp/requirements-docker.txt \
    && pip install --no-deps "tiny-voca-vi @ git+https://github.com/datmt/tiny-voca-vi.git" \
    && rm /tmp/requirements-docker.txt

# Application code (venv/models/data/logs excluded by .dockerignore;
# config.yaml, profiles/, models/, data/ are bind-mounted in docker-compose.yml)
COPY . .

RUN mkdir -p /app/data /app/logs /app/tmp /app/models

# Web UI/server and local ASR/TTS services (network_mode: host in compose)
EXPOSE 8000 11435 11436

HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# run.py starts local Zipformer ASR (:11435) and Tiny-Voca TTS (:11436) when
# configured on 127.0.0.1, then runs Uvicorn with workers=1 because DeviceHub
# and DeviceMCPManager keep per-device state in RAM.
CMD ["python", "run.py"]
