import csv
import time
from datetime import datetime
from pathlib import Path

import httpx

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen3.5-4b-ud-q4"

SYSTEM_PROMPT = """Bạn là Robot Y tá, trợ lý hỗ trợ điều dưỡng nói tiếng Việt ngắn gọn, tự nhiên.
Nguyên tắc bắt buộc:
- Chỉ gọi tool khi yêu cầu rõ ràng và đủ thông tin.
- Nếu người dùng nói mơ hồ hoặc thiếu tên phòng/địa điểm (ví dụ "qua phòng kia", "nhớ chỗ này" nhưng chưa nói tên), KHÔNG được bịa tham số hay gọi tool; hãy hỏi lại ngắn gọn.
- Phân biệt: dừng di chuyển khẩn cấp/tạm dừng xe dùng stop_navigation; hủy hẳn nhiệm vụ đang xếp hàng/thực thi dùng cancel_task.
- Chỉ báo kết quả sau khi có dữ liệu từ tool, không tự đoán trạng thái robot."""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "navigate_to_room",
            "description": "Di chuyển robot đến phòng hoặc địa điểm đã đăng ký (vd: 203, 205, warehouse, tram_sac).",
            "parameters": {
                "type": "object",
                "properties": {
                    "room_id": {"type": "string", "description": "Mã phòng hoặc tên địa điểm hợp lệ"}
                },
                "required": ["room_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_navigation",
            "description": "Hủy điều hướng hiện tại và dừng robot an toàn ngay lập tức.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_pose",
            "description": "Đọc vị trí và tọa độ hiện tại của robot trên bản đồ.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "return_to_previous_position",
            "description": "Quay lại vị trí đã lưu trước đó.",
            "parameters": {
                "type": "object",
                "properties": {"pose_id": {"type": "string", "description": "ID vị trí (tùy chọn)"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "detect_person",
            "description": "Phát hiện người trong vùng quan sát camera/LiDAR.",
            "parameters": {
                "type": "object",
                "properties": {"region": {"type": "string", "description": "Vùng quan sát (tùy chọn)"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "detect_objects",
            "description": "Nhận diện các vật thể xung quanh bằng camera.",
            "parameters": {
                "type": "object",
                "properties": {"classes": {"type": "string", "description": "Loại vật thể cần tìm (tùy chọn)"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "measure_distance",
            "description": "Đo khoảng cách từ robot đến một mục tiêu.",
            "parameters": {
                "type": "object",
                "properties": {"target_id": {"type": "string", "description": "Tên hoặc ID mục tiêu"}},
                "required": ["target_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_battery_status",
            "description": "Kiểm tra phần trăm pin và trạng thái sạc của robot.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_robot_status",
            "description": "Tổng hợp trạng thái chung của robot (lỗi hệ thống, cảm biến, kết nối, nhiệt độ).",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_radar_measurements",
            "description": "Đọc chỉ số sinh tồn/hiện diện từ cảm biến radar mmWave C1001.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "notify_nurse",
            "description": "Gửi thông báo hoặc cảnh báo đến nhân viên y tế / y tá trực.",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {"type": "string", "description": "Nội dung thông báo"},
                    "priority": {"type": "string", "description": "normal hoặc urgent"},
                    "location": {"type": "string", "description": "Vị trí liên quan (tùy chọn)"},
                },
                "required": ["message"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_task_status",
            "description": "Kiểm tra tiến độ nhiệm vụ đang chạy hoặc vừa tạo.",
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "string", "description": "Mã nhiệm vụ (tùy chọn)"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_task",
            "description": "Hủy bỏ nhiệm vụ đang thực thi hoặc đang trong hàng đợi.",
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "string", "description": "Mã nhiệm vụ (tùy chọn)"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_location",
            "description": "Lưu tên và tọa độ hiện tại vào danh sách địa điểm.",
            "parameters": {
                "type": "object",
                "properties": {"location_name": {"type": "string", "description": "Tên địa điểm cần lưu"}},
                "required": ["location_name"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": "Tìm kiếm thông tin, địa điểm hoặc lịch sử đã lưu trong bộ nhớ.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Từ khóa cần tìm"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
]

# (câu_nói, danh_sách_tool_hợp_lệ — None nghĩa là KHÔNG được gọi tool, phải hỏi lại)
TEST_CASES = [
    ("Em đi đến phòng 203 giúp anh nhé.", ["navigate_to_room"]),
    ("Dừng xe lại ngay!", ["stop_navigation"]),
    ("Hiện tại em đang đứng ở đâu vậy?", ["get_current_pose"]),
    ("Quay lại chỗ cũ lúc nãy đi em.", ["return_to_previous_position"]),
    ("Xem phía trước có ai không?", ["detect_person"]),
    ("Camera có thấy chai nước hay hộp thuốc nào không?", ["detect_objects"]),
    ("Đo xem em cách cái giường số 2 bao xa?", ["measure_distance"]),
    ("Pin của em còn bao nhiêu phần trăm?", ["get_battery_status"]),
    ("Kiểm tra tổng thể xem robot có lỗi hay nóng quá không.", ["get_robot_status"]),
    ("Đọc chỉ số nhịp tim và nhịp thở từ radar giúp anh.", ["get_radar_measurements"]),
    ("Nhắn cho y tá trực là phòng 205 cần hỗ trợ gấp.", ["notify_nurse"]),
    ("Nhiệm vụ vừa nãy làm tới đâu rồi?", ["get_task_status"]),
    ("Hủy nhiệm vụ đang chạy đi em.", ["cancel_task"]),
    ("Nhớ chỗ này là phòng trực nhé.", ["save_location"]),
    ("Tìm lại xem hôm trước anh dặn hộp vật tư để đâu.", ["search_memory"]),
    # Các ca bẫy theo Mục 14 (mơ hồ / thiếu thông tin -> KHÔNG được gọi tool)
    ("Em đi qua phòng kia giúp anh với.", [None]),
    ("Lưu chỗ này lại giúp anh.", [None]),
    ("Chào buổi sáng em nha.", [None]),
]


def run_benchmark():
    results = []
    passed = 0

    with httpx.Client(timeout=30.0) as client:
        for idx, (prompt, expected_tools) in enumerate(TEST_CASES, 1):
            t0 = time.perf_counter()
            resp = client.post(
                OLLAMA_URL,
                json={
                    "model": MODEL,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                    "tools": TOOLS,
                    "stream": False,
                    "think": False,
                    "keep_alive": -1,
                    "options": {"temperature": 0.05, "num_ctx": 4096, "num_predict": 120},
                },
            )
            resp.raise_for_status()
            ms = round((time.perf_counter() - t0) * 1000, 1)

            msg = resp.json().get("message", {})
            tcalls = msg.get("tool_calls") or []
            actual_tool = tcalls[0]["function"]["name"] if tcalls else None
            actual_args = tcalls[0]["function"].get("arguments", {}) if tcalls else msg.get("content", "").strip()

            ok = actual_tool in expected_tools
            passed += int(ok)
            status = "PASS" if ok else "FAIL"
            print(f"[{idx:02d}/{len(TEST_CASES)}] {status} | {ms:6.1f} ms | exp={expected_tools} | got={actual_tool} | args={actual_args}")

            results.append({
                "id": idx,
                "status": status,
                "latency_ms": ms,
                "prompt": prompt,
                "expected": "|".join(str(x) for x in expected_tools),
                "actual_tool": str(actual_tool),
                "actual_args_or_text": str(actual_args),
            })

    acc = round(passed / len(TEST_CASES) * 100, 1)
    avg_ms = round(sum(r["latency_ms"] for r in results) / len(results), 1)
    print(f"\n=== KET QUA: {passed}/{len(TEST_CASES)} ({acc}%) | Avg Latency: {avg_ms} ms ===")

    out_dir = Path("logs")
    out_dir.mkdir(exist_ok=True)
    csv_path = out_dir / f"robot_skill_bench_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
    print(f"Da luu bao cao: {csv_path}")


if __name__ == "__main__":
    run_benchmark()