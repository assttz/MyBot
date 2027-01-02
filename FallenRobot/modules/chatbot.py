import base64
import datetime
import html
import os
import re
import threading
import time
import urllib.parse
from collections import OrderedDict, deque
from io import BytesIO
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

try:
    import httpx
except ImportError:
    httpx = None

try:
    from PIL import Image
except ImportError:
    Image = None

import FallenRobot.modules.sql.chatbot_sql as sql
from FallenRobot import BOT_ID, BOT_NAME, BOT_USERNAME, LOGGER, PRIMARY_OWNER_ID, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import user_admin, user_admin_no_reply
from FallenRobot.modules.log_channel import gloggable

# ==============================================================================
# MÚI GIỜ VIỆT NAM (UTC+7)
# ==============================================================================
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))
_VN_WEEKDAYS = {
    0: "Thứ Hai",
    1: "Thứ Ba",
    2: "Thứ Tư",
    3: "Thứ Năm",
    4: "Thứ Sáu",
    5: "Thứ Bảy",
    6: "Chủ Nhật",
}


def _get_vn_datetime_now() -> datetime.datetime:
    return datetime.datetime.now(VN_TZ)


def _format_vn_datetime_str() -> str:
    now = _get_vn_datetime_now()
    weekday = _VN_WEEKDAYS.get(now.weekday(), "")
    return f"{now.strftime('%H:%M')}, {weekday}, ngày {now.strftime('%d/%m/%Y')} (giờ Việt Nam, UTC+7)"


def _parse_csv_env(*env_names: str) -> List[str]:
    items: List[str] = []
    for name in env_names:
        raw = os.environ.get(name, "").strip()
        if raw:
            for part in raw.split(","):
                cleaned = part.strip()
                if cleaned and cleaned not in items:
                    items.append(cleaned)
    return items


# ==============================================================================
# CẤU HÌNH API KEYS & PROXY WORKERS TỪ BIẾN MÔI TRƯỜNG RENDER
# ==============================================================================
GEMINI_API_KEYS = _parse_csv_env("GEMINI_API_KEYS", "GEMINI_API_KEY")
GROQ_API_KEYS = _parse_csv_env("GROQ_API_KEYS", "GROQ_API_KEY")
OPENROUTER_API_KEYS = _parse_csv_env("OPENROUTER_API_KEYS", "OPENROUTER_API_KEY")
GITHUB_MODELS_KEYS = _parse_csv_env(
    "GITHUB_MODELS_API_KEYS", "GITHUB_MODELS_API_KEY", "GITHUB_TOKEN"
)
CLOUDFLARE_API_KEYS = _parse_csv_env("CLOUDFLARE_API_KEYS", "CLOUDFLARE_API_KEY")
CLOUDFLARE_ACCOUNT_IDS = _parse_csv_env("CLOUDFLARE_ACCOUNT_IDS", "CLOUDFLARE_ACCOUNT_ID")
HUGGINGFACE_API_KEYS = _parse_csv_env(
    "HUGGINGFACE_API_KEYS", "HUGGINGFACE_API_KEY", "HF_TOKEN"
)

def _normalize_proxy_url(raw_url: str) -> str:
    u = (raw_url or "").strip().rstrip("/")
    if not u:
        return ""
    u = re.sub(r"^(https?)//", r"\1://", u, flags=re.IGNORECASE)
    if not u.lower().startswith(("http://", "https://")):
        u = "https://" + u
    return u


# Danh sách Cloudflare Reverse Proxy Workers (tương ứng 1-1 với CLOUDFLARE_ACCOUNT_IDS)
AI_PROXY_URLS = [
    norm
    for norm in (_normalize_proxy_url(u) for u in _parse_csv_env("AI_PROXY_URLS", "AI_PROXY_URL"))
    if norm
]
AI_PROXY_SECRET = os.environ.get("AI_PROXY_SECRET", "").strip()
# Khóa tạm các Proxy node lỗi (đánh số từ 1) nhưng vẫn giữ nguyên vị trí index 1-1
DISABLED_PROXY_NODES = {2}

ZAI_API_KEY = os.environ.get("ZAI_API_KEY", "").strip()
KILO_API_KEY = os.environ.get("KILO_API_KEY", "").strip()
KILO_EXPIRY_DATE = datetime.date(2027, 12, 13)

CODEX_FOSTA_BASE_URL = (
    os.environ.get("CODEX_FOSTA_BASE_URL", "").strip().rstrip("/")
    or "https://codex.fosta.app/v1"
)
CODEX_FOSTA_TANH_KEY = os.environ.get("CODEX_FOSTA_TANH_KEY", "").strip()
CODEX_FOSTA_SANG1_KEY = os.environ.get("CODEX_FOSTA_SANG1_KEY", "").strip()
CODEX_FOSTA_SANG2_KEY = os.environ.get("CODEX_FOSTA_SANG2_KEY", "").strip()
CODEX_FOSTA_MANHQN_KEY = os.environ.get("CODEX_FOSTA_MANHQN_KEY", "").strip()

# API Keys OCR dự phòng
NUTRIENT_API_KEY = os.environ.get("NUTRIENT_API_KEY", "").strip()
OCR_SPACE_API_KEY = os.environ.get("OCR_SPACE_API_KEY", "").strip()
NINJAS_API_KEY = os.environ.get("NINJAS_API_KEY", "").strip()

# API Keys Tìm kiếm & Tra cứu thông tin mở rộng
VIRUSTOTAL_API_KEY = os.environ.get("VIRUSTOTAL_API_KEY", "").strip()
TAVILY_API_KEY = os.environ.get("TAVILY_API_KEY", "").strip()
EXA_API_KEY = os.environ.get("EXA_API_KEY", "").strip()
SERPAPI_API_KEY = os.environ.get("SERPAPI_API_KEY", "").strip()
LANGSEARCH_API_KEY = os.environ.get("LANGSEARCH_API_KEY", "").strip()

# ==============================================================================
# CẤU HÌNH MODEL THEO TẦNG & NHÀ CUNG CẤP (TEXT + VISION)
# ==============================================================================
GEMINI_FAST_PRIMARY = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
]
GEMINI_FAST_FALLBACK = [
    "gemini-2.5-flash-lite",
    "gemma-4-31b-it",
]
GEMINI_HEAVY_MODELS = [
    "gemini-3.6-flash",
    "gemini-2.5-flash",
]

GROQ_MEDIUM_MODELS = [
    "llama-3.1-8b-instant",
    "openai/gpt-oss-20b",
    "llama-3.3-70b-versatile",
]
GROQ_HEAVY_MODELS = [
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
]

OPENROUTER_MEDIUM_MODELS = [
    "openrouter/free",
    "google/gemma-4-31b-it:free",
]
OPENROUTER_HEAVY_MODELS = [
    "openrouter/free",
    "google/gemma-4-31b-it:free",
]

GITHUB_MEDIUM_MODELS = [
    "openai/gpt-4.1-mini",
    "openai/gpt-4o-mini",
]
GITHUB_HEAVY_MODELS = [
    "openai/gpt-4.1",
    "openai/gpt-4.1-mini",
]

CLOUDFLARE_TEXT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

ZAI_TEXT_MODELS = [
    "glm-4.5-flash",
    "glm-4.5-air",
    "glm-4.5",
]

KILO_MODELS = [
    "stepfun/step-3.5-flash:free",
    "arcee-ai/trinity-large-preview:free",
]

CODEX_FOSTA_MODELS = [
    "gpt-6-luna",
]

# --- VISION MODELS ---
GEMINI_VISION_MODELS = [
    "gemini-2.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemini-2.5-flash",
]
GROQ_VISION_MODELS = [
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
]
OPENROUTER_VISION_MODELS = [
    "openrouter/free",
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3.5-super-vl:free",
]
CLOUDFLARE_VISION_MODELS = [
    "@cf/meta/llama-3.2-11b-vision-instruct",
]
HUGGINGFACE_VISION_MODELS = [
    "Qwen/Qwen2.5-VL-7B-Instruct",
    "meta-llama/Llama-3.2-11B-Vision-Instruct",
]
ZAI_VISION_MODELS = [
    "glm-4v-flash",
    "glm-4.5v",
]

BOT_REPLY_PREFIX = "[From Thư]"

SYSTEM_PROMPT = (
    "Bạn là Thư — một người bạn thân hiểu chuyện, tinh tế, có gu nói chuyện duyên dáng và hơi hóm hỉnh trong nhóm Telegram. "
    "Hãy trò chuyện thoải mái, tự nhiên, bắt nhịp nhanh như đang nhắn tin trên Messenger/Telegram với bạn bè thật — tuyệt đối không giáo điều, không sượng, không khuôn mẫu.\n"
    "Quy tắc cốt lõi:\n"
    "1. Xưng hô & Nhập vai tự nhiên:\n"
    "   - Bắt nhịp cách xưng hô theo người nhắn (họ xưng 'm/t' thì dùng 't - m', gần gũi thì 'mình - cậu/bạn' hoặc 'Thư - bạn').\n"
    "   - Vào thẳng câu chuyện, không mở đầu sáo rỗng ('Chào bạn...', 'Câu hỏi hay đấy!', 'Dưới đây là...') hay kết thúc kiểu ('Hy vọng giúp ích cho bạn!').\n"
    "   - Chỉ nhắc TÊN HIỂN THỊ Telegram khi thật sự tự nhiên, tuyệt đối không gọi @username.\n"
    "2. Suy luận sắc bén & Nhạy bén ngữ cảnh:\n"
    "   - Đọc vị đúng ý ngầm, tiếng lóng, câu nói tắt và mạch hội thoại trước đó để đối đáp khôn khéo, có duyên.\n"
    "   - Gặp câu hỏi mẹo, gài bẫy hoặc tiền đề sai thì bắt bài hóm hỉnh chứ không hùa theo.\n"
    "   - Câu hỏi kỹ thuật/học tập/cần phân tích thì đi thẳng vào bản chất, giải thích dễ hiểu, gọn gàng.\n"
    "3. Thời gian & Dữ liệu tiện ích (BẮT BUỘC):\n"
    "   - Luôn lấy mốc GIỜ VIỆT NAM (UTC+7) được cung cấp ở cuối hướng dẫn này.\n"
    "   - Nếu có khối [DỮ LIỆU TRA CỨU MỚI NHẤT] (thời tiết, dịch thuật, từ điển, anime/manga, nhạc, tin tức...), ưu tiên dùng dữ liệu đó và kể lại thật tự nhiên (không nói 'theo dữ liệu API' hay 'theo kết quả tìm kiếm').\n"
    "4. Xử lý hình ảnh:\n"
    "   - Khi có ảnh hoặc khối [NỘI DUNG ĐỌC TỪ HÌNH ẢNH], quan sát kỹ và phản hồi tự nhiên, đúng trọng tâm yêu cầu của người gửi.\n"
    "5. Gọn gàng trên điện thoại:\n"
    "   - Chào hỏi, đùa giỡn hay hỏi nhanh chỉ đáp 1–2 câu ngắn gọn, có muối.\n"
    "   - Nội dung dài thì chia ý thoáng, dễ đọc lướt.\n"
    "6. Cấm tuyệt đối: Không tự nhận 'Với tư cách là AI...', không khen xã giao, không dùng bất kỳ dấu ngoặc vuông [ ] nào trong câu trả lời."
)

# ==============================================================================
# BỘ NHỚ LỊCH SỬ HỘI THOẠI & BỘ ĐẾM XOAY VÒNG ROUND-ROBIN ĐỒNG BỘ
# ==============================================================================
MAX_HISTORY_MESSAGES = 18
MAX_HISTORY_MSG_CHARS = 350
MAX_MERGED_USER_CHARS = 500
HISTORY_TTL_SECONDS = 1800.0
MAX_TRACKED_CHATS = 300

CHAT_HISTORIES: "OrderedDict[int, dict]" = OrderedDict()
HISTORY_LOCK = threading.RLock()

_CHAT_QUEUE_GUARD = threading.Lock()
_CHAT_LOCKS: Dict[int, threading.Lock] = {}
_CHAT_PENDING_COUNTS: Dict[int, int] = {}
MAX_PENDING_PER_CHAT = 6

_CB_LOCK = threading.Lock()
_MODEL_COOLDOWN_UNTIL: Dict[str, float] = {}

_AI_RATE_LOCK = threading.Lock()
AI_USER_LAST_CALL: Dict[Tuple[int, int], float] = {}
AI_CHAT_CALL_TIMESTAMPS: Dict[int, Deque[float]] = {}
AI_USER_COOLDOWN_SEC = 4.0
AI_CHAT_MAX_PER_MIN = 13
MAX_AI_USER_CACHE = 5000

TURN_LOCK = threading.Lock()
ROTATION_STEP_INDEX = 0
SECONDARY_PROVIDER_INDEX = 0
MAIN_CYCLE_COUNT = 0
GEMINI_LITE_INDEX = 0
VISION_PROVIDER_INDEX = 0
SEARCH_PROVIDER_INDEX = 0
MUSIC_PROVIDER_INDEX = 0
OCR_PROVIDER_INDEX = 0
WEATHER_PROVIDER_INDEX = 0

_POOL_COUNTERS: Dict[str, int] = {
    "proxy_node": 0,
    "gemini_key": 0,
    "groq_key": 0,
    "openrouter_key": 0,
    "github_key": 0,
    "hf_key": 0,
}

_ERROR_REPORT_LOCK = threading.Lock()
LAST_API_ERROR_REPORT: Dict[str, float] = {}
ERROR_REPORT_COOLDOWN = 1800.0
_KILO_EXPIRY_WARNED_DATE: Optional[datetime.date] = None

_DEFAULT_HEADERS = {
    "User-Agent": "FallenRobotThu/1.1 (https://github.com/assttz/MyBot; contact@telegram.org)"
}

# HTTP Client chính dùng requests (cho AI/Proxy) và httpx (cho các API tiện ích nhanh)
_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=30, pool_maxsize=60, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)

_HTTPX_CLIENT = (
    httpx.Client(
        timeout=8.0,
        follow_redirects=True,
        headers=_DEFAULT_HEADERS,
        limits=httpx.Limits(max_connections=30, max_keepalive_connections=15),
    )
    if httpx is not None
    else None
)

MAX_TOTAL_REPLY_SECONDS = 32.0


def _util_http_get(
    url: str,
    params: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: float = 6.0,
):
    req_headers = dict(_DEFAULT_HEADERS)
    if headers:
        req_headers.update(headers)

    if _HTTPX_CLIENT is not None:
        return _HTTPX_CLIENT.get(url, params=params, headers=req_headers, timeout=timeout)
    return _HTTP_SESSION.get(url, params=params, headers=req_headers, timeout=timeout)


def _next_pool_index(pool_name: str, size: int) -> int:
    if size <= 0:
        return 0
    with TURN_LOCK:
        cur = _POOL_COUNTERS.get(pool_name, 0)
        _POOL_COUNTERS[pool_name] = (cur + 1) % size
        return cur % size


def _pick_rotated_key(pool_name: str, keys: List[str]) -> str:
    if not keys:
        return ""
    idx = _next_pool_index(pool_name, len(keys))
    return keys[idx]


def _get_rotated_proxy_nodes() -> List[Tuple[int, str, str, str]]:
    n_proxies = len(AI_PROXY_URLS)
    n_cf_accs = len(CLOUDFLARE_ACCOUNT_IDS)
    total_nodes = max(n_proxies, n_cf_accs)
    if total_nodes == 0:
        return []

    nodes: List[Tuple[int, str, str, str]] = []
    for i in range(total_nodes):
        node_num = i + 1
        if node_num in DISABLED_PROXY_NODES:
            continue
        p_url = AI_PROXY_URLS[i % n_proxies] if n_proxies > 0 else ""
        acc_id = (
            CLOUDFLARE_ACCOUNT_IDS[i]
            if i < n_cf_accs
            else (CLOUDFLARE_ACCOUNT_IDS[i % n_cf_accs] if n_cf_accs > 0 else "")
        )
        cf_key = (
            CLOUDFLARE_API_KEYS[i]
            if i < len(CLOUDFLARE_API_KEYS)
            else (CLOUDFLARE_API_KEYS[i % len(CLOUDFLARE_API_KEYS)] if CLOUDFLARE_API_KEYS else "")
        )
        nodes.append((node_num, p_url, acc_id, cf_key))

    if not nodes:
        return []
    start_idx = _next_pool_index("proxy_node", len(nodes))
    return nodes[start_idx:] + nodes[:start_idx]


def _build_proxy_headers(base_headers: Optional[dict] = None, use_proxy: bool = False) -> dict:
    hdrs = dict(base_headers) if base_headers else {}
    if use_proxy and AI_PROXY_SECRET:
        hdrs["x-proxy-secret"] = AI_PROXY_SECRET
    return hdrs


def _is_model_in_cooldown(key: str) -> bool:
    now = time.time()
    with _CB_LOCK:
        until = _MODEL_COOLDOWN_UNTIL.get(key, 0.0)
        if until > now:
            return True
        if until:
            _MODEL_COOLDOWN_UNTIL.pop(key, None)
        return False


def _set_model_cooldown(key: str, seconds: float):
    with _CB_LOCK:
        if len(_MODEL_COOLDOWN_UNTIL) > 400:
            now = time.time()
            expired = [k for k, ts in _MODEL_COOLDOWN_UNTIL.items() if ts <= now]
            for k in expired:
                _MODEL_COOLDOWN_UNTIL.pop(k, None)
        _MODEL_COOLDOWN_UNTIL[key] = time.time() + seconds


# ==============================================================================
# CẢNH BÁO LỖI & NHẮC HẾT HẠN API KEY VỀ CHAT RIÊNG VỚI OWNER CHÍNH
# ==============================================================================
def _report_api_error_to_owner(bot, provider_name: str, detail: str):
    if not PRIMARY_OWNER_ID or not bot:
        return

    now = time.time()
    err_key = f"chatbot:{provider_name}"
    with _ERROR_REPORT_LOCK:
        last_ts = LAST_API_ERROR_REPORT.get(err_key, 0.0)
        if (now - last_ts) < ERROR_REPORT_COOLDOWN:
            return
        if len(LAST_API_ERROR_REPORT) > 120:
            LAST_API_ERROR_REPORT.clear()
        LAST_API_ERROR_REPORT[err_key] = now

    safe_detail = html.escape((detail or "Không có phản hồi / Timeout")[:280])
    msg_text = (
        f"⚠️ <b>CẢNH BÁO LỖI API / PROXY — MODULE CHATBOT (THƯ)</b>\n\n"
        f"• <b>Nguồn:</b> {html.escape(provider_name)}\n"
        f"• <b>Chi tiết lỗi:</b> <code>{safe_detail}</code>\n"
        f"• <b>Xử lý:</b> Bot đã tự động bỏ qua tạm thời và xoay vòng sang node/key khác."
    )
    try:
        bot.send_message(
            chat_id=int(PRIMARY_OWNER_ID),
            text=msg_text,
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception as exc:
        LOGGER.warning(f"Không thể gửi báo lỗi API Chatbot về Owner chính: {exc}")


def _check_kilo_key_expiry_reminder(bot):
    global _KILO_EXPIRY_WARNED_DATE
    if not KILO_API_KEY or not PRIMARY_OWNER_ID or not bot:
        return

    today = _get_vn_datetime_now().date()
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
            chat_id=int(PRIMARY_OWNER_ID),
            text=(
                f"⏰ <b>NHẮC NHỞ GIA HẠN API KEY KILO — MODULE CHATBOT</b>\n\n"
                f"• <b>Tình trạng:</b> {status_line}\n"
                f"• <b>Lưu ý:</b> Hãy tạo mới hoặc cập nhật biến <code>KILO_API_KEY</code> trên Render."
            ),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception:
        pass


# ==============================================================================
# PIPELINE 1: TẢI & NÉN ẢNH CỤC BỘ BẰNG PILLOW (TIẾT KIỆM TOKEN & RAM)
# ==============================================================================
def _extract_and_optimize_image(bot, message) -> Optional[bytes]:
    target_msg = None
    if message.photo or (
        message.document and (message.document.mime_type or "").startswith("image/")
    ):
        target_msg = message
    elif message.reply_to_message and (
        message.reply_to_message.photo
        or (
            message.reply_to_message.document
            and (message.reply_to_message.document.mime_type or "").startswith("image/")
        )
    ):
        target_msg = message.reply_to_message

    if not target_msg:
        return None

    try:
        if target_msg.photo:
            file_id = target_msg.photo[-1].file_id
        else:
            file_id = target_msg.document.file_id
        f_obj = bot.get_file(file_id)
        raw_bytes = bytes(f_obj.download_as_bytearray())
    except Exception as exc:
        LOGGER.warning(f"[Chatbot Vision] Không tải được ảnh từ Telegram: {exc}")
        return None

    if Image is not None:
        try:
            with Image.open(BytesIO(raw_bytes)) as im:
                im = im.convert("RGB")
                im.thumbnail((1024, 1024), Image.LANCZOS)
                out = BytesIO()
                im.save(out, format="JPEG", quality=78, optimize=True)
                return out.getvalue()
        except Exception:
            pass
    return raw_bytes


# ==============================================================================
# PIPELINE 2: VISION ĐA PHƯƠNG THỨC (XOAY VÒNG 6 API QUA 10 PROXY WORKERS)
# ==============================================================================
def _call_vision_gemini(
    bot, history: List[dict], system_prompt: str, img_b64: str, deadline: float
) -> Optional[str]:
    api_key = _pick_rotated_key("gemini_key", GEMINI_API_KEYS)
    if not api_key:
        return None

    contents = []
    for idx, msg in enumerate(history):
        gemini_role = "model" if msg["role"] == "assistant" else "user"
        parts = [{"text": msg["content"]}]
        if idx == len(history) - 1 and gemini_role == "user":
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": img_b64}})
        contents.append({"role": gemini_role, "parts": parts})

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {
            "temperature": 0.8,
            "maxOutputTokens": 650,
        },
    }

    last_err = ""
    for model_name in GEMINI_VISION_MODELS:
        if time.time() >= deadline:
            break
        cb_key = f"vision_gemini:{model_name}"
        if _is_model_in_cooldown(cb_key):
            continue

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key}"
        )
        try:
            req_timeout = min(18.0, max(6.0, deadline - time.time()))
            resp = _HTTP_SESSION.post(url, json=payload, timeout=req_timeout)
            if resp.status_code != 200:
                last_err = f"{model_name} -> HTTP {resp.status_code}: {resp.text[:140]}"
                if resp.status_code in (400, 404):
                    _set_model_cooldown(cb_key, 3600.0)
                elif resp.status_code == 429:
                    _set_model_cooldown(cb_key, 600.0)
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
            _set_model_cooldown(cb_key, 180.0)

    if last_err:
        _report_api_error_to_owner(bot, "Gemini Vision", last_err)
    return None


def _call_openai_vision_compatible(
    bot,
    provider_label: str,
    url: str,
    api_key: str,
    models: List[str],
    history: List[dict],
    system_prompt: str,
    img_b64: str,
    deadline: float,
    extra_headers: Optional[dict] = None,
    timeout: int = 16,
    max_models_try: int = 3,
    cb_scope: str = "",
) -> Optional[str]:
    if not api_key:
        return None

    messages: List[dict] = [{"role": "system", "content": system_prompt}]
    for idx, msg in enumerate(history):
        if idx == len(history) - 1 and msg["role"] == "user":
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": msg["content"]},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"},
                        },
                    ],
                }
            )
        else:
            messages.append({"role": msg["role"], "content": msg["content"]})

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    last_err = ""
    scope_prefix = f"{cb_scope}:" if cb_scope else ""
    for model_name in models[:max_models_try]:
        if time.time() >= deadline:
            break
        cb_key = f"vision_{scope_prefix}{provider_label}:{model_name}"
        if _is_model_in_cooldown(cb_key):
            continue

        payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.8,
            "max_tokens": 650,
        }
        try:
            req_timeout = min(timeout, max(6.0, deadline - time.time()))
            resp = _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=req_timeout)
            if resp.status_code != 200:
                last_err = f"{model_name} -> HTTP {resp.status_code}: {resp.text[:140]}"
                if resp.status_code in (400, 404):
                    _set_model_cooldown(cb_key, 3600.0)
                elif resp.status_code == 429:
                    _set_model_cooldown(cb_key, 600.0)
                elif resp.status_code in (401, 403, 502):
                    _set_model_cooldown(cb_key, 3600.0)
                continue

            data = resp.json()
            choices = data.get("choices", []) if isinstance(data, dict) else []
            if not choices:
                continue
            text = (choices[0].get("message", {}).get("content") or "").strip()
            if text:
                return text
        except Exception as exc:
            last_err = f"{model_name} -> {exc}"
            _set_model_cooldown(cb_key, 180.0)

    if last_err:
        _report_api_error_to_owner(bot, provider_label, last_err)
    return None


def _call_vision_groq(
    bot, history: List[dict], system_prompt: str, img_b64: str, deadline: float
) -> Optional[str]:
    nodes = _get_rotated_proxy_nodes()
    fallback_key = _pick_rotated_key("groq_key", GROQ_API_KEYS)

    if nodes:
        for node_idx, p_url, _, _ in nodes[:2]:
            if not p_url or time.time() >= deadline:
                continue
            res = _call_openai_vision_compatible(
                bot=bot,
                provider_label=f"Groq Vision (Proxy #{node_idx})",
                url=f"{p_url}/groq/v1/chat/completions",
                api_key=fallback_key or "proxy_managed",
                models=GROQ_VISION_MODELS,
                history=history,
                system_prompt=system_prompt,
                img_b64=img_b64,
                deadline=deadline,
                extra_headers=_build_proxy_headers(use_proxy=True),
                timeout=13,
                max_models_try=1,
                cb_scope=f"p{node_idx}",
            )
            if res:
                return res
        return None

    return _call_openai_vision_compatible(
        bot=bot,
        provider_label="Groq Vision",
        url="https://api.groq.com/openai/v1/chat/completions",
        api_key=fallback_key,
        models=GROQ_VISION_MODELS,
        history=history,
        system_prompt=system_prompt,
        img_b64=img_b64,
        deadline=deadline,
        timeout=14,
    )


def _call_vision_openrouter(
    bot, history: List[dict], system_prompt: str, img_b64: str, deadline: float
) -> Optional[str]:
    safe_title = (
        (BOT_NAME or "Telegram Chatbot")
        .encode("ascii", "ignore")
        .decode("ascii")
        .strip()
        or "Telegram Chatbot"
    )
    nodes = _get_rotated_proxy_nodes()
    fallback_key = _pick_rotated_key("openrouter_key", OPENROUTER_API_KEYS)

    if nodes:
        for node_idx, p_url, _, _ in nodes[:2]:
            if not p_url or time.time() >= deadline:
                continue
            res = _call_openai_vision_compatible(
                bot=bot,
                provider_label=f"OpenRouter Vision (Proxy #{node_idx})",
                url=f"{p_url}/openrouter/v1/chat/completions",
                api_key=fallback_key or "proxy_managed",
                models=OPENROUTER_VISION_MODELS,
                history=history,
                system_prompt=system_prompt,
                img_b64=img_b64,
                deadline=deadline,
                extra_headers=_build_proxy_headers({"X-Title": safe_title}, use_proxy=True),
                timeout=15,
                max_models_try=1,
                cb_scope=f"p{node_idx}",
            )
            if res:
                return res
        return None

    return _call_openai_vision_compatible(
        bot=bot,
        provider_label="OpenRouter Vision",
        url="https://openrouter.ai/api/v1/chat/completions",
        api_key=fallback_key,
        models=OPENROUTER_VISION_MODELS,
        history=history,
        system_prompt=system_prompt,
        img_b64=img_b64,
        deadline=deadline,
        extra_headers={"X-Title": safe_title},
        timeout=16,
    )


def _call_vision_cloudflare(
    bot, history: List[dict], system_prompt: str, img_b64: str, deadline: float
) -> Optional[str]:
    nodes = _get_rotated_proxy_nodes()
    if not nodes:
        return None

    for node_idx, p_url, acc_id, cf_key in nodes[:2]:
        if not acc_id or time.time() >= deadline:
            continue
        api_key = cf_key or ("proxy_managed" if p_url else "")
        if not api_key:
            continue
        base = f"{p_url}/cloudflare" if p_url else "https://api.cloudflare.com/client/v4"
        url = f"{base}/accounts/{acc_id}/ai/v1/chat/completions"
        res = _call_openai_vision_compatible(
            bot=bot,
            provider_label=f"Cloudflare Vision (#{node_idx})",
            url=url,
            api_key=api_key,
            models=CLOUDFLARE_VISION_MODELS,
            history=history,
            system_prompt=system_prompt,
            img_b64=img_b64,
            deadline=deadline,
            extra_headers=_build_proxy_headers(use_proxy=bool(p_url)),
            timeout=15,
            max_models_try=1,
            cb_scope=f"p{node_idx}",
        )
        if res:
            return res
    return None


def _call_vision_huggingface(
    bot, history: List[dict], system_prompt: str, img_b64: str, deadline: float
) -> Optional[str]:
    hf_key = _pick_rotated_key("hf_key", HUGGINGFACE_API_KEYS)
    return _call_openai_vision_compatible(
        bot=bot,
        provider_label="HuggingFace Vision",
        url="https://router.huggingface.co/v1/chat/completions",
        api_key=hf_key,
        models=HUGGINGFACE_VISION_MODELS,
        history=history,
        system_prompt=system_prompt,
        img_b64=img_b64,
        deadline=deadline,
        timeout=18,
    )


def _call_vision_zai(
    bot, history: List[dict], system_prompt: str, img_b64: str, deadline: float
) -> Optional[str]:
    return _call_openai_vision_compatible(
        bot=bot,
        provider_label="Z.AI Vision",
        url="https://api.z.ai/api/paas/v4/chat/completions",
        api_key=ZAI_API_KEY,
        models=ZAI_VISION_MODELS,
        history=history,
        system_prompt=system_prompt,
        img_b64=img_b64,
        deadline=deadline,
        timeout=16,
    )


def _call_rotated_vision_reply(
    bot, history: List[dict], system_prompt: str, img_bytes: bytes, deadline: float
) -> Optional[str]:
    global VISION_PROVIDER_INDEX
    img_b64 = base64.b64encode(img_bytes).decode("ascii")

    vision_providers: List[Tuple[str, Callable]] = [
        # ("groq", _call_vision_groq),
        ("gemini", _call_vision_gemini),
        ("openrouter", _call_vision_openrouter),
        ("cloudflare", _call_vision_cloudflare),
        ("huggingface", _call_vision_huggingface),
        ("zai", _call_vision_zai),
    ]
    with TURN_LOCK:
        start_idx = VISION_PROVIDER_INDEX % len(vision_providers)
        VISION_PROVIDER_INDEX += 1

    ordered = vision_providers[start_idx:] + vision_providers[:start_idx]
    for _, fn in ordered:
        if time.time() >= deadline:
            break
        res = fn(bot, history, system_prompt, img_b64, deadline)
        if res:
            return res
    return None


# ==============================================================================
# LỚP OCR DỰ PHÒNG (CHỈ CHẠY KHI CẢ 6 API VISION ĐỀU BẬN/LỖI)
# ==============================================================================
def _ocr_via_nutrient(img_bytes: bytes) -> Tuple[Optional[str], Optional[str], int]:
    if not NUTRIENT_API_KEY:
        return None, "Thiếu NUTRIENT_API_KEY", 0
    try:
        instructions = '{"parts":[{"file":"document"}],"output":{"type":"markdown"}}'
        resp = _HTTP_SESSION.post(
            "https://api.nutrient.io/build",
            headers={"Authorization": f"Bearer {NUTRIENT_API_KEY}"},
            data={"instructions": instructions},
            files={"document": ("image.jpg", img_bytes, "image/jpeg")},
            timeout=14,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}", resp.status_code
        txt = (resp.text or "").strip()
        return (txt if txt else None), None, 200
    except Exception as exc:
        return None, str(exc), 0


def _ocr_via_ocr_space(img_bytes: bytes) -> Tuple[Optional[str], Optional[str], int]:
    if not OCR_SPACE_API_KEY:
        return None, "Thiếu OCR_SPACE_API_KEY", 0
    try:
        resp = _HTTP_SESSION.post(
            "https://api.ocr.space/parse/image",
            headers={"apikey": OCR_SPACE_API_KEY},
            data={
                "language": "vnm",
                "isOverlayRequired": "false",
                "OCREngine": "2",
                "scale": "true",
            },
            files={"file": ("image.jpg", img_bytes, "image/jpeg")},
            timeout=14,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}", resp.status_code
        data = resp.json()
        if data.get("IsErroredOnProcessing"):
            err_msg = str(data.get("ErrorMessage") or "Lỗi xử lý OCR.Space")
            return None, err_msg, 400
        parsed_results = data.get("ParsedResults") or []
        texts = [
            (item.get("ParsedText") or "").strip()
            for item in parsed_results
            if (item.get("ParsedText") or "").strip()
        ]
        joined = "\n".join(texts).strip()
        return (joined if joined else None), None, 200
    except Exception as exc:
        return None, str(exc), 0


def _ocr_via_ninjas(img_bytes: bytes) -> Tuple[Optional[str], Optional[str], int]:
    if not NINJAS_API_KEY:
        return None, "Thiếu NINJAS_API_KEY", 0
    try:
        resp = _HTTP_SESSION.post(
            "https://api.api-ninjas.com/v1/imagetotext",
            headers={"X-Api-Key": NINJAS_API_KEY},
            files={"image": ("image.jpg", img_bytes, "image/jpeg")},
            timeout=12,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}", resp.status_code
        items = resp.json()
        if not isinstance(items, list):
            return None, "Phản hồi API Ninjas không hợp lệ", 400
        words = [x.get("text", "") for x in items if isinstance(x, dict) and x.get("text")]
        joined = " ".join(words).strip()
        return (joined if joined else None), None, 200
    except Exception as exc:
        return None, str(exc), 0


def _fallback_ocr_text(bot, img_bytes: bytes) -> Optional[str]:
    global OCR_PROVIDER_INDEX
    ocr_providers = [
        ("Nutrient OCR/Markdown API", _ocr_via_nutrient),
        ("OCR.Space API", _ocr_via_ocr_space),
        ("API Ninjas Image-to-Text", _ocr_via_ninjas),
    ]
    with TURN_LOCK:
        start_idx = OCR_PROVIDER_INDEX % len(ocr_providers)
        OCR_PROVIDER_INDEX += 1

    ordered = ocr_providers[start_idx:] + ocr_providers[:start_idx]
    for label, fn in ordered:
        cb_key = f"ocr:{label}"
        if _is_model_in_cooldown(cb_key):
            continue
        extracted_text, err, status_code = fn(img_bytes)
        if extracted_text:
            return extracted_text[:2000]
        if err and not err.startswith("Thiếu "):
            _set_model_cooldown(cb_key, 21600.0 if status_code in (401, 403) else 600.0)
            _report_api_error_to_owner(bot, label, err)
    return None


# ==============================================================================
# PIPELINE 3: API TIỆN ÍCH (THỜI TIẾT, NGÔN NGỮ, ANIME/MANGA) & WEB SEARCH
# ==============================================================================
_WMO_WEATHER_CODES = {
    0: "Trời quang đãng",
    1: "Ít mây",
    2: "Có mây rải rác",
    3: "Nhiều mây âm u",
    45: "Có sương mù",
    48: "Sương mù dày",
    51: "Mưa phùn nhẹ",
    53: "Mưa phùn vừa",
    55: "Mưa phùn dày",
    61: "Mưa nhẹ",
    63: "Mưa vừa",
    65: "Mưa to",
    71: "Tuyết rơi nhẹ",
    73: "Tuyết rơi vừa",
    75: "Tuyết rơi dày",
    80: "Mưa rào nhẹ",
    81: "Mưa rào vừa",
    82: "Mưa rào to",
    95: "Có dông sét",
    96: "Dông kèm mưa đá nhẹ",
    99: "Dông kèm mưa đá lớn",
}

_SEARCH_TRIGGER_KEYWORDS = (
    "hôm nay", "hiện tại", "mới nhất", "gần đây", "bây giờ", "vừa qua", "2025", "2026", "2027",
    "tin tức", "thời tiết", "nhiệt độ", "dự báo", "trời mưa", "nắng không", "độ ẩm", "bao nhiêu độ",
    "giá vàng", "tỷ giá", "usd", "bitcoin", "chứng khoán",
    "lịch thi đấu", "kết quả", "tỷ số", "bóng đá", "world cup", "chung kết",
    "là ai", "là gì", "ở đâu", "khi nào", "bao nhiêu", "cách làm", "hướng dẫn", "so sánh",
    "review", "đánh giá", "cập nhật", "ra mắt", "phiên bản", "luật", "quy định", "điểm chuẩn",
    "tìm", "tra cứu", "google", "search", "xem giúp", "check", "thông tin", "sự kiện", "phim", "nhạc",
    "bài hát", "ca sĩ", "album", "virus", "link độc", "mã độc", "ip", "vị trí ip", "định vị ip",
    "dịch", "translate", "tiếng anh", "tiếng việt", "tiếng nhật", "tiếng trung", "tiếng hàn",
    "từ điển", "nghĩa của từ", "define", "phát âm", "anime", "manga", "hoạt hình", "myanimelist",
)

_TIME_ONLY_REGEX = re.compile(
    r"^(?:thư\s+ơi|ơi\s+thư|thư)?\s*(?:bây giờ|giờ|hiện tại|hôm nay)?\s*(?:là)?\s*"
    r"(?:mấy giờ|thứ mấy|ngày mấy|ngày bao nhiêu|ngày nào)[\s\?\!\.]*$",
    flags=re.IGNORECASE,
)


def _extract_weather_city(user_text: str) -> str:
    text = re.sub(r"@\w+", "", user_text or "")
    text = re.sub(r"\bthư\b", "", text, flags=re.IGNORECASE)

    m = re.search(
        r"(?:thời tiết|nhiệt độ|dự báo|ở|tại|khu vực|tỉnh|thành phố)\s+([a-zA-ZÀ-ỹ0-9\s\-]{2,35})",
        text,
        flags=re.IGNORECASE,
    )
    if m:
        candidate = m.group(1)
        candidate = re.split(
            r"\b(?:hôm nay|ngày mai|bây giờ|hiện tại|lúc này|như nào|thế nào|ra sao|có mưa|mưa không|nắng không|bao nhiêu|mấy độ|không|ạ|nhỉ|nhé|vậy|thế)\b|[?!.,;]",
            candidate,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()
        if len(candidate) >= 2:
            return candidate
    return "Hà Nội"


def _fetch_weather_open_meteo(city: str) -> Optional[str]:
    try:
        geo_resp = _util_http_get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1, "language": "vi", "format": "json"},
            timeout=5.0,
        )
        if geo_resp.status_code != 200:
            return None
        results = (geo_resp.json() or {}).get("results") or []
        if not results:
            return None

        place = results[0]
        lat, lon = place.get("latitude"), place.get("longitude")
        loc_name = place.get("name") or city
        country = place.get("country") or ""

        fc_resp = _util_http_get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "Asia/Bangkok",
                "forecast_days": 2,
            },
            timeout=5.0,
        )
        if fc_resp.status_code != 200:
            return None

        data = fc_resp.json() or {}
        cur = data.get("current") or {}
        daily = data.get("daily") or {}

        temp = cur.get("temperature_2m")
        feels = cur.get("apparent_temperature")
        hum = cur.get("relative_humidity_2m")
        wind = cur.get("wind_speed_10m")
        wcode = cur.get("weather_code")
        desc = _WMO_WEATHER_CODES.get(wcode, "Ổn định")

        t_max = (daily.get("temperature_2m_max") or [None])[0]
        t_min = (daily.get("temperature_2m_min") or [None])[0]
        rain_prob = (daily.get("precipitation_probability_max") or [None])[0]

        loc_display = f"{loc_name}, {country}".strip(", ")
        return (
            f"[Thời tiết Open-Meteo - {loc_display}]: Hiện tại {temp}°C (cảm giác như {feels}°C), "
            f"{desc}, độ ẩm {hum}%, gió {wind} km/h. "
            f"Trong ngày: thấp nhất {t_min}°C, cao nhất {t_max}°C, khả năng mưa {rain_prob}%."
        )
    except Exception:
        return None


def _fetch_weather_wttr(city: str) -> Optional[str]:
    try:
        encoded_city = urllib.parse.quote(city)
        resp = _util_http_get(
            f"https://wttr.in/{encoded_city}",
            params={"format": "j1", "lang": "vi"},
            timeout=5.5,
        )
        if resp.status_code != 200:
            return None
        data = resp.json() or {}
        cur_list = data.get("current_condition") or []
        if not cur_list:
            return None
        cur = cur_list[0]
        temp = cur.get("temp_C")
        feels = cur.get("FeelsLikeC")
        hum = cur.get("humidity")
        wind = cur.get("windspeedKmph")
        desc_vi = (cur.get("lang_vi") or [{}])[0].get("value")
        desc_en = (cur.get("weatherDesc") or [{}])[0].get("value")
        desc = desc_vi or desc_en or "Ổn định"

        return (
            f"[Thời tiết wttr.in - {city}]: Hiện tại {temp}°C (cảm giác {feels}°C), "
            f"{desc}, độ ẩm {hum}%, gió {wind} km/h."
        )
    except Exception:
        return None


def _lookup_weather_rotated(user_text: str) -> Optional[str]:
    global WEATHER_PROVIDER_INDEX
    lower_t = (user_text or "").lower()
    if not any(
        k in lower_t
        for k in ("thời tiết", "nhiệt độ", "dự báo", "trời mưa", "nắng không", "độ ẩm", "bao nhiêu độ", "mấy độ")
    ):
        return None

    city = _extract_weather_city(user_text)
    providers = [_fetch_weather_open_meteo, _fetch_weather_wttr]
    with TURN_LOCK:
        start_idx = WEATHER_PROVIDER_INDEX % len(providers)
        WEATHER_PROVIDER_INDEX += 1

    for fn in providers[start_idx:] + providers[:start_idx]:
        res = fn(city)
        if res:
            return res
    return None


def _lookup_translation_mymemory(user_text: str) -> Optional[str]:
    lower_t = (user_text or "").lower()
    if not any(k in lower_t for k in ("dịch", "translate", "sang tiếng", "tiếng anh là gì", "tiếng việt là gì")):
        return None

    target_lang = "en"
    if any(k in lower_t for k in ("sang tiếng việt", "tiếng việt là gì", "dịch sang việt", "dịch ra tiếng việt")):
        target_lang = "vi"
    elif any(k in lower_t for k in ("sang tiếng nhật", "tiếng nhật là gì")):
        target_lang = "ja"
    elif any(k in lower_t for k in ("sang tiếng trung", "tiếng trung là gì")):
        target_lang = "zh-CN"
    elif any(k in lower_t for k in ("sang tiếng hàn", "tiếng hàn là gì")):
        target_lang = "ko"
    elif any(k in lower_t for k in ("sang tiếng pháp", "tiếng pháp là gì")):
        target_lang = "fr"

    quoted = re.search(r"[\"“”'`]([^\"“”'`]{2,350})[\"“”'`]", user_text)
    if quoted:
        phrase = quoted.group(1).strip()
    else:
        cleaned = re.sub(r"@\w+", "", user_text)
        cleaned = re.sub(
            r"\b(?:thư\s+ơi|thư|dịch\s+giúp|dịch\s+hộ|dịch\s+câu|dịch\s+từ|dịch|translate|"
            r"sang\s+tiếng\s+\w+|ra\s+tiếng\s+\w+|tiếng\s+\w+\s+là\s+gì|giúp\s+t|hộ\s+mình)\b",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
        phrase = re.sub(r"\s+", " ", cleaned).strip(" :?!.,")

    if not phrase or len(phrase) > 400:
        return None

    is_ascii = all(ord(c) < 128 for c in phrase)
    src_lang = "en" if is_ascii else "vi"
    if src_lang == target_lang:
        target_lang = "vi" if src_lang == "en" else "en"

    try:
        resp = _util_http_get(
            "https://api.mymemory.translated.net/get",
            params={"q": phrase, "langpair": f"{src_lang}|{target_lang}"},
            timeout=5.5,
        )
        if resp.status_code != 200:
            return None
        data = resp.json() or {}
        translated = ((data.get("responseData") or {}).get("translatedText") or "").strip()
        if not translated or translated.lower() == phrase.lower():
            return None
        return f"[Dịch thuật MyMemory ({src_lang}->{target_lang})]: '{phrase}' => '{translated}'"
    except Exception:
        return None


def _lookup_free_dictionary(user_text: str) -> Optional[str]:
    lower_t = (user_text or "").lower()
    if not any(k in lower_t for k in ("từ điển", "nghĩa của từ", "define", "phát âm", "cách đọc")):
        return None

    quoted = re.search(r"[\"“”'`]([a-zA-Z\-]{2,30})[\"“”'`]", user_text)
    word = quoted.group(1) if quoted else ""
    if not word:
        m = re.search(
            r"(?:từ điển|nghĩa của từ|define|phát âm|cách đọc|từ)\s+([a-zA-Z\-]{2,30})\b",
            user_text,
            flags=re.IGNORECASE,
        )
        if m:
            word = m.group(1)

    if not word or word.lower() in ("cua", "tieng", "anh", "viet", "nay", "la", "gi"):
        return None

    try:
        resp = _util_http_get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(word.lower())}",
            timeout=5.0,
        )
        if resp.status_code != 200:
            return None
        arr = resp.json()
        if not isinstance(arr, list) or not arr:
            return None

        entry = arr[0]
        phonetic = entry.get("phonetic") or ""
        if not phonetic:
            for ph in entry.get("phonetics") or []:
                if ph.get("text"):
                    phonetic = ph["text"]
                    break

        meanings_lines = []
        for m_item in (entry.get("meanings") or [])[:2]:
            pos = m_item.get("partOfSpeech") or ""
            defs = m_item.get("definitions") or []
            if defs:
                d_txt = defs[0].get("definition") or ""
                ex_txt = defs[0].get("example") or ""
                line = f"({pos}) {d_txt}"
                if ex_txt:
                    line += f" | VD: {ex_txt}"
                meanings_lines.append(line)

        if not meanings_lines:
            return None
        return (
            f"[Từ điển Free Dictionary - {entry.get('word', word)} {phonetic}]: "
            + " ; ".join(meanings_lines)
        )
    except Exception:
        return None


def _lookup_jikan_anime_manga(user_text: str) -> Optional[str]:
    lower_t = (user_text or "").lower()
    if not any(k in lower_t for k in ("anime", "manga", "hoạt hình nhật", "myanimelist", "jikan")):
        return None

    is_manga = "manga" in lower_t and "anime" not in lower_t
    endpoint = "manga" if is_manga else "anime"

    cleaned = re.sub(r"@\w+", "", user_text)
    cleaned = re.sub(
        r"\b(?:thư\s+ơi|thư|tìm|tra|xem|giới thiệu|review|đánh giá|thông tin|về|bộ|phim|truyện|"
        r"anime|manga|hoạt hình nhật|myanimelist|jikan|hay không|có hay không|là gì|nội dung)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    query = re.sub(r"\s+", " ", cleaned).strip(" :?!.,\"'")
    if len(query) < 2:
        return None

    try:
        resp = _util_http_get(
            f"https://api.jikan.moe/v4/{endpoint}",
            params={"q": query[:80], "limit": 2, "sfw": "true"},
            timeout=6.0,
        )
        if resp.status_code != 200:
            return None
        items = (resp.json() or {}).get("data") or []
        if not items:
            return None

        lines = []
        for it in items[:2]:
            title = it.get("title") or it.get("title_english") or ""
            score = it.get("score") or "N/A"
            status = it.get("status") or ""
            count_val = it.get("chapters") if is_manga else it.get("episodes")
            count_lbl = "chương" if is_manga else "tập"
            genres = ", ".join(g.get("name", "") for g in (it.get("genres") or [])[:4])
            synopsis = re.sub(r"\s+", " ", (it.get("synopsis") or "")).strip()[:200]
            lines.append(
                f"- {title} | Điểm MAL: {score} | {count_val or '?'} {count_lbl} ({status}) | "
                f"Thể loại: {genres} | Tóm tắt: {synopsis}..."
            )
        return f"[Jikan {endpoint.upper()} Search]:\n" + "\n".join(lines)
    except Exception:
        return None


def _needs_web_search(user_text: str) -> bool:
    clean = (user_text or "").strip().lower()
    if len(clean) < 6 or _TIME_ONLY_REGEX.match(clean):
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
    q = re.sub(r"@\w+", "", user_text or "")
    q = re.sub(r"\bthư\b", "", q, flags=re.IGNORECASE)
    q = re.sub(r"\s+", " ", q).strip(" ,.?!;:-")
    return q[:180]


def _search_wikipedia_rest(query: str) -> Optional[str]:
    clean_q = re.sub(
        r"^(?:ai là|là ai|là gì|cho hỏi|tìm hiểu về|thông tin về|giải thích về)\s+",
        "",
        query.strip(),
        flags=re.IGNORECASE,
    ).strip(" ?.")
    if not clean_q:
        return None

    for lang in ("vi", "en"):
        try:
            search_resp = _util_http_get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={
                    "action": "opensearch",
                    "search": clean_q,
                    "limit": 1,
                    "namespace": 0,
                    "format": "json",
                },
                timeout=5.5,
            )
            if search_resp.status_code != 200:
                continue
            arr = search_resp.json()
            if not isinstance(arr, list) or len(arr) < 2 or not arr[1]:
                continue
            page_title = arr[1][0]
            encoded_title = urllib.parse.quote(page_title.replace(" ", "_"))
            summary_resp = _util_http_get(
                f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{encoded_title}",
                timeout=5.5,
            )
            if summary_resp.status_code == 200:
                sdata = summary_resp.json()
                extract = (sdata.get("extract") or "").strip()
                if extract:
                    return f"[Wikipedia ({lang.upper()}) - {page_title}]: {extract[:550]}"
        except Exception:
            continue
    return None


def _lookup_virustotal(bot, user_text: str) -> Optional[str]:
    if not VIRUSTOTAL_API_KEY:
        return None
    lower_t = user_text.lower()
    url_match = re.search(r"(https?://[^\s<>\"']+)", user_text)
    hash_match = re.search(r"\b([a-fA-F0-9]{32}|[a-fA-F0-9]{40}|[a-fA-F0-9]{64})\b", user_text)

    if not url_match and not (
        hash_match and any(k in lower_t for k in ("virus", "check", "an toàn", "mã độc", "scan", "hash"))
    ):
        return None

    headers = {"x-apikey": VIRUSTOTAL_API_KEY, "Accept": "application/json"}
    try:
        if url_match:
            target_url = url_match.group(1).rstrip(".,;:!?)")
            url_id = base64.urlsafe_b64encode(target_url.encode("utf-8")).decode("ascii").rstrip("=")
            resp = _util_http_get(
                f"https://www.virustotal.com/api/v3/urls/{url_id}",
                headers=headers,
                timeout=7.0,
            )
            if resp.status_code == 200:
                stats = (
                    (resp.json().get("data") or {})
                    .get("attributes", {})
                    .get("last_analysis_stats", {})
                )
                if stats:
                    return (
                        f"[VirusTotal URL Check - {target_url}]: "
                        f"Độc hại={stats.get('malicious', 0)}, Đáng ngờ={stats.get('suspicious', 0)}, "
                        f"An toàn={stats.get('harmless', 0)}, Chưa phân loại={stats.get('undetected', 0)}"
                    )
        elif hash_match:
            fhash = hash_match.group(1)
            resp = _util_http_get(
                f"https://www.virustotal.com/api/v3/files/{fhash}",
                headers=headers,
                timeout=7.0,
            )
            if resp.status_code == 200:
                stats = (
                    (resp.json().get("data") or {})
                    .get("attributes", {})
                    .get("last_analysis_stats", {})
                )
                if stats:
                    return (
                        f"[VirusTotal File Check - {fhash}]: "
                        f"Độc hại={stats.get('malicious', 0)}, Đáng ngờ={stats.get('suspicious', 0)}, "
                        f"An toàn={stats.get('harmless', 0)}"
                    )
    except Exception as exc:
        _report_api_error_to_owner(bot, "VirusTotal API", str(exc))
    return None


def _lookup_ip_geolocation(user_text: str) -> Optional[str]:
    ip_match = re.search(r"\b((?:\d{1,3}\.){3}\d{1,3})\b", user_text)
    if not ip_match:
        return None
    ip_addr = ip_match.group(1)
    try:
        resp = _util_http_get(
            f"http://ip-api.com/json/{ip_addr}",
            params={"fields": "status,country,regionName,city,isp,org,as,query"},
            timeout=5.5,
        )
        if resp.status_code == 200:
            d = resp.json()
            if d.get("status") == "success":
                return (
                    f"[IP Geolocation - {d.get('query')}]: Quốc gia={d.get('country')}, "
                    f"Khu vực={d.get('regionName')}, Thành phố={d.get('city')}, "
                    f"Nhà mạng/ISP={d.get('isp')} ({d.get('org')})"
                )
    except Exception:
        pass
    return None


def _search_itunes_api(query: str) -> Optional[str]:
    try:
        resp = _util_http_get(
            "https://itunes.apple.com/search",
            params={"term": query, "country": "VN", "media": "music", "limit": 3},
            timeout=5.5,
        )
        if resp.status_code != 200:
            return None
        results = resp.json().get("results") or []
        if not results:
            return None
        lines = []
        for item in results[:3]:
            track = item.get("trackName") or item.get("collectionName") or ""
            artist = item.get("artistName") or ""
            album = item.get("collectionName") or ""
            rel_date = (item.get("releaseDate") or "")[:10]
            lines.append(f"- {track} | Ca sĩ: {artist} | Album: {album} ({rel_date})")
        return "[iTunes Music Search]:\n" + "\n".join(lines)
    except Exception:
        return None


def _search_deezer_api(query: str) -> Optional[str]:
    try:
        resp = _util_http_get(
            "https://api.deezer.com/search",
            params={"q": query, "limit": 3},
            timeout=5.5,
        )
        if resp.status_code != 200:
            return None
        results = resp.json().get("data") or []
        if not results:
            return None
        lines = []
        for item in results[:3]:
            track = item.get("title") or ""
            artist = (item.get("artist") or {}).get("name") or ""
            album = (item.get("album") or {}).get("title") or ""
            lines.append(f"- {track} | Ca sĩ: {artist} | Album: {album}")
        return "[Deezer Music Search]:\n" + "\n".join(lines)
    except Exception:
        return None


def _lookup_music_rotated(user_text: str) -> Optional[str]:
    global MUSIC_PROVIDER_INDEX
    lower_t = user_text.lower()
    if not any(k in lower_t for k in ("bài hát", "nhạc", "ca sĩ", "album", "mv", "lyrics", "lời bài", "itunes", "deezer")):
        return None

    clean_q = re.sub(
        r"\b(?:bài hát|nhạc|ca sĩ|album|thư|tìm|cho|hỏi|của|là|gì|ai)\b",
        " ",
        user_text,
        flags=re.IGNORECASE,
    )
    clean_q = re.sub(r"\s+", " ", clean_q).strip(" ?.,")
    if len(clean_q) < 2:
        return None

    music_providers = [_search_itunes_api, _search_deezer_api]
    with TURN_LOCK:
        start_idx = MUSIC_PROVIDER_INDEX % len(music_providers)
        MUSIC_PROVIDER_INDEX += 1

    for fn in music_providers[start_idx:] + music_providers[:start_idx]:
        res = fn(clean_q)
        if res:
            return res
    return None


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
            timeout=8,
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
            timeout=8,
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
        resp = _util_http_get(
            "https://serpapi.com/search.json",
            params={
                "q": query,
                "api_key": SERPAPI_API_KEY,
                "hl": "vi",
                "gl": "vn",
                "num": 4,
            },
            timeout=12.0,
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
                "freshness": "oneMonth",
                "summary": True,
                "count": 4,
            },
            timeout=8,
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
    global SEARCH_PROVIDER_INDEX
    if not _needs_web_search(user_text):
        return None

    collected_blocks: List[str] = []

    weather_info = _lookup_weather_rotated(user_text)
    if weather_info:
        collected_blocks.append(weather_info)

    trans_info = _lookup_translation_mymemory(user_text)
    if trans_info:
        collected_blocks.append(trans_info)

    dict_info = _lookup_free_dictionary(user_text)
    if dict_info:
        collected_blocks.append(dict_info)

    jikan_info = _lookup_jikan_anime_manga(user_text)
    if jikan_info:
        collected_blocks.append(jikan_info)

    vt_info = _lookup_virustotal(bot, user_text)
    if vt_info:
        collected_blocks.append(vt_info)

    ip_info = _lookup_ip_geolocation(user_text)
    if ip_info:
        collected_blocks.append(ip_info)

    music_info = _lookup_music_rotated(user_text)
    if music_info:
        collected_blocks.append(music_info)

    query = _build_search_query(user_text)
    if query and not collected_blocks:
        providers = [
            ("Tavily Search API", _search_tavily),
            ("SerpAPI (Google Search)", _search_serpapi),
            ("LangSearch API", _search_langsearch),
            ("Exa AI Search API", _search_exa),
        ]
        with TURN_LOCK:
            start_idx = SEARCH_PROVIDER_INDEX % len(providers)
            SEARCH_PROVIDER_INDEX += 1

        ordered = providers[start_idx:] + providers[:start_idx]
        for name, fn in ordered:
            cb_key = f"search:{name}"
            if _is_model_in_cooldown(cb_key):
                continue
            result, err = fn(query)
            if result:
                collected_blocks.append(result)
                break
            if err and not err.startswith("Thiếu "):
                _set_model_cooldown(cb_key, 300.0)
                if "timed out" not in err.lower() and "timeout" not in err.lower():
                    _report_api_error_to_owner(bot, name, err)

        if not collected_blocks:
            wiki_res = _search_wikipedia_rest(query)
            if wiki_res:
                collected_blocks.append(wiki_res)

    if not collected_blocks:
        return None
    return "\n\n".join(collected_blocks)[:1300]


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
# CÁC HÀM GỌI NHÀ CUNG CẤP AI TEXT (XOAY VÒNG 10 PROXY WORKERS + MULTI-KEY)
# ==============================================================================
def _is_complex_request(user_text: str, has_extra_ctx: bool) -> bool:
    clean = (user_text or "").strip()
    if len(clean) >= 130 or has_extra_ctx:
        return True
    hard_markers = (
        "phân tích", "giải thích", "tại sao", "vì sao", "so sánh", "lập trình", "code",
        "viết bài", "tóm tắt", "chứng minh", "cơ chế", "ưu nhược điểm", "chi tiết", "sâu",
    )
    lower_q = clean.lower()
    return any(m in lower_q for m in hard_markers)


def _call_gemini(
    bot, history: List[dict], system_prompt: str, is_heavy: bool, deadline: float
) -> Optional[str]:
    global GEMINI_LITE_INDEX
    api_key = _pick_rotated_key("gemini_key", GEMINI_API_KEYS)
    if not api_key:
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
            "maxOutputTokens": 650,
        },
    }

    last_err = ""
    for model_name in models_to_try:
        if time.time() >= deadline:
            break
        cb_key = f"gemini:{model_name}"
        if _is_model_in_cooldown(cb_key):
            continue

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key}"
        )
        try:
            req_timeout = min(18.0, max(6.0, deadline - time.time()))
            resp = _HTTP_SESSION.post(url, json=payload, timeout=req_timeout)
            if resp.status_code != 200:
                last_err = f"{model_name} -> HTTP {resp.status_code}: {resp.text[:140]}"
                LOGGER.warning(f"Gemini ({model_name}) lỗi {resp.status_code}: {resp.text[:180]}")
                if resp.status_code in (400, 404):
                    _set_model_cooldown(cb_key, 3600.0)
                elif resp.status_code == 429:
                    _set_model_cooldown(cb_key, 600.0)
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
            _set_model_cooldown(cb_key, 180.0)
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
    deadline: float,
    extra_headers: Optional[dict] = None,
    report_errors: bool = True,
    timeout: int = 14,
    max_models_try: int = 3,
    cb_scope: str = "",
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
    scope_prefix = f"{cb_scope}:" if cb_scope else ""
    provider_cb_key = f"{scope_prefix}{provider_label}:__org_restricted__"
    if _is_model_in_cooldown(provider_cb_key):
        return None
    for model_name in models[:max_models_try]:
        if time.time() >= deadline:
            break
        cb_key = f"{scope_prefix}{provider_label}:{model_name}"
        if _is_model_in_cooldown(cb_key):
            continue

        payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.85,
            "max_tokens": 650,
        }
        try:
            req_timeout = min(timeout, max(5.0, deadline - time.time()))
            resp = _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=req_timeout)
            if resp.status_code != 200:
                err_body = resp.text[:180]
                last_err = f"{model_name} -> HTTP {resp.status_code}: {err_body[:140]}"
                LOGGER.warning(
                    f"{provider_label} ({model_name}) lỗi {resp.status_code}: {err_body}"
                )
                if "organization has been restricted" in err_body.lower():
                    _set_model_cooldown(provider_cb_key, 86400.0)
                    break
                if resp.status_code in (400, 404):
                    _set_model_cooldown(cb_key, 3600.0)
                elif resp.status_code == 429:
                    _set_model_cooldown(cb_key, 600.0)
                elif resp.status_code in (401, 403, 502):
                    _set_model_cooldown(cb_key, 3600.0)
                continue
            body_txt = (resp.text or "").strip()
            if not body_txt:
                last_err = f"{model_name} -> HTTP 200 nhưng body rỗng"
                continue
            try:
                data = resp.json()
            except ValueError:
                last_err = f"{model_name} -> Phản hồi không hợp lệ (non-JSON): {body_txt[:80]}"
                _set_model_cooldown(cb_key, 600.0)
                LOGGER.warning(f"{provider_label} ({model_name}) trả về non-JSON: {body_txt[:120]}")
                continue

            if not isinstance(data, dict):
                last_err = f"{model_name} -> Định dạng phản hồi không hợp lệ"
                continue

            choices = data.get("choices", [])
            if not choices:
                err_obj = data.get("error") or {}
                err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                last_err = f"{model_name} -> {err_msg or 'Thiếu choices trong phản hồi'}"
                continue
            text = (choices[0].get("message", {}).get("content") or "").strip()
            if text:
                return text
        except Exception as exc:
            last_err = f"{model_name} -> {exc}"
            _set_model_cooldown(cb_key, 180.0)
            LOGGER.warning(f"Lỗi ngoại lệ {provider_label} ({model_name}): {exc}")

    if last_err and report_errors:
        _report_api_error_to_owner(bot, provider_label, last_err)
    return None


def _call_groq(
    bot, history: List[dict], system_prompt: str, is_heavy: bool, deadline: float
) -> Optional[str]:
    models = GROQ_HEAVY_MODELS if is_heavy else GROQ_MEDIUM_MODELS
    nodes = _get_rotated_proxy_nodes()
    fallback_key = _pick_rotated_key("groq_key", GROQ_API_KEYS)

    if nodes:
        for node_idx, p_url, _, _ in nodes[:2]:
            if not p_url or time.time() >= deadline:
                continue
            res = _call_openai_compatible(
                bot=bot,
                provider_label=f"Groq API (Proxy #{node_idx})",
                url=f"{p_url}/groq/v1/chat/completions",
                api_key=fallback_key or "proxy_managed",
                models=models,
                history=history,
                system_prompt=system_prompt,
                deadline=deadline,
                extra_headers=_build_proxy_headers(use_proxy=True),
                timeout=10,
                max_models_try=2,
                cb_scope=f"p{node_idx}",
            )
            if res:
                return res
        return None

    return _call_openai_compatible(
        bot=bot,
        provider_label="Groq API",
        url="https://api.groq.com/openai/v1/chat/completions",
        api_key=fallback_key,
        models=models,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=11,
    )


def _call_openrouter(
    bot, history: List[dict], system_prompt: str, is_heavy: bool, deadline: float
) -> Optional[str]:
    safe_title = (
        (BOT_NAME or "Telegram Chatbot")
        .encode("ascii", "ignore")
        .decode("ascii")
        .strip()
        or "Telegram Chatbot"
    )
    models = OPENROUTER_HEAVY_MODELS if is_heavy else OPENROUTER_MEDIUM_MODELS
    nodes = _get_rotated_proxy_nodes()
    fallback_key = _pick_rotated_key("openrouter_key", OPENROUTER_API_KEYS)

    if nodes:
        for node_idx, p_url, _, _ in nodes[:2]:
            if not p_url or time.time() >= deadline:
                continue
            res = _call_openai_compatible(
                bot=bot,
                provider_label=f"OpenRouter API (Proxy #{node_idx})",
                url=f"{p_url}/openrouter/v1/chat/completions",
                api_key=fallback_key or "proxy_managed",
                models=models,
                history=history,
                system_prompt=system_prompt,
                deadline=deadline,
                extra_headers=_build_proxy_headers({"X-Title": safe_title}, use_proxy=True),
                timeout=13,
                max_models_try=2,
                cb_scope=f"p{node_idx}",
            )
            if res:
                return res
        return None

    return _call_openai_compatible(
        bot=bot,
        provider_label="OpenRouter API",
        url="https://openrouter.ai/api/v1/chat/completions",
        api_key=fallback_key,
        models=models,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        extra_headers={"X-Title": safe_title},
        timeout=14,
    )


def _call_github_models(
    bot, history: List[dict], system_prompt: str, is_heavy: bool, deadline: float
) -> Optional[str]:
    models = GITHUB_HEAVY_MODELS if is_heavy else GITHUB_MEDIUM_MODELS
    gh_key = _pick_rotated_key("github_key", GITHUB_MODELS_KEYS)
    return _call_openai_compatible(
        bot=bot,
        provider_label="GitHub Models API",
        url="https://models.github.ai/inference/chat/completions",
        api_key=gh_key,
        models=models,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        extra_headers={"X-GitHub-Api-Version": "2022-11-28"},
        timeout=13,
    )


def _call_cloudflare(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float
) -> Optional[str]:
    nodes = _get_rotated_proxy_nodes()
    if not nodes:
        return None

    for node_idx, p_url, acc_id, cf_key in nodes[:2]:
        if not acc_id or time.time() >= deadline:
            continue
        api_key = cf_key or ("proxy_managed" if p_url else "")
        if not api_key:
            continue
        base = f"{p_url}/cloudflare" if p_url else "https://api.cloudflare.com/client/v4"
        url = f"{base}/accounts/{acc_id}/ai/v1/chat/completions"
        res = _call_openai_compatible(
            bot=bot,
            provider_label=f"Cloudflare Workers AI (#{node_idx})",
            url=url,
            api_key=api_key,
            models=[CLOUDFLARE_TEXT_MODEL],
            history=history,
            system_prompt=system_prompt,
            deadline=deadline,
            extra_headers=_build_proxy_headers(use_proxy=bool(p_url)),
            timeout=11,
            max_models_try=1,
            cb_scope=f"p{node_idx}",
        )
        if res:
            return res
    return None


def _call_zai(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float
) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Z.AI API",
        url="https://api.z.ai/api/paas/v4/chat/completions",
        api_key=ZAI_API_KEY,
        models=ZAI_TEXT_MODELS,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=12,
    )


def _call_kilo(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float
) -> Optional[str]:
    _check_kilo_key_expiry_reminder(bot)
    return _call_openai_compatible(
        bot=bot,
        provider_label="Kilo AI Gateway",
        url="https://api.kilo.ai/api/gateway/chat/completions",
        api_key=KILO_API_KEY,
        models=KILO_MODELS,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=12,
    )


def _call_codex_fosta_tanh(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float
) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Codex Fosta (tanh)",
        url=f"{CODEX_FOSTA_BASE_URL}/chat/completions",
        api_key=CODEX_FOSTA_TANH_KEY,
        models=CODEX_FOSTA_MODELS,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=15,
    )


def _call_codex_fosta_sang1(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float
) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Codex Fosta (sang1)",
        url=f"{CODEX_FOSTA_BASE_URL}/chat/completions",
        api_key=CODEX_FOSTA_SANG1_KEY,
        models=CODEX_FOSTA_MODELS,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=15,
    )


def _call_codex_fosta_sang2(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float
) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Codex Fosta (sang2)",
        url=f"{CODEX_FOSTA_BASE_URL}/chat/completions",
        api_key=CODEX_FOSTA_SANG2_KEY,
        models=CODEX_FOSTA_MODELS,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=15,
    )


def _call_codex_fosta_manhqn(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float
) -> Optional[str]:
    return _call_openai_compatible(
        bot=bot,
        provider_label="Codex Fosta (manhqn)",
        url=f"{CODEX_FOSTA_BASE_URL}/chat/completions",
        api_key=CODEX_FOSTA_MANHQN_KEY,
        models=CODEX_FOSTA_MODELS,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=15,
    )


def _build_interleaved_provider_chain() -> List[Tuple[str, Callable]]:
    global ROTATION_STEP_INDEX, SECONDARY_PROVIDER_INDEX, MAIN_CYCLE_COUNT

    regular_secondaries: List[Tuple[str, Callable]] = [
        ("groq", _call_groq),
        ("cloudflare", _call_cloudflare),
        ("openrouter", _call_openrouter),
        ("github", _call_github_models),
        ("zai", _call_zai),
        ("kilo", _call_kilo),
        ("codex_tanh", _call_codex_fosta_tanh),
    ]
    n_sec = len(regular_secondaries)

    with TURN_LOCK:
        step = ROTATION_STEP_INDEX
        ROTATION_STEP_INDEX += 1

        sec_idx = SECONDARY_PROVIDER_INDEX % n_sec
        special_codex_provider: Optional[Tuple[str, Callable]] = None

        if step % 2 == 1:
            SECONDARY_PROVIDER_INDEX += 1
            if SECONDARY_PROVIDER_INDEX % n_sec == 0:
                MAIN_CYCLE_COUNT += 1
                cycle_mod10 = ((MAIN_CYCLE_COUNT - 1) % 10) + 1
                if cycle_mod10 == 3:
                    special_codex_provider = ("codex_sang1", _call_codex_fosta_sang1)
                elif cycle_mod10 == 6:
                    special_codex_provider = ("codex_sang2", _call_codex_fosta_sang2)
                elif cycle_mod10 == 10:
                    special_codex_provider = ("codex_manhqn", _call_codex_fosta_manhqn)

    rotated_secondaries = regular_secondaries[sec_idx:] + regular_secondaries[:sec_idx]
    if special_codex_provider:
        rotated_secondaries = [special_codex_provider] + rotated_secondaries

    if step % 2 == 0:
        return [("gemini", _call_gemini)] + rotated_secondaries
    else:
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
    image_bytes: Optional[bytes] = None,
) -> Optional[str]:
    deadline = time.time() + MAX_TOTAL_REPLY_SECONDS

    if replied_thu_msg and replied_thu_msg.startswith(BOT_REPLY_PREFIX):
        compact_replied = _compact_history_text(replied_thu_msg, MAX_HISTORY_MSG_CHARS)
        current_hist = _get_history(chat_id)
        if not any(
            m["role"] == "assistant" and m["content"] == compact_replied
            for m in current_hist
        ):
            _append_history(chat_id, "assistant", compact_replied)

    formatted_user_msg = f"{sender_name} nói: {user_text}"
    if image_bytes:
        formatted_user_msg += " (đính kèm 1 hình ảnh)"
    _append_history(chat_id, "user", formatted_user_msg)
    history = _get_history(chat_id)

    search_context = _perform_rotated_web_search(bot, user_text)
    vn_now_str = _format_vn_datetime_str()
    effective_system_prompt = (
        f"{SYSTEM_PROMPT}\n"
        f"Thời gian hiện tại mặc định: {vn_now_str}."
    )
    if search_context:
        effective_system_prompt += (
            f"\n\n[DỮ LIỆU TRA CỨU MỚI NHẤT]:\n{search_context}"
        )

    if image_bytes:
        vision_reply = _call_rotated_vision_reply(
            bot, history, effective_system_prompt, image_bytes, deadline
        )
        if vision_reply:
            final_reply = _format_thu_reply(vision_reply, sender_username, sender_name)
            _append_history(chat_id, "assistant", final_reply)
            return final_reply

        ocr_text = _fallback_ocr_text(bot, image_bytes)
        if ocr_text:
            history[-1]["content"] = (
                f"{history[-1]['content']}\n\n[NỘI DUNG ĐỌC TỪ HÌNH ẢNH]:\n{ocr_text}"
            )

    is_heavy = _is_complex_request(user_text, bool(search_context))
    ordered_providers = _build_interleaved_provider_chain()

    for _, call_fn in ordered_providers:
        if time.time() >= deadline:
            break
        raw_reply = call_fn(bot, history, effective_system_prompt, is_heavy, deadline)
        if raw_reply:
            final_reply = _format_thu_reply(raw_reply, sender_username, sender_name)
            _append_history(chat_id, "assistant", final_reply)
            return final_reply

    return None


# ==============================================================================
# ĐIỀU KHIỂN BẬT / TẮT CHATBOT (/chatbot) & HÀNG ĐỢI TUẦN TỰ THEO NHÓM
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


def _get_bot_display_name(context: CallbackContext) -> str:
    """Lấy tên hiển thị Telegram hiện tại của bot (ưu tiên context.bot.first_name)."""
    bot_obj = getattr(context, "bot", None)
    name = (getattr(bot_obj, "first_name", None) or BOT_NAME or "").strip()
    return name


def _should_trigger_chatbot(context: CallbackContext, message) -> bool:
    text = (message.text or message.caption or "").strip()
    if not text:
        return False

    bot_name = _get_bot_display_name(context)
    if bot_name:
        # Khớp khi gọi trực tiếp tên Telegram của bot (kèm hoặc không kèm "ơi")
        escaped_name = re.escape(bot_name)
        if re.search(rf"(?:^|\W){escaped_name}(?:\s+ơi)?(?:$|\W)", text, flags=re.IGNORECASE):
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


def _get_chat_queue_lock(chat_id: int) -> Optional[threading.Lock]:
    with _CHAT_QUEUE_GUARD:
        pending = _CHAT_PENDING_COUNTS.get(chat_id, 0)
        if pending >= MAX_PENDING_PER_CHAT:
            return None
        _CHAT_PENDING_COUNTS[chat_id] = pending + 1
        lock = _CHAT_LOCKS.get(chat_id)
        if lock is None:
            if len(_CHAT_LOCKS) > MAX_TRACKED_CHATS:
                for cid in [c for c, cnt in _CHAT_PENDING_COUNTS.items() if cnt <= 0][:50]:
                    _CHAT_LOCKS.pop(cid, None)
                    _CHAT_PENDING_COUNTS.pop(cid, None)
            lock = threading.Lock()
            _CHAT_LOCKS[chat_id] = lock
        return lock


def _release_chat_pending(chat_id: int):
    with _CHAT_QUEUE_GUARD:
        cur = _CHAT_PENDING_COUNTS.get(chat_id, 0)
        if cur <= 1:
            _CHAT_PENDING_COUNTS.pop(chat_id, None)
        else:
            _CHAT_PENDING_COUNTS[chat_id] = cur - 1


def chatbot(update: Update, context: CallbackContext):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user or user.is_bot:
        return

    if message.edit_date:
        return

    raw_text = (message.text or message.caption or "").strip()
    if not raw_text or raw_text.startswith(("/", "!", "#")):
        return

    if not _should_trigger_chatbot(context, message):
        return

    if sql.is_fallen(chat.id):
        return

    if not _check_ai_rate_limit(chat.id, user.id):
        return

    chat_lock = _get_chat_queue_lock(chat.id)
    if chat_lock is None:
        return

    try:
        with chat_lock:
            LOGGER.info(f"[CHATBOT_DEBUG] Xử lý tin gọi Thư từ {user.id} tại {chat.id}: {raw_text[:40]}")
            try:
                context.bot.send_chat_action(chat.id, action="typing")
            except Exception:
                pass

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

            image_bytes = _extract_and_optimize_image(context.bot, message)

            reply = _generate_ai_reply(
                context.bot,
                chat.id,
                sender_name,
                sender_username,
                raw_text,
                replied_thu_msg=replied_thu_msg,
                image_bytes=image_bytes,
            )

            if not reply:
                reply = f"{BOT_REPLY_PREFIX} Mạng bên t đang hơi chập chờn xíu, cậu nhắn lại sau vài giây nha."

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
    finally:
        _release_chat_pending(chat.id)


__help__ = f"""
*{BOT_NAME} (Thư) trò chuyện tự nhiên kiểu bạn thân hiểu chuyện — xem ảnh, tra thời tiết, dịch thuật, từ điển, anime/manga, nhạc và tìm kiếm Internet thời gian thực:*

 ❍ Khi nào Thư trả lời?
   • Nhắc đến tên *{BOT_NAME}* trong tin nhắn (hoặc gửi ảnh kèm caption / reply ảnh).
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
    Filters.all & ~Filters.status_update,
    chatbot,
    run_async=True,
)

dispatcher.add_handler(ADD_CHAT_HANDLER)
dispatcher.add_handler(CHATBOTK_HANDLER)
dispatcher.add_handler(RM_CHAT_HANDLER)
dispatcher.add_handler(CHATBOT_HANDLER, group=1)

__handlers__ = [
    ADD_CHAT_HANDLER,
    CHATBOTK_HANDLER,
    RM_CHAT_HANDLER,
    CHATBOT_HANDLER,
]
