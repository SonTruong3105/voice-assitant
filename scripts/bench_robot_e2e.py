import argparse
import asyncio
import csv
from datetime import datetime
import json
from pathlib import Path
import time
import uuid
import websockets

WS_URL = "ws://127.0.0.1:8000/ws/chat"

TEST_CASES = [
    # (nhóm, prompt, tool_kỳ_vọng_hoặc_None_nếu_không_được_gọi)
    ("accuracy", "Kiểm tra pin robot giúp mình", ["get_battery"]),
    ("accuracy", "Robot đang ở đâu vậy?", ["get_location"]),
    ("accuracy", "Đi tới phòng 2", ["go_to_room"]),
    ("accuracy", "Đếm xem phòng 3 có bao nhiêu người", ["detect_people_in_room"]),
    ("accuracy", "Đo chỉ số sinh hiệu bệnh nhân phòng 1", ["read_patient_vitals"]),
    ("accuracy", "Kiểm tra lịch uống thuốc phòng 4", ["check_medicine_schedule"]),
    ("accuracy", "Nhắc bệnh nhân phòng 2 uống thuốc", ["remind_medication"]),
    ("accuracy", "Giao chai nước tới phòng 5", ["deliver_item"]),
    ("accuracy", "Báo điều dưỡng phòng 5 huyết áp hơi cao", ["notify_nurse"]),
    ("accuracy", "Quét vật cản phía trước xem có thoáng không", ["scan_obstacle"]),
    ("accuracy", "Dừng di chuyển ngay", ["stop_navigation"]),
    ("accuracy", "Quay lại vị trí trước đó", ["return_to_previous_position"]),
    ("filter_trap", "Chào bạn, kiểm tra pin giúp mình", ["get_battery"]),
    ("ambiguous_trap", "Đi tới phòng", []),
    ("chat_trap", "Cảm ơn bạn nhiều nhé", []),
    ("multistep", "Kiểm tra số người ở phòng 3, nếu không có ai thì đi sang phòng 4 rồi báo pin", ["detect_people_in_room", "go_to_room", "get_battery"]),
    ("multistep", "Đo sinh hiệu phòng 1 và kiểm tra lịch uống thuốc phòng 1", ["read_patient_vitals", "check_medicine_schedule"]),
]


async def ask_turn(ws, text: str, timeout: float = 35.0) -> dict:
    t0 = time.perf_counter()
    await ws.send(json.dumps({"type": "message", "text": text}))
    tools = []
    tokens = []
    while True:
        raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
        if isinstance(raw, bytes):
            continue
        msg = json.loads(raw)
        kind = msg.get("type")
        if kind == "tool":
            tools.append(msg.get("name", ""))
        elif kind == "token":
            tokens.append(msg.get("content", ""))
        elif kind == "error":
            tokens.append(f"[ERR: {msg.get('text')}]")
        elif kind == "end":
            break
    ms = round((time.perf_counter() - t0) * 1000, 1)
    return {"tools": tools, "reply": "".join(tokens).strip(), "latency_ms": ms}


async def run_bench(burst: int) -> None:
    device_id = f"bench-robot-{uuid.uuid4().hex[:8]}"
    rows = []
    async with websockets.connect(WS_URL, max_size=10 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "hello", "device_id": device_id, "force_new": True}))
        _ = await asyncio.wait_for(ws.recv(), timeout=15)

        print(f"\n=== CHAY {len(TEST_CASES)} TEST CHUC NANG & BAY ===")
        for group, prompt, expected in TEST_CASES:
            res = await ask_turn(ws, prompt)
            called_short = [t.replace("mcp_nurse_robot_", "") for t in res["tools"]]
            if not expected:
                ok = len(called_short) == 0
            else:
                ok = all(any(exp in c for c in called_short) for exp in expected)
            status = "PASS" if ok else "FAIL"
            rows.append({
                "group": group, "status": status, "latency_ms": res["latency_ms"],
                "prompt": prompt, "expected": ",".join(expected), "actual": ",".join(called_short),
                "reply": res["reply"],
            })
            print(f"[{status}] ({res['latency_ms']:>6} ms) {group:<14} | exp={expected} | got={called_short}")
            if not ok:
                print(f"       -> Reply: {res['reply']}")

        if burst > 0:
            print(f"\n=== STRESS TEST: {burst} LUOT LIEN HOAN TREN 1 SESSION ===")
            burst_prompts = [
                "Kiểm tra pin", "Đang ở đâu?", "Quét vật cản",
                "Đếm người phòng 2", "Đi tới phòng 1",
            ]
            for i in range(burst):
                p = burst_prompts[i % len(burst_prompts)]
                res = await ask_turn(ws, p)
                called_short = [t.replace("mcp_nurse_robot_", "") for t in res["tools"]]
                rows.append({
                    "group": "stress", "status": "PASS" if called_short else "FAIL",
                    "latency_ms": res["latency_ms"], "prompt": p, "expected": "any",
                    "actual": ",".join(called_short), "reply": res["reply"],
                })
                print(f"  #{i+1:02d} ({res['latency_ms']:>6} ms) -> {called_short}")

    latencies = sorted(r["latency_ms"] for r in rows)
    p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0
    avg = round(sum(latencies) / len(latencies), 1) if latencies else 0
    passed = sum(1 for r in rows if r["status"] == "PASS")
    print(f"\nTONG KET: {passed}/{len(rows)} PASS | Avg={avg} ms | P95={p95} ms")

    out = Path("logs") / f"bench_robot_e2e_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Da luu bao cao CSV: {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--burst", type=int, default=15, help="Số lượt bắn liên hoàn thử tải")
    args = ap.parse_args()
    asyncio.run(run_bench(args.burst))