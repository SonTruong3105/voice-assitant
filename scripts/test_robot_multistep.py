import json
import time
import httpx

OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen3.5-4b-ud-q4"

SYSTEM_PROMPT = """Bạn là Robot Y tá, trợ lý điều dưỡng tiếng Việt.
Nguyên tắc thực thi nhiều bước:
- Với yêu cầu gồm nhiều hành động liên tiếp hoặc có điều kiện ("nếu... thì..."), hãy thực hiện TỪNG BƯỚC bằng cách gọi tool, đọc kết quả trả về rồi mới quyết định bước tiếp theo.
- Nếu cần quay lại vị trí ban đầu sau khi đi kiểm tra, hãy kiểm tra/lưu vị trí hiện tại trước khi rời đi (hoặc dùng return_to_previous_position).
- Chỉ trả lời kết thúc khi đã hoàn tất mọi bước và chỉ báo đúng số liệu từ tool trả về."""

TOOLS = [
    {"type": "function", "function": {"name": "get_current_pose", "description": "Đọc tọa độ hiện tại của robot.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "save_location", "description": "Lưu vị trí hiện tại với tên gọi.", "parameters": {"type": "object", "properties": {"location_name": {"type": "string"}}, "required": ["location_name"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "navigate_to_room", "description": "Di chuyển robot đến phòng hoặc địa điểm (vd: '3', '4', '203', 'kho').", "parameters": {"type": "object", "properties": {"room_id": {"type": "string"}}, "required": ["room_id"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "return_to_previous_position", "description": "Quay về vị trí ban đầu/trước đó.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "detect_person", "description": "Kiểm tra và đếm số người trong phòng/vùng quan sát hiện tại.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_battery_status", "description": "Kiểm tra phần trăm pin hiện tại.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_task_status", "description": "Kiểm tra nhiệm vụ hiện tại.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "get_robot_status", "description": "Kiểm tra tổng hợp trạng thái pin, định vị, camera.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
]


class MockRobotEnv:
    def __init__(self, room3_people: int = 0):
        self.pose = "(1.2, 3.5, 0.0)"
        self.location = "start_point"
        self.prev_location = "start_point"
        self.battery = 78
        self.room3_people = room3_people

    def execute(self, name: str, args: dict) -> str:
        if name == "get_current_pose":
            return json.dumps({"ok": True, "location": self.location, "pose": self.pose}, ensure_ascii=False)
        if name == "save_location":
            return json.dumps({"ok": True, "saved": args.get("location_name", "start"), "pose": self.pose}, ensure_ascii=False)
        if name == "navigate_to_room":
            self.prev_location = self.location
            self.location = f"room_{args.get('room_id', '?')}"
            return json.dumps({"ok": True, "status": "SUCCEEDED", "arrived_at": self.location}, ensure_ascii=False)
        if name == "return_to_previous_position":
            self.location = "start_point"
            return json.dumps({"ok": True, "status": "SUCCEEDED", "arrived_at": self.location}, ensure_ascii=False)
        if name == "detect_person":
            count = self.room3_people if "3" in self.location else 1
            return json.dumps({"ok": True, "location": self.location, "people_count": count}, ensure_ascii=False)
        if name == "get_battery_status":
            return json.dumps({"ok": True, "battery_percent": self.battery, "charging": False}, ensure_ascii=False)
        if name == "get_task_status":
            return json.dumps({"ok": True, "active_task": "Không có nhiệm vụ đang chạy"}, ensure_ascii=False)
        if name == "get_robot_status":
            return json.dumps({"ok": True, "battery_percent": self.battery, "nav": "READY", "camera": "READY"}, ensure_ascii=False)
        return json.dumps({"ok": False, "error": f"Unknown tool {name}"})


def run_scenario(title: str, prompt: str, room3_people: int = 0, max_steps: int = 8):
    print(f"\n{'='*65}\n{title}\nUser: {prompt} (mock room_3={room3_people} nguoi)\n{'='*65}")
    env = MockRobotEnv(room3_people=room3_people)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    t_start = time.perf_counter()

    with httpx.Client(timeout=30.0) as client:
        for step in range(1, max_steps + 1):
            t0 = time.perf_counter()
            resp = client.post(
                OLLAMA_URL,
                json={
                    "model": MODEL,
                    "messages": messages,
                    "tools": TOOLS,
                    "stream": False,
                    "think": False,
                    "keep_alive": -1,
                    "options": {"temperature": 0.05, "num_ctx": 4096, "num_predict": 200},
                },
            )
            resp.raise_for_status()
            ms = round((time.perf_counter() - t0) * 1000, 1)
            msg = resp.json()["message"]
            messages.append(msg)

            tcalls = msg.get("tool_calls") or []
            if not tcalls:
                total_ms = round((time.perf_counter() - t_start) * 1000, 1)
                print(f"[Step {step} | {ms} ms] Robot tra loi: {msg.get('content', '').strip()}")
                print(f"--> Tong thoi gian: {total_ms} ms | Vi tri cuoi: {env.location}")
                return

            for tc in tcalls:
                fn = tc["function"]["name"]
                args = tc["function"].get("arguments", {})
                out = env.execute(fn, args)
                print(f"[Step {step} | {ms} ms] Call: {fn}({args}) -> {out}")
                messages.append({"role": "tool", "content": out})

    print("--> Dung vi vuot qua max_steps!")


if __name__ == "__main__":
    run_scenario(
        "1. Thu thap nhieu thong tin",
        "Pin còn bao nhiêu, hiện đang ở đâu và có nhiệm vụ gì?",
    )
    run_scenario(
        "2. Chuoi hanh dong (anh 1)",
        "Em kiểm tra xem phòng số ba có người không, rồi quay về báo cho anh biết pin của em còn bao nhiêu nhé.",
        room3_people=2,
    )
    run_scenario(
        "3A. Dieu kien (phong 3 KHONG co nguoi -> phai qua phong 4)",
        "Qua phòng số ba kiểm tra, nếu không có người thì đi tiếp qua phòng số bốn nhé.",
        room3_people=0,
    )
    run_scenario(
        "3B. Dieu kien (phong 3 CO nguoi -> KHONG qua phong 4)",
        "Qua phòng số ba kiểm tra, nếu không có người thì đi tiếp qua phòng số bốn nhé.",
        room3_people=2,
    )