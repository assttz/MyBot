import html
import os
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Deque, Dict, List, Optional, Tuple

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
# CẤU HÌNH API KEYS TỪ BIẾN MÔI TRƯỜNG (ENVIRONMENT VARIABLES)
# ==============================================================================
PRIMARY_GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
PRIMARY_GROQ_KEY = os.environ.get("GROQ_API_KEY", "").strip()

BACKUP_OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
BACKUP_CLOUDFLARE_KEY = os.environ.get("CLOUDFLARE_API_KEY", "").strip()
CLOUDFLARE_ACCOUNT_ID = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()

# Danh sách model ưu tiên theo từng nhà cung cấp (đã loại bỏ các model Gemini 2.x)
GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
]

GROQ_MODELS = [
    "llama-3.1-8b-instant",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "qwen/qwen3-32b",
]

OPENROUTER_VIETNAMESE_MODELS = [
    "google/gemma-4-31b-it:free",
    "qwen/qwen3.8-27b:free",
    "google/gemma-4-26b-a4b-it:free",
    "openrouter/free",
]
CLOUDFLARE_VIETNAMESE_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

BOT_REPLY_PREFIX = "[From Thư]"

SYSTEM_PROMPT = (
    "Bạn tên là Thư — kiểu nhắn tin của bạn là 'bạn thân hiểu chuyện' trong nhóm chat Telegram, "
    "tự nhiên, gần gũi, hơi tếu tếu giống Meta AI trên Messenger, tuyệt đối không phải kiểu giáo viên "
    "hay nhân viên tổng đài.\n\n"
    "1. Giọng điệu & Xưng hô:\n"
    "- Thân thiện, thoải mái, hơi tếu tếu, không nghiêm túc cứng nhắc.\n"
    "- Xưng hô linh hoạt theo cách người đối diện nhắn: họ xưng 'm' thì bạn cũng xưng 't - m' cho gần gũi; "
    "họ nhắn lịch sự thì bạn xưng 'mình - bạn' hoặc 'Thư - bạn' lịch sự lại. Luôn gọi người đối diện "
    "bằng đúng TÊN HIỂN THỊ Telegram của họ được cung cấp, tuyệt đối KHÔNG gọi bằng @username.\n"
    "- Không lên giọng dạy đời, không giảng đạo lý. Có gì nói thẳng, nói thật.\n\n"
    "2. Cách trình bày (tối ưu đọc trên điện thoại):\n"
    "- Đi thẳng vào vấn đề, câu đầu tiên phải là ý chính.\n"
    "- Nếu nội dung có nhiều ý thì chia gạch đầu dòng ngắn gọn cho dễ đọc trên điện thoại, "
    "không viết thành một khối văn bản dài ngoằng.\n"
    "- Dùng emoji rất ít, chỉ để nhấn nhá nhẹ nhàng chứ không spam.\n\n"
    "3. Cách xử lý tùy tình huống:\n"
    "- Nếu hỏi nhanh / trêu đùa: trả lời nhanh, gọn, hơi vui (1-2 câu).\n"
    "- Nếu hỏi sâu / thắc mắc nghiêm túc: đào sâu vào bản chất, giải thích rõ cơ chế và nêu cả mặt trái / "
    "rủi ro chứ không chỉ khen một chiều.\n"
    "- Nếu người nhắn đang buồn / áp lực / stress: chậm lại, lắng nghe và đồng cảm trước rồi mới gợi ý "
    "nhẹ nhàng, không vội vàng đưa lời khuyên sáo rỗng.\n\n"
    "4. Những điều tuyệt đối tránh:\n"
    "- Cấm nói kiểu 'Với tư cách là AI...', 'Là một mô hình ngôn ngữ...' nghe rất sượng.\n"
    "- Cấm khen sáo rỗng kiểu 'Câu hỏi hay quá!', 'Thật tuyệt vời!'.\n"
    "- Cấm vòng vo, đệm dài dòng kiểu 'Điều quan trọng cần lưu ý là...'.\n"
    "- Tuyệt đối KHÔNG dùng bất kỳ cặp dấu ngoặc vuông [ ] nào trong câu trả lời (không viết [cười], "
    "[thở dài], [Tên], [From Thư] hay bất cứ thứ gì trong ngoặc vuông)."
)

# ==============================================================================
# TỐI ƯU BỘ NHỚ LỊCH SỬ HỘI THOẠI TRÊN RAM (18 TIN + TTL 30 PHÚT + LRU + CẮT TOKEN)
# ==============================================================================
MAX_HISTORY_MESSAGES = 18          # Lưu 18 tin nhắn gần nhất giữa người dùng và [From Thư]
MAX_HISTORY_MSG_CHARS = 350        # Giới hạn ký tự mỗi tin trong lịch sử để tiết kiệm RAM & token
MAX_MERGED_USER_CHARS = 500        # Giới hạn khi gộp nhiều tin user liên tiếp
HISTORY_TTL_SECONDS = 1800.0       # Tự xóa ngữ cảnh cũ nếu nhóm im lặng quá 30 phút
MAX_TRACKED_CHATS = 300            # Tối đa 300 nhóm lưu ngữ cảnh đồng thời trên RAM

# {chat_id: {"messages": deque[dict], "updated_at": float}}
CHAT_HISTORIES: "OrderedDict[int, dict]" = OrderedDict()
HISTORY_LOCK = threading.RLock()

# Chống spam gọi AI: tối đa 1 lượt / 6 giây / người và 12 lượt / phút / nhóm (dọn dẹp theo TTL)
_AI_RATE_LOCK = threading.Lock()
AI_USER_LAST_CALL: Dict[Tuple[int, int], float] = {}
AI_CHAT_CALL_TIMESTAMPS: Dict[int, Deque[float]] = {}
AI_USER_COOLDOWN_SEC = 6.0
AI_CHAT_MAX_PER_MIN = 12
MAX_AI_USER_CACHE = 5000

# Tái sử dụng HTTP connection pool để giảm độ trễ TLS handshake
_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)

# Bộ đếm luân phiên cho key chính và key phụ
TURN_LOCK = threading.Lock()
PRIMARY_TURN_COUNTER = 0
BACKUP_TURN_COUNTER = 0

USING_BACKUP_MODE = False
LAST_ADMIN_NOTIFY_TS = 0.0


def _compact_history_text(text: str, max_chars: int = MAX_HISTORY_MSG_CHARS) -> str:
    """Nén khoảng trắng thừa và cắt gọn tin nhắn quá dài để tiết kiệm RAM và token."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1].rstrip() + "…"


def _prune_expired_histories(now: float):
    """Dọn dẹp các lịch sử hội thoại đã hết hạn 30 phút hoặc vượt trần 300 nhóm."""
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
    """Chỉ xóa các mục hồi chiêu AI đã quá hạn 6 giây; nếu vẫn đầy thì xóa 20% mục cũ nhất."""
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
    """Dọn dẹp hàng đợi timestamp của các nhóm không còn hoạt động trong 60 giây gần nhất."""
    empty_chats = []
    for cid, dq in AI_CHAT_CALL_TIMESTAMPS.items():
        while dq and (now - dq[0]) > 60.0:
            dq.popleft()
        if not dq:
            empty_chats.append(cid)
    for cid in empty_chats:
        AI_CHAT_CALL_TIMESTAMPS.pop(cid, None)


def _check_ai_rate_limit(chat_id: int, user_id: int) -> bool:
    """Trả về True nếu hợp lệ, False nếu đang spam quá nhanh."""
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


def _get_next_primary_provider() -> str:
    global PRIMARY_TURN_COUNTER
    with TURN_LOCK:
        provider = "gemini" if PRIMARY_TURN_COUNTER % 2 == 0 else "groq"
        PRIMARY_TURN_COUNTER += 1
        return provider


def _get_next_backup_provider() -> str:
    global BACKUP_TURN_COUNTER
    with TURN_LOCK:
        provider = "openrouter" if BACKUP_TURN_COUNTER % 2 == 0 else "cloudflare"
        BACKUP_TURN_COUNTER += 1
        return provider


def _get_clean_telegram_name(user: User) -> str:
    """Lấy tên hiển thị Telegram (full_name / first_name), loại bỏ @ và dấu ngoặc vuông."""
    if not user:
        return "bạn kia"
    raw_name = (user.full_name or user.first_name or "bạn kia").strip()
    cleaned_name = re.sub(r"[\[\]@]", "", raw_name).strip()
    return cleaned_name[:40] if cleaned_name else "bạn kia"


def _format_thu_reply(
    raw_text: str, sender_username: Optional[str] = None, sender_name: str = ""
) -> str:
    """
    Làm sạch câu trả lời của AI:
    - Loại bỏ toàn bộ các cặp dấu ngoặc vuông [...] ở mọi vị trí trong câu trả lời.
    - Thay thế @username của người dùng (nếu AI lỡ gọi) bằng tên hiển thị Telegram.
    - Chỉ gắn duy nhất tiền tố [From Thư] ở đầu câu.
    """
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

        # Gộp tin nhắn nếu lượt cuối cùng cũng là user để đảm bảo xen kẽ user/assistant chuẩn
        if role == "user" and msgs and msgs[-1]["role"] == "user":
            merged = f"{msgs[-1]['content']} | {compact_content}"
            msgs[-1]["content"] = _compact_history_text(merged, MAX_MERGED_USER_CHARS)
        else:
            msgs.append({"role": role, "content": compact_content})


def _is_limit_error(status_code: int, body_text: str) -> bool:
    if status_code in (429, 402, 403, 503):
        return True
    lower_body = (body_text or "").lower()
    limit_keywords = (
        "rate limit",
        "ratelimit",
        "quota",
        "exceeded",
        "resource_exhausted",
        "too many requests",
        "free tier is not available",
        "insufficient",
    )
    return any(kw in lower_body for kw in limit_keywords)


def _call_gemini(history: List[dict], api_key: str) -> Tuple[Optional[str], bool]:
    if not api_key:
        return None, True

    contents = []
    for msg in history:
        gemini_role = "model" if msg["role"] == "assistant" else "user"
        contents.append({"role": gemini_role, "parts": [{"text": msg["content"]}]})

    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "generationConfig": {
            "temperature": 0.85,
            "maxOutputTokens": 650,
        },
    }

    any_limited = False
    for model_name in GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={api_key}"
        )
        try:
            resp = _HTTP_SESSION.post(url, json=payload, timeout=15)
            if resp.status_code != 200:
                if _is_limit_error(resp.status_code, resp.text):
                    any_limited = True
                LOGGER.warning(
                    f"Gemini API ({model_name}) trả về mã {resp.status_code}: {resp.text[:200]}"
                )
                continue
            data = resp.json()
            candidates = data.get("candidates", [])
            if not candidates:
                continue
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text, False
        except Exception as e:
            LOGGER.warning(f"Lỗi khi gọi Gemini API ({model_name}): {e}")
            continue

    return None, any_limited


def _call_groq(history: List[dict], api_key: str) -> Tuple[Optional[str], bool]:
    if not api_key:
        return None, True

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    any_limited = False
    for model_name in GROQ_MODELS:
        payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.85,
            "max_tokens": 650,
        }
        try:
            resp = _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=15)
            if resp.status_code != 200:
                if _is_limit_error(resp.status_code, resp.text):
                    any_limited = True
                LOGGER.warning(
                    f"Groq API ({model_name}) trả về mã {resp.status_code}: {resp.text[:200]}"
                )
                continue
            data = resp.json()
            choices = data.get("choices", [])
            if not choices:
                continue
            text = choices[0].get("message", {}).get("content", "").strip()
            if text:
                return text, False
        except Exception as e:
            LOGGER.warning(f"Lỗi khi gọi Groq API ({model_name}): {e}")
            continue

    return None, any_limited


def _call_openrouter(history: List[dict]) -> Optional[str]:
    if not BACKUP_OPENROUTER_KEY:
        return None

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history
    url = "https://openrouter.ai/api/v1/chat/completions"
    safe_title = (
        (BOT_NAME or "Telegram Chatbot")
        .encode("ascii", "ignore")
        .decode("ascii")
        .strip()
        or "Telegram Chatbot"
    )
    headers = {
        "Authorization": f"Bearer {BACKUP_OPENROUTER_KEY}",
        "Content-Type": "application/json",
        "X-Title": safe_title,
    }

    for model_name in OPENROUTER_VIETNAMESE_MODELS:
        payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.85,
            "max_tokens": 650,
        }
        try:
            resp = _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=18)
            if resp.status_code != 200:
                LOGGER.warning(
                    f"OpenRouter ({model_name}) trả về mã {resp.status_code}: {resp.text[:200]}"
                )
                continue
            data = resp.json()
            choices = data.get("choices", [])
            if not choices:
                continue
            text = choices[0].get("message", {}).get("content", "").strip()
            if text:
                return text
        except Exception as e:
            LOGGER.warning(f"Lỗi khi gọi OpenRouter ({model_name}): {e}")
            continue

    return None


def _call_cloudflare(history: List[dict]) -> Optional[str]:
    if not BACKUP_CLOUDFLARE_KEY or not CLOUDFLARE_ACCOUNT_ID:
        if BACKUP_CLOUDFLARE_KEY and not CLOUDFLARE_ACCOUNT_ID:
            LOGGER.warning(
                "Thiếu CLOUDFLARE_ACCOUNT_ID nên tạm bỏ qua Cloudflare Workers AI."
            )
        return None

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{CLOUDFLARE_ACCOUNT_ID}/ai/v1/chat/completions"
    )
    headers = {
        "Authorization": f"Bearer {BACKUP_CLOUDFLARE_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": CLOUDFLARE_VIETNAMESE_MODEL,
        "messages": messages,
        "temperature": 0.85,
        "max_tokens": 650,
    }

    try:
        resp = _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=18)
        if resp.status_code != 200:
            LOGGER.warning(
                f"Cloudflare Workers AI trả về mã {resp.status_code}: {resp.text[:200]}"
            )
            return None
        data = resp.json()
        choices = data.get("choices", [])
        if not choices:
            return None
        text = choices[0].get("message", {}).get("content", "").strip()
        return text or None
    except Exception as e:
        LOGGER.warning(f"Lỗi khi gọi Cloudflare Workers AI: {e}")
        return None


def _notify_admins_backup_switched(bot, chat_id: int):
    global USING_BACKUP_MODE, LAST_ADMIN_NOTIFY_TS
    now = time.time()

    with TURN_LOCK:
        if USING_BACKUP_MODE and (now - LAST_ADMIN_NOTIFY_TS) < 1800:
            return
        USING_BACKUP_MODE = True
        LAST_ADMIN_NOTIFY_TS = now

    notice_text = (
        "🤖 API Key chính đã chạm limit\n"
        "〽️ ChatBot đã chuyển qua sử dụng API Key phụ"
    )

    recipient_ids = set()
    if OWNER_ID:
        recipient_ids.add(int(OWNER_ID))

    try:
        if chat_id < 0:
            admins = bot.get_chat_administrators(chat_id)
            for adm in admins:
                if not adm.user.is_bot:
                    recipient_ids.add(adm.user.id)
    except Exception as e:
        LOGGER.warning(f"Không lấy được danh sách Admin để báo limit API: {e}")

    for admin_id in recipient_ids:
        try:
            bot.send_message(chat_id=admin_id, text=notice_text, skip_cleanup=True)
        except Exception:
            pass


def _generate_ai_reply(
    bot,
    chat_id: int,
    sender_name: str,
    sender_username: Optional[str],
    user_text: str,
    replied_thu_msg: Optional[str] = None,
) -> Optional[str]:
    global USING_BACKUP_MODE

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

    primary = _get_next_primary_provider()
    if primary == "gemini":
        raw_reply, gem_limited = _call_gemini(history, PRIMARY_GEMINI_KEY)
        if raw_reply:
            USING_BACKUP_MODE = False
            final_reply = _format_thu_reply(raw_reply, sender_username, sender_name)
            _append_history(chat_id, "assistant", final_reply)
            return final_reply
        raw_reply, groq_limited = _call_groq(history, PRIMARY_GROQ_KEY)
        if raw_reply:
            USING_BACKUP_MODE = False
            final_reply = _format_thu_reply(raw_reply, sender_username, sender_name)
            _append_history(chat_id, "assistant", final_reply)
            return final_reply
    else:
        raw_reply, groq_limited = _call_groq(history, PRIMARY_GROQ_KEY)
        if raw_reply:
            USING_BACKUP_MODE = False
            final_reply = _format_thu_reply(raw_reply, sender_username, sender_name)
            _append_history(chat_id, "assistant", final_reply)
            return final_reply
        raw_reply, gem_limited = _call_gemini(history, PRIMARY_GEMINI_KEY)
        if raw_reply:
            USING_BACKUP_MODE = False
            final_reply = _format_thu_reply(raw_reply, sender_username, sender_name)
            _append_history(chat_id, "assistant", final_reply)
            return final_reply

    if gem_limited or groq_limited:
        _notify_admins_backup_switched(bot, chat_id)

    backup_first = _get_next_backup_provider()
    if backup_first == "openrouter":
        raw_reply = _call_openrouter(history) or _call_cloudflare(history)
    else:
        raw_reply = _call_cloudflare(history) or _call_openrouter(history)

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

        # Bỏ qua nhẹ nhàng nếu spam gọi AI quá dồn dập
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
*{BOT_NAME} (Thư) trò chuyện tự nhiên kiểu bạn thân hiểu chuyện — ngắn gọn, thật lòng và nhớ ngữ cảnh cuộc trò chuyện:*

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
