# Xiaozhi Robot Server

<div align="center">

**Máy chủ trợ lý giọng nói tiếng Việt cho Web, ESP32 và robot**

FastAPI · Ollama · Groq · Zipformer ASR · VieNeu TTS · MCP

[Bắt đầu nhanh](#-bắt-đầu-nhanh) · [Tính năng](#-tính-năng) · [Kiến trúc](#-kiến-trúc) · [Profiles](#-profiles) · [API](#-api) · [Kiểm thử](#-kiểm-thử)

</div>

---

## Tổng quan

**Xiaozhi Robot Server** là nền tảng hội thoại giọng nói thời gian thực dành cho ứng dụng robot, nhà thông minh và trợ lý y tế.

Hệ thống kết hợp nhận dạng giọng nói tiếng Việt, LLM tool-calling, tổng hợp giọng nói và hai lớp MCP:

- **Server MCP** — công cụ chạy trên máy chủ
- **Device MCP** — công cụ do thiết bị ESP32 tự công bố

## ✨ Tính năng

| | Tính năng |
|---|---|
| 🗣️ | Hội thoại tiếng Việt qua Web hoặc ESP32 |
| 🎙️ | VAD Silero và ASR Zipformer |
| 🧠 | Ollama local, Groq hoặc hybrid provider |
| 🔊 | VieNeu TTS và Edge TTS |
| 🧩 | Profile, module và MCP có thể bật/tắt |
| 🤖 | Robot y tế với điều phối MCP chuyên biệt |
| 💡 | Điều khiển đèn, scene và lịch hẹn |
| 🎵 | Tìm kiếm, phát nhạc và theo dõi tiến trình |
| 📅 | Lịch SQLite với reminder và xác nhận thao tác |
| 🔌 | Audio Opus hai chiều và Device MCP động |

## 🏗️ Kiến trúc

```mermaid
flowchart LR
    A[Trình duyệt Web] -->|Text / JSON / Audio| B[/WebSocket /ws/chat/]
    C[ESP32 / Robot] -->|Opus / JSON-RPC| D[/WebSocket /xiaozhi/v1/]

    B --> E[Connection Handler]
    D --> E
    E --> F[VAD + ASR]
    F --> G[Intent Filter]
    G --> H[Hybrid LLM]

    H --> I[Unified Tool Handler]
    I --> J[Python Modules]
    I --> K[Server MCP]
    I --> L[Device MCP]
    L --> C

    H --> M[TTS]
    M --> A
    M --> C
```

### Luồng xử lý

1. ESP32 hoặc trình duyệt gửi âm thanh hoặc văn bản.
2. VAD phát hiện giọng nói và Zipformer ASR chuyển audio thành text.
3. Intent filter xây dựng tối đa 15 schema tool phù hợp.
4. Hybrid LLM chọn Ollama hoặc Groq, sau đó dispatch tool thống nhất.
5. Server MCP, Python module hoặc Device MCP thực thi hành động.
6. VieNeu/Edge TTS tạo phản hồi và phát về Web hoặc ESP32.

## 🚀 Bắt đầu nhanh

### Yêu cầu

- Windows 10/11
- Python **3.11**
- [FFmpeg](https://ffmpeg.org/) trong `PATH`
- `libopus.dll` trong `PATH`
- Ollama hoặc Groq API key

### Cài đặt

```powershell
cd D:\Xiaozhi_robot_server

py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements-win.txt
```

### Khởi động Ollama

Ví dụ cấu hình phù hợp để chạy Ollama trong terminal riêng:

```powershell
$env:OLLAMA_KV_CACHE_TYPE = "q8_0"
$env:OLLAMA_NUM_PARALLEL = "1"
ollama serve
```

Tính hợp lệ của `num_ctx`, `num_batch` và `num_gpu` phụ thuộc model và VRAM đang dùng. Có thể điều chỉnh trong `LLM.hybrid.ollama_chat` tại [config.yaml](./config.yaml).

### Chạy server

```powershell
# Robot y tế
.\venv\Scripts\python.exe run.py --profile nurse_robot

# Nhà thông minh
.\venv\Scripts\python.exe run.py --profile smart_lamp
```

Hoặc chọn profile bằng biến môi trường:

```powershell
$env:XIAOZHI_PROFILE = "smart_lamp"
.\venv\Scripts\python.exe run.py
```

Mở giao diện tại:

- Web UI: <http://localhost:8000/>
- Chat: <http://localhost:8000/chat>
- Health: <http://localhost:8000/health>

`run.py` tự khởi động Zipformer ASR và VieNeu TTS khi URL được cấu hình trỏ về dịch vụ local tương ứng.

## 🎛️ Profiles

Profile được deep-merge với [config.yaml](./config.yaml). Danh sách `enabled_modules` quyết định module nào được nạp.

| Profile | Assistant | Module / MCP |
|---|---|---|
| `nurse_robot` | Trợ lý y tế | `nurse_robot` và server MCP stdio |
| `smart_lamp` | Trợ lý nhà thông minh | `builtin`, `lamp`, `scenes`, `calendar`, `music` |

Các profile có sẵn tại thư mục [profiles/](./profiles/).

## 🧩 Module

| Module | Chức năng chính |
|---|---|
| `builtin` | Thời tiết, thời gian, tính toán, tìm kiếm, tin tức, tỷ giá |
| `lamp` | Cảm biến, trạng thái không khí, bật/tắt và điều chỉnh đèn |
| `scenes` | Preset scene và lịch hẹn |
| `calendar` | CRUD lịch, nhắc hẹn và xác nhận thao tác |
| `music` | Tìm kiếm, tải và phát nhạc |
| `nurse_robot` | Điều phối robot y tế qua MCP |

> Lệnh điều khiển thiết bị chỉ chạy khi thiết bị liên kết cung cấp Device MCP và `device_id` hợp lệ.

## 🔌 MCP

### Server MCP

Cấu hình server MCP trong profile:

```yaml
mcp_servers:
  - name: nurse_robot
    transport: stdio
    enabled: true
    command: venv/Scripts/python.exe
    args:
      - mcp_servers/nurse_mcp_server.py
      - "--extra-tools"
      - "30"
```

Máy chủ hỗ trợ transport `stdio` và `http`. MCP server được khởi tạo khi ứng dụng startup.

### Device MCP

ESP32 có thể công bố tool qua `/xiaozhi/v1/`. Server thực hiện discovery theo từng thiết bị, lưu schema và chỉ route tool call tới đúng `device_id`.

## 🔐 Biến môi trường

Tạo hoặc export các biến môi trường khi provider tương ứng cần:

```powershell
$env:GROQ_API_KEY = "..."
$env:ASR_URL = "http://127.0.0.1:11435/v1/audio/transcriptions"
$env:TTS_URL = "http://127.0.0.1:11436"
$env:TTS_VOICE = "tiny-voca-vi"
$env:OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
```

Không commit khóa API vào [config.yaml](./config.yaml) hoặc các file profile.

## 🌐 API

| Endpoint | Mục đích |
|---|---|
| `GET /` | Trang Web UI theo profile |
| `GET /chat` | Giao diện chat |
| `GET /health` | Kiểm tra trạng thái |
| `WS /ws/chat` | Chat text/audio trên Web |
| `WS /xiaozhi/v1/` | Kết nối ESP32, Opus và Device MCP |
| `GET /api/profile` | Profile và module đang dùng |
| `GET /api/devices/active` | Thiết bị đang hoạt động |
| `GET /api/sessions` | Danh sách session |
| `GET /api/events` | Danh sách sự kiện lịch |
| `POST /api/events` | Tạo sự kiện lịch |
| `GET /api/agenda` | Lịch theo khoảng thời gian |

## 🧪 Kiểm thử

Chạy test cốt lõi:

```powershell
.\venv\Scripts\python.exe -m pytest `
  tests/test_config_profiles.py `
  tests/test_module_profiles.py `
  tests/test_intent_filter.py `
  tests/test_device_mcp.py `
  tests/test_server_mcp.py `
  -q
```

Để benchmark End-to-end, server cần chạy tại `127.0.0.1:8000`:

```powershell
# 17 tình huống robot y tế
.\venv\Scripts\python.exe scripts\bench_robot_e2e.py --burst 15

# Benchmark 45 tool, session riêng
.\venv\Scripts\python.exe scripts\bench_45tools_nckh.py

# Benchmark 45 tool, cùng session
.\venv\Scripts\python.exe scripts\bench_45tools_nckh.py --same-session
```

Kết quả benchmark được ghi vào [logs/](./logs/).

## 📁 Cấu trúc

```text
app/
  core/       Runtime, provider, routing, transport và tool
  routes/     REST và WebSocket endpoints
  services/   Logic nghiệp vụ
  models.py   Models và persistence
  main.py     FastAPI application
profiles/     Cấu hình profile
mcp_servers/  MCP server nội bộ
scripts/      Benchmark và tiện ích vận hành
templates/    Giao diện Web
tests/        Bộ test tự động
```

## 🛠️ Vận hành

- Có thể đặt nhiều worker nhưng SQLite và scheduler hiện dùng state trong tiến trình.
- Top-15 giới hạn schema gửi cho mỗi lượt, không giới hạn tổng tool của MCP server.
- Profile `smart_lamp` có MCP `smart_home` ở trạng thái tắt mặc định.
- Chỉ import module được bật trong profile để giảm nhiễu tool và số schema gửi tới LLM.

---

<div align="center">

Xiaozhi Robot Server · Vietnamese Voice AI Platform

</div>
