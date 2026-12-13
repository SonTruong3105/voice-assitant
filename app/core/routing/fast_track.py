"""Fast track v4 — chỉ giữ tiện ích thuần server/realtime, gỡ toàn bộ điều khiển thiết bị cứng."""
from __future__ import annotations

from datetime import date as _date, datetime as _dt, timedelta
import re
from typing import Any, Callable, Optional

from app.core.providers.tools import builtin as tools
from app.core.routing.greeting import build_greeting, is_greeting

FAREWELL_RE = re.compile(
    r"^\s*(?:(?:tạm\s+biệt|chào\s+nhé|hẹn\s+gặp\s+lại|ngủ\s+ngon|"
    r"goodbye|bye)(?:\s+(?:bạn|nhé|nha|em))*[.!\s]*)$",
    re.IGNORECASE,
)

def is_farewell(text: str) -> bool:
    return bool(FAREWELL_RE.fullmatch(text or ""))


WEEKDAYS_VI = [
    "Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm",
    "Thứ Sáu", "Thứ Bảy", "Chủ Nhật",
]

MATH_PREFIX_RE = re.compile(
    r"^(?:tính|giải|tính\s+toán|tính\s+giúp|tính\s+hộ|"
    r"giải\s+giúp|giải\s+hộ|bằng|kết\s+quả\s+của|"
    r"cho\s+(?:tôi|mình)\s+biết|hãy\s+tính)\s+",
    re.IGNORECASE,
)
MATH_EXPR_RE = re.compile(r"^[\d\.\+\-\*/%\^\(\)\s]+$")
MATH_WORD_EXPR_RE = re.compile(
    r"^(?:(?:không|một|hai|ba|bốn|năm|sáu|bảy|tám|chín|mười|\d+(?:[.,]\d+)?)"
    r"|cộng|trừ|nhân|chia|mũ|phẩy|x|×|÷|[()+\-*/%^.,\s])+$",
    re.IGNORECASE,
)
WORD_TO_NUM = {
    "không": "0", "một": "1", "hai": "2", "ba": "3",
    "bốn": "4", "năm": "5", "sáu": "6", "bảy": "7",
    "tám": "8", "chín": "9", "mười": "10",
}
MATH_KEYWORD_RE = re.compile(r"\b(cộng|trừ|nhân|chia|mũ|phẩy)\b", re.IGNORECASE)

TIME_RE = re.compile(
    r"^(?:bây\s+giờ\s+(?:là\s+)?mấy\s+giờ|mấy\s+giờ(?:\s+rồi)?|giờ\s+rồi)\??$",
    re.IGNORECASE,
)
WEEKDAY_RE = re.compile(
    r"^(hôm\s+nay|ngày\s+mai|ngày\s+kia|hôm\s+qua)\s+(?:là\s+)?thứ\s+mấy\??$",
    re.IGNORECASE,
)
DAY_RE = re.compile(
    r"^(hôm\s+nay|ngày\s+mai)\s+(?:là\s+)?ngày\s+(?:mấy|bao\s+nhiêu)\??$",
    re.IGNORECASE,
)

def _norm(text: str) -> str:
    t = text.strip().lower()
    t = re.sub(r"[.!?,;:…]+", "", t)
    t = re.sub(r"\s+", " ", t)
    return t


def _normalize_math(text: str) -> str:
    t = text.lower()
    for word, num in sorted(WORD_TO_NUM.items(), key=lambda x: -len(x[0])):
        t = re.sub(rf"\b{re.escape(word)}\b", num, t)
    t = re.sub(r"\bphẩy\b", ".", t)
    t = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", t)
    t = re.sub(r"(\d+),(\d+)", r"\1.\2", t)
    t = re.sub(r"\bcộng\b", "+", t)
    t = re.sub(r"\btrừ\b", "-", t)
    t = re.sub(r"\bnhân\b", "*", t)
    t = re.sub(r"\bchia\b", "/", t)
    t = re.sub(r"\bmũ\b", "**", t)
    t = re.sub(r"\b(?:bằng\s+bao\s+nhiêu|bằng)\b", "", t)
    t = re.sub(r"[x×]", "*", t)
    t = re.sub(r"÷", "/", t)
    t = re.sub(r"[^\d\+\-\*/\.\(\)\s]", "", t)
    return t.strip()


def _try_math(q_norm: str) -> Optional[str]:
    stripped = MATH_PREFIX_RE.sub("", q_norm).strip()
    if MATH_EXPR_RE.match(stripped):
        return re.sub(r"\s+", "", stripped)
    if MATH_KEYWORD_RE.search(q_norm):
        normalized = _normalize_math(q_norm)
        if normalized and MATH_EXPR_RE.match(normalized):
            return re.sub(r"\s+", "", normalized)
    return None


async def process_fast_track(
    user_text: str,
    quick_response_func: Callable,
    log: Any,
) -> Any:
    assistant_name = "trợ lý"
    try:
        from app.config import config
        if not config._get("pipeline", "fast_track_enabled", default=True):
            return None
        assistant_name = config.assistant_name
    except Exception:
        pass

    _q_norm = _norm(user_text)

    # 1. GREETING (0ms, time-aware), restricted to short social greetings.
    if is_greeting(user_text, assistant_name):
        try:
            reply = build_greeting(
                user_text, time_aware=True, assistant_name=assistant_name,
            )
        except Exception as e:
            log.warning(f"Greeting fallback: {e}")
            reply = "Chào bạn!"
        await quick_response_func(user_text, reply)
        return reply

    # 3. MATH
    math_input = MATH_PREFIX_RE.sub("", _q_norm).strip()
    math_candidate = (
        bool(MATH_EXPR_RE.fullmatch(math_input))
        or bool(MATH_WORD_EXPR_RE.fullmatch(math_input))
    )
    expr = _try_math(_q_norm) if math_candidate else None
    if expr:
        try:
            result = await tools._tool_calculate(expr)
            await quick_response_func(user_text, result)
            return result
        except Exception as e:
            log.warning(f"Math fast-track lỗi: {e}")

    # 4. TIME / WEEKDAY / DAY
    if TIME_RE.fullmatch(_q_norm):
        now = _dt.now()
        reply = f"Bây giờ là {now.hour} giờ {now.minute} phút."
        await quick_response_func(user_text, reply)
        return reply

    m_wk = WEEKDAY_RE.fullmatch(_q_norm)
    if m_wk:
        offset = 1 if "ngày mai" in m_wk.group(1) else (-1 if "hôm qua" in m_wk.group(1) else 0)
        day = _dt.now() + timedelta(days=offset)
        reply = f"{WEEKDAYS_VI[day.weekday()]}."
        await quick_response_func(user_text, reply)
        return reply

    m_day = DAY_RE.fullmatch(_q_norm)
    if m_day:
        offset = 1 if "ngày mai" in m_day.group(1) else 0
        day = _dt.now() + timedelta(days=offset)
        prefix = "Ngày mai" if offset == 1 else "Hôm nay"
        reply = f"{prefix} là ngày {day.day} tháng {day.month} năm {day.year}."
        await quick_response_func(user_text, reply)
        return reply

    return None
