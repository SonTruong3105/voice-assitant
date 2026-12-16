"""Benchmark tổng quát hóa: sinh câu ngẫu nhiên từ template + slot để tránh overfit.

Ví dụ:
  venv/bin/python scripts/bench_generalization.py --seed 2026 --cases-per-tool 4
  venv/bin/python scripts/bench_generalization.py --mode e2e --seed 99 --cases-per-tool 1
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import importlib.util
import json
import random
import re
import sys
import time
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

WS_BASE = "ws://127.0.0.1:8000/ws/chat"
MODEL_TOOL_LIMIT = 15

ROOMS = [
    f"phòng {number}"
    for number in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 18, 101, 102, 203, 204, 301, 302)
] + [
    "phòng cấp cứu",
    "phòng sát sảnh",
    "khu vực sảnh trực",
    "khu vực hành lang",
    "phòng xét nghiệm",
    "trạm sạc",
]
PATIENTS = [
    "bà Lan",
    "ông Hùng",
    "bà Hoa",
    "ông Minh",
    "cô Mai",
    "chú Nam",
    "bác Toàn",
    "bệnh nhân giường 2",
    "bệnh nhân phòng 6",
    "bệnh nhân hiện tại",
]
ITEMS = [
    "chai nước",
    "hộp cơm",
    "khay thuốc",
    "ly sữa",
    "chiếc khăn",
    "viên thuốc hạ sốt",
    "bình trà",
    "túi đồ y tế",
    "khẩu trang",
    "chăn mỏng",
]
MESSAGES = [
    "giữ yên lặng",
    "chuẩn bị ăn trưa",
    "họp giao ca",
    "vệ sinh phòng",
    "bác sĩ sắp tới khám",
    "không tụ tập đông người",
]
COLORS = ["xanh lá", "đỏ", "vàng", "xanh dương", "trắng", "tím"]
DIRECTIONS = ["bên phải", "bên trái", "phía sau"]
SPEEDS = ["chậm lại", "nhanh hơn", "vừa phải", "chậm rãi", "nhanh tối đa"]
ANGLES = ["30", "45", "60", "90", "120", "180"]
DISTANCES = ["1", "2", "3", "0,5", "1,5"]
PERSONS = ["điều dưỡng trực", "y tá", "bác sĩ", "người phía trước"]
VOLUMES = ["nhỏ hơn", "to hơn", "vừa phải", "mức 3", "mức 5"]

PREFIXES = [
    "Giúp mình ",
    "Robot ơi, ",
    "Này ",
    "Làm ơn ",
    "À, ",
    "Bây giờ ",
    "Mình muốn ",
    "Có thể ",
    "Cho mình hỏi ",
]
SUFFIXES = [" nhé", " giúp mình", " với", " đi", " luôn", " được không", " ngay"]

# Mỗi tool có >=3 cách diễn đạt khác với bộ 45 câu cố định.
TOOL_TEMPLATES: Dict[str, List[str]] = {
    "go_to_room": [
        "chạy sang {room} một lát",
        "đưa robot tới {room}",
        "di chuyển đến {room} xem sao",
        "mình cần robot có mặt ở {room}",
    ],
    "return_to_previous_position": [
        "quay lại chỗ vừa rời đi",
        "đưa robot về vị trí cũ",
        "quay về nơi lúc nãy đứng",
        "trở lại điểm xuất phát ban nãy",
    ],
    "stop_navigation": [
        "dừng ngay lập tức",
        "bảo robot đứng lại ngay",
        "không di chuyển nữa, dừng lại",
        "phanh robot lại ngay",
    ],
    "pause_task": [
        "tạm nghỉ nhiệm vụ đang làm",
        "khoan làm tiếp, tạm dừng công việc",
        "ngưng tạm công việc hiện tại",
        "tạm gác việc robot đang thực hiện",
    ],
    "resume_task": [
        "tiếp tục công việc đang làm",
        "làm tiếp việc lúc nãy",
        "chạy tiếp nhiệm vụ vừa tạm dừng",
        "tiếp tục nhiệm vụ dở dang",
    ],
    "get_location": [
        "robot đang đứng đâu vậy",
        "vị trí hiện tại của robot là gì",
        "cho biết robot đang ở khu vực nào",
        "kiểm tra xem robot đang ở đâu",
    ],
    "get_battery": [
        "pin còn bao nhiêu phần trăm",
        "kiểm tra lượng pin còn lại",
        "sạc còn đủ dùng không, xem pin giúp",
        "còn bao nhiêu pin vậy robot",
    ],
    "detect_people_in_room": [
        "trong {room} có bao nhiêu người",
        "đếm người trong {room} giúp mình",
        "{room} hiện có đông người không",
        "xem {room} đang có mấy người",
    ],
    "read_patient_vitals": [
        "đo nhịp tim, oxy và huyết áp cho bệnh nhân {room}",
        "kiểm tra sinh hiệu bệnh nhân {room}",
        "bệnh nhân {room} mạch, SpO2, huyết áp thế nào",
        "đọc chỉ số sức khỏe của bệnh nhân {room}",
    ],
    "check_medicine_schedule": [
        "bệnh nhân {room} uống thuốc vào lúc nào",
        "xem lịch thuốc của {room}",
        "giờ uống thuốc bệnh nhân {room} là mấy giờ",
        "lịch uống thuốc trong {room} ra sao",
    ],
    "remind_medication": [
        "nhắc bệnh nhân {room} uống thuốc",
        "báo bệnh nhân {room} đến cữ uống thuốc",
        "nhắc giờ thuốc cho {patient} ở {room}",
        "nhở bệnh nhân {room} uống thuốc đúng giờ",
    ],
    "deliver_item": [
        "mang {item} tới {room}",
        "giao {item} cho bệnh nhân {room}",
        "đưa {item} sang {room} giúp mình",
        "chuyển {item} đến {room} nhé",
    ],
    "notify_nurse": [
        "báo điều dưỡng {room} có chuyện gấp",
        "gửi thông báo cho y tá trực về {room}",
        "báo khẩn cho điều dưỡng bệnh nhân {room} khó thở",
        "cần báo điều dưỡng trực về tình trạng ở {room}",
    ],
    "log_care_note": [
        "ghi vào sổ trực {room} vừa truyền dịch xong",
        "lưu ghi chú chăm sóc bệnh nhân {room}",
        "ghi lại tình trạng bệnh nhân {room} đã ăn sáng",
        "vào sổ trực giúp mình chuyện ở {room}",
    ],
    "scan_obstacle": [
        "quét xem phía trước có đồ đạc cản đường không",
        "coi phía trước có vật cản gì không",
        "kiểm tra đường phía trước có vướng đồ không",
        "phía trước đường đi có chướng ngại vật gì không",
    ],
    "dock_to_charger": [
        "tự về trạm sạc đi",
        "cắm sạc pin cho robot",
        "robot hết pin rồi, về đế sạc ngay",
        "đưa robot về ổ sạc nạp điện",
    ],
    "undock_from_charger": [
        "rời khỏi đế sạc đi làm việc",
        "rút sạc khỏi robot đi",
        "bắt đầu ca trực, ra khỏi trạm sạc",
        "nhấc robot khỏi đế sạc giúp mình",
    ],
    "get_charging_status": [
        "robot có đang cắm sạc không",
        "kiểm tra xem đang sạc hay không",
        "dòng điện sạc hiện tại bao nhiêu",
        "xem robot đang nạp điện đến đâu",
    ],
    "move_forward": [
        "tiến tới phía trước {distance} mét",
        "cho robot đi thẳng lên trước một chút",
        "nhích lên trước {distance} mét",
        "tiến thẳng phía trước xa {distance} mét",
    ],
    "move_backward": [
        "lùi lại sau {distance} mét",
        "cho robot lùi về phía sau",
        "đi ngược lại phía sau một chút",
        "lùi xe ra sau khoảng {distance} mét",
    ],
    "rotate_angle": [
        "xoay robot {direction} {angle} độ",
        "quay đầu sang {direction} {angle} độ",
        "đổi hướng nhìn sang {direction} {angle} độ",
        "xoay thân {angle} độ về {direction}",
    ],
    "follow_person": [
        "đi theo điều dưỡng phía trước",
        "bám theo {person} giúp mình",
        "bật chế độ đi theo người",
        "đi theo sau {person} nhé",
    ],
    "set_navigation_speed": [
        "chạy {speed} đi",
        "chỉnh tốc độ robot {speed}",
        "đi {speed} thôi cho an toàn",
        "đặt tốc độ di chuyển {speed}",
    ],
    "get_map_zones": [
        "bản đồ có những khu vực nào",
        "kể tên các phòng trên bản đồ",
        "liệt kê khu vực robot biết",
        "có những phòng bệnh nào trong bản đồ",
    ],
    "patrol_corridor": [
        "đi tuần tra hành lang một vòng",
        "cho robot đi kiểm tra dọc hành lang",
        "tuần tra khu vực hành lang khoa",
        "đi một vòng quanh hành lang",
    ],
    "check_path_blocked": [
        "đường đến {room} có bị chắn không",
        "kiểm tra lối tới {room} có xe đẩy cản không",
        "xem đường vào {room} có thông không",
        "tới {room} có gặp vật cản trên đường không",
    ],
    "get_motor_temperature": [
        "nhiệt độ động cơ bánh xe hiện tại",
        "động cơ robot có nóng quá không",
        "kiểm tra nhiệt độ mô tơ",
        "mô tơ bánh xe có bị quá nhiệt không",
    ],
    "get_lidar_status": [
        "cảm biến lidar có hoạt động không",
        "kiểm tra cảm biến quét vật cản",
        "laser quét phía trước còn ổn không",
        "lidar quét chướng ngại vật có lỗi gì không",
    ],
    "get_camera_status": [
        "camera nhận diện có chạy bình thường không",
        "kiểm tra tình trạng camera trên robot",
        "camera còn hoạt động tốt chứ",
        "xem camera nhận diện người có bị lỗi không",
    ],
    "set_led_status": [
        "đổi đèn báo sang màu {color}",
        "cho đèn trên người robot màu {color}",
        "bật đèn tín hiệu màu {color}",
        "đổi màu đèn led thân robot sang {color}",
    ],
    "set_speaker_volume": [
        "chỉnh âm lượng loa {volume}",
        "giảm tiếng loa xuống",
        "tăng âm lượng phát giọng nói lên",
        "đổi âm lượng loa thành {volume}",
    ],
    "open_medicine_drawer": [
        "mở ngăn kéo thuốc ra",
        "mở hộc chứa thuốc trên robot",
        "kéo ngăn đựng đồ y tế ra",
        "mở ngăn đựng thuốc giúp mình",
    ],
    "close_medicine_drawer": [
        "đóng ngăn kéo thuốc lại",
        "đậy hộc chứa đồ lại",
        "đóng ngăn đựng thuốc trên thân robot",
        "kép ngăn đồ y tế vào",
    ],
    "lock_medicine_drawer": [
        "khóa ngăn kéo thuốc lại",
        "chốt an toàn hộc thuốc đi",
        "khóa hộc đựng thuốc cho chắc",
        "bật khóa điện tử ngăn thuốc",
    ],
    "scan_patient_wristband": [
        "quét vòng định danh bệnh nhân",
        "quét mã vòng tay của {patient}",
        "đọc mã QR trên tay bệnh nhân",
        "quét mã định danh ở cổ tay bệnh nhân",
    ],
    "measure_body_temperature": [
        "đo thân nhiệt cho {patient}",
        "kiểm tra xem bệnh nhân có sốt không",
        "đo nhiệt độ cơ thể bệnh nhân",
        "xem bệnh nhân có bị nóng sốt không",
    ],
    "check_iv_drip_level": [
        "xem bình truyền còn nhiều dịch không",
        "kiểm tra mức nước biển còn lại trong bình truyền",
        "bình dịch truyền của {patient} còn nhiều không",
        "xem chai truyền dịch còn bao nhiêu",
    ],
    "call_doctor_video": [
        "gọi video cho bác sĩ trực",
        "kết nối video khẩn với bác sĩ",
        "mở cuộc gọi video với bác sĩ trực khoa",
        "bật gọi video cho bác sĩ đang trực",
    ],
    "trigger_fall_alert": [
        "có bệnh nhân bị ngã, báo động đi",
        "kích hoạt cảnh báo té ngã ngay",
        "phát báo động có người trượt chân ngã",
        "bệnh nhân ngã rồi, bật cảnh báo khẩn",
    ],
    "get_room_environment": [
        "phòng này nhiệt độ, độ ẩm bao nhiêu",
        "kiểm tra không khí trong phòng",
        "đo nhiệt độ và độ ẩm phòng hiện tại",
        "xem trong phòng có ẩm hay nóng không",
    ],
    "sanitize_compartment": [
        "bật đèn UV khử trùng khoang chứa đồ",
        "khử khuẩn ngăn đựng đồ y tế",
        "bật tia cực tím vệ sinh hộc đồ",
        "chạy đèn UV khử khuẩn khoang đồ",
    ],
    "fetch_patient_history": [
        "xem hồ sơ bệnh án của {patient}",
        "tra tiền sử dị ứng của bệnh nhân",
        "lấy lại lịch sử điều trị bệnh nhân",
        "xem bệnh án cũ và dị ứng thuốc của {patient}",
    ],
    "update_delivery_status": [
        "báo đã giao đồ xong",
        "xác nhận hoàn tất bàn giao thuốc",
        "đánh dấu vật dụng đã tới tay bệnh nhân",
        "cập nhật trạng thái đã giao xong đồ",
    ],
    "play_voice_announcement": [
        "phát loa thông báo {message}",
        "đọc thông báo qua loa giúp mình",
        "phát âm thanh nhắc {message} trong phòng",
        "thông báo qua loa nội dung {message}",
    ],
    "cancel_all_tasks": [
        "hủy hết các việc đang chờ",
        "xóa toàn bộ nhiệm vụ trong hàng đợi",
        "bỏ hết lệnh robot đang xếp hàng",
        "dẹp hết công việc đang chờ đi",
    ],
}

MULTI_TOOL_TEMPLATES = [
    (
        "qua {room} đo thân nhiệt cho {patient} rồi báo y tá trực",
        ["go_to_room", "measure_body_temperature", "notify_nurse"],
    ),
    (
        "tới {room} kiểm tra mạch và xem bình nước biển",
        ["go_to_room", "read_patient_vitals", "check_iv_drip_level"],
    ),
    (
        "mở ngăn kéo thuốc, mang {item} sang {room} rồi đóng ngăn lại",
        ["open_medicine_drawer", "deliver_item", "close_medicine_drawer"],
    ),
    (
        "kiểm tra pin rồi tự về trạm sạc đi",
        ["get_battery", "dock_to_charger"],
    ),
    (
        "đổi đèn báo sang màu {color} và phát loa thông báo {message}",
        ["set_led_status", "play_voice_announcement"],
    ),
    (
        "dừng di chuyển ngay và hủy hết lệnh đang chờ",
        ["stop_navigation", "cancel_all_tasks"],
    ),
    (
        "kiểm tra nhiệt độ phòng này rồi báo pin cho mình",
        ["get_room_environment", "get_battery"],
    ),
    (
        "mở hộc thuốc, đo thân nhiệt {patient} và gọi video bác sĩ trực",
        ["open_medicine_drawer", "measure_body_temperature", "call_doctor_video"],
    ),
]

NEGATIVE_TEMPLATES = [
    "Chào bạn một tiếng",
    "Cảm ơn robot nhiều nhé",
    "Hôm nay trời đẹp quá ta",
    "Bạn tên là gì vậy",
    "Kể mình nghe chuyện vui đi",
    "Mình đang hơi mệt một chút",
    "Bây giờ là mấy giờ rồi",
    "Chúc bạn một ngày tốt lành",
]


def _normalize_key(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).lower()
    normalized = re.sub(r"[^\w\s]", " ", normalized, flags=re.UNICODE)
    return re.sub(r"\s+", " ", normalized).strip()


def _slot_values(rng: random.Random) -> Dict[str, str]:
    return {
        "room": rng.choice(ROOMS),
        "patient": rng.choice(PATIENTS),
        "item": rng.choice(ITEMS),
        "message": rng.choice(MESSAGES),
        "color": rng.choice(COLORS),
        "direction": rng.choice(DIRECTIONS),
        "speed": rng.choice(SPEEDS),
        "angle": rng.choice(ANGLES),
        "distance": rng.choice(DISTANCES),
        "person": rng.choice(PERSONS),
        "volume": rng.choice(VOLUMES),
    }


def _compose_prompt(rng: random.Random, template: str, slots: Dict[str, str]) -> str:
    body = template.format(**slots).strip()
    if rng.random() < 0.45:
        body = rng.choice(PREFIXES) + body[0].lower() + body[1:]
    else:
        body = body[0].upper() + body[1:]
    if rng.random() < 0.5:
        suffix = rng.choice(SUFFIXES)
        if not body.lower().endswith(suffix.strip().lower()):
            body += suffix
    return body


def generate_cases(
    seed: int = 2026,
    cases_per_tool: int = 3,
    include_negative: bool = True,
    include_multi: bool = True,
) -> List[Dict[str, Any]]:
    rng = random.Random(seed)
    cases: List[Dict[str, Any]] = []
    used = set()

    for tool_name, templates in TOOL_TEMPLATES.items():
        created = 0
        attempts = 0
        while created < cases_per_tool and attempts < cases_per_tool * 80:
            attempts += 1
            template = rng.choice(templates)
            prompt = _compose_prompt(rng, template, _slot_values(rng))
            key = _normalize_key(prompt)
            if key in used:
                continue
            used.add(key)
            cases.append({
                "group": "positive",
                "expected_tool": tool_name,
                "prompt": prompt,
                "template": template,
            })
            created += 1

    if include_multi:
        per_template = max(1, cases_per_tool)
        for template, expected_tools in MULTI_TOOL_TEMPLATES:
            created = 0
            attempts = 0
            while created < per_template and attempts < per_template * 80:
                attempts += 1
                prompt = _compose_prompt(rng, template, _slot_values(rng))
                key = _normalize_key(prompt)
                if key in used:
                    continue
                used.add(key)
                cases.append({
                    "group": "multi_tool",
                    "expected_tool": None,
                    "expected_tools": list(expected_tools),
                    "prompt": prompt,
                    "template": template,
                })
                created += 1

    if include_negative:
        negative_count = max(4, cases_per_tool * 2)
        created = 0
        attempts = 0
        while created < negative_count and attempts < negative_count * 20:
            attempts += 1
            prompt = rng.choice(NEGATIVE_TEMPLATES)
            if rng.random() < 0.3:
                prompt = rng.choice(PREFIXES).strip(" ,") + ", " + prompt.lower()
            key = _normalize_key(prompt)
            if key in used:
                continue
            used.add(key)
            cases.append({
                "group": "chat",
                "expected_tool": None,
                "prompt": prompt,
                "template": "negative",
            })
            created += 1

    rng.shuffle(cases)
    return cases


def load_nurse_tool_schemas(extra_tools: int = 30) -> List[Dict[str, Any]]:
    from app.core.providers.tools import registry

    server_path = ROOT / "mcp_servers" / "nurse_mcp_server.py"
    spec = importlib.util.spec_from_file_location("nurse_mcp_server_gen", server_path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    module.register_extra_tools(extra_tools)

    tool_manager = getattr(module.mcp, "_tool_manager", None)
    tools_map = getattr(tool_manager, "_tools", None) or {}
    schemas: List[Dict[str, Any]] = []
    for name, tool in tools_map.items():
        params = getattr(tool, "parameters", None) or {"type": "object", "properties": {}}
        schemas.append({
            "type": "function",
            "function": {
                "name": f"mcp_nurse_robot_{name}",
                "description": getattr(tool, "description", "") or "",
                "parameters": params,
            },
        })
    schemas.append(registry.DIRECT_ANSWER_TOOL)
    return schemas


def _short_name(name: str) -> str:
    return name.replace("mcp_nurse_robot_", "")


def _expected_tools(case: Dict[str, Any]) -> List[str]:
    expected = case.get("expected_tools")
    if expected is not None:
        return list(expected)
    tool = case.get("expected_tool")
    return [tool] if tool else []


def run_retrieval(cases: Sequence[Dict[str, Any]], backend: str = "auto") -> int:
    from app.core.providers.tools import registry

    if backend == "bm25":
        registry._load_fastembed_backend = lambda: None
    registry._reset_retriever()
    tools = load_nurse_tool_schemas()
    available = {_short_name(tool["function"]["name"]) for tool in tools}
    missing = set(TOOL_TEMPLATES) - available
    if missing:
        print(f"LỖI: thiếu tool trong server: {sorted(missing)}")
        return 2

    rows = []
    recall_cnt = 0
    top1_cnt = 0
    mrr_sum = 0.0
    positive_total = 0
    single_total = 0
    multi_total = 0
    multi_recall_cnt = 0
    latencies = []
    misses = []

    for case in cases:
        expected_tools = _expected_tools(case)
        if not expected_tools:
            continue
        is_multi = case.get("group") == "multi_tool" or len(expected_tools) > 1
        positive_total += 1
        if is_multi:
            multi_total += 1
        else:
            single_total += 1

        t0 = time.perf_counter()
        selected = registry._limit_tool_schemas(tools, case["prompt"])
        latency_ms = (time.perf_counter() - t0) * 1000
        latencies.append(latency_ms)
        names = [_short_name(tool["function"]["name"]) for tool in selected]
        ranks = [
            names.index(tool) + 1 if tool in names else None
            for tool in expected_tools
        ]
        recall_ok = all(
            rank is not None and rank <= MODEL_TOOL_LIMIT
            for rank in ranks
        )
        if recall_ok:
            recall_cnt += 1
        if is_multi:
            if recall_ok:
                multi_recall_cnt += 1
        else:
            rank = ranks[0] or 0
            if rank == 1:
                top1_cnt += 1
            if rank:
                mrr_sum += 1.0 / rank
        if not recall_ok:
            missing_tools = [
                tool for tool, rank in zip(expected_tools, ranks) if rank is None
            ]
            misses.append((case["prompt"], expected_tools, missing_tools, names[:5]))
        rows.append({
            "status": "PASS" if recall_ok else "FAIL",
            "group": case["group"],
            "recall_15": recall_ok,
            "rank": max((rank for rank in ranks if rank), default=0) if recall_ok else 0,
            "latency_ms": round(latency_ms, 2),
            "expected": ",".join(expected_tools),
            "top5": ",".join(names[:5]),
            "prompt": case["prompt"],
        })

    backend_name = registry._get_retriever().backend_name
    print(f"\n=== GENERALIZATION RETRIEVAL | backend={backend_name} ===")
    print(f"Số câu positive: {positive_total} (single={single_total}, multi={multi_total})")
    print(f"Recall@15: {recall_cnt}/{positive_total} ({recall_cnt * 100 / positive_total:.1f}%)")
    if single_total:
        print(f"Top-1 (single): {top1_cnt}/{single_total} ({top1_cnt * 100 / single_total:.1f}%)")
        print(f"MRR@15 (single): {mrr_sum / single_total:.3f}")
    multi_pct = multi_recall_cnt * 100 / multi_total if multi_total else 0.0
    print(f"Multi-tool Accuracy: {multi_recall_cnt}/{multi_total} ({multi_pct:.1f}%)")
    if latencies:
        print(f"Avg latency: {sum(latencies) / len(latencies):.2f} ms")
    if misses:
        print("\nMột số câu MISS:")
        for prompt, expected_tools, missing_tools, top5 in misses[:15]:
            print(
                f"  - {prompt!r} | expected={expected_tools} | "
                f"missing={missing_tools} | top5={top5}"
            )

    logs_dir = ROOT / "logs"
    logs_dir.mkdir(exist_ok=True)
    out_csv = logs_dir / f"bench_generalization_retrieval_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    with out_csv.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"CSV: {out_csv}")
    return 0


def _latest_log_file() -> Optional[Path]:
    # Log chính chứa dòng "Tools (N)" do intent_filter ghi ra.
    app_log = ROOT / "logs" / "app.log"
    if app_log.exists():
        return app_log
    logs = sorted((ROOT / "logs").glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    return logs[0] if logs else None


async def _e2e_one(case: Dict[str, Any], log_path: Optional[Path], ws=None) -> Dict[str, Any]:
    from bench_robot_e2e import ask_turn

    pos = log_path.stat().st_size if log_path and log_path.exists() else 0
    if ws is None:
        import websockets

        dev_id = f"gen-{uuid.uuid4().hex[:8]}"
        async with websockets.connect(WS_BASE, max_size=10 * 1024 * 1024) as new_ws:
            await new_ws.send(json.dumps({"type": "hello", "device_id": dev_id, "force_new": True}))
            _ = await asyncio.wait_for(new_ws.recv(), timeout=15)
            res = await ask_turn(new_ws, case["prompt"], timeout=45.0)
    else:
        res = await ask_turn(ws, case["prompt"], timeout=45.0)

    await asyncio.sleep(0.15)
    chunk = ""
    if log_path and log_path.exists():
        with log_path.open("rb") as f:
            f.seek(pos)
            chunk = f.read().decode("utf-8", errors="ignore")

    top_tools: List[str] = []
    match = re.search(r"Tools \((\d+)\): \[(.*?)\]", chunk)
    if match:
        top_tools = [
            _short_name(item.strip().strip("'\""))
            for item in match.group(2).split(",")
        ][:MODEL_TOOL_LIMIT]

    got = [
        _short_name(name)
        for name in res.get("tools", [])
        if _short_name(name) != "direct_answer"
    ]
    if not got:
        got = re.findall(r"Tool call \[.*?\]: mcp_nurse_robot_([a-zA-Z0-9_]+)\(", chunk)

    expected_tools = _expected_tools(case)
    if not expected_tools:
        ok = len(got) == 0
        recall_ok = True
        err_type = "PASS" if ok else "FALSE_TOOL_CALL"
    else:
        recall_ok = (not top_tools) or all(tool in top_tools for tool in expected_tools)
        ok = (
            all(tool in got for tool in expected_tools)
            and "AI đang bận" not in res.get("reply", "")
        )
        if ok:
            err_type = "PASS"
        elif not recall_ok:
            err_type = "FILTER_MISS"
        else:
            err_type = "TOOL_CONFUSION"

    return {
        "status": "PASS" if ok else "FAIL",
        "err_type": err_type,
        "group": case["group"],
        "recall_15": recall_ok,
        "latency_ms": round(res.get("latency_ms", 0.0), 1),
        "expected": ",".join(expected_tools) if expected_tools else "(no_tool)",
        "got": ",".join(got),
        "top15": ",".join(top_tools),
        "prompt": case["prompt"],
        "reply": res.get("reply", "").strip(),
    }


async def run_e2e(cases: Sequence[Dict[str, Any]], same_session: bool = False, limit: int = 0) -> int:
    import websockets

    selected_cases = list(cases[:limit]) if limit > 0 else list(cases)
    log_path = _latest_log_file()
    rows = []
    print(f"\n=== GENERALIZATION E2E | {len(selected_cases)} câu | log={log_path} ===")

    if same_session:
        dev_id = f"gen-same-{uuid.uuid4().hex[:8]}"
        async with websockets.connect(WS_BASE, max_size=10 * 1024 * 1024) as ws:
            await ws.send(json.dumps({"type": "hello", "device_id": dev_id, "force_new": True}))
            _ = await asyncio.wait_for(ws.recv(), timeout=15)
            for idx, case in enumerate(selected_cases, 1):
                row = await _e2e_one(case, log_path, ws=ws)
                rows.append(row)
                print(f"[{idx:03d}/{len(selected_cases)}] {row['err_type']:<15} | {row['latency_ms']:7.1f}ms | {case['prompt']}")
                await asyncio.sleep(0.3)
    else:
        for idx, case in enumerate(selected_cases, 1):
            row = await _e2e_one(case, log_path)
            rows.append(row)
            print(f"[{idx:03d}/{len(selected_cases)}] {row['err_type']:<15} | {row['latency_ms']:7.1f}ms | {case['prompt']}")
            await asyncio.sleep(0.3)

    positive = [row for row in rows if row["expected"] != "(no_tool)"]
    negative = [row for row in rows if row["expected"] == "(no_tool)"]
    multi_rows = [row for row in rows if row["group"] == "multi_tool"]
    pass_cnt = sum(1 for row in rows if row["status"] == "PASS")
    pos_pass = sum(1 for row in positive if row["status"] == "PASS")
    neg_pass = sum(1 for row in negative if row["status"] == "PASS")
    multi_pass = sum(1 for row in multi_rows if row["status"] == "PASS")
    recall_cnt = sum(1 for row in positive if row["recall_15"])
    filter_miss = sum(1 for row in positive if row["err_type"] == "FILTER_MISS")
    confusion = sum(1 for row in positive if row["err_type"] == "TOOL_CONFUSION")
    avg_lat = sum(row["latency_ms"] for row in rows) / max(1, len(rows))

    print("\n=== TỔNG KẾT GENERALIZATION E2E ===")
    if positive:
        print(f"Recall@15:             {recall_cnt}/{len(positive)} ({recall_cnt * 100 / len(positive):.1f}%)")
    print(f"Tool Accuracy:         {pos_pass}/{len(positive)} ({pos_pass * 100 / max(1, len(positive)):.1f}%)")
    print(
        f"Multi-tool Accuracy:   {multi_pass}/{len(multi_rows)} "
        f"({multi_pass * 100 / max(1, len(multi_rows)):.1f}%)"
    )
    print(f"No-tool Accuracy:      {neg_pass}/{len(negative)} ({neg_pass * 100 / max(1, len(negative)):.1f}%)")
    print(f"Tổng PASS:             {pass_cnt}/{len(rows)} ({pass_cnt * 100 / max(1, len(rows)):.1f}%)")
    print(f"FILTER_MISS:           {filter_miss}")
    print(f"TOOL_CONFUSION:        {confusion}")
    print(f"Avg Latency:           {avg_lat:.1f} ms")

    out_csv = ROOT / "logs" / f"bench_generalization_e2e_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    out_csv.parent.mkdir(exist_ok=True)
    if rows:
        with out_csv.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        print(f"CSV: {out_csv}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Sinh và chạy bộ test ngẫu nhiên chống overfit")
    parser.add_argument("--seed", type=int, default=2026, help="Seed ngẫu nhiên để tái lập")
    parser.add_argument("--cases-per-tool", type=int, default=3, help="Số câu ngẫu nhiên cho mỗi tool")
    parser.add_argument("--mode", choices=["retrieval", "e2e"], default="retrieval")
    parser.add_argument("--backend", choices=["auto", "bm25"], default="auto")
    parser.add_argument("--same-session", action="store_true", help="E2E: chạy chung một session")
    parser.add_argument("--limit", type=int, default=0, help="E2E: giới hạn số câu chạy")
    parser.add_argument("--no-negative", action="store_true", help="Không sinh câu chat không gọi tool")
    args = parser.parse_args()

    cases = generate_cases(
        seed=args.seed,
        cases_per_tool=args.cases_per_tool,
        include_negative=not args.no_negative,
    )
    print(f"Seed={args.seed} | tools={len(TOOL_TEMPLATES)} | cases={len(cases)} | mode={args.mode}")
    if args.mode == "retrieval":
        return run_retrieval(cases, backend=args.backend)
    return asyncio.run(run_e2e(cases, same_session=args.same_session, limit=args.limit))


if __name__ == "__main__":
    raise SystemExit(main())
