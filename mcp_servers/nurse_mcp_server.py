import argparse
from datetime import datetime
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
    """Di chuyển robot tới phòng bệnh hoặc khu vực chỉ định (ví dụ: phòng 1, phòng 3, trạm sạc)."""
    r = _norm_room(room)
    STATE["previous_location"] = STATE["location"]
    STATE["location"] = f"Phòng {r}" if r.isdigit() else room
    STATE["status"] = "đã đến nơi"
    return f"Đã di chuyển từ {STATE['previous_location']} tới {STATE['location']}."


@mcp.tool()
def return_to_previous_position() -> str:
    """Quay lại vị trí trước đó của robot."""
    prev = STATE["previous_location"]
    STATE["previous_location"] = STATE["location"]
    STATE["location"] = prev
    STATE["status"] = "đã quay lại"
    return f"Đã quay lại vị trí trước đó: {STATE['location']}."


@mcp.tool()
def stop_navigation() -> str:
    """Dừng di chuyển robot ngay lập tức khi có lệnh dừng hoặc gặp nguy hiểm."""
    STATE["status"] = "đã dừng"
    return f"Đã dừng di chuyển tại {STATE['location']}."


@mcp.tool()
def pause_task() -> str:
    """Tạm dừng nhiệm vụ hiện tại của robot."""
    STATE["status"] = "tạm dừng"
    return "Đã tạm dừng nhiệm vụ hiện tại."


@mcp.tool()
def resume_task() -> str:
    """Tiếp tục nhiệm vụ đang tạm dừng."""
    STATE["status"] = "đang thực hiện"
    return "Đã tiếp tục nhiệm vụ."


@mcp.tool()
def get_location() -> str:
    """Kiểm tra vị trí hiện tại và trạng thái hoạt động của robot."""
    return f"Robot đang ở {STATE['location']}, trạng thái: {STATE['status']}."


@mcp.tool()
def get_battery() -> str:
    """Kiểm tra phần trăm pin còn lại của robot."""
    return f"Pin robot hiện còn {STATE['battery']} phần trăm."


@mcp.tool()
def detect_people_in_room(room: str = "") -> str:
    """Đếm số người đang có mặt trong phòng bệnh (dùng camera/cảm biến)."""
    r = _norm_room(room) if room else _norm_room(STATE["location"])
    info = STATE["rooms"].get(r)
    if not info:
        return f"Không tìm thấy dữ liệu cho phòng {room}."
    return f"Phòng {r} hiện có {info['people']} người."


@mcp.tool()
def read_patient_vitals(room: str) -> str:
    """Đọc chỉ số sinh hiệu bệnh nhân (nhịp tim, SpO2, huyết áp) tại phòng chỉ định."""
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
    """Kiểm tra lịch uống thuốc của bệnh nhân theo số phòng."""
    r = _norm_room(room)
    if r not in STATE["rooms"]:
        return f"Không có lịch thuốc cho phòng {room}."
    return f"Phòng {r}: cần uống thuốc cữ sáng lúc 08:00 và cữ tối lúc 20:00."


@mcp.tool()
def remind_medication(room: str, note: str = "đến giờ uống thuốc") -> str:
    """Phát nhắc nhở uống thuốc cho bệnh nhân tại phòng chỉ định."""
    r = _norm_room(room)
    return f"Đã gửi nhắc nhở uống thuốc tới phòng {r}: {note}."


@mcp.tool()
def deliver_item(item: str, room: str) -> str:
    """Giao vật dụng y tế, nước uống hoặc thuốc tới phòng bệnh."""
    r = _norm_room(room)
    return f"Đã nhận lệnh giao '{item}' tới phòng {r}."


@mcp.tool()
def notify_nurse(message: str, urgent: bool = False) -> str:
    """Gửi thông báo hoặc cảnh báo khẩn cấp tới điều dưỡng trực."""
    level = "KHẨN CẤP" if urgent else "Thông thường"
    return f"Đã gửi báo cáo ({level}) tới điều dưỡng: {message}."


@mcp.tool()
def log_care_note(room: str, note: str) -> str:
    """Ghi chú tình trạng chăm sóc bệnh nhân vào nhật ký trực."""
    entry = f"[{datetime.now().strftime('%H:%M')}] Phòng {_norm_room(room)}: {note}"
    STATE["notes"].append(entry)
    return f"Đã lưu ghi chú: {entry}"


@mcp.tool()
def scan_obstacle() -> str:
    """Quét vật cản xung quanh đường đi của robot bằng LiDAR/cảm biến."""
    return "Phía trước thông thoáng 2,5 mét, không có vật cản."


REALISTIC_EXTRA_TOOLS = [
    ("dock_to_charger", "Cho robot tự động chạy về trạm sạc và cắm sạc pin."),
    ("undock_from_charger", "Cho robot rời khỏi trạm sạc để bắt đầu làm nhiệm vụ."),
    ("get_charging_status", "Kiểm tra xem robot có đang cắm sạc hay không và dòng sạc hiện tại."),
    ("move_forward", "Di chuyển robot tiến thẳng về phía trước một khoảng cách ngắn tính bằng mét."),
    ("move_backward", "Lùi robot về phía sau một khoảng cách an toàn."),
    ("rotate_angle", "Xoay thân robot tại chỗ theo góc độ chỉ định."),
    ("follow_person", "Bật chế độ đi theo sau điều dưỡng hoặc người chỉ định."),
    ("set_navigation_speed", "Điều chỉnh tốc độ di chuyển của robot (chậm, bình thường, nhanh)."),
    ("get_map_zones", "Liệt kê danh sách các phòng bệnh và khu vực có trên bản đồ."),
    ("patrol_corridor", "Cho robot đi tuần tra dọc hành lang khoa bệnh."),
    ("check_path_blocked", "Kiểm tra xem hành lang tới phòng chỉ định có đang bị chắn đường không."),
    ("get_motor_temperature", "Đọc nhiệt độ động cơ bánh xe và hệ thống truyền động."),
    ("get_lidar_status", "Kiểm tra trạng thái hoạt động của cảm biến LiDAR quét vật cản."),
    ("get_camera_status", "Kiểm tra trạng thái camera nhận diện người và khuôn mặt."),
    ("set_led_status", "Đổi màu đèn LED báo hiệu trạng thái trên thân robot."),
    ("set_speaker_volume", "Điều chỉnh âm lượng loa phát giọng nói của robot."),
    ("open_medicine_drawer", "Mở ngăn kéo chứa thuốc hoặc vật dụng trên thân robot."),
    ("close_medicine_drawer", "Đóng ngăn kéo chứa thuốc trên thân robot."),
    ("lock_medicine_drawer", "Khóa an toàn ngăn chứa thuốc bằng chốt điện tử."),
    ("scan_patient_wristband", "Quét mã QR hoặc vòng tay định danh bệnh nhân tại giường."),
    ("measure_body_temperature", "Đo thân nhiệt bệnh nhân bằng cảm biến hồng ngoại không chạm."),
    ("check_iv_drip_level", "Kiểm tra mức dịch truyền còn lại của bệnh nhân trong phòng."),
    ("call_doctor_video", "Kết nối cuộc gọi video khẩn cấp tới bác sĩ trực khoa."),
    ("trigger_fall_alert", "Phát cảnh báo té ngã khi phát hiện bệnh nhân ngã trong phòng."),
    ("get_room_environment", "Đo nhiệt độ và độ ẩm không khí bên trong phòng bệnh."),
    ("sanitize_compartment", "Bật đèn UV khử khuẩn khoang chứa đồ y tế của robot."),
    ("fetch_patient_history", "Tra cứu tóm tắt hồ sơ bệnh án và tiền sử dị ứng thuốc của bệnh nhân."),
    ("update_delivery_status", "Cập nhật trạng thái đã hoàn tất bàn giao thuốc hoặc vật dụng."),
    ("play_voice_announcement", "Phát thông báo âm thanh tùy chỉnh qua loa robot tại phòng hiện tại."),
    ("cancel_all_tasks", "Hủy bỏ toàn bộ hàng đợi nhiệm vụ đang chờ của robot."),
]


REALISTIC_EXTRA_TOOLS = [
    ("dock_to_charger", "Cho robot tự động chạy về trạm sạc và cắm sạc pin."),
    ("undock_from_charger", "Cho robot rời khỏi trạm sạc để bắt đầu làm nhiệm vụ."),
    ("get_charging_status", "Kiểm tra xem robot có đang cắm sạc hay không và dòng sạc hiện tại."),
    ("move_forward", "Di chuyển robot tiến thẳng về phía trước một khoảng cách ngắn tính bằng mét."),
    ("move_backward", "Lùi robot về phía sau một khoảng cách an toàn."),
    ("rotate_angle", "Xoay thân robot tại chỗ theo góc độ chỉ định."),
    ("follow_person", "Bật chế độ đi theo sau điều dưỡng hoặc người chỉ định."),
    ("set_navigation_speed", "Điều chỉnh tốc độ di chuyển của robot (chậm, bình thường, nhanh)."),
    ("get_map_zones", "Liệt kê danh sách các phòng bệnh và khu vực có trên bản đồ."),
    ("patrol_corridor", "Cho robot đi tuần tra dọc hành lang khoa bệnh."),
    ("check_path_blocked", "Kiểm tra xem hành lang tới phòng chỉ định có đang bị chắn đường không."),
    ("get_motor_temperature", "Đọc nhiệt độ động cơ bánh xe và hệ thống truyền động."),
    ("get_lidar_status", "Kiểm tra trạng thái hoạt động của cảm biến LiDAR quét vật cản."),
    ("get_camera_status", "Kiểm tra trạng thái camera nhận diện người và khuôn mặt."),
    ("set_led_status", "Đổi màu đèn LED báo hiệu trạng thái trên thân robot."),
    ("set_speaker_volume", "Điều chỉnh âm lượng loa phát giọng nói của robot."),
    ("open_medicine_drawer", "Mở ngăn kéo chứa thuốc hoặc vật dụng trên thân robot."),
    ("close_medicine_drawer", "Đóng ngăn kéo chứa thuốc trên thân robot."),
    ("lock_medicine_drawer", "Khóa an toàn ngăn chứa thuốc bằng chốt điện tử."),
    ("scan_patient_wristband", "Quét mã QR hoặc vòng tay định danh bệnh nhân tại giường."),
    ("measure_body_temperature", "Đo thân nhiệt bệnh nhân bằng cảm biến hồng ngoại không chạm."),
    ("check_iv_drip_level", "Kiểm tra mức dịch truyền còn lại của bệnh nhân trong phòng."),
    ("call_doctor_video", "Kết nối cuộc gọi video khẩn cấp tới bác sĩ trực khoa."),
    ("trigger_fall_alert", "Phát cảnh báo té ngã khi phát hiện bệnh nhân ngã trong phòng."),
    ("get_room_environment", "Đo nhiệt độ và độ ẩm không khí bên trong phòng bệnh."),
    ("sanitize_compartment", "Bật đèn UV khử khuẩn khoang chứa đồ y tế của robot."),
    ("fetch_patient_history", "Tra cứu tóm tắt hồ sơ bệnh án và tiền sử dị ứng thuốc của bệnh nhân."),
    ("update_delivery_status", "Cập nhật trạng thái đã hoàn tất bàn giao thuốc hoặc vật dụng."),
    ("play_voice_announcement", "Phát thông báo âm thanh tùy chỉnh qua loa robot tại phòng hiện tại."),
    ("cancel_all_tasks", "Hủy bỏ toàn bộ hàng đợi nhiệm vụ đang chờ của robot."),
]


def register_extra_tools(count: int) -> None:
    for idx in range(count):
        if idx < len(REALISTIC_EXTRA_TOOLS):
            name, doc = REALISTIC_EXTRA_TOOLS[idx]
        else:
            num = idx - len(REALISTIC_EXTRA_TOOLS) + 1
            name = f"aux_sensor_{num:02d}"
            doc = f"Công cụ phụ trợ cảm biến mở rộng số {num} để kiểm thử tải hệ thống."

        def _make_fn(tool_name: str, tool_doc: str):
            def extra_fn(param: str = "") -> str:
                return f"Đã thực thi {tool_name} ({param or 'mặc định'})."
            extra_fn.__name__ = tool_name
            extra_fn.__doc__ = tool_doc
            return extra_fn

        mcp.tool()(_make_fn(name, doc))

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--extra-tools", type=int, default=0)
    args, _ = parser.parse_known_args()
    if args.extra_tools > 0:
        register_extra_tools(args.extra_tools)
    mcp.run(transport="stdio")
    # cd D:\Xiaozhi_robot_server
    # .\venv\Scripts\python.exe scripts\bench_robot_e2e.py --burst 15