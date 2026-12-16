import argparse
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

mcp = MCPServer("nurse_robot")

STATE = {
    "location": "Sảnh trực",
    "previous_location": "Trạm sạc",
    "battery": 82,
    "status": "đang chờ",
    "rooms": {
        "1": {"people": 1, "patient": "Bà Lan", "hr": 76, "spo2": 98, "bp": "120/80"},
        "2": {"people": 2, "patient": "Ông Hùng", "hr": 84, "spo2": 96, "bp": "135/85"},
        "3": {"people": 0, "patient": "Trống", "hr": 0, "spo2": 0, "bp": "N/A"},
        "4": {"people": 1, "patient": "Bà Hoa", "hr": 72, "spo2": 99, "bp": "115/75"},
        "5": {"people": 1, "patient": "Ông Minh", "hr": 90, "spo2": 95, "bp": "140/90"},
    },
    "notes": [],
}


def _norm_room(room: str) -> str:
    digits = "".join(ch for ch in str(room) if ch.isdigit())
    return digits or str(room).strip()


@mcp.tool()
def go_to_room(room: str) -> str:
    """Cho robot đi hoặc chạy tới phòng bệnh, khu vực được chỉ định."""
    r = _norm_room(room)
    STATE["previous_location"] = STATE["location"]
    STATE["location"] = f"Phòng {r}" if r.isdigit() else room
    STATE["status"] = "đã đến nơi"
    return f"Đã di chuyển từ {STATE['previous_location']} tới {STATE['location']}."


@mcp.tool()
def return_to_previous_position() -> str:
    """Quay robot trở lại vị trí trước đó."""
    prev = STATE["previous_location"]
    STATE["previous_location"] = STATE["location"]
    STATE["location"] = prev
    STATE["status"] = "đã quay lại"
    return f"Đã quay lại vị trí trước đó: {STATE['location']}."


@mcp.tool()
def stop_navigation() -> str:
    """Dừng robot ngay lập tức khi có lệnh dừng hoặc gặp nguy hiểm."""
    STATE["status"] = "đã dừng"
    return f"Đã dừng di chuyển tại {STATE['location']}."


@mcp.tool()
def pause_task() -> str:
    """Tạm dừng nhiệm vụ robot đang thực hiện."""
    STATE["status"] = "tạm dừng"
    return "Đã tạm dừng nhiệm vụ hiện tại."


@mcp.tool()
def resume_task() -> str:
    """Tiếp tục nhiệm vụ robot đang tạm dừng."""
    STATE["status"] = "đang thực hiện"
    return "Đã tiếp tục nhiệm vụ."


@mcp.tool()
def get_location() -> str:
    """Cho biết robot đang ở đâu và trạng thái hoạt động."""
    return f"Robot đang ở {STATE['location']}, trạng thái: {STATE['status']}."


@mcp.tool()
def get_battery() -> str:
    """Xem phần trăm pin còn lại của robot."""
    return f"Pin robot hiện còn {STATE['battery']} phần trăm."


@mcp.tool()
def detect_people_in_room(room: str = "") -> str:
    """Đếm số người đang có mặt trong phòng bệnh."""
    r = _norm_room(room) if room else _norm_room(STATE["location"])
    info = STATE["rooms"].get(r)
    if not info:
        return f"Không tìm thấy dữ liệu cho phòng {room}."
    return f"Phòng {r} hiện có {info['people']} người."


@mcp.tool()
def read_patient_vitals(room: str) -> str:
    """Đo mạch, nhịp tim, SpO2 và huyết áp bệnh nhân tại phòng."""
    r = _norm_room(room)
    info = STATE["rooms"].get(r)
    if not info or info["people"] == 0:
        return f"Phòng {r} không có bệnh nhân để đo sinh hiệu."
    return (
        f"Phòng {r} ({info['patient']}): nhịp tim {info['hr']} lần/phút, "
        f"SpO2 {info['spo2']}%, huyết áp {info['bp']}."
    )


@mcp.tool()
def check_medicine_schedule(room: str) -> str:
    """Xem lịch uống thuốc của bệnh nhân theo phòng."""
    r = _norm_room(room)
    if r not in STATE["rooms"]:
        return f"Không có lịch thuốc cho phòng {room}."
    return f"Phòng {r}: cần uống thuốc cữ sáng lúc 08:00 và cữ tối lúc 20:00."


@mcp.tool()
def remind_medication(room: str, note: str = "đến giờ uống thuốc") -> str:
    """Nhắc bệnh nhân trong phòng uống thuốc đúng giờ."""
    r = _norm_room(room)
    return f"Đã gửi nhắc nhở uống thuốc tới phòng {r}: {note}."


@mcp.tool()
def deliver_item(item: str, room: str) -> str:
    """Mang hoặc giao thuốc, nước uống, vật dụng tới phòng hay khu vực."""
    r = _norm_room(room)
    return f"Đã nhận lệnh giao '{item}' tới phòng {r}."


@mcp.tool()
def notify_nurse(message: str, urgent: bool = False) -> str:
    """Báo thông tin hoặc cảnh báo khẩn cấp cho điều dưỡng trực."""
    level = "KHẨN CẤP" if urgent else "Thông thường"
    return f"Đã gửi báo cáo ({level}) tới điều dưỡng: {message}."


@mcp.tool()
def log_care_note(room: str, note: str) -> str:
    """Ghi ghi chú chăm sóc bệnh nhân vào nhật ký trực."""
    entry = f"[{datetime.now().strftime('%H:%M')}] Phòng {_norm_room(room)}: {note}"
    STATE["notes"].append(entry)
    return f"Đã lưu ghi chú: {entry}"


@mcp.tool()
def scan_obstacle() -> str:
    """Quét vật cản, đồ đạc vướng phía trước đường đi của robot."""
    return "Phía trước thông thoáng 2,5 mét, không có vật cản."


REALISTIC_EXTRA_TOOLS = [
    ("dock_to_charger", "Tự chạy về trạm sạc và cắm sạc pin cho robot."),
    ("undock_from_charger", "Rời khỏi trạm sạc để robot bắt đầu làm việc."),
    ("get_charging_status", "Kiểm tra robot có đang cắm sạc và dòng sạc không."),
    ("move_forward", "Cho robot tiến thẳng phía trước một đoạn ngắn."),
    ("move_backward", "Cho robot lùi lại phía sau an toàn."),
    ("rotate_angle", "Xoay thân robot tại chỗ theo góc chỉ định."),
    ("follow_person", "Cho robot đi bám theo điều dưỡng hoặc người được chọn."),
    ("set_navigation_speed", "Điều chỉnh tốc độ di chuyển robot chậm, vừa hoặc nhanh."),
    ("get_map_zones", "Liệt kê các phòng bệnh và khu vực có trên bản đồ."),
    ("patrol_corridor", "Cho robot đi tuần tra dọc hành lang khoa bệnh."),
    ("check_path_blocked", "Kiểm tra đường tới phòng chỉ định có bị chắn không."),
    ("get_motor_temperature", "Đọc nhiệt độ động cơ bánh xe của robot."),
    ("get_lidar_status", "Kiểm tra cảm biến LiDAR quét vật cản còn hoạt động không."),
    ("get_camera_status", "Kiểm tra camera nhận diện người hoạt động bình thường không."),
    ("set_led_status", "Đổi màu đèn LED báo trạng thái trên thân robot."),
    ("set_speaker_volume", "Điều chỉnh âm lượng loa phát giọng nói của robot."),
    ("open_medicine_drawer", "Mở ngăn kéo đựng thuốc và vật dụng trên robot."),
    ("close_medicine_drawer", "Đóng ngăn kéo đựng thuốc trên thân robot."),
    ("lock_medicine_drawer", "Khóa an toàn ngăn đựng thuốc bằng chốt điện tử."),
    (
        "scan_patient_wristband",
        "Quét mã vòng tay bệnh nhân; patient tùy chọn, mặc định bệnh nhân hiện tại.",
    ),
    (
        "measure_body_temperature",
        "Đo thân nhiệt bệnh nhân; patient tùy chọn, mặc định bệnh nhân hiện tại.",
    ),
    (
        "check_iv_drip_level",
        "Xem bình nước biển truyền còn nhiều không; room tùy chọn, mặc định phòng hiện tại.",
    ),
    ("call_doctor_video", "Gọi video khẩn cấp cho bác sĩ trực khoa."),
    ("trigger_fall_alert", "Phát cảnh báo khi phát hiện bệnh nhân bị ngã."),
    ("get_room_environment", "Đo nhiệt độ và độ ẩm không khí trong phòng bệnh."),
    ("sanitize_compartment", "Bật đèn UV khử khuẩn khoang chứa đồ y tế."),
    (
        "fetch_patient_history",
        "Xem hồ sơ bệnh án, tiền sử dị ứng; patient tùy chọn, mặc định bệnh nhân hiện tại.",
    ),
    ("update_delivery_status", "Xác nhận đã bàn giao xong thuốc hoặc vật dụng."),
    (
        "play_voice_announcement",
        "Phát loa thông báo chính thức cho phòng; không dùng cho lời chào xã giao; message tùy chọn.",
    ),
    ("cancel_all_tasks", "Hủy toàn bộ nhiệm vụ đang chờ của robot."),
]

# Tham số tùy chọn rõ nghĩa cho từng tool (không dùng `param` mơ hồ).
_EXTRA_TOOL_PARAMS: Dict[str, Tuple[str, str]] = {
    "move_forward": ("distance_m", "mặc định 1 mét"),
    "move_backward": ("distance_m", "mặc định 1 mét"),
    "rotate_angle": ("angle_deg", "mặc định theo yêu cầu"),
    "follow_person": ("person", "người chỉ định"),
    "set_navigation_speed": ("speed", "tốc độ bình thường"),
    "check_path_blocked": ("room", "phòng hiện tại"),
    "set_led_status": ("color", "màu hiện tại"),
    "set_speaker_volume": ("volume", "âm lượng hiện tại"),
    "scan_patient_wristband": ("patient", "bệnh nhân hiện tại"),
    "measure_body_temperature": ("patient", "bệnh nhân hiện tại"),
    "check_iv_drip_level": ("room", "phòng hiện tại"),
    "call_doctor_video": ("doctor", "bác sĩ trực"),
    "trigger_fall_alert": ("room", "phòng hiện tại"),
    "get_room_environment": ("room", "phòng hiện tại"),
    "fetch_patient_history": ("patient", "bệnh nhân hiện tại"),
    "update_delivery_status": ("item", "vật dụng vừa giao"),
    "play_voice_announcement": ("message", "thông báo hiện tại"),
}


def _make_extra_fn(tool_name: str, tool_doc: str, param_spec: Optional[Tuple[str, str]] = None):
    if param_spec is not None:
        param_name, default_label = param_spec
        namespace: Dict[str, Any] = {"tool_name": tool_name}
        exec(
            "\n".join([
                f"def extra_fn({param_name}: str = '') -> str:",
                f"    value = {param_name} or {default_label!r}",
                "    return f'Đã thực thi {tool_name} ({value}).'",
            ]),
            namespace,
        )
        extra_fn = namespace["extra_fn"]
    else:
        def extra_fn() -> str:
            return f"Đã thực thi {tool_name} (mặc định)."

    extra_fn.__name__ = tool_name
    extra_fn.__doc__ = tool_doc
    return extra_fn


def register_extra_tools(count: int) -> None:
    for idx in range(count):
        if idx < len(REALISTIC_EXTRA_TOOLS):
            name, doc = REALISTIC_EXTRA_TOOLS[idx]
            param_spec = _EXTRA_TOOL_PARAMS.get(name)
        else:
            num = idx - len(REALISTIC_EXTRA_TOOLS) + 1
            name = f"aux_sensor_{num:02d}"
            doc = f"Công cụ phụ trợ cảm biến mở rộng số {num} để kiểm thử tải hệ thống."
            param_spec = ("sensor", "cảm biến hiện tại")

        mcp.tool()(_make_extra_fn(name, doc, param_spec))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--extra-tools", type=int, default=0)
    args, _ = parser.parse_known_args()
    if args.extra_tools > 0:
        register_extra_tools(args.extra_tools)
    mcp.run(transport="stdio")
    # cd D:\Xiaozhi_robot_server
    # .\venv\Scripts\python.exe scripts\bench_robot_e2e.py --burst 15
