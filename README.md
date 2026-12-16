# Robot Voice Server

<div align="center">

**Máy chủ trợ lý giọng nói tiếng Việt cho Web, ESP32 và robot**

FastAPI · Ollama · Groq · Zipformer ASR · VieNeu TTS · MCP · CPU Semantic Tool Retrieval

[Bắt đầu nhanh](#-bắt-đầu-nhanh) · [Tool routing](#-tool-routing--retrieval) · [Cấu hình](#-cấu-hình) · [Profiles](#-profiles) · [API](#-api) · [Kiểm thử](#-kiểm-thử)

</div>

---

## Tổng quan

**Robot Voice Server** là nền tảng hội thoại giọng nói thời gian thực dành cho robot, nhà thông minh và trợ lý y tế. Hệ thống nhận âm thanh hoặc văn bản từ Web/ESP32, nhận dạng giọng nói tiếng Việt, để LLM gọi công cụ qua MCP, rồi tổng hợp giọng nói trả về thiết bị.

Kiến trúc tool gồm ba lớp:

- **Server tools** — plugin Python đăng ký theo module (`builtin`, `lamp`, `scenes`, `calendar`, `music`, ...)
- **Server MCP** — MCP server chạy trên máy chủ qua `stdio` hoặc `http` (ví dụ `nurse_robot`)
- **Device MCP** — công cụ do ESP32 tự công bố theo từng `device_id`

## ✨ Tính năng

| | Tính năng |
|---|---|
| 🗣️ | Hội thoại tiếng Việt qua Web hoặc ESP32 |
| 🎙️ | VAD Silero, ASR Zipformer local hoặc remote |
| 🧠 | Ollama local, Groq cloud hoặc hybrid provider |
| 🧩 | Tool routing top-15, hỗ trợ nhiều tool trong một câu |
| 🔍 | Semantic retrieval CPU-only (`fastembed`), fallback BM25 + character n-gram |
| 🔁 | Tool-calling loop tối đa 8 vòng, kiểm tra schema tham số |
| 🔊 | VieNeu/Tiny-Voca TTS local và Edge TTS |
| 🛡️ | Xác thực thiết bị, sanitize lỗi, rate limit WebSocket |
| 🤖 | Robot y tế với 45 MCP tool mô phỏng và benchmark chống overfit |
| 💡 | Điều khiển đèn, scene, cảm biến và lịch hẹn |
| 🎵 | Tìm kiếm, phát nhạc và theo dõi tiến trình |
| 📅 | Lịch SQLite với reminder và xác nhận thao tác trước khi ghi |
| 🔌 | Audio Opus hai chiều, Device MCP động và tunnel Cloudflare |
| 🖥️ | Hỗ trợ cả Linux/Ubuntu và Windows |

## 🏗️ Kiến trúc

```mermaid
flowchart LR
    A[Trình duyệt Web] -->|Text / JSON / Audio| B[/WebSocket /ws/chat/]
    C[ESP32 / Robot] -->|Opus / JSON-RPC| D[/WebSocket /xiaozhi/v1/]

    B --> E[Connection Handler]
    D --> E
    E --> F[VAD + ASR]
    F --> G[Tool Registry + Retrieval]
    G --> H[Hybrid LLM + Tool Loop]

    H --> I[Unified Tool Handler]
    I --> J[Server Modules]
    I --> K[Server MCP]
    I --> L[Device MCP]
    L --> C

    H --> M[TTS]
    M --> A
    M --> C
```

### Luồng xử lý

1. ESP32 hoặc trình duyệt gửi âm thanh/văn bản.
2. VAD phát hiện hết câu, Zipformer ASR chuyển audio thành text.
3. `tools_for_query()` hợp nhất Device MCP + Server MCP + server plugin và luôn thêm `direct_answer`.
4. Nếu tổng số tool `> 15`, `SemanticToolRetriever` chấm điểm và chọn tối đa 15 schema (14 tool + `direct_answer`). Nếu `<= 15`, bỏ qua retrieval hoàn toàn.
5. Hybrid LLM sinh câu trả lời hoặc `tool_call`; `tool_loop` thực thi tuần tự/từng lô và cho phép tối đa 8 vòng để tổng hợp kết quả.
6. Server module, Server MCP hoặc Device MCP thực thi hành động.
7. VieNeu/Edge TTS tổng hợp và stream audio về Web hoặc ESP32.

## 🔧 Tool routing & Retrieval

### Hợp nhất và giới hạn schema

- Danh sách tool theo thứ tự ưu tiên: **Device MCP** (của `device_id`) → **Server MCP** → **Server plugin**; loại bỏ trùng tên giữa các nguồn.
- Luôn giữ tool ảo `direct_answer` để LLM có thể trả lời hội thoại thông thường mà không gọi tool.
- Tối đa **15 schema/lượt** (`_MAX_TOOL_SCHEMAS = 15`): 14 tool phù hợp nhất + `direct_answer`.
- Khi tổng số tool `<= 15`: **bypass hoàn toàn retriever** (0 MB RAM thêm, 0 ms retrieval).

### Semantic retrieval CPU-only

Khi có hơn 15 tool, hệ thống lazy-load `SemanticToolRetriever`:

- **Backend chính:** `fastembed` chạy ONNX CPU (`CPUExecutionProvider`), không chiếm VRAM GPU.
- **Chọn model tự động:** `intfloat/multilingual-e5-small` nếu version fastembed hỗ trợ, nếu không dùng `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, rồi `intfloat/multilingual-e5-large`.
- **Ghi đè model:** đặt biến môi trường `FASTEMBED_MODEL`; cache model nằm ở `models/fastembed`.
- **Điểm kết hợp:** cosine similarity + `0.25 × BM25 chuẩn hóa` để không làm rớt tool khớp trực tiếp từ khóa.
- **Fallback:** nếu `fastembed` không cài, chưa có model hoặc offline, tự chuyển sang **BM25 từ + character n-gram 3–4 ký tự** thuần Python.
- **Cache:** index BM25 và vector tool được cache (LRU 4 phiên bản danh sách tool) theo `name + description` của từng tool.
- **Offline:** đặt `HF_HUB_OFFLINE=1` để buộc dùng model đã tải sẵn, không gọi mạng.

### Câu nhiều tool

- Câu được tách thành câu gốc + các mệnh đề theo dấu câu và liên từ ngắn (`và`, `rồi`, `xong`, `sau đó`, `tiếp theo`, `thì`).
- Mỗi mệnh đề chấm điểm độc lập, sau đó điểm từng tool lấy `max` trên toàn bộ mệnh đề (mệnh đề phụ có trọng số `0.95`).
- Không hardcode danh sách keyword/từ đồng nghĩa theo domain trong core retrieval.
- Tool-loop hỗ trợ nhiều `tool_calls` trong một lượt và tối đa 8 vòng; schema tham số được kiểm tra `required`, `additionalProperties`, kiểu dữ liệu, `enum`, `minimum`/`maximum`.
- Với LLM 4B, nên giữ 2–3 hành động trong một câu để giảm nguy cơ bỏ sót tool.

## 🚀 Bắt đầu nhanh

### Yêu cầu

- **Linux/Ubuntu** hoặc **Windows 10/11**
- Python **3.11** (khuyến nghị; venv hiện tại cũng chạy được Python 3.10)
- [FFmpeg](https://ffmpeg.org/) trong `PATH`
- `libopus` (Ubuntu) hoặc `libopus.dll` (Windows) trong `PATH`
- [Ollama](https://ollama.com/) local hoặc Groq API key
- Các model local trong `models/` (Silero VAD, Zipformer ASR, Tiny-Voca TTS); riêng model `fastembed` sẽ được tải về `models/fastembed` ở lần chạy đầu nếu có mạng

### Cài đặt — Ubuntu

```bash
sudo apt update
sudo apt install -y ffmpeg libopus0 libopus-dev python3.11 python3.11-venv python3-pip

cd /path/to/voice-assitant
python3.11 -m venv venv
source venv/bin/activate
venv/bin/python -m pip install --upgrade pip
venv/bin/python -m pip install -r requirements-ubuntu.txt
```

### Cài đặt — Windows

```powershell
cd C:\path\to\voice-assitant

py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements-win.txt
```

### Khởi động Ollama

Chạy trong terminal riêng (ví dụ cấu hình tiết kiệm VRAM cho GPU 4 GB):

```bash
# Linux
export OLLAMA_KV_CACHE_TYPE=q8_0
export OLLAMA_NUM_PARALLEL=1
ollama serve
```

```powershell
# Windows
$env:OLLAMA_KV_CACHE_TYPE = "q8_0"
$env:OLLAMA_NUM_PARALLEL = "1"
ollama serve
```

Đảm bảo model trong `LLM.hybrid.ollama_chat.model` đã có sẵn trong Ollama. Có thể chỉnh các tham số sinh trong [config.yaml](./config.yaml).

### Chạy server

```bash
# Linux — robot y tế
venv/bin/python run.py --profile nurse_robot

# Linux — nhà thông minh
venv/bin/python run.py --profile smart_lamp
```

```powershell
# Windows
.\venv\Scripts\python.exe run.py --profile nurse_robot
.\venv\Scripts\python.exe run.py --profile smart_lamp
```

Hoặc chọn profile bằng biến môi trường:

```bash
export XIAOZHI_PROFILE=nurse_robot
venv/bin/python run.py
```

Các tùy chọn của `run.py`:

| Tùy chọn | Ý nghĩa |
|---|---|
| `--profile <name>` | Nạp `profiles/<name>.yaml`, deep-merge với `config.yaml` |
| `--no-local-services` | Không tự khởi động ASR/TTS local cùng server |

Mở giao diện tại:

- Web UI: <http://localhost:8000/>
- Chat: <http://localhost:8000/chat>
- Health: <http://localhost:8000/health>
- Swagger: <http://localhost:8000/docs>

### Vòng đời ASR/TTS local

`run.py` tự khởi động dịch vụ local **chỉ khi** provider được chọn là `zipformer`/`vieneu` **và** URL cấu hình trỏ về đúng cổng local:

- Zipformer ASR: `http://127.0.0.1:11435` (health `/health`, chờ tối đa 90s)
- Tiny-Voca TTS: `http://127.0.0.1:11436` (health `/health`, chờ tối đa 120s)

Các URL remote sẽ được bỏ qua. Nếu dịch vụ đã chạy sẵn bên ngoài, `run.py` chỉ kiểm tra health và **không kill** tiến trình đó khi thoát. Các tiến trình do `run.py` khởi động được dừng theo process group (`SIGTERM` 5s rồi `SIGKILL` trên Linux) khi server thoát.

Khi FastAPI khởi động, warmup chạy song song (timeout 120s): preload prompt cho LLM, đọc thử một câu TTS và warmup ASR bằng `test.wav` nếu có hoặc WAV im lặng sinh trong bộ nhớ.

`/health` trả trạng thái tổng hợp `status`, `version`, `llm`, `asr`, `tts`; `status` là `degraded` nếu một trong ba thành phần `down`.

## 🎛️ Profiles

Profile được deep-merge với [config.yaml](./config.yaml). Tên profile chỉ chấp nhận `[A-Za-z0-9_-]`. Danh sách `enabled_modules` quyết định module nào được đăng ký và chỉ những module được bật mới đưa schema vào LLM.

| Profile | Assistant | Module / MCP |
|---|---|---|
| `nurse_robot` | Trợ lý y tế | `nurse_robot` + MCP stdio `nurse_robot` (45 tool) |
| `smart_lamp` | Trợ lý nhà thông minh | `builtin`, `lamp`, `scenes`, `calendar`, `music`; MCP `smart_home` HTTP tắt mặc định |

- `profiles/nurse_robot.yaml` có `system_prompt` riêng cho Robot Y tế: ưu tiên gọi tool ngay, dùng giá trị mặc định cho tham số ngữ cảnh tùy chọn, không hỏi lại khi không cần thiết.
- `profiles/smart_lamp.yaml` có `system_prompt` riêng cho nhà thông minh; bật MCP `smart_home` bằng cách đặt `enabled: true` và cung cấp `SMART_HOME_MCP_URL`.

## 🧩 Module

| Module | Chức năng chính |
|---|---|
| `builtin` | Thời tiết, dự báo, thời gian, thứ, âm lịch, tính toán, tìm kiếm web, tin tức, tỷ giá |
| `lamp` | Bật/tắt đèn, độ sáng, nhiệt độ màu, trạng thái cảm biến qua Device MCP |
| `scenes` | Preset scene và lịch hẹn điều khiển đèn |
| `calendar` | CRUD lịch, nhắc hẹn và xác nhận thao tác |
| `music` | Tìm kiếm, tải và phát nhạc |
| `nurse_robot` | Điều phối robot y tế qua Server MCP |

> Lệnh điều khiển thiết bị chỉ chạy khi thiết bị liên kết cung cấp Device MCP và `device_id` hợp lệ.

## 🔌 MCP

### Server MCP

Cấu hình trong profile hoặc `config.yaml`:

```yaml
mcp_servers:
  - name: nurse_robot
    transport: stdio
    enabled: true
    command: venv/bin/python
    args:
      - mcp_servers/nurse_mcp_server.py
      - "--extra-tools"
      - "30"
```

Hỗ trợ transport `stdio` và `http`, phân trang `tools/list`, timeout theo server (`timeout_seconds`, mặc định 30s). Tên tool công khai có dạng `mcp_<server>_<tool>` để tránh trùng.

`mcp_servers/nurse_mcp_server.py` là MCP server mô phỏng trong bộ nhớ: 15 tool gốc + 30 tool mở rộng (`--extra-tools 30`) = **45 tool** dùng cho demo và benchmark.

> Trên Linux, nếu `command` trong profile là đường dẫn Windows không tồn tại, executor tự fallback sang Python hiện tại (`sys.executable`).

### Device MCP

ESP32 công bố tool qua `/xiaozhi/v1/` bằng JSON-RPC (`initialize`, `tools/list`, `tools/call`). Server thực hiện discovery theo từng thiết bị, lưu schema theo `device_id` và chỉ route tool call tới đúng thiết bị. Tool của thiết bị này không leakage sang thiết bị khác hay registry toàn cục.

## 🧠 Cấu hình LLM

Các thiết lập chính trong `LLM.hybrid` tại [config.yaml](./config.yaml):

| Khóa | Giá trị mặc định | Ghi chú |
|---|---|---|
| `priority` | `[ollama_chat]` | Groq tạm tắt; bật lại bằng cách thêm `- groq` |
| `fail_threshold` / `cooldown_sec` | `3` / `300` | Ngắt provider lỗi tạm thời |
| `history_keep` / `max_history_chars` | `4` / `1400` | Giới hạn lịch sử hội thoại |
| `max_tool_iterations` | `8` | Số vòng tool-calling tối đa |
| `ollama_chat.model` | `qwen3.5-4b-ud-q4` | Đổi theo model đã pull |
| `ollama_chat.temperature` | `0.05` | Ưu tiên ổn định tool call |
| `ollama_chat.num_predict` | `200` | Đủ chỗ cho JSON nhiều tool call |
| `ollama_chat.num_ctx` | `3072` | Phù hợp GPU 4 GB |
| `ollama_chat.num_keep` | `512` | Giữ prompt hệ thống trong KV cache |
| `ollama_chat.num_batch` | `512` | Batch prompt |
| `ollama_chat.num_gpu` | `99` | Đẩy model lên GPU nếu đủ VRAM |
| `ollama_chat.keep_alive` | `-1` | Giữ model trong RAM/VRAM |
| `ollama_chat.think` | `false` | Tắt reasoning ẩn để giảm latency |

- **Groq:** cung cấp `GROQ_API_KEY` qua `.env`/biến môi trường, thêm `- groq` vào `priority` và bật `routing.enable` nếu muốn auto-escalate theo pattern. Không commit khóa API.
- **System prompt:** prompt gốc nằm ở `LLM.hybrid.system_prompt`; profile có thể override như `profiles/nurse_robot.yaml`. Khi chạy, server nối thêm nhắc nhở hội thoại và thời gian hiện tại UTC+7.

## 🔐 Biến môi trường

Copy `.env.example` thành `.env` hoặc export trực tiếp. Config hỗ trợ cú pháp `${TEN_BIEN}`.

| Biến | Mục đích |
|---|---|
| `XIAOZHI_PROFILE` | Chọn profile trong `profiles/` khi không truyền `--profile` |
| `OLLAMA_URL` | Ghi đè URL Ollama chat |
| `GROQ_API_KEY` | Khóa Groq/OpenAI-compatible khi bật Groq |
| `ASR_URL` | Ghi đè URL ASR remote |
| `TTS_URL` | Ghi đè URL TTS remote |
| `TTS_VOICE` | Ghi đè giọng TTS |
| `SMART_HOME_MCP_URL` | URL MCP HTTP cho profile `smart_lamp` |
| `FASTEMBED_MODEL` | Ghi đè model fastembed cho semantic retrieval |
| `HF_HUB_OFFLINE` | `1` để tránh gọi mạng khi tải model fastembed |

## 🌐 API

### HTTP

| Endpoint | Mục đích |
|---|---|
| `GET /`, `/index`, `/chat` | Web UI theo profile (`smart_lamp` dùng giao diện riêng) |
| `GET /health` | Health check LLM, ASR, TTS |
| `GET /api/profile` | Profile, assistant, module và MCP server đang dùng |
| `GET /api/devices/active` | Thiết bị đang hoạt động (`?capability=control\|chat`) |
| `GET /api/sessions` | 50 session gần nhất |
| `GET /api/sessions/{session_id}/messages` | 50 tin nhắn gần nhất của session |
| `GET /api/logs` | Danh sách log session |
| `GET /api/logs/{session_id}?tail=500` | Nội dung log session |
| `GET /api/audio/{message_id}` | Tải audio của message (yêu cầu header `X-Device-Id`, `?role=user\|assistant\|bot`) |
| `GET/POST /api/events`, `PUT/DELETE /api/events/{id}` | Lịch (chỉ mount khi bật module `calendar`) |
| `GET /api/agenda` | Lịch hôm nay và 7 ngày tới (chỉ module `calendar`) |
| `GET /api/devices/{device_id}/tools` | Tool Device MCP đã khai báo (module `lamp`/`scenes`) |
| `POST /api/devices/{device_id}/command` | Gửi lệnh điều khiển thiết bị (module `lamp`/`scenes`) |
| `POST /api/sensor/report` | ESP32 đẩy cảm biến qua HTTP (module `lamp`/`scenes`) |

### WebSocket

| Endpoint | Mục đích |
|---|---|
| `WS /ws/chat` | Chat text/audio trên Web; hỗ trợ `link` tới ESP32 |
| `WS /xiaozhi/v1/` | Kết nối ESP32: Opus hai chiều, VAD/ASR, Device MCP |
| `WS /ws/sync/{device_id}` | Dashboard đèn/cảm biến realtime (module `lamp`/`scenes`) |
| `WS /ws/observe?device_id=...` | Theo dõi event thiết bị; yêu cầu `server.auth.enabled: true` và token hợp lệ |

### Giao thức chat Web

1. Gửi `{"type":"hello","device_id":"...","force_new":true}` → nhận `session`.
2. Gửi `{"type":"message","text":"..."}` → nhận các event `token`, `tool`, `audio_meta`, binary audio, `end`.
3. Gửi binary audio → server chuyển WAV, ASR, xử lý và trả phản hồi tương tự.
4. Gửi `{"type":"clear_session"}` để tạo session mới; `{"type":"link","esp32_device_id":"..."}` để gắn chat Web với robot ESP32.

## 🧪 Kiểm thử

### Unit test

```bash
venv/bin/python -m pytest tests -q
```

Bộ test hiện có **62 test** cho registry/retrieval, intent filter, vòng đời `run.py`, MCP server/device, tool loop, profiles, audio, security endpoints và benchmark generator.

### Benchmark retrieval chống overfit

Không cần server; sinh câu ngẫu nhiên từ template + slot cho cả câu một tool, câu nhiều tool và câu chat không gọi tool:

```bash
# Mặc định seed 2026, 2 câu/tool
venv/bin/python scripts/bench_generalization.py --mode retrieval --cases-per-tool 2

# Đổi seed / số câu
venv/bin/python scripts/bench_generalization.py --mode retrieval --seed 99 --cases-per-tool 3

# Kiểm tra fallback BM25 + char n-gram
venv/bin/python scripts/bench_generalization.py --mode retrieval --cases-per-tool 2 --backend bm25
```

Kết quả tham khảo (seed 2026, `--cases-per-tool 2`, thư mục 45 tool, backend `fastembed`):

```text
Recall@15: 106/106 (100.0%)
Multi-tool Accuracy: 16/16 (100.0%)
Avg latency: ~17 ms/query
```

CSV được ghi vào `logs/bench_generalization_retrieval_*.csv`.

### Benchmark end-to-end với server thật

Khởi động server trước (Ollama + ASR/TTS + `run.py --profile nurse_robot`), sau đó chạy terminal khác:

```bash
venv/bin/python scripts/bench_generalization.py --mode e2e --seed 2026 --cases-per-tool 1
```

Benchmark đọc log `logs/app.log` để lấy danh sách `Tools (N)` và nhận diện tool đã gọi qua event WebSocket/log. Kết quả ghi vào `logs/bench_generalization_e2e_*.csv`.

Ý nghĩa các nhóm lỗi:

| Nhãn | Ý nghĩa |
|---|---|
| `PASS` | Tool yêu cầu có trong Top-15 và được LLM gọi đúng (đủ tất cả tool với câu multi-tool) |
| `FILTER_MISS` | Retrieval không đưa được (đủ) tool vào Top-15 |
| `TOOL_CONFUSION` | Tool có trong Top-15 nhưng LLM không gọi hoặc gọi thiếu |
| `FALSE_TOOL_CALL` | Câu chat thường nhưng LLM vẫn gọi tool |

Kết quả tham khảo gần nhất (seed 2026, 57 câu, model 4B):

```text
Recall@15:             53/53 (100.0%)
Tool Accuracy:         50/53 (94.3%)
Multi-tool Accuracy:   6/8 (75.0%)
No-tool Accuracy:      4/4 (100.0%)
Tổng PASS:             54/57 (94.7%)
FILTER_MISS:           0
TOOL_CONFUSION:        3
```

### Bộ benchmark khác

```bash
# 45 câu robot y tế cố định, session riêng
venv/bin/python scripts/bench_45tools_nckh.py

# Chạy cả 45 câu trên cùng một session
venv/bin/python scripts/bench_45tools_nckh.py --same-session

# 17 tình huống robot y tế + stress burst
venv/bin/python scripts/bench_robot_e2e.py --burst 15
```

Tất cả script ghi CSV vào `logs/`. Log chính của server: `logs/app.log`, log cảnh báo/lỗi: `logs/errors.log`, log theo session: `logs/sessions/<session_id>.log`.

## 📁 Cấu trúc

```text
app/
  core/
    providers/        ASR, LLM, TTS, VAD, memory, tools
      tools/          registry, retrieval, executors, MCP client, tool manager
    routing/          intent_filter (ghép tool + top-15)
    tool_loop.py      vòng lặp tool-calling tối đa 8 vòng
    tts_streamer.py   pipeline LLM → TTS song song
    runtime.py        provider dùng chung cấp process
    warmup.py         warmup LLM/ASR/TTS
    health.py         health check LLM/ASR/TTS
    tunnel_service.py quản lý cloudflared tunnel
  routes/             REST và WebSocket endpoints
  services/           logic nghiệp vụ (lưu hội thoại)
  repositories/       truy cập SQLite
  main.py             FastAPI application + lifespan
asr/                  Zipformer ASR server (cổng 11435)
vieneu-server/        Tiny-Voca TTS server (cổng 11436)
mcp_servers/          MCP server nội bộ (nurse_robot)
profiles/             Cấu hình profile YAML
scripts/              Benchmark và tiện ích vận hành
templates/, static/   Giao diện Web
tests/                Bộ test pytest
models/               Model local (VAD, ASR, TTS, fastembed cache)
data/                 SQLite, audio, music cache, trạng thái thiết bị
logs/                 Log và CSV benchmark
run.py                Khởi động ASR/TTS local + FastAPI
config.yaml           Cấu hình mặc định
```

## 🛠️ Ghi chú vận hành

- Chạy **một worker** cho FastAPI: SQLite, scheduler và trạng thái thiết bị/session nằm trong tiến trình.
- `run.py` chỉ quản lý ASR/TTS do chính nó spawn; dịch vụ external đang chạy sẵn sẽ không bị dừng khi thoát.
- `cloudflared` tunnel bật mặc định theo `tunnel.enabled`; đặt `tunnel.enabled: false` nếu chỉ chạy local.
- Không commit `.env`, khóa API, `data/`, `models/`, `logs/`.
- `data/`, `models/`, `logs/`, `venv/` đã nằm trong `.gitignore`.
- Model 4B có thể bỏ sót tool trong câu quá dài hoặc nhiều hơn 3 hành động; tách yêu cầu hoặc kiểm tra lại Top-15 khi gặp `TOOL_CONFUSION`.

---

<div align="center">

Robot Voice Server · Vietnamese Voice AI Platform

</div>
