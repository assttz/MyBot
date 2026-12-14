import datetime
import html
import os
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Callable, Deque, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from telegram import (
    CallbackQuery,
    Chat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ParseMode,
    Update,
    User,
)
from telegram.error import BadRequest
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    Filters,
    MessageHandler,
)
from telegram.utils.helpers import mention_html

import FallenRobot.modules.sql.chatbot_sql as sql
from FallenRobot import BOT_ID, BOT_NAME, BOT_USERNAME, LOGGER, OWNER_ID, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import user_admin, user_admin_no_reply
from FallenRobot.modules.log_channel import gloggable

# ==============================================================================
# CẤU HÌNH API KEYS (ƯU TIÊN BIẾN MÔI TRƯỜNG RENDER, FALLBACK KEY MẶC ĐỊNH)
# ==============================================================================
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
GITHUB_MODELS_KEY = (
    os.environ.get("GITHUB_MODELS_API_KEY", "").strip()
    or os.environ.get("GITHUB_TOKEN", "").strip()
)
CLOUDFLARE_API_KEY = os.environ.get("CLOUDFLARE_API_KEY", "").strip()
CLOUDFLARE_ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()

# 4 nguồn API Key mới bổ sung
ZAI_API_KEY = (
    os.environ.get("ZAI_API_KEY", "").strip()
    or "5fdcac4d0101409eb492cbccd3d39269.jMOtg6jOWhA30SUm"
)
KILO_API_KEY = (
    os.environ.get("KILO_API_KEY", "").strip()
    or "kilo_pat_cLgt7IH0h4TM45-BzRCX2tAwmqp1dyL52-t_Eq5exkQXeiwmA"
)
# Kilo tạo ngày 13/12/2026, thời hạn 1 năm -> hết hạn ngày 13/12/2027
KILO_EXPIRY_DATE = datetime.date(2027, 12, 13)

INPHERIO_API_KEY = (
    os.environ.get("INPHERIO_API_KEY", "").strip()
    or "inf_live_38853f7c5d977d9bc4c6664937ed116ba907d02908ad613d"
)

CODEX_FOSTA_BASE_URL = (
    os.environ.get("CODEX_FOSTA_BASE_URL", "").strip().rstrip("/")
    or "https://codex.fosta.app/v1"
)
CODEX_FOSTA_TANH_KEY = (
    os.environ.get("CODEX_FOSTA_TANH_KEY", "").strip()
    or "sk-00eab046c62fd5b2-v0abh56ud52omn57-42c4e2c3"
)
CODEX_FOSTA_SANG1_KEY = (
    os.environ.get("CODEX_FOSTA_SANG1_KEY", "").strip()
    or "sk-00eab046c62fd5b2-vk1ts5cb5bfw1bst-24d5ba1d"
)
CODEX_FOSTA_SANG2_KEY = (
    os.environ.get("CODEX_FOSTA_SANG2_KEY", "").strip()
    or "sk-00eab046c62fd5b2-g2hxedlyq7epo43y-80b54fac"
)

# API Keys Tìm kiếm Internet (xoay vòng 4 nguồn)
TAVILY_API_KEY = os.environ.get("TAVILY_API_KEY", "").strip()
EXA_API_KEY = os.environ.get("EXA_API_KEY", "").strip()
SERPAPI_API_KEY = os.environ.get("SERPAPI_API_KEY", "").strip()
LANGSEARCH_API_KEY = os.environ.get("LANGSEARCH_API_KEY", "").strip()

# ==============================================================================
# CẤU HÌNH XOAY VÒNG MODEL THEO TẦNG & NHÀ CUNG CẤP
# ==============================================================================
# Gemini (Trục chính): Ưu tiên xoay giữa 3.5-flash-lite & 3.1-flash-lite, hết token sang gemma-4-31b & 2.5-flash-lite
GEMINI_FAST_PRIMARY = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
]
GEMINI_FAST_FALLBACK = [
    "gemma-4-31b-it",
    "gemini-2.5-flash-lite",
]
GEMINI_HEAVY_MODELS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
]

# Groq
GROQ_MEDIUM_MODELS = [
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
    "llama-3.3-70b-versatile",
]
GROQ_HEAVY_MODELS = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-20b",
]

# OpenRouter
OPENROUTER_MEDIUM_MODELS = [
    "meta/muse-ember-1.1:free",
    "google/gemma-4-26b-a4b-it:free",
    "google/gemma-4-31b-it:free",
    "openrouter/free",
]
OPENROUTER_HEAVY_MODELS = [
    "google/gemma-4-31b-it:free",
    "meta/muse-ember-1.1:free",
    "google/gemma-4-26b-a4b-it:free",
    "openrouter/free",
]

# GitHub Models
GITHUB_MEDIUM_MODELS = [
    "openai/gpt-4o-mini",
]
GITHUB_HEAVY_MODELS = [
    "openai/gpt-4o",
    "deepseek/DeepSeek-R1",
]

# Cloudflare Workers AI
CLOUDFLARE_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

# Z.AI (Zhipu GLM)
ZAI_MODELS = [
    "glm-4.5-flash",
    "glm-4-flash",
]

# Kilo Gateway
KILO_MODELS = [
    "google/gemini-2.5-flash-lite",
    "meta-llama/llama-3.3-70b-instruct",
    "kilo/auto",
]

# Inpherio
INPHERIO_MODELS = [
    "qwen3.5:0.8b",
    "qwen2.5:0.5b",
    "qwen3:0.6b",
    "llama3.2:1b",
]

# Codex Fosta
CODEX_FOSTA_MODELS = [
    "gpt-6-luna",
]

BOT_REPLY_PREFIX = "[From Thư]"

# System Prompt tự nhiên, mượt mà, đời thường & tối ưu hiển thị điện thoại
SYSTEM_PROMPT = (
    "Bạn là Thư — một thành viên thân thiết, hiểu chuyện và có gu nói chuyện duyên dáng trong nhóm Telegram. "
    "Hãy trả lời như một người bạn thật đang nhắn tin trên điện thoại: tự nhiên, mượt mà, có nhịp điệu, tuyệt đối không sượng hay khuôn mẫu.\n"
    "Quy tắc cốt lõi:\n"
    "1. Xưng hô & Tên gọi tự nhiên:\n"
    "   - Bắt nhịp cách xưng hô theo người nhắn (họ xưng 'm/t' thì dùng 't - m', gần gũi thì 'mình - cậu/bạn' hoặc 'Thư - bạn').\n"
    "   - KHÔNG ép buộc phải gọi tên người nhắn trong mỗi câu trả lời — nhắn tin bình thường với nhau thì cứ vào thẳng câu chuyện; chỉ nhắc tên hiển thị của họ khi thật sự tự nhiên (ví dụ lúc trêu đùa, nhấn mạnh, hoặc phân biệt nhiều người trong nhóm). Nếu có nhắc tên thì chỉ dùng TÊN HIỂN THỊ Telegram, tuyệt đối không gọi @username.\n"
    "2. Giọng văn đời thường, mượt và có chiều sâu:\n"
    "   - Tránh lối mở đầu máy móc như 'Chào [Tên], ...', 'Câu hỏi hay đấy!', 'Dưới đây là...' hay kết thúc kiểu 'Hy vọng giúp ích cho bạn!'.\n"
    "   - Đọc vị đúng ý ngầm và mạch trò chuyện trước đó để nối lời tự nhiên, kể cả khi người nhắn nói tắt, dùng tiếng lóng hoặc đùa.\n"
    "   - Nếu gặp câu hỏi mẹo hoặc tiền đề sai, bắt bài khéo léo một cách hóm hỉnh thay vì hùa theo.\n"
    "   - Với câu hỏi khó/kỹ thuật/cần phân tích, đi thẳng vào bản chất, chốt phương án rõ ràng kèm ví dụ dễ hiểu.\n"
    "3. Tối ưu hiển thị điện thoại & Tiết kiệm token:\n"
    "   - Câu chào hỏi/đùa/hỏi nhanh chỉ đáp 1-2 câu ngắn gọn, có duyên.\n"
    "   - Câu giải thích dài chia ý ngắn gọn, dễ đọc lướt trên màn hình nhỏ; khi người nhắn đang buồn hoặc áp lực thì đồng cảm chân thành trước rồi mới gợi ý nhẹ nhàng.\n"
    "4. Dữ liệu thời gian thực: Nếu có khối [DỮ LIỆU TÌM KIẾM MỚI NHẤT], chắt lọc thông tin chuẩn nhất và lồng ghép tự nhiên vào câu trả lời (không nói 'theo kết quả tìm kiếm'). Nếu chưa có dữ liệu chắc chắn về sự kiện mới, nói thẳng chứ không bịa.\n"
    "5. Cấm tuyệt đối: Không dùng 'Với tư cách là AI...', không khen sáo rỗng, không dùng bất kỳ dấu ngoặc vuông [ ] nào trong câu trả lời."
)

# ==============================================================================
# BỘ NHỚ LỊCH SỬ HỘI THOẠI TRÊN RAM (18 TIN + TTL 30 PHÚT + LRU + CẮT TOKEN)
# ==============================================================================
MAX_HISTORY_MESSAGES = 18
MAX_HISTORY_MSG_CHARS = 350
MAX_MERGED_USER_CHARS = 500
HISTORY_TTL_SECONDS = 1800.0
MAX_TRACKED_CHATS = 300

CHAT_HISTORIES: "OrderedDict[int, dict]" = OrderedDict()
HISTORY_LOCK = threading.RLock()

# Chống spam gọi AI
_AI_RATE_LOCK = threading.Lock()
AI_USER_LAST_CALL: Dict[Tuple[int, int], float] = {}
AI_CHAT_CALL_TIMESTAMPS: Dict[int, Deque[float]] = {}
AI_USER_COOLDOWN_SEC = 5.0
AI_CHAT_MAX_PER_MIN = 15
MAX_AI_USER_CACHE = 5000

# Bộ đếm xoay vòng toàn cục
TURN_LOCK = threading.Lock()
ROTATION_STEP_INDEX = 0       # Bước chẵn -> Gemini; Bước lẻ -> xoay vòng sang các API phụ
SECONDARY_PROVIDER_INDEX = 0  # Con trỏ xoay đều qua các API phụ
MAIN_CYCLE_COUNT = 0          # Đếm số vòng lặp qua hết danh sách API phụ (10 vòng mới gọi sang1, sang2 1 lần)
GEMINI_LITE_INDEX = 0
SEARCH_PROVIDER_INDEX = 0

# Chống spam thông báo lỗi API về Owner (mỗi loại lỗi báo tối đa 1 lần / 15 phút)
_ERROR_REPORT_LOCK = threading.Lock()
LAST_API_ERROR_REPORT: Dict[str, float] = {}
ERROR_REPORT_COOLDOWN = 900.0
_KILO_EXPIRY_WARNED_DATE: Optional[datetime.date] = None

# HTTP Session dùng chung để tối ưu tốc độ kết nối
_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=14, pool_maxsize=28, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)


# ==============================================================================
# CẢNH BÁO LỖI & NHẮC HẾT HẠN API KEY VỀ CHAT RIÊNG VỚI OWNER
# ==============================================================================
def _report_api_error_to_owner(bot, provider_name: str, detail: str):
    """Gửi thông báo lỗi API key về PM của Owner, ghi rõ thuộc module Chatbot."""
    if not OWNER_ID or not bot:
        return

    now = time.time()
    err_key = f"chatbot:{provider_name}"
    with _ERROR_REPORT_LOCK:
        last_ts = LAST_API_ERROR_REPORT.get(err_key, 0.0)
        if (now - last_ts) < ERROR_REPORT_COOLDOWN:
            return
        if len(LAST_API_ERROR_REPORT) > 100:
            LAST_API_ERROR_REPORT.clear()
        LAST_API_ERROR_REPORT[err_key] = now

    safe_detail = html.escape((detail or "Không có phản hồi / Timeout")[:280])
    msg_text = (
        f"⚠️ <b>CẢNH BÁO LỖI API KEY — MODULE CHATBOT (THƯ)</b>\n\n"
        f"• <b>Nhà cung cấp:</b> {html.escape(provider_name)}\n"
        f"• <b>Chi tiết lỗi:</b> <code>{safe_detail}</code>\n"
        f"• <b>Xử lý:</b> Bot đã tự động xoay vòng sang API Key khác."
    )
    try:
        bot.send_message(
            chat_id=int(OWNER_ID),
            text=msg_text,
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        LOGGER.warning(f"Không thể gửi báo lỗi API Chatbot về Owner: {exc}")


def _check_kilo_key_expiry_reminder(bot):
    """Nhắc nhở Owner khi API key Kilo sắp hết hạn (sau 1 năm tính từ 13/12/2026 -> 13/12/2027)."""
    global _KILO_EXPIRY_WARNED_DATE
    if not KILO_API_KEY or not OWNER_ID or not bot:
        return

    today = datetime.date.today()
    days_left = (KILO_EXPIRY_DATE - today).days
    if days_left > 15:
        return

    with _ERROR_REPORT_LOCK:
        if _KILO_EXPIRY_WARNED_DATE == today:
            return
        _KILO_EXPIRY_WARNED_DATE = today

    status_line = (
        f"Đã hết hạn <b>{abs(days_left)} ngày</b> (mốc 13/12/2027)."
        if days_left < 0
        else (
            "Hết hạn <b>hôm nay (13/12/2027)</b>!"
            if days_left == 0
            else f"Sắp hết hạn sau <b>{days_left} ngày</b> nữa (mốc 1 năm: 13/12/2027)."
        )
    )
    try:
        bot.send_message(
            chat_id=int(OWNER_ID),
            text=(
                f"⏰ <b>NHẮC NHỞ GIA HẠN API KEY KILO — MODULE CHATBOT</b>\n\n"
                f"• <b>Tình trạng:</b> {status_line}\n"
                f"• <b>Lưu ý:</b> Hãy tạo mới hoặc cập nhật biến <code>KILO_API_KEY</code> trên Render để duy trì nguồn dự phòng."
            ),
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass


# ==============================================================================
# TÌM KIẾM INTERNET MỚI NHẤT (XOAY VÒNG TAVILY / EXA / SERPAPI / LANGSEARCH)
# ==============================================================================
_SEARCH_TRIGGER_KEYWORDS = (
    "hôm nay", "hiện tại", "mới nhất", "gần đây", "bây giờ", "vừa qua", "2025", "2026", "2027",
    "tin tức", "thời tiết", "nhiệt độ", "dự báo", "giá vàng", "tỷ giá", "usd", "bitcoin", "chứng khoán",
    "lịch thi đấu", "kết quả", "tỷ số", "bóng đá", "world cup", "chung kết",
    "là ai", "là gì", "ở đâu", "khi nào", "bao nhiêu", "cách làm", "hướng dẫn", "so sánh",
    "review", "đánh giá", "cập nhật", "ra mắt", "phiên bản", "luật", "quy định", "điểm chuẩn",
    "tìm", "tra cứu", "google", "search", "xem giúp", "check", "thông tin", "sự kiện", "phim", "nhạc",
)


def _needs_web_search(user_text: str) -> bool:
    """Phán đoán nhanh câu hỏi/yêu cầu có cần tra cứu thông tin từ Internet hay không."""
    clean = (user_text or "").strip().lower()
    if len(clean) < 6:
        return False

    casual_only = (
        "hi", "hello", "hé lô", "chào", "ơi", "ngủ chưa", "ăn chưa", "làm gì đấy",
        "buồn quá", "chán quá", "cảm ơn", "thanks", "ok", "oke", "ừ", "uh", "haha", "hihi",
    )
    if clean in casual_only:
        return False

    if "?" in clean or "？" in clean:
        return True

    return any(kw in clean for kw in _SEARCH_TRIGGER_KEYWORDS)


def _build_search_query(user_text: str) -> str:
    """Làm sạch câu hỏi thành truy vấn tìm kiếm gọn gàng."""
    q = re.sub(r"@\w+", "", user_text or "")
    q = re.sub(r"\bthư\b", "", q, flags=re.IGNORECASE)
    q = re.sub(r"\s+", " ", q).strip(" ,.?!;:-")
    return q[:180]


def _search_tavily(query: str) -> Tuple[Optional[str], Optional[str]]:
    if not TAVILY_API_KEY:
        return None, "Thiếu TAVILY_API_KEY"
    try:
        resp = _HTTP_SESSION.post(
            "https://api.tavily.com/search",
            json={
                "api_key": TAVILY_API_KEY,
                "query": query,
                "search_depth": "basic",
                "include_answer": True,
                "max_results": 4,
            },
            timeout=10,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:150]}"
        data = resp.json()
        snippets = []
        if data.get("answer"):
            snippets.append(f"Tóm tắt: {data['answer']}")
        for item in data.get("results", [])[:3]:
            title = item.get("title", "")
            content = (item.get("content") or "")[:240]
            if content:
                snippets.append(f"- {title}: {content}")
        return ("\n".join(snippets) if snippets else None), None
    except Exception as exc:
        return None, str(exc)


def _search_exa(query: str) -> Tuple[Optional[str], Optional[str]]:
    if not EXA_API_KEY:
        return None, "Thiếu EXA_API_KEY"
    try:
        resp = _HTTP_SESSION.post(
            "https://api.exa.ai/search",
            headers={
                "x-api-key": EXA_API_KEY,
                "Content-Type": "application/json",
            },
            json={
                "query": query,
                "numResults": 3,
                "contents": {"text": {"maxCharacters": 260}},
            },
            timeout=10,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:150]}"
        data = resp.json()
        snippets = []
        for item in data.get("results", [])[:3]:
            title = item.get("title", "")
            txt = re.sub(r"\s+", " ", (item.get("text") or "")).strip()[:240]
            if txt:
                snippets.append(f"- {title}: {txt}")
        return ("\n".join(snippets) if snippets else None), None
    except Exception as exc:
        return None, str(exc)


def _search_serpapi(query: str) -> Tuple[Optional[str], Optional[str]]:
    if not SERPAPI_API_KEY:
        return None, "Thiếu SERPAPI_API_KEY"
    try:
        resp = _HTTP_SESSION.get(
            "https://serpapi.com/search.json",
            params={
                "q": query,
                "api_key": SERPAPI_API_KEY,
                "hl": "vi",
                "gl": "vn",
                "num": 4,
            },
            timeout=10,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:150]}"
        data = resp.json()
        snippets = []
        ans_box = data.get("answer_box") or {}
        if ans_box.get("answer") or ans_box.get("snippet"):
            snippets.append(f"Trả lời nhanh: {ans_box.get('answer') or ans_box.get('snippet')}")
        for item in data.get("organic_results", [])[:3]:
            title = item.get("title", "")
            snip = item.get("snippet", "")
            if snip:
                snippets.append(f"- {title}: {snip[:240]}")
        return ("\n".join(snippets) if snippets else None), None
    except Exception as exc:
        return None, str(exc)


def _search_langsearch(query: str) -> Tuple[Optional[str], Optional[str]]:
    if not LANGSEARCH_API_KEY:
        return None, "Thiếu LANGSEARCH_API_KEY"
    try:
        resp = _HTTP_SESSION.post(
            "https://api.langsearch.com/v1/web-search",
            headers={
                "Authorization": f"Bearer {LANGSEARCH_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "query": query,
                "freshness": "noLimit",
                "summary": True,
                "count": 4,
            },
            timeout=10,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:150]}"
        data = resp.json()
        web_pages = (data.get("data") or {}).get("webPages", {}).get("value", [])
        snippets = []
        for item in web_pages[:3]:
            title = item.get("name", "")
            snip = item.get("summary") or item.get("snippet") or ""
            if snip:
                snippets.append(f"- {title}: {snip[:240]}")
        return ("\n".join(snippets) if snippets else None), None
    except Exception as exc:
        return None, str(exc)


def _perform_rotated_web_search(bot, user_text: str) -> Optional[str]:
    """Xoay vòng 4 API tìm kiếm (Tavily, Exa AI, SerpAPI, LangSearch) khi cần thông tin mới."""
    global SEARCH_PROVIDER_INDEX
    if not _needs_web_search(user_text):
        return None

    query = _build_search_query(user_text)
    if not query:
        return None

    providers = [
        ("Tavily Search API", _search_tavily),
        ("Exa AI Search API", _search_exa),
        ("SerpAPI (Google Search)", _search_serpapi),
        ("LangSearch API", _search_langsearch),
    ]

    with TURN_LOCK:
        start_idx = SEARCH_PROVIDER_INDEX % len(providers)
        SEARCH_PROVIDER_INDEX += 1

    ordered = providers[start_idx:] + providers[:start_idx]
    for name, fn in ordered:
        result, err = fn(query)
        if result:
            return result[:950]
        if err and not err.startswith("Thiếu "):
            _report_api_error_to_owner(bot, name, err)

    return None


# ==============================================================================
# QUẢN LÝ LỊCH SỬ HỘI THOẠI TRÊN RAM
# ==============================================================================
def _compact_history_text(text: str, max_chars: int = MAX_HISTORY_MSG_CHARS) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1].rstrip() + "…"


def _prune_expired_histories(now: float):
    expired_cids = [
        cid
        for cid, entry in CHAT_HISTORIES.items()
        if (now - entry.get("updated_at", 0.0)) >= HISTORY_TTL_SECONDS
    ]
    for cid in expired_cids:
        CHAT_HISTORIES.pop(cid, None)

    while len(CHAT_HISTORIES) >= MAX_TRACKED_CHATS:
        CHAT_HISTORIES.popitem(last=False)


def _prune_ai_user_calls(now: float):
    expired = [
        k for k, ts in AI_USER_LAST_CALL.items() if (now - ts) >= AI_USER_COOLDOWN_SEC
    ]
    for k in expired:
        AI_USER_LAST_CALL.pop(k, None)

    if len(AI_USER_LAST_CALL) >= MAX_AI_USER_CACHE:
        drop_count = max(1, len(AI_USER_LAST_CALL) // 5)
        for k in list(AI_USER_LAST_CALL.keys())[:drop_count]:
            AI_USER_LAST_CALL.pop(k, None)


def _prune_ai_chat_queues(now: float):
    empty_chats = []
    for cid, dq in AI_CHAT_CALL_TIMESTAMPS.items():
        while dq and (now - dq[0]) > 60.0:
            dq.popleft()
        if not dq:
            empty_chats.append(cid)
    for cid in empty_chats:
        AI_CHAT_CALL_TIMESTAMPS.pop(cid, None)


def _check_ai_rate_limit(chat_id: int, user_id: int) -> bool:
    now = time.time()
    user_key = (chat_id, user_id)

    with _AI_RATE_LOCK:
        last_u = AI_USER_LAST_CALL.get(user_key, 0.0)
        if (now - last_u) < AI_USER_COOLDOWN_SEC:
            return False

        dq = AI_CHAT_CALL_TIMESTAMPS.get(chat_id)
        if dq is None:
            if len(AI_CHAT_CALL_TIMESTAMPS) >= MAX_TRACKED_CHATS:
                _prune_ai_chat_queues(now)
            dq = deque()
            AI_CHAT_CALL_TIMESTAMPS[chat_id] = dq

        while dq and (now - dq[0]) > 60.0:
            dq.popleft()

        if len(dq) >= AI_CHAT_MAX_PER_MIN:
            return False

        if len(AI_USER_LAST_CALL) >= MAX_AI_USER_CACHE:
            _prune_ai_user_calls(now)

        AI_USER_LAST_CALL.pop(user_key, None)
        AI_USER_LAST_CALL[user_key] = now
        dq.append(now)
        return True


def _get_clean_telegram_name(user: User) -> str:
    if not user:
        return "bạn kia"
    raw_name = (user.full_name or user.first_name or "bạn kia").strip()
    cleaned_name = re.sub(r"[\[\]@]", "", raw_name).strip()
    return cleaned_name[:40] if cleaned_name else "bạn kia"


def _format_thu_reply(
    raw_text: str, sender_username: Optional[str] = None, sender_name: str = ""
) -> str:
    cleaned = (raw_text or "").strip()
    cleaned = re.sub(r"\[[^\]]*\]", "", cleaned)
    cleaned = cleaned.replace("[", "").replace("]", "")

    if sender_username:
        uname = sender_username.lstrip("@")
        if uname:
            replacement = sender_name or "bạn kia"
            cleaned = re.sub(
                rf"@{re.escape(uname)}\b",
                replacement,
                cleaned,
                flags=re.IGNORECASE,
            )

    cleaned = re.sub(
        r"^\s*(?:from\s+thư|thư)\s*[:\-–]\s*", "", cleaned, flags=re.IGNORECASE
    )
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()

    if not cleaned:
        cleaned = "Mạng hơi lag xíu, nhắn lại giúp t nha."

    return f"{BOT_REPLY_PREFIX} {cleaned}"


def _get_history(chat_id: int) -> List[dict]:
    now = time.time()
    with HISTORY_LOCK:
        entry = CHAT_HISTORIES.get(chat_id)
        if not entry:
            return []

        if (now - entry.get("updated_at", 0.0)) >= HISTORY_TTL_SECONDS:
            CHAT_HISTORIES.pop(chat_id, None)
            return []

        CHAT_HISTORIES.move_to_end(chat_id)
        valid_history = []
        for item in entry["messages"]:
            role = item.get("role")
            content = item.get("content", "")
            if role == "user" and content:
                valid_history.append({"role": "user", "content": content})
            elif role == "assistant" and content.startswith(BOT_REPLY_PREFIX):
                valid_history.append({"role": "assistant", "content": content})
        return valid_history


def _append_history(chat_id: int, role: str, content: str):
    if not content or role not in ("user", "assistant"):
        return
    if role == "assistant" and not content.startswith(BOT_REPLY_PREFIX):
        return

    compact_content = _compact_history_text(content, MAX_HISTORY_MSG_CHARS)
    if not compact_content:
        return

    now = time.time()
    with HISTORY_LOCK:
        entry = CHAT_HISTORIES.get(chat_id)
        if entry and (now - entry.get("updated_at", 0.0)) >= HISTORY_TTL_SECONDS:
            CHAT_HISTORIES.pop(chat_id, None)
            entry = None

        if entry is None:
            _prune_expired_histories(now)
            entry = {
                "messages": deque(maxlen=MAX_HISTORY_MESSAGES),
                "updated_at": now,
            }
            CHAT_HISTORIES[chat_id] = entry

        msgs: Deque[dict] = entry["messages"]
        entry["updated_at"] = now
        CHAT_HISTORIES.move_to_end(chat_id)

        if role == "user" and msgs and msgs[-1]["role"] == "user":
            merged = f"{msgs[-1]['content']} | {compact_content}"
            msgs[-1]["content"] = _compact_history_text(merged, MAX_MERGED_USER_CHARS)
        else:
            msgs.append({"role": role, "content": compact_content})


# ==============================================================================
# CÁC HÀM GỌI NHÀ CUNG CẤP AI (GEMINI CHÍNH + CÁC API PHỤ XOAY VÒNG XEN KẼ)
# ==============================================================================
def _is_complex_request(user_text: str, has_search_ctx: bool) -> bool:
    """Phân loại câu hỏi/yêu cầu dài hoặc phức tạp để ưu tiên các model mạnh."""
    clean = (user_text or "").strip()
    if len(clean) >= 130 or has_search_ctx:
        return True
    hard_markers = (
        "phân tích", "giải thích", "tại sao", "vì sao", "so sánh", "lập trình", "code",
        "viết bài", "tóm tắt", "chứng minh", "cơ chế", "ưu nhược điểm", "chi tiết", "sâu",
    )
    lower_q = clean.lower()
    return any(m in lower_q for m in hard_markers)


def _call_gemini(
    bot, history: List[dict], system_prompt: str, is_heavy: bool
) -> Optional[str]:
    global GEMINI_LITE_INDEX
    if not GEMINI_API_KEY:
        return None

    with TURN_LOCK:
        start_lite = GEMINI_LITE_INDEX % len(GEMINI_FAST_PRIMARY)
        GEMINI_LITE_INDEX += 1

    rotated_lite = GEMINI_FAST_PRIMARY[start_lite:] + GEMINI_FAST_PRIMARY[:start_lite]
    if is_heavy:
        models_to_try = GEMINI_HEAVY_MODELS + rotated_lite + GEMINI_FAST_FALLBACK
    else:
        models_to_try = rotated_lite + GEMINI_FAST_FALLBACK

    contents = []
    for msg in history:
        gemini_role = "model" if msg["role"] == "assistant" else "user"
        contents.append({"role": gemini_role, "parts": [{"text": msg["content"]}]})

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {
            "temperature": 0.85,
            "maxOutputTokens": 700,
        },
    }

    last_err = ""
    for model_name in models_to_try:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        try:
            resp = _HTTP_SESSION.post(url, json=payload, timeout=16)
            if resp.status_code != 200:
                last_err = f"{model_name} -> HTTP {resp.status_code}: {resp.text[:140]}"
                LOGGER.warning(f"Gemini ({model_name}) lỗi {resp.status_code}: {resp.text[:180]}")
                continue
            if not resp.text or not resp.text.strip():
                last_err = f"{model_name} -> Phản hồi rỗng từ máy chủ"
                continue
            data = resp.json()
            candidates = data.get("candidates", [])
            if not candidates:
                continue
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text
        except Exception as exc:
            last_err = f"{model_name} -> {exc}"
            LOGGER.warning(f"Lỗi ngoại lệ Gemini ({model_name}): {exc}")

    if last_err:
        _report_api_error_to_owner(bot, "Gemini API", last_err)
    return None


def _call_openai_compatible(
    bot,
    provider_label: str,
    url: str,
    api_key: str,
    models: List[str],
    history: List[dict],
    system_prompt: str,
    extra_headers: Optional[dict] = None,
    report_errors: bool = True,
) -> Optional[str]:
    if not api_key:
        return None

    messages = [{"role": "system", "content": system_prompt}] + history
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    last_err = ""
    for model_name in models:
        payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.85,
            "max_tokens": 700,
        }
        try:
            resp = _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=18)
            if resp.status_code != 200:
                last_err = f"{model_name} -> HTTP {resp.status_code}: {resp.text[:140]}"
                LOGGER.warning(
                    f"{provider_label} ({model_name}) lỗi {resp.status_code}: {resp.text[:180]}"
                )
                continue
            if not resp.text or not resp.text.strip():
                last_err = f"{model_name} -> HTTP 200 nhưng body rỗng (empty response)"
                LOGGER.warning(f"{provider_label} ({model_name}) trả về body rỗng.")
                continue
            try:
                data = resp.json()
            except ValueError:
                last_err = f"{model_name} -> Dữ liệu không phải JSON: {resp.text[:120]}"
                LOGGER.warning(f"{provider_label} ({model_name}) trả về non-JSON: {resp.text[:150]}")
                continue

            choices = data.get("choices", [])
            if not choices:
                last_err = f"{model_name} -> Thiếu trường choices trong phản hồi"
                continue
            text = (choices[0].get("message", {}).get("content") or "").strip()
            if text:
                return text
        except Exception as exc:
            last_err = f"{model_name} -> {exc}"
            LOGGER.warning(f"Lỗi ngoại lệ {provider_label} ({model_name}): {exc}")

    if last_err and report_errors:
        _report_api_error_to_owner(bot, provider_label, last_err)
    return None


def _call_groq(bot, history: List[dict], system_prompt: str, is_heavy: bool) -> Optional[str]:
    models = GROQ_HEAVY_MODELS if is_heavy else GROQ_MEDIUM_MODELS
    return _call_openai_compatible(
        bot=bot,
        provider_label="Groq API",
        url="https://api.groq.com/openai/v1/chat/completions",
        api_key=GROQ_API_KEY,
        models=models,
        history=history,
        system_prompt=system_prompt,
    )


def _call_openrouter(
    bot, history: List[dict], system_prompt: str, is_heavy: bool
) -> Optional[str]:
    safe_title = (
        (BOT_NAME or "Telegram Chatbot")
        .encode("ascii", "ignore")
        .decode("ascii")
        .strip()
        or "Telegram Chatbot"
    )
    models = OPENROUTER_HEAVY_MODELS if is_heavy else OPENROUTER_MEDIUM_MODELS
    return _call_openai_compatible(
        bot=bot,
        provider_label="OpenRouter API",
        url="https://openrouter.ai/api/v1/chat/completions",
        api_key=OPENROUTER_API_KEY,
        models=models,
        history=history,
        system_prompt=system_prompt,
        extra_headers={"X-Title": safe_title},
    )


def _call_github_models(
    bot, history: List[dict], system_prompt: str, is_heavy: bool
) -> Optional[str]:
    models = GITHUB_HEAVY_MODELS if is_heavy else GITHUB_MEDIUM_MODELS
    return _call_openai_compatible(
        bot=bot,
        provider_label="GitHub Models API",
        url="https://models.github.ai/inference/chat/completions",
        api_key=GITHUB_MODELS_KEY,
        models=models,
        history=history,
        system_prompt=system_prompt,
        extra_headers={
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )


def _call_cloudflare(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool
) -> Optional[str]:
    if not CLOUDFLARE_API_KEY or not CLOUDFLARE_ACCOUNT_ID:
        return None
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{CLOUDFLARE_ACCOUNT_ID}/ai/v1/chat/completions"
    )
    return _call_openai_compatible(
        bot=bot,
        provider_label="Cloudflare Workers AI",
        url=url,
        api_key=CLOUDFLARE_API_KEY,
        models=[CLOUDFLARE_MODEL],
        history=history,
        system_prompt=system_prompt,
    )


def _call_zai(bot, history: List[dict], system_prompt: str, _is_heavy: bool) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Z.AI API",
        url="https://api.z.ai/api/paas/v4/chat/completions",
        api_key=ZAI_API_KEY,
        models=ZAI_MODELS,
        history=history,
        system_prompt=system_prompt,
    )


def _call_kilo(bot, history: List[dict], system_prompt: str, _is_heavy: bool) -> Optional[str]:
    _check_kilo_key_expiry_reminder(bot)
    return _call_openai_compatible(
        bot=bot,
        provider_label="Kilo AI Gateway",
        url="https://api.kilo.ai/api/gateway/chat/completions",
        api_key=KILO_API_KEY,
        models=KILO_MODELS,
        history=history,
        system_prompt=system_prompt,
    )


def _call_inpherio(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool
) -> Optional[str]:
    if not INPHERIO_API_KEY:
        return None

    endpoints = [
        "https://api.inpherio.com/v1/chat/completions",
        "https://inpherio.com/api/v1/chat/completions",
    ]
    for idx, ep in enumerate(endpoints):
        is_last = idx == len(endpoints) - 1
        res = _call_openai_compatible(
            bot=bot,
            provider_label="Inpherio API",
            url=ep,
            api_key=INPHERIO_API_KEY,
            models=INPHERIO_MODELS,
            history=history,
            system_prompt=system_prompt,
            report_errors=is_last,
        )
        if res:
            return res
    return None


def _call_codex_fosta_tanh(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool
) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Codex Fosta (tanh)",
        url=f"{CODEX_FOSTA_BASE_URL}/chat/completions",
        api_key=CODEX_FOSTA_TANH_KEY,
        models=CODEX_FOSTA_MODELS,
        history=history,
        system_prompt=system_prompt,
    )


def _call_codex_fosta_sang1(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool
) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Codex Fosta (sang1)",
        url=f"{CODEX_FOSTA_BASE_URL}/chat/completions",
        api_key=CODEX_FOSTA_SANG1_KEY,
        models=CODEX_FOSTA_MODELS,
        history=history,
        system_prompt=system_prompt,
    )


def _call_codex_fosta_sang2(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool
) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Codex Fosta (sang2)",
        url=f"{CODEX_FOSTA_BASE_URL}/chat/completions",
        api_key=CODEX_FOSTA_SANG2_KEY,
        models=CODEX_FOSTA_MODELS,
        history=history,
        system_prompt=system_prompt,
    )


def _build_interleaved_provider_chain() -> List[Tuple[str, Callable]]:
    """
    Xây dựng thứ tự xoay vòng với Gemini làm chính:
    - Bước chẵn (0, 2, 4, ...): Bắt đầu bằng Gemini -> các API phụ xoay vòng -> quay lại Gemini.
    - Bước lẻ (1, 3, 5, ...): Bắt đầu bằng API phụ tiếp theo -> Gemini -> các API phụ còn lại.
    - 2 key codex_sang1 & codex_sang2 không nằm trong vòng lặp thường xuyên;
      mỗi 10 vòng lặp qua danh sách API phụ, mỗi key này chỉ được chèn 1 lần duy nhất
      (vòng thứ 5 chèn sang1, vòng thứ 10 chèn sang2).
    """
    global ROTATION_STEP_INDEX, SECONDARY_PROVIDER_INDEX, MAIN_CYCLE_COUNT

    regular_secondaries: List[Tuple[str, Callable]] = [
        ("groq", _call_groq),
        ("openrouter", _call_openrouter),
        ("github", _call_github_models),
        ("cloudflare", _call_cloudflare),
        ("zai", _call_zai),
        ("kilo", _call_kilo),
        ("inpherio", _call_inpherio),
        ("codex_tanh", _call_codex_fosta_tanh),
    ]
    n_sec = len(regular_secondaries)

    with TURN_LOCK:
        step = ROTATION_STEP_INDEX
        ROTATION_STEP_INDEX += 1

        sec_idx = SECONDARY_PROVIDER_INDEX % n_sec
        special_sang_provider: Optional[Tuple[str, Callable]] = None

        # Mỗi lượt chọn API phụ (step lẻ), tiến con trỏ vòng xoay chính
        if step % 2 == 1:
            SECONDARY_PROVIDER_INDEX += 1
            if SECONDARY_PROVIDER_INDEX % n_sec == 0:
                MAIN_CYCLE_COUNT += 1
                cycle_mod10 = ((MAIN_CYCLE_COUNT - 1) % 10) + 1
                if cycle_mod10 == 5:
                    special_sang_provider = ("codex_sang1", _call_codex_fosta_sang1)
                elif cycle_mod10 == 10:
                    special_sang_provider = ("codex_sang2", _call_codex_fosta_sang2)

    rotated_secondaries = regular_secondaries[sec_idx:] + regular_secondaries[:sec_idx]
    if special_sang_provider:
        rotated_secondaries = [special_sang_provider] + rotated_secondaries

    if step % 2 == 0:
        # Lượt ưu tiên Gemini chính -> API phụ -> dự phòng các nguồn còn lại
        return [("gemini", _call_gemini)] + rotated_secondaries
    else:
        # Lượt xen kẽ sang API phụ -> quay về Gemini chính -> dự phòng các nguồn còn lại
        first_sec = rotated_secondaries[0]
        rest_sec = rotated_secondaries[1:]
        return [first_sec, ("gemini", _call_gemini)] + rest_sec


def _generate_ai_reply(
    bot,
    chat_id: int,
    sender_name: str,
    sender_username: Optional[str],
    user_text: str,
    replied_thu_msg: Optional[str] = None,
) -> Optional[str]:
    if replied_thu_msg and replied_thu_msg.startswith(BOT_REPLY_PREFIX):
        compact_replied = _compact_history_text(replied_thu_msg, MAX_HISTORY_MSG_CHARS)
        current_hist = _get_history(chat_id)
        if not any(
            m["role"] == "assistant" and m["content"] == compact_replied
            for m in current_hist
        ):
            _append_history(chat_id, "assistant", compact_replied)

    formatted_user_msg = f"{sender_name} nói: {user_text}"
    _append_history(chat_id, "user", formatted_user_msg)
    history = _get_history(chat_id)

    # 1. Phán đoán và tìm kiếm Internet mới nhất nếu câu hỏi cần dữ liệu
    search_context = _perform_rotated_web_search(bot, user_text)
    is_heavy = _is_complex_request(user_text, bool(search_context))

    today_str = datetime.datetime.now().strftime("%d/%m/%Y")
    effective_system_prompt = f"{SYSTEM_PROMPT}\nHôm nay là ngày {today_str}."
    if search_context:
        effective_system_prompt += (
            f"\n\n[DỮ LIỆU TÌM KIẾM MỚI NHẤT]:\n{search_context}"
        )

    # 2. Xoay vòng xen kẽ Gemini làm trục chính qua toàn bộ nhà cung cấp
    ordered_providers = _build_interleaved_provider_chain()

    for _, call_fn in ordered_providers:
        raw_reply = call_fn(bot, history, effective_system_prompt, is_heavy)
        if raw_reply:
            final_reply = _format_thu_reply(raw_reply, sender_username, sender_name)
            _append_history(chat_id, "assistant", final_reply)
            return final_reply

    return None


# ==============================================================================
# ĐIỀU KHIỂN BẬT / TẮT CHATBOT (/chatbot)
# ==============================================================================
@user_admin_no_reply
@gloggable
def fallenrm(update: Update, context: CallbackContext) -> str:
    query: Optional[CallbackQuery] = update.callback_query
    user: Optional[User] = update.effective_user
    match = re.match(r"rm_chat\((.+?)\)", query.data)
    if match:
        chat: Optional[Chat] = update.effective_chat
        sql.set_fallen(chat.id)
        with HISTORY_LOCK:
            CHAT_HISTORIES.pop(chat.id, None)
        query.answer("Đã tắt Chatbot AI!")
        update.effective_message.edit_text(
            "Đã <b>tắt</b> chế độ trò chuyện AI của Thư bởi {}.".format(
                mention_html(user.id, html.escape(user.first_name or "Admin"))
            ),
            parse_mode=ParseMode.HTML,
        )
        chat_title = html.escape(chat.title or "Chat Riêng")
        return (
            f"<b>{chat_title}:</b>\n"
            f"#CHATBOT_DISABLED\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
        )
    return ""


@user_admin_no_reply
@gloggable
def fallenadd(update: Update, context: CallbackContext) -> str:
    query: Optional[CallbackQuery] = update.callback_query
    user: Optional[User] = update.effective_user
    match = re.match(r"add_chat\((.+?)\)", query.data)
    if match:
        chat: Optional[Chat] = update.effective_chat
        sql.rem_fallen(chat.id)
        query.answer("Đã bật Chatbot AI!")
        update.effective_message.edit_text(
            "Đã <b>bật</b> chế độ trò chuyện AI của Thư bởi {}.".format(
                mention_html(user.id, html.escape(user.first_name or "Admin"))
            ),
            parse_mode=ParseMode.HTML,
        )
        chat_title = html.escape(chat.title or "Chat Riêng")
        return (
            f"<b>{chat_title}:</b>\n"
            f"#CHATBOT_ENABLED\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
        )
    return ""


@user_admin
@gloggable
def fallen(update: Update, context: CallbackContext):
    message = update.effective_message
    user = update.effective_user
    msg = "• Chọn chế độ <b>Bật</b> hoặc <b>Tắt</b> tính năng trò chuyện AI (Thư) trong nhóm:"
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    text="Bật Chatbot", callback_data=f"add_chat({user.id})"
                ),
                InlineKeyboardButton(
                    text="Tắt Chatbot", callback_data=f"rm_chat({user.id})"
                ),
            ],
        ]
    )
    message.reply_text(
        text=msg,
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML,
    )


def _should_trigger_chatbot(context: CallbackContext, message) -> bool:
    text = message.text or ""
    if not text:
        return False

    if re.search(r"(?:^|\W)thư(?:$|\W)", text, flags=re.IGNORECASE):
        return True

    bot_uname = (BOT_USERNAME or context.bot.username or "").lstrip("@").lower()
    if bot_uname and f"@{bot_uname}" in text.lower():
        return True

    reply_msg = message.reply_to_message
    if reply_msg and reply_msg.from_user:
        bot_id = BOT_ID or context.bot.id
        replied_text = (reply_msg.text or reply_msg.caption or "").strip()
        if reply_msg.from_user.id == bot_id and replied_text.startswith(BOT_REPLY_PREFIX):
            return True

    return False


def chatbot(update: Update, context: CallbackContext):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user or user.is_bot:
        return

    if sql.is_fallen(chat.id):
        return

    if message.text and not message.document:
        if not _should_trigger_chatbot(context, message):
            return

        if not _check_ai_rate_limit(chat.id, user.id):
            return

        context.bot.send_chat_action(chat.id, action="typing")
        sender_name = _get_clean_telegram_name(user)
        sender_username = getattr(user, "username", None)

        replied_thu_msg = None
        reply_msg = message.reply_to_message
        if reply_msg and reply_msg.from_user:
            bot_id = BOT_ID or context.bot.id
            if reply_msg.from_user.id == bot_id:
                replied_text = (reply_msg.text or "").strip()
                if replied_text.startswith(BOT_REPLY_PREFIX):
                    replied_thu_msg = replied_text

        reply = _generate_ai_reply(
            context.bot,
            chat.id,
            sender_name,
            sender_username,
            message.text,
            replied_thu_msg=replied_thu_msg,
        )

        if reply:
            try:
                context.bot.send_message(
                    chat_id=chat.id,
                    text=reply,
                    reply_to_message_id=message.message_id,
                    skip_cleanup=True,
                )
            except BadRequest:
                context.bot.send_message(
                    chat_id=chat.id,
                    text=reply,
                    skip_cleanup=True,
                )


__help__ = f"""
*{BOT_NAME} (Thư) trò chuyện tự nhiên kiểu bạn thân hiểu chuyện — tự động tra cứu thông tin mới nhất trên Internet và nhớ ngữ cảnh cuộc trò chuyện:*

 ❍ Khi nào Thư trả lời?
   • Nhắc đến tên *"Thư"* trong tin nhắn.
   • Gắn thẻ `@{BOT_USERNAME}` trong tin nhắn.
   • Reply trực tiếp tin nhắn `[From Thư]` của bot.

*Chỉ dành cho Quản trị viên:*
 ❍ /chatbot*:* Mở bảng điều khiển Bật / Tắt tính năng trò chuyện AI trong nhóm.
"""

__mod_name__ = "Chatbot"

CHATBOTK_HANDLER = CommandHandler("chatbot", fallen, run_async=True)
ADD_CHAT_HANDLER = CallbackQueryHandler(fallenadd, pattern=r"add_chat", run_async=True)
RM_CHAT_HANDLER = CallbackQueryHandler(fallenrm, pattern=r"rm_chat", run_async=True)
CHATBOT_HANDLER = MessageHandler(
    Filters.text
    & (~Filters.regex(r"^#[^\s]+") & ~Filters.regex(r"^!") & ~Filters.regex(r"^\/")),
    chatbot,
    run_async=True,
)

dispatcher.add_handler(ADD_CHAT_HANDLER)
dispatcher.add_handler(CHATBOTK_HANDLER)
dispatcher.add_handler(RM_CHAT_HANDLER)
dispatcher.add_handler(CHATBOT_HANDLER)

__handlers__ = [
    ADD_CHAT_HANDLER,
    CHATBOTK_HANDLER,
    RM_CHAT_HANDLER,
    CHATBOT_HANDLER,
]
