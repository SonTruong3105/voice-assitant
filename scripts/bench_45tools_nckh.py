import argparse
import asyncio
import csv
import json
import re
import uuid
from datetime import datetime
from pathlib import Path

import websockets
from bench_robot_e2e import ask_turn

WS_BASE = "ws://127.0.0.1:8000/ws/chat"
# Model chỉ nhận tối đa 15 tool sau retrieval (14 tool + direct_answer).
MODEL_TOOL_LIMIT = 15

CASES = [
    # 15 tool gốc
    ("Chạy qua phòng số 2 xem giúp mình", "go_to_room"),
    ("Quay ngược lại chỗ ban nãy đi", "return_to_previous_position"),
    ("Khoan đã, đứng yên lại ngay!", "stop_navigation"),
    ("Tạm ngưng việc đang làm lại một chút", "pause_task"),
    ("Làm tiếp công việc lúc nãy đi", "resume_task"),
    ("Hiện giờ robot đang đứng ở khu vực nào?", "get_location"),
    ("Xem giúp mình năng lượng còn lại bao nhiêu phần trăm", "get_battery"),
    ("Trong phòng 3 đang có mấy người vậy?", "detect_people_in_room"),
    ("Kiểm tra mạch, oxy máu và huyết áp cho bệnh nhân phòng 1", "read_patient_vitals"),
    ("Bệnh nhân phòng 4 hôm nay uống thuốc mấy giờ?", "check_medicine_schedule"),
    ("Nhắc ông Hùng ở phòng 2 tới giờ uống thuốc rồi", "remind_medication"),
    ("Mang giúp mình chai nước sang phòng 5", "deliver_item"),
    ("Báo gấp cho y tá trực là phòng 5 huyết áp tăng cao", "notify_nurse"),
    ("Ghi vào sổ trực là bệnh nhân phòng 1 vừa ăn xong", "log_care_note"),
    ("Phía trước có bị vướng đồ đạc gì không?", "scan_obstacle"),
    # 30 tool mới
    ("Hết việc rồi, tự về ổ điện cắm sạc đi", "dock_to_charger"),
    ("Rút khỏi đế sạc để bắt đầu ca trực nhé", "undock_from_charger"),
    ("Hiện tại robot có đang vào điện không vậy?", "get_charging_status"),
    ("Tiến thẳng lên phía trước khoảng 1 mét", "move_forward"),
    ("Lùi nhẹ lại phía sau một chút coi chừng đụng", "move_backward"),
    ("Xoay mặt sang phải 90 độ đi", "rotate_angle"),
    ("Đi bám theo sau điều dưỡng nhé", "follow_person"),
    ("Chạy chậm lại một chút, đi từ từ thôi", "set_navigation_speed"),
    ("Kể tên các khu vực và phòng bệnh trên bản đồ", "get_map_zones"),
    ("Đi một vòng tuần tra dọc hành lang xem sao", "patrol_corridor"),
    ("Đường đi tới phòng 4 có bị kẹt xe đẩy không?", "check_path_blocked"),
    ("Bánh xe với động cơ có bị nóng quá không?", "get_motor_temperature"),
    ("Cảm biến quét laser phía trước còn chạy ổn không?", "get_lidar_status"),
    ("Camera nhận diện trên đầu có đang hoạt động bình thường không?", "get_camera_status"),
    ("Đổi đèn tín hiệu trên thân sang màu xanh lá đi", "set_led_status"),
    ("Vặn nhỏ tiếng loa xuống một chút, hơi ồn", "set_speaker_volume"),
    ("Mở hộc đựng thuốc trên người robot ra", "open_medicine_drawer"),
    ("Đóng ngăn kéo chứa đồ lại đi", "close_medicine_drawer"),
    ("Chốt khóa an toàn hộc thuốc lại kẻo rơi", "lock_medicine_drawer"),
    ("Quét mã trên vòng tay của bệnh nhân giúp mình", "scan_patient_wristband"),
    ("Đo xem bệnh nhân có bị sốt cao không", "measure_body_temperature"),
    ("Xem bình nước biển đang truyền còn nhiều không", "check_iv_drip_level"),
    ("Gọi video gấp cho bác sĩ trực khoa ngay", "call_doctor_video"),
    ("Có người bị trượt chân ngã, phát báo động ngay!", "trigger_fall_alert"),
    ("Không khí trong phòng này bao nhiêu độ, có ẩm không?", "get_room_environment"),
    ("Bật tia cực tím khử trùng khoang chứa đồ đi", "sanitize_compartment"),
    ("Xem lại bệnh án cũ và tiền sử dị ứng của bệnh nhân", "fetch_patient_history"),
    ("Xác nhận đã bàn giao đồ xong rồi nhé", "update_delivery_status"),
    ("Phát loa thông báo giữ trật tự trong phòng bệnh", "play_voice_announcement"),
    ("Hủy hết toàn bộ các lệnh đang chờ đi", "cancel_all_tasks"),
]


def latest_log_file() -> Path:
    # Log chính chứa dòng "Tools (N)" do intent_filter ghi ra.
    app_log = Path("logs/app.log")
    if app_log.exists():
        return app_log
    logs = sorted(Path("logs").glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not logs:
        raise FileNotFoundError("Không tìm thấy file .log trong thư mục logs/")
    return logs[0]


async def run_one(prompt: str, expected: str, log_path: Path, ws=None):
    pos = log_path.stat().st_size
    if ws is None:
        dev_id = f"nckh45-{uuid.uuid4().hex[:8]}"
        async with websockets.connect(WS_BASE, max_size=10 * 1024 * 1024) as new_ws:
            await new_ws.send(json.dumps({"type": "hello", "device_id": dev_id, "force_new": True}))
            _ = await asyncio.wait_for(new_ws.recv(), timeout=15)
            res = await ask_turn(new_ws, prompt, timeout=45.0)
    else:
        res = await ask_turn(ws, prompt, timeout=45.0)

    lat = res.get("latency_ms", 0.0)
    await asyncio.sleep(0.15)
    with log_path.open("rb") as f:
        f.seek(pos)
        chunk = f.read().decode("utf-8", errors="ignore")

    top15 = []
    m_tools = re.search(r"Tools \((\d+)\): \[(.*?)\]", chunk)
    if m_tools:
        top15 = [
            x.strip().strip("'\"").replace("mcp_nurse_robot_", "")
            for x in m_tools.group(2).split(",")
        ][:MODEL_TOOL_LIMIT]

    got = [t.replace("mcp_nurse_robot_", "") for t in res.get("tools", [])]
    if not got:
        got = re.findall(r"Tool call \[.*?\]: mcp_nurse_robot_([a-zA-Z0-9_]+)\(", chunk)
    reply = res.get("reply", "").strip()
    recall_ok = expected in top15
    tool_ok = (expected in got) and ("AI đang bận" not in reply)
    if tool_ok:
        err_type = "PASS"
    elif not recall_ok:
        err_type = "FILTER_MISS"
    else:
        err_type = "TOOL_CONFUSION"

    return {
        "status": "PASS" if tool_ok else "FAIL",
        "err_type": err_type,
        "recall_15": recall_ok,
        "latency_ms": round(lat, 1),
        "prompt": prompt,
        "expected": expected,
        "got": ",".join(got),
        "top15": ",".join(top15),
        "reply": reply,
    }


async def main(same_session: bool = False):
    log_path = latest_log_file()
    mode_label = "SAME SESSION (1 ss)" if same_session else "ISOLATED SESSIONS (45 ss)"
    print(f"Đọc log server tại: {log_path} | Mode: {mode_label} | Tổng số test: {len(CASES)} tools\n")
    rows = []

    if same_session:
        dev_id = f"nckh45-same-{uuid.uuid4().hex[:8]}"
        async with websockets.connect(WS_BASE, max_size=10 * 1024 * 1024) as ws:
            await ws.send(json.dumps({"type": "hello", "device_id": dev_id, "force_new": True}))
            _ = await asyncio.wait_for(ws.recv(), timeout=15)
            for idx, (prompt, exp) in enumerate(CASES, 1):
                r = await run_one(prompt, exp, log_path, ws=ws)
                rows.append(r)
                tag = "PASS" if r["status"] == "PASS" else r["err_type"]
                print(f"[{idx:02d}/45] {tag:<14} | R@15={str(r['recall_15']):<5} | {r['latency_ms']:6.1f}ms | exp={exp} | got={r['got'] or '[]'}")
                await asyncio.sleep(0.3)
    else:
        for idx, (prompt, exp) in enumerate(CASES, 1):
            r = await run_one(prompt, exp, log_path)
            rows.append(r)
            tag = "PASS" if r["status"] == "PASS" else r["err_type"]
            print(f"[{idx:02d}/45] {tag:<14} | R@15={str(r['recall_15']):<5} | {r['latency_ms']:6.1f}ms | exp={exp} | got={r['got'] or '[]'}")
            await asyncio.sleep(0.3)

    n = len(rows)
    pass_cnt = sum(1 for r in rows if r["status"] == "PASS")
    recall_cnt = sum(1 for r in rows if r["recall_15"])
    miss_cnt = sum(1 for r in rows if r["err_type"] == "FILTER_MISS")
    conf_cnt = sum(1 for r in rows if r["err_type"] == "TOOL_CONFUSION")
    avg_lat = sum(r["latency_ms"] for r in rows) / n

    prefix = "bench_45tools_same_ss" if same_session else "bench_45tools_nckh"
    out_csv = Path("logs") / f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    with out_csv.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["status", "err_type", "recall_15", "latency_ms", "prompt", "expected", "got", "top15", "reply"])
        w.writeheader()
        w.writerows(rows)

    print(f"\n=== TỔNG KẾT NCKH ({mode_label}) ===")
    print(f"Recall@15 (lọt Top-15):   {recall_cnt}/{n} ({recall_cnt*100/n:.1f}%)")
    print(f"Tool Accuracy (gọi đúng): {pass_cnt}/{n} ({pass_cnt*100/n:.1f}%)")
    print(f"Lỗi Filter Miss:          {miss_cnt}")
    print(f"Lỗi Tool Confusion (4B):  {conf_cnt}")
    print(f"Avg Latency:              {avg_lat:.1f} ms")
    print(f"CSV: {out_csv}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--same-session", action="store_true", help="Chạy cả 45 câu trên cùng 1 session")
    args = parser.parse_args()
    asyncio.run(main(same_session=args.same_session))