import io
import wave
from pathlib import Path

import numpy as np
import onnxruntime as ort
import uvicorn
from fastapi import FastAPI, Response
from pydantic import BaseModel
from tiny_voca_vi.g2p import phonemize, stress_features

MODEL_DIR = Path(__file__).resolve().parent.parent / "models" / "tiny-voca-vi"
ONNX_PATH = MODEL_DIR / "onnx" / "tiny-voca-vi-v0.2.2-hnvocos-fp16.onnx"
SAMPLE_RATE = 24000

VOICE_MAP = {
    "0": 0,
    "mai anh": 0,
    "1": 1,
    "quỳnh anh": 1,
    "quynh anh": 1,
    "2": 2,
    "trúc ly": 2,
    "truc ly": 2,
    "default": 2,
    "tiny-voca-vi": 2,
}

sess_opts = ort.SessionOptions()
sess_opts.intra_op_num_threads = 2
sess_opts.inter_op_num_threads = 1
session = ort.InferenceSession(
    str(ONNX_PATH),
    sess_options=sess_opts,
    providers=["CPUExecutionProvider"],
)

app = FastAPI()


class TTSRequest(BaseModel):
    text: str
    voice: str = "Trúc Ly"
    speed: float = 1.0


def resolve_voice_id(voice: str) -> int:
    key = (voice or "").strip().lower()
    return VOICE_MAP.get(key, 2)


def float_to_wav_bytes(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    audio = np.clip(audio, -0.99, 0.99)
    pcm16 = (audio * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def synthesize(text: str, voice: str = "Trúc Ly", speed: float = 1.0) -> bytes:
    utt = phonemize(text or "")
    if not utt.phoneme_ids:
        return float_to_wav_bytes(np.zeros(int(SAMPLE_RATE * 0.05), dtype=np.float32))

    stress = np.array([stress_features(utt)], dtype=np.float32)
    inputs = {
        "phoneme_ids": np.array([utt.phoneme_ids], dtype=np.int64),
        "tone_ids": np.array([utt.tone_ids], dtype=np.int64),
        "syl_pos": np.array([utt.syl_pos], dtype=np.int64),
        "voice_id": np.array([resolve_voice_id(voice)], dtype=np.int64),
        "speed": np.array([float(np.clip(speed, 0.7, 1.5))], dtype=np.float32),
        "pitch_shift": np.array([0.0], dtype=np.float32),
        "pause": np.array([1.0], dtype=np.float32),
        "stress": stress,
    }
    (audio,) = session.run(["audio"], inputs)
    return float_to_wav_bytes(audio.reshape(-1), SAMPLE_RATE)


@app.get("/health")
def health():
    return {"status": "ok", "model": "tiny-voca-vi-v0.2.2", "default_voice": "Trúc Ly"}


@app.post("/tts")
def tts(req: TTSRequest):
    wav_bytes = synthesize(req.text, req.voice, req.speed)
    return Response(content=wav_bytes, media_type="audio/wav")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=11436)