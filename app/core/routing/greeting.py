"""Greeting module — configurable assistant name and time-aware responses."""

import random
import re
from datetime import datetime

SIMPLE_REPLIES = [
    "Chào bạn!",
    "Ơ, chào bạn!",
    "Chào nhé!",
    "Hế lô, chào bạn!",
    "Chào bạn, mình nghe nè!",
]

WARM_REPLIES = [
    "Chào bạn! Hôm nay thế nào?",
    "Chào nhé, có gì vui không bạn?",
    "Chào bạn, bạn tới rồi, cần gì cứ nói nha!",
]

TIME_AWARE = {
    "morning": ["Chào buổi sáng! Hôm nay bạn dậy sớm ghê.", "Chào buổi sáng, ngày mới tốt lành nhé!"],
    "noon": ["Chào buổi trưa! Ăn cơm chưa bạn?", "Chào bạn, trưa rồi, nhớ ăn uống đầy đủ nha."],
    "afternoon": ["Chào buổi chiều! Chiều nay thế nào?", "Chào buổi chiều nhé, công việc ổn không bạn?"],
    "evening": ["Chào buổi tối! Hôm nay có gì vui không?", "Chào buổi tối nhé, thư giãn chút đi bạn."],
    "night": ["Chào bạn, khuya rồi đó, chưa ngủ sao?", "Chào bạn, đêm rồi nhớ nghỉ sớm nha."],
}

EXPLICIT_TIME = {
    "sáng": "morning", "sáng sớm": "morning", "trưa": "noon",
    "chiều": "afternoon", "tối": "evening", "đêm": "night", "khuya": "night",
}

_BASE_GREETING = r"(?:xin\s+chào|chào|hello|hi|hey|hế\s+lô|hê\s+lô|alo)"


def _assistant_name(assistant_name: str | None = None) -> str:
    if assistant_name and assistant_name.strip():
        return assistant_name.strip()
    try:
        from app.config import config
        return config.assistant_name
    except (ImportError, AttributeError):
        return "trợ lý"


def _signature_replies(name: str) -> list[str]:
    return [
        f"Chào bạn, {name} đã sẵn sàng.",
        f"Chào bạn, {name} đang nghe đây. Bạn cần gì cứ nói nhé.",
        f"Chào bạn, mình là {name}. Rất vui được đồng hành cùng bạn.",
        f"Chào bạn, {name} đây ạ.",
    ]


def _intro_replies(name: str) -> list[str]:
    return [
        f"Chào bạn, mình là {name} đây! Bạn cần gì cứ gọi mình nhé.",
        f"Chào bạn! Mình là {name}. Rất vui được gặp bạn.",
        f"Chào bạn! {name} đây. Hôm nay bạn thế nào?",
    ]


def is_greeting(user_text: str, assistant_name: str | None = None) -> bool:
    text = re.sub(r"\s+", " ", (user_text or "").strip().lower())
    words = text.strip(" .!?").split()
    if not words:
        return False
    name = re.escape(_assistant_name(assistant_name).lower())
    if not re.fullmatch(
        rf"{_BASE_GREETING}(?:\s+(?:{name}|bạn|em|anh|chị))?[.!?]*",
        text,
        re.IGNORECASE,
    ):
        return False
    max_words = 3
    if name and re.search(rf"\s+{name}[.!?]*$", text, re.IGNORECASE):
        max_words = len(_assistant_name(assistant_name).split()) + 2
    return len(words) <= max_words


def _get_time_slot() -> str:
    hour = datetime.now().hour
    if 5 <= hour < 11:
        return "morning"
    if 11 <= hour < 13:
        return "noon"
    if 13 <= hour < 18:
        return "afternoon"
    if 18 <= hour < 22:
        return "evening"
    return "night"


def build_greeting(
    user_text: str,
    time_aware: bool = True,
    assistant_name: str | None = None,
) -> str:
    """Generate a natural greeting using the configured assistant name."""
    name = _assistant_name(assistant_name)
    query = (user_text or "").lower().strip()
    name_pattern = re.escape(name.lower())
    intro_triggers = re.compile(
        rf"\b(?:chào\s+{name_pattern}|{name_pattern}\s+ơi|"
        rf"hey\s+{name_pattern}|hế\s+lô\s+{name_pattern})\b",
        re.IGNORECASE,
    )
    signature_replies = _signature_replies(name)

    if intro_triggers.search(query):
        return random.choice(signature_replies + _intro_replies(name))

    for keyword, slot in EXPLICIT_TIME.items():
        if keyword in query:
            return random.choice(TIME_AWARE[slot])

    if random.random() < 0.2:
        return random.choice(signature_replies)
    if time_aware and random.random() < 0.6:
        return random.choice(TIME_AWARE[_get_time_slot()])
    return random.choice(SIMPLE_REPLIES + WARM_REPLIES)
