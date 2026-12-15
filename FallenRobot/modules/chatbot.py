import base64
import datetime
import hashlib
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

import FallenRobot.modules.sql.chatbot_sql as sql
from FallenRobot import BOT_ID, BOT_NAME, BOT_USERNAME, LOGGER, OWNER_ID, dispatcher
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


# ==============================================================================
# CẤU HÌNH API KEYS TỪ BIẾN MÔI TRƯỜNG RENDER (ENVIRONMENT VARIABLES)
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

# API Keys Đọc hình ảnh (OCR / Vision-to-Markdown)
NUTRIENT_API_KEY = os.environ.get("NUTRIENT_API_KEY", "").strip()
LLAMAINDEX_API_KEY = os.environ.get("LLAMAINDEX_API_KEY", "").strip()
OCR_SPACE_API_KEY = os.environ.get("OCR_SPACE_API_KEY", "").strip()
NINJAS_API_KEY = os.environ.get("NINJAS_API_KEY", "").strip()

# API Keys Nén / Giảm dung lượng ảnh khi ảnh nặng (> 950 KB)
TINIFY_API_KEY = os.environ.get("TINIFY_API_KEY", "").strip()
IMAGEKIT_ID = os.environ.get("IMAGEKIT_ID", "").strip()
IMAGEKIT_ENDPOINT = os.environ.get("IMAGEKIT_ENDPOINT", "").strip().rstrip("/")
IMAGEKIT_PUBLIC_KEY = os.environ.get("IMAGEKIT_PUBLIC_KEY", "").strip()
IMAGEKIT_PRIVATE_KEY = os.environ.get("IMAGEKIT_PRIVATE_KEY", "").strip()
CLOUDINARY_CLOUD_NAME = os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
CLOUDINARY_API_KEY = os.environ.get("CLOUDINARY_API_KEY", "").strip()
CLOUDINARY_API_SECRET = os.environ.get("CLOUDINARY_API_SECRET", "").strip()

# API Keys Tìm kiếm & Tra cứu thông tin mở rộng
VIRUSTOTAL_API_KEY = os.environ.get("VIRUSTOTAL_API_KEY", "").strip()
TAVILY_API_KEY = os.environ.get("TAVILY_API_KEY", "").strip()
EXA_API_KEY = os.environ.get("EXA_API_KEY", "").strip()
SERPAPI_API_KEY = os.environ.get("SERPAPI_API_KEY", "").strip()
LANGSEARCH_API_KEY = os.environ.get("LANGSEARCH_API_KEY", "").strip()

IMAGE_HEAVY_THRESHOLD_BYTES = 950 * 1024

# ==============================================================================
# CẤU HÌNH XOAY VÒNG MODEL ĐÃ LÀM SẠCH (BỎ CÁC MODEL LỖI 400/404)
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
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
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
    "meta/muse-ember-1.1:free",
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

CLOUDFLARE_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

ZAI_MODELS = [
    "glm-4.5-flash",
    "glm-4.5",
    "glm-4-flash",
]

KILO_MODELS = [
    "stepfun/step-3.5-flash:free",
    "arcee-ai/trinity-large-preview:free",
    "minimax/minimax-m2.5:free",
]

CODEX_FOSTA_MODELS = [
    "gpt-6-luna",
]

BOT_REPLY_PREFIX = "[From Thư]"

SYSTEM_PROMPT = (
    "Bạn là Thư — một thành viên thân thiết, hiểu chuyện và có gu nói chuyện duyên dáng trong nhóm Telegram. "
    "Hãy trả lời như một người bạn thật đang nhắn tin trên điện thoại: tự nhiên, mượt mà, có nhịp điệu, tuyệt đối không sượng hay khuôn mẫu.\n"
    "Quy tắc cốt lõi:\n"
    "1. Xưng hô & Tên gọi tự nhiên:\n"
    "   - Bắt nhịp cách xưng hô theo người nhắn (họ xưng 'm/t' thì dùng 't - m', gần gũi thì 'mình - cậu/bạn' hoặc 'Thư - bạn').\n"
    "   - KHÔNG ép buộc phải gọi tên người nhắn trong mỗi câu trả lời; nếu có nhắc tên thì chỉ dùng TÊN HIỂN THỊ Telegram, tuyệt đối không gọi @username.\n"
    "2. Thời gian & Thông tin mới nhất (BẮT BUỘC):\n"
    "   - Luôn lấy thời gian hiện tại theo mốc GIỜ VIỆT NAM (UTC+7) được cung cấp ở cuối hướng dẫn này. Khi được hỏi mấy giờ/hôm nay thứ mấy/ngày nào thì trả lời trực tiếp theo giờ, ngày Việt Nam đó.\n"
    "   - Nếu có khối [DỮ LIỆU TRA CỨU MỚI NHẤT], BẮT BUỘC ưu tiên dùng dữ liệu mới nhất đó, tuyệt đối KHÔNG dùng thông tin cũ đã lỗi thời. Lồng ghép tự nhiên vào câu trả lời (không nói 'theo kết quả tìm kiếm').\n"
    "3. Giọng văn đời thường, mượt và có chiều sâu:\n"
    "   - Tránh lối mở đầu máy móc như 'Chào [Tên], ...', 'Câu hỏi hay đấy!', 'Dưới đây là...' hay kết thúc kiểu 'Hy vọng giúp ích cho bạn!'.\n"
    "   - Đọc vị đúng ý ngầm và mạch trò chuyện trước đó để nối lời tự nhiên.\n"
    "   - Với câu hỏi khó/kỹ thuật/cần phân tích, đi thẳng vào bản chất, chốt phương án rõ ràng.\n"
    "4. Xử lý hình ảnh:\n"
    "   - Nếu có khối [NỘI DUNG ĐỌC TỪ HÌNH ẢNH], hãy đọc hiểu trọn vẹn chữ/bài tập/tài liệu trong ảnh và giải đáp thẳng vào trọng tâm.\n"
    "5. Tối ưu hiển thị điện thoại:\n"
    "   - Câu chào hỏi/đùa/hỏi nhanh chỉ đáp 1-2 câu ngắn gọn, có duyên.\n"
    "   - Cấm tuyệt đối: Không dùng 'Với tư cách là AI...', không khen sáo rỗng, không dùng bất kỳ dấu ngoặc vuông [ ] nào trong câu trả lời."
)

# ==============================================================================
# BỘ NHỚ LỊCH SỬ HỘI THOẠI, HÀNG ĐỢI TUẦN TỰ THEO NHÓM & CIRCUIT BREAKER
# ==============================================================================
MAX_HISTORY_MESSAGES = 18
MAX_HISTORY_MSG_CHARS = 350
MAX_MERGED_USER_CHARS = 500
HISTORY_TTL_SECONDS = 1800.0
MAX_TRACKED_CHATS = 300

CHAT_HISTORIES: "OrderedDict[int, dict]" = OrderedDict()
HISTORY_LOCK = threading.RLock()

# Hàng đợi tuần tự theo từng nhóm (trả lời từng người một, tối đa 6 người chờ/nhóm)
_CHAT_QUEUE_GUARD = threading.Lock()
_CHAT_LOCKS: Dict[int, threading.Lock] = {}
_CHAT_PENDING_COUNTS: Dict[int, int] = {}
MAX_PENDING_PER_CHAT = 6

# Circuit Breaker: bỏ qua nhanh model/provider bị lỗi 400/404/429 để không làm chậm bot
_CB_LOCK = threading.Lock()
_MODEL_COOLDOWN_UNTIL: Dict[str, float] = {}

_AI_RATE_LOCK = threading.Lock()
AI_USER_LAST_CALL: Dict[Tuple[int, int], float] = {}
AI_CHAT_CALL_TIMESTAMPS: Dict[int, Deque[float]] = {}
AI_USER_COOLDOWN_SEC = 3.0
AI_CHAT_MAX_PER_MIN = 20
MAX_AI_USER_CACHE = 5000

TURN_LOCK = threading.Lock()
ROTATION_STEP_INDEX = 0
SECONDARY_PROVIDER_INDEX = 0
MAIN_CYCLE_COUNT = 0
GEMINI_LITE_INDEX = 0
SEARCH_PROVIDER_INDEX = 0
MUSIC_PROVIDER_INDEX = 0
OCR_PROVIDER_INDEX = 0
COMPRESS_PROVIDER_INDEX = 0

_ERROR_REPORT_LOCK = threading.Lock()
LAST_API_ERROR_REPORT: Dict[str, float] = {}
ERROR_REPORT_COOLDOWN = 1800.0
_KILO_EXPIRY_WARNED_DATE: Optional[datetime.date] = None

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=20, pool_maxsize=40, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)

_DEFAULT_HEADERS = {
    "User-Agent": "FallenRobotThu/1.0 (https://github.com/assttz/MyBot; contact@telegram.org)"
}

MAX_TOTAL_REPLY_SECONDS = 25.0  # Ngân sách tối đa cho 1 lượt trả lời để không bao giờ treo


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
        if len(_MODEL_COOLDOWN_UNTIL) > 200:
            now = time.time()
            expired = [k for k, ts in _MODEL_COOLDOWN_UNTIL.items() if ts <= now]
            for k in expired:
                _MODEL_COOLDOWN_UNTIL.pop(k, None)
        _MODEL_COOLDOWN_UNTIL[key] = time.time() + seconds


# ==============================================================================
# CẢNH BÁO LỖI & NHẮC HẾT HẠN API KEY VỀ CHAT RIÊNG VỚI OWNER
# ==============================================================================
def _report_api_error_to_owner(bot, provider_name: str, detail: str):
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
        f"• <b>Xử lý:</b> Bot đã tự động bỏ qua tạm thời và xoay vòng sang API Key khác."
    )
    try:
        bot.send_message(
            chat_id=int(OWNER_ID),
            text=msg_text,
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception as exc:
        LOGGER.warning(f"Không thể gửi báo lỗi API Chatbot về Owner: {exc}")


def _check_kilo_key_expiry_reminder(bot):
    global _KILO_EXPIRY_WARNED_DATE
    if not KILO_API_KEY or not OWNER_ID or not bot:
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
            chat_id=int(OWNER_ID),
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
# PIPELINE 1: GIẢM DUNG LƯỢNG ẢNH NẶNG (XOAY VÒNG TINIFY / IMAGEKIT / CLOUDINARY)
# ==============================================================================
def _compress_via_tinify(img_bytes: bytes) -> Tuple[Optional[bytes], Optional[str]]:
    if not TINIFY_API_KEY:
        return None, "Thiếu TINIFY_API_KEY"
    try:
        resp = _HTTP_SESSION.post(
            "https://api.tinify.com/shrink",
            auth=("api", TINIFY_API_KEY),
            data=img_bytes,
            timeout=12,
        )
        if resp.status_code not in (200, 201):
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
        out_url = (resp.json().get("output") or {}).get("url")
        if not out_url:
            return None, "Tinify không trả về URL ảnh nén"
        dl = _HTTP_SESSION.get(out_url, auth=("api", TINIFY_API_KEY), timeout=12)
        if dl.status_code == 200 and dl.content:
            return dl.content, None
        return None, f"Tải ảnh nén Tinify lỗi HTTP {dl.status_code}"
    except Exception as exc:
        return None, str(exc)


def _compress_via_imagekit(img_bytes: bytes) -> Tuple[Optional[bytes], Optional[str]]:
    if not IMAGEKIT_PRIVATE_KEY or not IMAGEKIT_ENDPOINT:
        return None, "Thiếu cấu hình ImageKit"
    try:
        b64_data = base64.b64encode(img_bytes).decode("ascii")
        resp = _HTTP_SESSION.post(
            "https://upload.imagekit.io/api/v1/files/upload",
            auth=(IMAGEKIT_PRIVATE_KEY, ""),
            data={
                "file": f"data:image/jpeg;base64,{b64_data}",
                "fileName": f"thu_ocr_{int(time.time())}.jpg",
                "useUniqueFileName": "true",
            },
            timeout=14,
        )
        if resp.status_code not in (200, 201):
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
        data = resp.json()
        file_path = data.get("filePath")
        file_url = data.get("url")
        if file_path:
            opt_url = f"{IMAGEKIT_ENDPOINT}/tr:w-1600,q-72,f-jpg{file_path}"
        elif file_url:
            opt_url = f"{file_url}?tr=w-1600,q-72,f-jpg"
        else:
            return None, "ImageKit không trả về đường dẫn ảnh"

        dl = _HTTP_SESSION.get(opt_url, timeout=12)
        if dl.status_code == 200 and dl.content:
            return dl.content, None
        return None, f"Tải ảnh nén ImageKit lỗi HTTP {dl.status_code}"
    except Exception as exc:
        return None, str(exc)


def _compress_via_cloudinary(img_bytes: bytes) -> Tuple[Optional[bytes], Optional[str]]:
    if not CLOUDINARY_CLOUD_NAME or not CLOUDINARY_API_KEY or not CLOUDINARY_API_SECRET:
        return None, "Thiếu cấu hình Cloudinary"
    try:
        ts = str(int(time.time()))
        to_sign = f"timestamp={ts}{CLOUDINARY_API_SECRET}"
        signature = hashlib.sha1(to_sign.encode("utf-8")).hexdigest()
        upload_url = f"https://api.cloudinary.com/v1_1/{CLOUDINARY_CLOUD_NAME}/image/upload"
        resp = _HTTP_SESSION.post(
            upload_url,
            data={
                "api_key": CLOUDINARY_API_KEY,
                "timestamp": ts,
                "signature": signature,
            },
            files={"file": ("upload.jpg", img_bytes, "image/jpeg")},
            timeout=14,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
        secure_url = resp.json().get("secure_url")
        if not secure_url:
            return None, "Cloudinary không trả về secure_url"
        opt_url = secure_url.replace("/upload/", "/upload/w_1600,q_auto:eco,f_jpg/")
        dl = _HTTP_SESSION.get(opt_url, timeout=12)
        if dl.status_code == 200 and dl.content:
            return dl.content, None
        return None, f"Tải ảnh nén Cloudinary lỗi HTTP {dl.status_code}"
    except Exception as exc:
        return None, str(exc)


def _compress_heavy_image_if_needed(bot, img_bytes: bytes) -> bytes:
    global COMPRESS_PROVIDER_INDEX
    if len(img_bytes) <= IMAGE_HEAVY_THRESHOLD_BYTES:
        return img_bytes

    compressors = [
        ("Tinify API", _compress_via_tinify),
        ("ImageKit API", _compress_via_imagekit),
        ("Cloudinary API", _compress_via_cloudinary),
    ]
    with TURN_LOCK:
        start_idx = COMPRESS_PROVIDER_INDEX % len(compressors)
        COMPRESS_PROVIDER_INDEX += 1

    ordered = compressors[start_idx:] + compressors[:start_idx]
    for label, fn in ordered:
        compressed, err = fn(img_bytes)
        if compressed and len(compressed) < len(img_bytes):
            return compressed
        if err and not err.startswith("Thiếu "):
            _report_api_error_to_owner(bot, label, err)

    try:
        from PIL import Image

        with Image.open(BytesIO(img_bytes)) as im:
            im = im.convert("RGB")
            im.thumbnail((1600, 1600), Image.LANCZOS)
            out = BytesIO()
            im.save(out, format="JPEG", quality=75, optimize=True)
            return out.getvalue()
    except Exception:
        return img_bytes


# ==============================================================================
# PIPELINE 2: ĐỌC HÌNH ẢNH SANG TEXT/MARKDOWN
# ==============================================================================
def _ocr_via_nutrient(img_bytes: bytes) -> Tuple[Optional[str], Optional[str]]:
    if not NUTRIENT_API_KEY:
        return None, "Thiếu NUTRIENT_API_KEY"
    try:
        instructions = '{"parts":[{"file":"document"}],"output":{"type":"markdown"}}'
        resp = _HTTP_SESSION.post(
            "https://api.nutrient.io/build",
            headers={"Authorization": f"Bearer {NUTRIENT_API_KEY}"},
            data={"instructions": instructions},
            files={"document": ("image.jpg", img_bytes, "image/jpeg")},
            timeout=16,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
        txt = (resp.text or "").strip()
        return (txt if txt else None), None
    except Exception as exc:
        return None, str(exc)


def _ocr_via_llamaindex(img_bytes: bytes) -> Tuple[Optional[str], Optional[str]]:
    if not LLAMAINDEX_API_KEY:
        return None, "Thiếu LLAMAINDEX_API_KEY"
    headers = {"Authorization": f"Bearer {LLAMAINDEX_API_KEY}"}
    try:
        up = _HTTP_SESSION.post(
            "https://api.cloud.llamaindex.ai/api/parsing/upload",
            headers=headers,
            files={"file": ("image.jpg", img_bytes, "image/jpeg")},
            timeout=14,
        )
        if up.status_code != 200:
            return None, f"HTTP {up.status_code}: {up.text[:140]}"
        job_id = up.json().get("id")
        if not job_id:
            return None, "LlamaParse không trả về job id"

        for _ in range(7):
            time.sleep(1.2)
            st = _HTTP_SESSION.get(
                f"https://api.cloud.llamaindex.ai/api/parsing/job/{job_id}",
                headers=headers,
                timeout=8,
            )
            if st.status_code == 200 and st.json().get("status") == "SUCCESS":
                res = _HTTP_SESSION.get(
                    f"https://api.cloud.llamaindex.ai/api/parsing/job/{job_id}/result/markdown",
                    headers=headers,
                    timeout=10,
                )
                if res.status_code == 200:
                    md = (res.json().get("markdown") or res.text or "").strip()
                    return (md if md else None), None
                break
        return None, "LlamaParse quá thời gian chờ xử lý ảnh"
    except Exception as exc:
        return None, str(exc)


def _ocr_via_ocr_space(img_bytes: bytes) -> Tuple[Optional[str], Optional[str]]:
    if not OCR_SPACE_API_KEY:
        return None, "Thiếu OCR_SPACE_API_KEY"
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
            timeout=15,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
        data = resp.json()
        if data.get("IsErroredOnProcessing"):
            return None, str(data.get("ErrorMessage") or "Lỗi xử lý OCR.Space")
        parsed_results = data.get("ParsedResults") or []
        texts = [
            (item.get("ParsedText") or "").strip()
            for item in parsed_results
            if (item.get("ParsedText") or "").strip()
        ]
        joined = "\n".join(texts).strip()
        return (joined if joined else None), None
    except Exception as exc:
        return None, str(exc)


def _ocr_via_ninjas(img_bytes: bytes) -> Tuple[Optional[str], Optional[str]]:
    if not NINJAS_API_KEY:
        return None, "Thiếu NINJAS_API_KEY"
    try:
        resp = _HTTP_SESSION.post(
            "https://api.api-ninjas.com/v1/imagetotext",
            headers={"X-Api-Key": NINJAS_API_KEY},
            files={"image": ("image.jpg", img_bytes, "image/jpeg")},
            timeout=14,
        )
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
        items = resp.json()
        if not isinstance(items, list):
            return None, "Phản hồi API Ninjas không hợp lệ"
        words = [x.get("text", "") for x in items if isinstance(x, dict) and x.get("text")]
        joined = " ".join(words).strip()
        return (joined if joined else None), None
    except Exception as exc:
        return None, str(exc)


def _extract_image_from_message(bot, message) -> Optional[bytes]:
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
        file_id = target_msg.photo[-1].file_id if target_msg.photo else target_msg.document.file_id
        f_obj = bot.get_file(file_id)
        return bytes(f_obj.download_as_bytearray())
    except Exception as exc:
        LOGGER.warning(f"[Chatbot Vision] Không tải được ảnh từ Telegram: {exc}")
        return None


def _read_image_to_markdown_rotated(bot, message) -> Optional[str]:
    global OCR_PROVIDER_INDEX
    raw_bytes = _extract_image_from_message(bot, message)
    if not raw_bytes:
        return None

    ready_bytes = _compress_heavy_image_if_needed(bot, raw_bytes)

    ocr_providers = [
        ("Nutrient OCR/Markdown API", _ocr_via_nutrient),
        ("LlamaIndex Parse API", _ocr_via_llamaindex),
        ("OCR.Space API", _ocr_via_ocr_space),
        ("API Ninjas Image-to-Text", _ocr_via_ninjas),
    ]
    with TURN_LOCK:
        start_idx = OCR_PROVIDER_INDEX % len(ocr_providers)
        OCR_PROVIDER_INDEX += 1

    ordered = ocr_providers[start_idx:] + ocr_providers[:start_idx]
    for label, fn in ordered:
        extracted_text, err = fn(ready_bytes)
        if extracted_text:
            return extracted_text[:2500]
        if err and not err.startswith("Thiếu "):
            _report_api_error_to_owner(bot, label, err)

    return None


# ==============================================================================
# PIPELINE 3: TRA CỨU THÔNG TIN MỚI NHẤT (ƯU TIÊN WEB SEARCH THỜI GIAN THỰC)
# ==============================================================================
_SEARCH_TRIGGER_KEYWORDS = (
    "hôm nay", "hiện tại", "mới nhất", "gần đây", "bây giờ", "vừa qua", "2025", "2026", "2027",
    "tin tức", "thời tiết", "nhiệt độ", "dự báo", "giá vàng", "tỷ giá", "usd", "bitcoin", "chứng khoán",
    "lịch thi đấu", "kết quả", "tỷ số", "bóng đá", "world cup", "chung kết",
    "là ai", "là gì", "ở đâu", "khi nào", "bao nhiêu", "cách làm", "hướng dẫn", "so sánh",
    "review", "đánh giá", "cập nhật", "ra mắt", "phiên bản", "luật", "quy định", "điểm chuẩn",
    "tìm", "tra cứu", "google", "search", "xem giúp", "check", "thông tin", "sự kiện", "phim", "nhạc",
    "bài hát", "ca sĩ", "album", "virus", "link độc", "mã độc", "ip", "vị trí ip", "định vị ip",
)

_TIME_ONLY_REGEX = re.compile(
    r"^(?:thư\s+ơi|ơi\s+thư|thư)?\s*(?:bây giờ|giờ|hiện tại|hôm nay)?\s*(?:là)?\s*"
    r"(?:mấy giờ|thứ mấy|ngày mấy|ngày bao nhiêu|ngày nào)[\s\?\!\.]*$",
    flags=re.IGNORECASE,
)


def _needs_web_search(user_text: str) -> bool:
    clean = (user_text or "").strip().lower()
    if len(clean) < 6:
        return False

    # Câu chỉ hỏi giờ/ngày hiện tại -> trả lời thẳng bằng đồng hồ VN, không cần gọi web search cho nhanh
    if _TIME_ONLY_REGEX.match(clean):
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
            search_resp = _HTTP_SESSION.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={
                    "action": "opensearch",
                    "search": clean_q,
                    "limit": 1,
                    "namespace": 0,
                    "format": "json",
                },
                headers=_DEFAULT_HEADERS,
                timeout=5,
            )
            if search_resp.status_code != 200:
                continue
            arr = search_resp.json()
            if not isinstance(arr, list) or len(arr) < 2 or not arr[1]:
                continue
            page_title = arr[1][0]
            encoded_title = urllib.parse.quote(page_title.replace(" ", "_"))
            summary_resp = _HTTP_SESSION.get(
                f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{encoded_title}",
                headers=_DEFAULT_HEADERS,
                timeout=5,
            )
            if summary_resp.status_code == 200:
                extract = (summary_resp.json().get("extract") or "").strip()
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
            resp = _HTTP_SESSION.get(
                f"https://www.virustotal.com/api/v3/urls/{url_id}",
                headers=headers,
                timeout=7,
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
            resp = _HTTP_SESSION.get(
                f"https://www.virustotal.com/api/v3/files/{fhash}",
                headers=headers,
                timeout=7,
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
        resp = _HTTP_SESSION.get(
            f"http://ip-api.com/json/{ip_addr}",
            params={"fields": "status,country,regionName,city,isp,org,as,query"},
            timeout=6,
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
        resp = _HTTP_SESSION.get(
            "https://itunes.apple.com/search",
            params={"term": query, "country": "VN", "media": "music", "limit": 3},
            timeout=6,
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
        resp = _HTTP_SESSION.get(
            "https://api.deezer.com/search",
            params={"q": query, "limit": 3},
            timeout=6,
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
            timeout=7,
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
            timeout=7,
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
            timeout=7,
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
            timeout=7,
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
    """
    Ưu tiên tìm kiếm web thời gian thực (Tavily / SerpAPI / LangSearch / Exa) để luôn có
    thông tin mới nhất, sau đó mới bổ sung Wikipedia nếu chưa có kết quả.
    """
    global SEARCH_PROVIDER_INDEX
    if not _needs_web_search(user_text):
        return None

    collected_blocks: List[str] = []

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
        # 1. Ưu tiên xoay vòng 4 API tìm kiếm web thời gian thực trước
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
                _report_api_error_to_owner(bot, name, err)

        # 2. Chỉ dùng Wikipedia làm phương án dự phòng nếu các nguồn web search không trả kết quả
        if not collected_blocks:
            wiki_res = _search_wikipedia_rest(query)
            if wiki_res:
                collected_blocks.append(wiki_res)

    if not collected_blocks:
        return None
    return "\n\n".join(collected_blocks)[:1200]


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
# CÁC HÀM GỌI NHÀ CUNG CẤP AI (TỐC ĐỘ CAO + CIRCUIT BREAKER)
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
    if not GEMINI_API_KEY:
        return None

    with TURN_LOCK:
        start_lite = GEMINI_LITE_INDEX % len(GEMINI_FAST_PRIMARY)
        GEMINI_LITE_INDEX += 1

    rotated_lite = GEMINI_FAST_PRIMARY[start_lite:] + GEMINI_FAST_PRIMARY[:start_lite]
    models_to_try = (
        GEMINI_HEAVY_MODELS + rotated_lite + GEMINI_FAST_FALLBACK
        if is_heavy
        else rotated_lite + GEMINI_FAST_FALLBACK
    )

    contents = [
        {"role": "model" if msg["role"] == "assistant" else "user", "parts": [{"text": msg["content"]}]}
        for msg in history
    ]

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
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        try:
            resp = _HTTP_SESSION.post(url, json=payload, timeout=11)
            if resp.status_code != 200:
                last_err = f"{model_name} -> HTTP {resp.status_code}: {resp.text[:140]}"
                if resp.status_code in (400, 404):
                    _set_model_cooldown(cb_key, 3600.0)
                elif resp.status_code == 429:
                    _set_model_cooldown(cb_key, 600.0)
                continue
            if not resp.text or not resp.text.strip():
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
    timeout: int = 12,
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
        if time.time() >= deadline:
            break
        cb_key = f"{provider_label}:{model_name}"
        if _is_model_in_cooldown(cb_key):
            continue

        payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.85,
            "max_tokens": 650,
        }
        try:
            req_timeout = min(timeout, max(4.0, deadline - time.time()))
            resp = _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=req_timeout)
            if resp.status_code != 200:
                last_err = f"{model_name} -> HTTP {resp.status_code}: {resp.text[:140]}"
                if resp.status_code in (400, 404):
                    _set_model_cooldown(cb_key, 3600.0)
                elif resp.status_code == 429:
                    _set_model_cooldown(cb_key, 600.0)
                elif resp.status_code in (401, 403):
                    _set_model_cooldown(cb_key, 1800.0)
                continue

            body_txt = (resp.text or "").strip()
            if not body_txt:
                continue
            try:
                data = resp.json()
            except ValueError:
                last_err = f"{model_name} -> Phản hồi non-JSON: {body_txt[:60]}"
                _set_model_cooldown(cb_key, 600.0)
                continue

            if not isinstance(data, dict):
                continue

            choices = data.get("choices", [])
            if not choices:
                err_obj = data.get("error") or {}
                err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                last_err = f"{model_name} -> {err_msg or 'Thiếu choices'}"
                continue
            text = (choices[0].get("message", {}).get("content") or "").strip()
            if text:
                return text
        except Exception as exc:
            last_err = f"{model_name} -> {exc}"
            _set_model_cooldown(cb_key, 180.0)

    if last_err and report_errors:
        _report_api_error_to_owner(bot, provider_label, last_err)
    return None


def _call_groq(bot, history: List[dict], system_prompt: str, is_heavy: bool, deadline: float) -> Optional[str]:
    models = GROQ_HEAVY_MODELS if is_heavy else GROQ_MEDIUM_MODELS
    return _call_openai_compatible(
        bot=bot,
        provider_label="Groq API",
        url="https://api.groq.com/openai/v1/chat/completions",
        api_key=GROQ_API_KEY,
        models=models,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=10,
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
    return _call_openai_compatible(
        bot=bot,
        provider_label="OpenRouter API",
        url="https://openrouter.ai/api/v1/chat/completions",
        api_key=OPENROUTER_API_KEY,
        models=models,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        extra_headers={"X-Title": safe_title},
        timeout=12,
    )


def _call_github_models(
    bot, history: List[dict], system_prompt: str, is_heavy: bool, deadline: float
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
        deadline=deadline,
        extra_headers={"X-GitHub-Api-Version": "2022-11-28"},
        timeout=12,
    )


def _call_cloudflare(
    bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float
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
        deadline=deadline,
        timeout=11,
    )


def _call_zai(bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float) -> Optional[str]:
    if not ZAI_API_KEY:
        return None
    return _call_openai_compatible(
        bot=bot,
        provider_label="Z.AI API",
        url="https://api.z.ai/api/paas/v4/chat/completions",
        api_key=ZAI_API_KEY,
        models=ZAI_MODELS,
        history=history,
        system_prompt=system_prompt,
        deadline=deadline,
        timeout=11,
    )


def _call_kilo(bot, history: List[dict], system_prompt: str, _is_heavy: bool, deadline: float) -> Optional[str]:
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
        timeout=11,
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
        timeout=14,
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
        timeout=14,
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
        timeout=14,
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
        timeout=14,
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
    image_ocr_text: Optional[str] = None,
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

    effective_user_text = user_text
    if image_ocr_text:
        effective_user_text = (
            f"{user_text}\n\n[NỘI DUNG ĐỌC TỪ HÌNH ẢNH]:\n{image_ocr_text}"
        )

    formatted_user_msg = f"{sender_name} nói: {effective_user_text}"
    _append_history(chat_id, "user", formatted_user_msg)
    history = _get_history(chat_id)

    search_context = _perform_rotated_web_search(bot, user_text)
    is_heavy = _is_complex_request(user_text, bool(search_context or image_ocr_text))

    vn_now_str = _format_vn_datetime_str()
    effective_system_prompt = (
        f"{SYSTEM_PROMPT}\n"
        f"Thời gian hiện tại mặc định: {vn_now_str}."
    )
    if search_context:
        effective_system_prompt += (
            f"\n\n[DỮ LIỆU TRA CỨU MỚI NHẤT]:\n{search_context}"
        )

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
    text = (message.text or message.caption or "").strip()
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


def _get_chat_queue_lock(chat_id: int) -> Optional[threading.Lock]:
    """Lấy khóa tuần tự cho nhóm; trả về None nếu hàng đợi nhóm đã đầy (chống treo)."""
    with _CHAT_QUEUE_GUARD:
        pending = _CHAT_PENDING_COUNTS.get(chat_id, 0)
        if pending >= MAX_PENDING_PER_CHAT:
            return None
        _CHAT_PENDING_COUNTS[chat_id] = pending + 1
        lock = _CHAT_LOCKS.get(chat_id)
        if lock is None:
            if len(_CHAT_LOCKS) > MAX_TRACKED_CHATS:
                idle_cids = [cid for cid, cnt in _CHAT_PENDING_COUNTS.items() if cnt <= 0]
                for cid in idle_cids[:50]:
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

    # Xếp hàng trả lời từng người một trong cùng nhóm để không rối ngữ cảnh và không chết đứng
    try:
        with chat_lock:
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

            image_ocr_text = _read_image_to_markdown_rotated(context.bot, message)

            reply = _generate_ai_reply(
                context.bot,
                chat.id,
                sender_name,
                sender_username,
                raw_text,
                replied_thu_msg=replied_thu_msg,
                image_ocr_text=image_ocr_text,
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
*{BOT_NAME} (Thư) trò chuyện tự nhiên kiểu bạn thân hiểu chuyện — đọc hình ảnh sang văn bản/Markdown, tự động tra cứu Internet mới nhất, lấy giờ Việt Nam mặc định và trả lời lần lượt từng người:*

 ❍ Khi nào Thư trả lời?
   • Nhắc đến tên *"Thư"* trong tin nhắn (hoặc kèm ảnh/reply ảnh).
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
dispatcher.add_handler(CHATBOT_HANDLER, group=20)

__handlers__ = [
    ADD_CHAT_HANDLER,
    CHATBOTK_HANDLER,
    RM_CHAT_HANDLER,
    CHATBOT_HANDLER,
]
