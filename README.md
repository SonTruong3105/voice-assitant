# Xiaozhi Robot Server

Máy chủ thoại tiếng Việt cho ESP32 và Web, thiết kế theo kiến trúc **1 Core + Profiles + Dual MCP**. Core xử lý audio, hội thoại và tool loop; profile chọn prompt, module và các MCP server được dùng trong một lần chạy.

## 1. Kiến trúc tổng thể

```mermaid
flowchart LR
    ESP["ESP32\n/xiaozhi/v1/\nOpus + MCP"] --> VAD["Opus decode + VAD"]
    WEB["Web\n/ws/chat"] --> CHAT["ConnectionHandler"]
    VAD --> ASR["ASR HTTP\nZipformer"]
    ASR --> CHAT
    CHAT --> FT["Fast-track / greeting"]
    FT --> FILTER["Intent filter\nchọn tối đa 15 tool"]
    FILTER --> HYBRID["Hybrid LLM\nOllama / Groq"]
    HYBRID -->|tool_call| UNIFIED["UnifiedToolHandler"]
    UNIFIED --> PLUGIN["Server modules\nbuiltin / lamp / calendar / music / scenes"]
    UNIFIED --> SERVERMCP["Server MCP\nstdio / Streamable HTTP"]
    UNIFIED --> DEVICEMCP["Device MCP\nDeviceMCPManager"]
    DEVICEMCP --> ESP
    HYBRID --> TTS["TTS provider"]
    TTS --> ESP
    TTS --> WEB
```

### Luồng request

1. Web gửi JSON/text hoặc audio tới `/ws/chat`. ESP32 kết nối thực tế tại `/xiaozhi/v1/` (không có route `/ws/esp32` trong mã hiện tại); audio Opus được giải mã, VAD gom thành đoạn tiếng nói và đưa vào hàng đợi xử lý tuần tự.
2. `ConnectionHandler.handle_voice_wav()` gửi WAV tới ASR; kết quả văn bản đi vào `handle_text()`. Web text đi thẳng vào bước này.
3. Nếu `pipeline.fast_track_enabled` bật, `fast_track.py` xử lý chào hỏi, tính toán thuần và một số câu hỏi ngày/giờ trước LLM. Cấu hình hiện tại đặt mục này là `false`.
4. `intent_filter.build_tool_schema()` bỏ tool cho câu xã giao ngắn; các request khác nhận schema phù hợp từ module đang bật, MCP server và MCP của thiết bị đang liên kết. Schema tối đa 15 tool, gồm `direct_answer` nếu danh sách cần cắt.
5. `HybridLLMProvider` chọn provider theo `LLM.hybrid.priority`/routing. Ollama và Groq đều là HTTP provider; chỉ cấu hình có trong profile mới được tạo.
6. Tool call đi qua `UnifiedToolHandler` → `ToolManager` → plugin, Server MCP hoặc Device MCP. Device MCP discovery và gọi tool được cách ly theo `device_id`; lệnh đèn dùng `_send_mcp_command()` qua `DeviceMCPManager`.
7. Văn bản phản hồi được tách câu, tổng hợp TTS song song và gửi xuống Web hoặc mã hóa Opus về ESP32. Module music có luồng phát riêng: ESP32 nhận Ogg được giải mã/mã hóa Opus và gửi qua audio WebSocket; Web nhận URL MP3 và trạng thái tiến trình.

`intent_llm.py` không chạy song song theo mặc định: `selected_module.Intent` mặc định là `function_call`. Nếu profile chọn `intent_llm`, classifier đó có thể được gọi trước tool loop; nó khác với `intent_filter`, vốn lọc schema và giới hạn Top-15. File không phải code legacy đã bị bỏ.

## 2. Bảng chức năng toàn bộ `app/core/`

### `core/`

| File | Vai trò / I/O | Trạng thái sử dụng |
|---|---|---|
| `api/__init__.py` | Namespace cho API handler tùy chọn; hiện không có handler con đang được include. | Placeholder |
| `config_validator.py` | Đọc cấu hình đã hợp nhất, kiểm tra điều kiện khởi động và cảnh báo lỗi cấu hình. | Được `main.py` gọi |
| `connection.py` | Vòng đời hội thoại: text/WAV → ASR/fast-track/tool loop → TTS; giữ state của từng phiên Web/thiết bị. | Đường xử lý chính |
| `connection_registry.py` | Đăng ký, hủy đăng ký và liệt kê handler ESP32 đang hoạt động qua `DeviceHub`. | Được reminder engine dùng |
| `device_auth.py` | Đọc token thiết bị và xác minh token bằng so sánh an toàn. | ESP32 route gọi khi bật auth |
| `device_hub.py` | Trạng thái thiết bị, kết nối ESP32, Web chat liên kết và event observer. | Dùng bởi routes/tool |
| `error_sanitizer.py` | Làm sạch exception/message để không gửi thông tin nhạy cảm ra client. | Được cài ở startup |
| `esp32_connection.py` | Adapter của `ConnectionHandler` cho audio ESP32: hàng đợi gửi duy nhất, rate control, Opus và music stream. | Được `/xiaozhi/v1/` tạo |
| `logger.py` | Cấu hình log ứng dụng/session, đọc và dọn log theo retention. | Được khởi tạo ở startup |
| `reminder_engine.py` | Lập chỉ mục reminder từ DB, gửi thông báo tới ESP32 đang online và nhận ACK/retry. | Chỉ chạy khi bật `calendar` |
| `runtime.py` | Tạo/chia sẻ ASR, LLM, TTS và `UnifiedToolHandler`; đóng tài nguyên khi shutdown. | Được `main.py` gọi |
| `scheduler.py` | APScheduler cho hẹn giờ đèn/scene, gửi lệnh MCP theo `device_id`. | Chỉ khởi chạy khi bật `scenes` |
| `signal_handler.py` | Cài handler tín hiệu và watchdog để shutdown an toàn. | Được `main.py` gọi |
| `tunnel_service.py` | Quản lý Cloudflare Tunnel, monitor và restart. | Tùy cấu hình tunnel |
| `warmup.py` | Warmup LLM, TTS và ASR trước khi phục vụ request. | Được gọi trong lifespan |

### `core/routing/`

| File | Vai trò / I/O | Trạng thái sử dụng |
|---|---|---|
| `routing/fast_track.py` | Nhận text, xử lý farewell/greeting, phép tính và ngày/giờ; gọi callback phản hồi nhanh. | Được `ConnectionHandler` gọi; có thể tắt bằng config |
| `routing/greeting.py` | Nhận câu chào + tên assistant, trả lời theo thời điểm trong ngày. | Được fast-track dùng |
| `routing/intent_filter.py` | Phát hiện xã giao ngắn và xây schema tool từ registry/MCP, giới hạn Top-15. | Được gọi mỗi lượt chat |

### `core/providers/`

| File | Vai trò / I/O | Trạng thái sử dụng |
|---|---|---|
| `providers/__init__.py` | Namespace providers. | Package |
| `providers/base.py` | Interface ASR/LLM/TTS/Memory và `ProviderRegistry` factory. | Nền tảng cho providers |
| `providers/asr/zipformer.py` | Gửi WAV tới ASR HTTP endpoint, trả text; quản lý HTTP client. | Runtime chọn theo config |
| `providers/intent/__init__.py` | Export các intent provider. | Package export |
| `providers/intent/base.py` | Interface cho intent classifier. | Provider base |
| `providers/intent/function_call.py` | Provider mặc định không phân loại trước; để LLM native tool calling. Cũng có `NoIntentProvider`. | Mặc định |
| `providers/intent/intent_llm.py` | Classifier LLM tùy chọn, cache intent và fallback khi classifier lỗi. | Chỉ được khởi tạo nếu `selected_module.Intent: intent_llm` |
| `providers/llm/hybrid_provider.py` | Chọn Ollama/Groq, cooldown/fallback, chuẩn hóa messages/schema và auto-escalation. | Runtime chọn `hybrid` |
| `providers/llm/ollama.py` | Provider chat Ollama qua HTTP connection pool. | Được Hybrid dùng nếu cấu hình |
| `providers/llm/openai_compatible.py` | Provider tương thích OpenAI API, ví dụ Groq. | Được Hybrid dùng nếu cấu hình |
| `providers/memory/__init__.py` | Export memory providers. | Package export |
| `providers/memory/local.py` | Memory ngắn hạn trong RAM theo phiên. | Runtime chọn theo config |
| `providers/memory/none.py` | Memory no-op. | Provider tùy chọn |
| `providers/tools/__init__.py` | Bootstrap plugin cốt lõi và chỉ import tool module có trong `enabled_modules`. | Nạp tool theo profile |
| `providers/tools/builtin.py` | Helper tìm kiếm/thời tiết/ngày giờ/tính toán và `_send_mcp_command` qua device MCP. | Fast-track và module plugin |
| `providers/tools/calendar.py` | Tool lịch đọc/tạo/sửa/xóa; thay đổi lịch được staging và cần xác nhận dùng một lần trong 15 phút. | Chỉ import khi bật `calendar` |
| `providers/tools/context.py` | `ContextVar` để plugin lấy connection/tool-device hiện tại. | Server plugin executor thiết lập |
| `providers/tools/device_mcp_manager.py` | Discovery MCP theo thiết bị, giữ schema, gửi `tools/call` và ghép reply theo request ID. | Dual MCP: Device MCP |
| `providers/tools/executors.py` | Executor cho Python plugin, MCP server và MCP thiết bị; quản lý session MCP server. | Được ToolManager dùng |
| `providers/tools/lamp.py` | Sensor và `lamp_*`; gọi lệnh thiết bị qua `_send_mcp_command`/Device MCP. | Chỉ import khi bật `lamp` |
| `providers/tools/music.py` | `play_music`: YouTube search/cache, báo trạng thái và giao audio cho connection. | Chỉ import khi bật `music` |
| `providers/tools/parallel_search.py` | Client tìm kiếm web song song/MCP. | Được builtin search dùng |
| `providers/tools/plugins.py` | Wrapper tool builtin, đăng ký trực tiếp với registry; `direct_answer` luôn có, builtin phụ thuộc module. | Được bootstrap |
| `providers/tools/registry.py` | Schema tool server/MCP, lọc theo query và giới hạn Top-15. Có `execute_tool()` kiểu cũ, hiện không nằm trên đường execute thống nhất. | `tools_for_query()` được dùng; `execute_tool()` legacy |
| `providers/tools/scene_plugins.py` | Wrapper `set_scene` và `set_schedule`. | Chỉ import khi bật `scenes` |
| `providers/tools/scenes.py` | Preset scene, parse giờ/màu và gọi lệnh đèn hoặc scheduler. | Chỉ dùng bởi scene module |
| `providers/tools/tool_manager.py` | Chọn executor theo `ToolType`, route call MCP thiết bị/server hoặc plugin. | Được UnifiedToolHandler dùng |
| `providers/tools/unified/__init__.py` | Export unified tool API. | Package export |
| `providers/tools/unified/register.py` | `Action`, `ActionResponse`, decorator và registry metadata/schema tool. | Đăng ký plugin |
| `providers/tools/unified/unified_tool_handler.py` | Validate/dispatch một tool, gọi callback hiển thị và áp timeout. | Được connection dùng |
| `providers/tts/edge.py` | Edge TTS và chuẩn hóa văn bản/đơn vị trước phát âm. | Provider tùy chọn |
| `providers/tts/vieneu.py` | VieNeu HTTP TTS, giới hạn đồng thời và quản lý client. | Runtime chọn theo config |
| `providers/vad/__init__.py` | Namespace các VAD provider. | Package |
| `providers/vad/energy.py` | Energy-based VAD trên PCM. | ESP32 route chọn khi cấu hình |
| `providers/vad/silero.py` | Silero ONNX VAD trên frame PCM. | ESP32 route chọn khi cấu hình |

### `core/protocols/`

| File | Vai trò / I/O | Trạng thái sử dụng |
|---|---|---|
| `protocols/__init__.py` | Export transport. | Package export |
| `protocols/base.py` | `Transport` interface và WebSocket transport adapter. | ESP32 route dùng |
| `protocols/binary.py` | Bọc/tháo header Opus theo phiên bản firmware. | ESP32 route dùng |

### `core/utils/`

| File | Vai trò / I/O | Trạng thái sử dụng |
|---|---|---|
| `utils/__init__.py` | Export tiện ích dùng chung. | Package export |
| `utils/audio.py` | WAV/audio conversion, FFmpeg helper có timeout/cancel. | Web và ESP32 audio |
| `utils/audio_metrics.py` | Đo duration/peak/clipping PCM, không lưu audio. | ASR diagnostics |
| `utils/audio_sync.py` | Rate controller và reorder audio chunk cho TTS. | ESP32/Web streaming |
| `utils/dialogue.py` | Lưu message/tool call, xây lịch sử hội thoại cho LLM. | Connection |
| `utils/opus_codec.py` | Decode/encode Opus; music encoder chỉ khởi tạo khi dùng. | ESP32 audio |
| `utils/text_utils.py` | Tách câu, làm sạch response/tool output và lọc ký tự không mong muốn. | LLM/TTS |
| `utils/tts_cache.py` | Cache audio TTS theo text/voice. | Quick response |

**Phân biệt code đang chạy và legacy:** `/ws/chat` cùng `/xiaozhi/v1/` dùng `ConnectionHandler` → `build_tool_schema()` → `UnifiedToolHandler`. `intent_filter` là filter schema đang chạy; `intent_llm` là classifier tùy chọn, không phải filter thứ hai mặc định. `registry.execute_tool()` và alias `QUERY_PATTERNS`/`ALL_TOOL_NAMES` là đường tương thích cũ; không thay thế UnifiedToolHandler. `core/api/__init__.py` hiện chỉ là package rỗng.

## 3. Module và Profiles

`app.config.Config` deep-merge `config.yaml` với `profiles/<name>.yaml`; list trong profile thay list gốc. Chọn profile bằng `python run.py --profile <name>` hoặc `XIAOZHI_PROFILE`. Tên profile bị giới hạn ký tự an toàn. `enabled_modules` là danh sách plugin Python; nếu không khai báo thì mặc định chỉ bật `builtin`. Module không có trong list sẽ không import/register tool, tránh làm nhiễu Top-15.

| Module | Tools được đăng ký |
|---|---|
| `builtin` | `get_weather`, `get_forecast`, `get_current_time`, `get_weekday`, `days_between`, `get_lunar`, `calculate`, `web_search`, `get_news`, `get_exchange_rate` |
| `lamp` | `get_sensor`, `get_air_quality`, `lamp_turn_on`, `lamp_turn_off`, `lamp_set_brightness`, `lamp_set_color_temp` |
| `scenes` | `set_scene`, `set_schedule` |
| `calendar` | `list_calendar`, `add_calendar_event`, `update_calendar_event`, `delete_calendar_event`; CRUD REST tại `/api/events` và `/api/agenda`; lịch nhắc được lưu trong SQLite và gửi tới ESP32 online |
| `music` | `play_music`; progress `searching`, `downloading`, `ready`, `error`; phát qua Opus audio sender trên ESP32 hoặc MP3 URL trên Web |
| `nurse_robot` | Không phải plugin Python: MCP server stdio khai trong `profiles/nurse_robot.yaml`. Có 15 tool cơ bản và 30 tool mở rộng do `--extra-tools 30` đăng ký: `go_to_room`, `return_to_previous_position`, `stop_navigation`, `pause_task`, `resume_task`, `get_location`, `get_battery`, `detect_people_in_room`, `read_patient_vitals`, `check_medicine_schedule`, `remind_medication`, `deliver_item`, `notify_nurse`, `log_care_note`, `scan_obstacle`; mở rộng: `dock_to_charger`, `undock_from_charger`, `get_charging_status`, `move_forward`, `move_backward`, `rotate_angle`, `follow_person`, `set_navigation_speed`, `get_map_zones`, `patrol_corridor`, `check_path_blocked`, `get_motor_temperature`, `get_lidar_status`, `get_camera_status`, `set_led_status`, `set_speaker_volume`, `open_medicine_drawer`, `close_medicine_drawer`, `lock_medicine_drawer`, `scan_patient_wristband`, `measure_body_temperature`, `check_iv_drip_level`, `call_doctor_video`, `trigger_fall_alert`, `get_room_environment`, `sanitize_compartment`, `fetch_patient_history`, `update_delivery_status`, `play_voice_announcement`, `cancel_all_tasks` |
| Device MCP | Schema động lấy từ `tools/list` của ESP32 đang liên kết; firmware quyết định danh sách tool/tên. Không có danh sách cố định trong server. |
| Core | `direct_answer` luôn sẵn để trả lời hội thoại mà không gọi tool. |

Profile hiện tại:

* `nurse_robot.yaml`: `enabled_modules: [nurse_robot]`; chỉ có nurse server MCP bật, không đăng ký builtin/lamp/calendar/music/scenes.
* `smart_lamp.yaml`: bật `builtin`, `lamp`, `scenes`, `calendar`, `music`. MCP `smart_home` qua HTTP đang `enabled: false`; chỉ bật khi có URL hợp lệ và chủ ý kết nối server MCP ngoài. Lệnh đèn hiện gọi Device MCP của ESP32.

`lamp_*` và scene không gọi MQTT/manager cũ; `_send_mcp_command` lấy `tool_device_id` (khi Web link ESP32) hoặc `device_id`, sau đó gọi `DeviceMCPManager.call_tool()`. Không có connection/device ID hợp lệ thì trả lỗi thay vì đoán thiết bị.

Calendar dùng bảng `calendar_events` và `calendar_reminders`, được tạo qua `Base.metadata.create_all`; dữ liệu hiện có không bị drop. Calendar write tool staging bắt buộc xác nhận; reminder engine chạy theo profile calendar, retry khi thiết bị chưa online và nhận ACK từ ESP32.

## 4. Cài đặt và vận hành Windows

### Yêu cầu

* Windows 10/11, Python 3.11, FFmpeg trong `PATH`, `libopus.dll` trong `PATH`.
* Ollama/Groq, Zipformer ASR và VieNeu TTS phải sẵn sàng theo URL trong YAML. `run.py` có thể tự chạy ASR/TTS local nếu chọn provider và URL đúng endpoint local mặc định.
* Nhạc cần `yt-dlp` Python package và FFmpeg có encoder Ogg/Opus + MP3; packages đã khai báo trong `requirements-win.txt`.

### Tạo môi trường

```powershell
cd D:\Xiaozhi_robot_server
py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements-win.txt
```

Đặt các biến Ollama **trước khi khởi chạy Ollama** trong cùng terminal:

```powershell
$env:OLLAMA_KV_CACHE_TYPE = "q8_0"
$env:OLLAMA_NUM_PARALLEL = "1"
ollama serve
```

Giảm `num_batch` (và nếu cần `num_ctx`) trong `LLM.hybrid.ollama_chat` của `config.yaml` để vừa VRAM; `num_keep` giới hạn token giữ lại khi xử lý prompt. Giá trị tối ưu phụ thuộc model/GPU, không có giá trị chung bảo đảm hết OOM. `OLLAMA_URL` đổi URL endpoint chat của app, không thay thế cấu hình môi trường của tiến trình Ollama.

Mở terminal khác để chạy server:

```powershell
.\venv\Scripts\python.exe run.py --profile nurse_robot
# hoặc
.\venv\Scripts\python.exe run.py --profile smart_lamp
```

Có thể đặt profile qua `$env:XIAOZHI_PROFILE = "smart_lamp"` rồi chạy `python run.py`. Lệnh `run.py` nhận `--profile`; `profiles/*.yaml` được deep-merge với `config.yaml`. `ASR_URL`, `TTS_URL`, `TTS_VOICE`, `OLLAMA_URL` và `GROQ_API_KEY` được đọc từ môi trường khi có.

### Benchmark

Server cần đang chạy ở `127.0.0.1:8000`; benchmark dùng WebSocket `/ws/chat`.

```powershell
# 17 tình huống end-to-end / nurse_robot, mặc định burst 15
.\venv\Scripts\python.exe scripts\bench_robot_e2e.py --burst 15

# 45 tool nurse, mỗi request session riêng
.\venv\Scripts\python.exe scripts\bench_45tools_nckh.py

# 45 tool trên cùng một session
.\venv\Scripts\python.exe scripts\bench_45tools_nckh.py --same-session
```

Kết quả CSV được ghi vào `logs/`. Benchmark 45 tool kiểm tra recall sau filter Top-15; một lần gọi không gửi cả 45 schema cùng lúc.

## 5. MCP và mở rộng module

### Thêm module tool

1. Tạo module trong `app/core/providers/tools/`, khai báo function với `@register_function` và schema JSON parameters.
2. Tạo wrapper/đăng ký module trong bootstrap `app/core/providers/tools/__init__.py` theo pattern `enabled_modules`; module tắt không được import và không xuất hiện trong registry.
3. Bảo đảm dispatcher dùng `ActionResponse` phù hợp. Server plugin có `ContextVar` connection; thao tác thiết bị phải sử dụng `tool_device_id` và `DeviceMCPManager`, không chọn thiết bị mặc định.
4. Thêm tên module vào profile cần dùng; viết test cho schema bật/tắt và ít nhất một đường execute.

### Thêm MCP server

Thêm cấu hình trong profile, ví dụ:

```yaml
mcp_servers:
  - name: my_service
    transport: stdio
    enabled: true
    command: .\venv\Scripts\python.exe
    args:
      - mcp_servers\my_server.py
```

Hoặc dùng `transport: http` và `url: http://127.0.0.1:8001/mcp`. Server MCP được khởi tạo lúc app startup; schema công khai có prefix `mcp_<server>_`, executor ánh xạ lại tên gốc. Bổ sung dependency/secret vào môi trường, không commit secret.

### Tạo profile mới

Tạo `profiles/<name>.yaml` với `enabled_modules`, assistant/system prompt, provider overrides và `mcp_servers`. Bắt đầu từ module tối thiểu cần dùng; kiểm tra danh sách tool bằng test/registry trước khi bật server. Device MCP tự discovery riêng theo kết nối ESP32, không cần hardcode tên tool vào profile.

## 6. API, kiểm thử và lưu ý vận hành

| Endpoint | Mục đích |
|---|---|
| `/ws/chat` | WebSocket text/audio chat |
| `/xiaozhi/v1/` | WebSocket ESP32: Opus, VAD, JSON-RPC Device MCP |
| `/health` | Kiểm tra trạng thái LLM/ASR/TTS |
| `/api/events`, `/api/agenda` | Calendar REST, chỉ include khi bật module `calendar` |

Chạy kiểm tra cú pháp và test trọng tâm:

```powershell
Get-ChildItem app -Recurse -Filter *.py | ForEach-Object {
    .\venv\Scripts\python.exe -m py_compile $_.FullName
}
.\venv\Scripts\python.exe -m pytest tests\test_config_profiles.py tests\test_module_profiles.py tests\test_intent_filter.py tests\test_device_mcp.py tests\test_server_mcp.py -q
```

Các điểm cần biết:

* Top-15 là giới hạn schema gửi cho từng lượt, không giới hạn tổng số tool được MCP server khai báo.
* Profile nurse chỉ loại plugin server-side; thiết bị MCP riêng của thiết bị đang kết nối vẫn được discovery và có thể bị chọn trong Top-15.
* `smart_home` server MCP mẫu đang tắt vì URL là tuỳ chọn; bật nó chỉ khi URL thật hoạt động.
* Scheduler scene và reminder engine giữ state trong tiến trình hiện tại; triển khai nhiều worker cần một cơ chế điều phối trạng thái dùng chung.
* Một số helper cũ còn tồn tại để tương thích, nhưng luồng tool chính là `UnifiedToolHandler`. Không dùng helper registry legacy để dispatch tool mới.
#   v o i c e - a s s i t a n t  
 