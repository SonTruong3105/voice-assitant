import asyncio
import io
import time
from pathlib import Path
import numpy as np
import sherpa_onnx
import soundfile as sf
import soxr
import uvicorn
from fastapi import FastAPI, File, UploadFile

ROOT_DIR = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT_DIR / "models" / "sherpa-onnx-zipformer-vi-30M-int8-2026-02-09"
HOTWORDS_FILE = ROOT_DIR / "asr" / "hotwords.txt"

app = FastAPI(title="Zipformer CPU ASR")

recognizer_kwargs = dict(
    encoder=str(MODEL_DIR / "encoder.int8.onnx"),
    decoder=str(MODEL_DIR / "decoder.onnx"),
    joiner=str(MODEL_DIR / "joiner.int8.onnx"),
    tokens=str(MODEL_DIR / "tokens.txt"),
    num_threads=4,
    sample_rate=16000,
    provider="cpu",
)

if HOTWORDS_FILE.exists() and HOTWORDS_FILE.read_text(encoding="utf-8").strip():
    recognizer_kwargs.update(
        decoding_method="modified_beam_search",
        max_active_paths=4,
        modeling_unit="bpe",
        bpe_vocab=str(MODEL_DIR / "bpe.model"),
        hotwords_file=str(HOTWORDS_FILE),
        hotwords_score=1.5,
    )
else:
    recognizer_kwargs["decoding_method"] = "greedy_search"

recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(**recognizer_kwargs)


def decode_audio(raw_bytes: bytes) -> str:
    if not raw_bytes:
        return ""
    try:
        audio, sr = sf.read(io.BytesIO(raw_bytes), dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        if sr != 16000:
            audio = soxr.resample(audio, sr, 16000)
    except Exception:
        audio = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0

    if len(audio) == 0:
        return ""

    # Đệm 150ms khoảng lặng đầu/cuối giúp transducer không bị hụt âm tiết
    pad = np.zeros(int(16000 * 0.15), dtype=np.float32)
    padded_audio = np.concatenate([pad, audio, pad])

    t0 = time.perf_counter()
    stream = recognizer.create_stream()
    stream.accept_waveform(16000, padded_audio)
    recognizer.decode_stream(stream)

    text = stream.result.text.strip().lower()
    if text:
        text = text[0].upper() + text[1:]

    ms = (time.perf_counter() - t0) * 1000
    print(f"[Zipformer] {len(audio)/16000:.2f}s audio -> {ms:.0f}ms | {text!r}")
    return text


@app.get("/health")
async def health():
    return {"status": "ok", "model": "zipformer-vi-30m-int8"}


@app.post("/v1/audio/transcriptions")
async def transcribe(file: UploadFile = File(...)):
    raw_bytes = await file.read()
    text = await asyncio.to_thread(decode_audio, raw_bytes)
    return {"text": text}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=11435)