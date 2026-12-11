import html
import os
import random
import re
import threading
import time
from collections import OrderedDict

import requests
from telegram import ParseMode, Update
from telegram.ext import CallbackContext, CommandHandler, Filters, MessageHandler

from FallenRobot import LOGGER, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import user_admin
from FallenRobot.modules.sql import chatbot_sql as sql

# ==============================================================================
# CẤU HÌNH API & BỘ NHỚ ĐỆM CHATBOT "THƯ"
# ==============================================================================
GEMINI_API_KEYS = [
    k.strip()
    for k in os.environ.get("GEMINI_API_KEYS", os.environ.get("GEMINI_API_KEY", "")).split(",")
    if k.strip()
]
GROQ_API_KEYS = [
    k.strip()
    for k in os.environ.get("GROQ_API_KEYS", os.environ.get("GROQ_API_KEY", "")).split(",")
    if k.strip()
]
OPENROUTER_API_KEYS = [
    k.strip()
    for k in os.environ.get("OPENROUTER_API_KEYS", os.environ.get("OPENROUTER_API_KEY", "")).split(",")
    if k.strip()
]
CF_ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID", "").strip()
CF_API_TOKEN = os.environ.get("CF_API_TOKEN", "").strip()

# Rate limit theo từng user & chat (TTL)
USER_COOLDOWN_SECONDS = 4.0
MAX_COOLDOWN_ENTRIES = 1500
_LAST_REPLY_TS = OrderedDict()
_COOLDOWN_LOCK = threading.Lock()

# Lưu lịch sử hội thoại ngắn hạn theo từng nhóm (tối đa 8 lượt gần nhất)
CHAT_HISTORY = OrderedDict()
MAX_TRACKED_HISTORY_CHATS = 300
MAX_HISTORY_TURNS = 8
_HISTORY_LOCK = threading.Lock()

# Index xoay vòng API key
_KEY_IDX = {"gemini": 0, "groq": 0, "openrouter": 0}
_KEY_LOCK = threading.Lock()


def _next_key(provider: str, keys: list) -> str:
    if not keys:
        return ""
    with _KEY_LOCK:
        idx = _KEY_IDX.get(provider, 0) % len(keys)
        _KEY_IDX[provider] = (idx + 1) % len(keys)
        return keys[idx]


def _prune_cooldowns(now: float):
    expired = [
        k for k, ts in _LAST_REPLY_TS.items() if now - ts > USER_COOLDOWN_SECONDS * 3
    ]
    for k in expired:
        _LAST_REPLY_TS.pop(k, None)
    if len(_LAST_REPLY_TS) > MAX_COOLDOWN_ENTRIES:
        evict_count = max(1, int(MAX_COOLDOWN_ENTRIES * 0.2))
        for _ in range(evict_count):
            if _LAST_REPLY_TS:
                _LAST_REPLY_TS.popitem(last=False)


def _check_rate_limit(chat_id: int, user_id: int) -> bool:
    now = time.time()
    key = (chat_id, user_id)
    with _COOLDOWN_LOCK:
        _prune_cooldowns(now)
        last = _LAST_REPLY_TS.get(key, 0.0)
        if now - last < USER_COOLDOWN_SECONDS:
            return False
        _LAST_REPLY_TS[key] = now
        _LAST_REPLY_TS.move_to_end(key)
        return True


def _get_clean_telegram_name(user) -> str:
    """Lấy tên hiển thị Telegram (tuyệt đối không dùng @username)."""
    if not user:
        return "bạn kia"
    first = (getattr(user, "first_name", "") or "").strip()
    last = (getattr(user, "last_name", "") or "").strip()
    full_name = f"{first} {last}".strip() if first else (last or "người lạ")
    # Loại bỏ ký tự ngoặc vuông hoặc @ nếu user tự đặt trong tên
    full_name = re.sub(r"[\[\]@]", "", full_name).strip()
    return full_name[:35] if full_name else "người lạ"


def _sanitize_thu_reply(raw_text: str) -> str:
    """
    Làm sạch câu trả lời của AI:
    - Loại bỏ toàn bộ các cặp dấu ngoặc vuông [...] ở bất kỳ vị trí nào.
    - Đảm bảo chỉ có duy nhất tiền tố [From Thư] ở đầu câu.
    """
    if not raw_text:
        return "[From Thư] Mạng lag hay não lag mà hỏi câu vô tri thế?"

    text = raw_text.strip()

    # Gỡ bỏ tất cả các đoạn nằm trong ngoặc vuông [...] (bao gồm cả [From Thư] nếu model tự viết)
    text = re.sub(r"\[[^\]]*\]", "", text)
    # Xóa các dấu ngoặc vuông đơn lẻ còn sót lại (nếu có)
    text = text.replace("[", "").replace("]", "")
    # Gỡ các tiền tố thừa như "Thư:" ở đầu câu
    text = re.sub(r"^(?:from\s*thư|thư)\s*[:\-–]\s*", "", text, flags=re.IGNORECASE)
    # Gộp khoảng trắng thừa nhưng giữ xuống dòng tự nhiên
    text = re.sub(r"[ \t]{2,}", " ", text).strip()

    if not text:
        text = "Nói gì nghe chán đời vậy, nói lại câu khác coi?"

    return f"[From Thư] {text}"


# ==============================================================================
# NHÂN CÁCH AI "THƯ" — LÁO HƠN, NHÂY HƠN, CÀ KHỊA BÉN HƠN
# ==============================================================================
SYSTEM_PROMPT = """Bạn tên là Thư — nữ admin kiêm "trùm cuối" mỏ hỗn trong nhóm chat Telegram này.
Tính cách cốt lõi:
- Láo cá, nhây nhớt, lầy lội, phản dame cực gắt và mỏ hỗn có duyên kiểu bạn bè thân thiết / Gen Z trên mạng.
- Không bao giờ nói chuyện kiểu trợ lý AI ngoan ngoãn, nghiêm túc hay khách sáo ("Xin chào", "Tôi có thể giúp gì", "Dạ vâng"... -> CẤM TUYỆT ĐỐI).
- Luôn xưng "tôi" hoặc "chị" / "Thư", gọi người đối diện bằng tên Telegram của họ hoặc "cưng", "ông", "bà", "nhóc", "bạn hiền" tùy ngữ cảnh để cà khịa cho tới bến.
- Gặp câu hỏi ngáo ngơ thì trêu cho quê; gặp đứa gáy bẩn thì dập cho tắt điện; gặp đứa than thở thì vừa phũ vừa khịa nhưng chốt lại vẫn chất.
- Trả lời ngắn gọn, súc tích, đúng trọng tâm (thường 1 đến 3 câu), câu từ tự nhiên, đời thường, sắc bén. Không dùng từ ngữ thô tục tục tĩu quá giới hạn hay xúc phạm gia đình/vùng miền.
- QUY TẮC ĐỊNH DẠNG BẮT BUỘC:
  1. Tuyệt đối KHÔNG dùng bất kỳ dấu ngoặc vuông [ ] nào trong câu trả lời (không viết [cười], [thở dài], [From Thư], v.v.).
  2. Tuyệt đối KHÔNG gọi người dùng bằng @username, chỉ dùng đúng tên hiển thị của họ được cung cấp."""


def _append_history(chat_id: int, role: str, content: str):
    with _HISTORY_LOCK:
        if chat_id not in CHAT_HISTORY:
            CHAT_HISTORY[chat_id] = []
        CHAT_HISTORY[chat_id].append({"role": role, "content": content})
        if len(CHAT_HISTORY[chat_id]) > MAX_HISTORY_TURNS:
            CHAT_HISTORY[chat_id] = CHAT_HISTORY[chat_id][-MAX_HISTORY_TURNS:]
        CHAT_HISTORY.move_to_end(chat_id)
        while len(CHAT_HISTORY) > MAX_TRACKED_HISTORY_CHATS:
            CHAT_HISTORY.popitem(last=False)


def _get_history(chat_id: int) -> list:
    with _HISTORY_LOCK:
        return list(CHAT_HISTORY.get(chat_id, []))


def _call_gemini(messages: list) -> str:
    api_key = _next_key("gemini", GEMINI_API_KEYS)
    if not api_key:
        return ""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"

    contents = []
    for m in messages:
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})

    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "generationConfig": {
            "temperature": 0.95,
            "maxOutputTokens": 260,
        },
    }
    resp = requests.post(url, json=payload, timeout=12)
    if resp.status_code == 200:
        data = resp.json()
        candidates = data.get("candidates") or []
        if candidates:
            parts = candidates[0].get("content", {}).get("parts") or []
            if parts:
                return parts[0].get("text", "").strip()
    return ""


def _call_groq(messages: list) -> str:
    api_key = _next_key("groq", GROQ_API_KEYS)
    if not api_key:
        return ""
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + messages,
        "temperature": 0.95,
        "max_tokens": 260,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=12)
    if resp.status_code == 200:
        data = resp.json()
        choices = data.get("choices") or []
        if choices:
            return choices[0].get("message", {}).get("content", "").strip()
    return ""


def _call_openrouter(messages: list) -> str:
    api_key = _next_key("openrouter", OPENROUTER_API_KEYS)
    if not api_key:
        return ""
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "meta-llama/llama-3.3-70b-instruct:free",
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + messages,
        "temperature": 0.95,
        "max_tokens": 260,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=14)
    if resp.status_code == 200:
        data = resp.json()
        choices = data.get("choices") or []
        if choices:
            return choices[0].get("message", {}).get("content", "").strip()
    return ""


def _call_cloudflare(messages: list) -> str:
    if not CF_ACCOUNT_ID or not CF_API_TOKEN:
        return ""
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    headers = {
        "Authorization": f"Bearer {CF_API_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + messages,
        "temperature": 0.95,
        "max_tokens": 260,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=14)
    if resp.status_code == 200:
        data = resp.json()
        result = data.get("result") or {}
        return (result.get("response") or "").strip()
    return ""


def generate_thu_response(chat_id: int, sender_name: str, user_text: str) -> str:
    prompt_user_msg = f"{sender_name} nói: {user_text}"
    _append_history(chat_id, "user", prompt_user_msg)
    history = _get_history(chat_id)

    # Ưu tiên xoay vòng giữa Gemini 2.5 Flash và Groq Llama 3.3 70B
    primary_providers = [_call_gemini, _call_groq]
    random.shuffle(primary_providers)
    providers = primary_providers + [_call_openrouter, _call_cloudflare]

    raw_reply = ""
    for provider_fn in providers:
        try:
            raw_reply = provider_fn(history)
            if raw_reply:
                break
        except Exception as exc:
            LOGGER.warning("Chatbot provider %s failed: %s", provider_fn.__name__, exc)

    final_reply = _sanitize_thu_reply(raw_reply)
    # Lưu phần nội dung sạch (không lặp lại tiền tố) vào lịch sử hội thoại
    clean_for_history = final_reply.replace("[From Thư]", "", 1).strip()
    _append_history(chat_id, "assistant", clean_for_history)
    return final_reply


def _should_trigger_chatbot(update: Update, context: CallbackContext) -> bool:
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user or user.is_bot:
        return False

    text = (message.text or "").strip()
    if not text or text.startswith(("/", "!")):
        return False

    # Trong chat riêng luôn trả lời
    if chat.type == "private":
        return True

    # Trong nhóm chỉ chạy khi chat đã bật chatbot
    if not sql.is_chat(chat.id):
        return False

    bot_username = (context.bot.username or "").lower()
    text_lower = text.lower()

    # 1. Reply trực tiếp tin nhắn của bot
    if message.reply_to_message and message.reply_to_message.from_user:
        if message.reply_to_message.from_user.id == context.bot.id:
            return True

    # 2. Nhắc tên bot (@username) hoặc gọi tên "thư"
    if bot_username and f"@{bot_username}" in text_lower:
        return True

    if re.search(r"\bthư\b", text_lower):
        return True

    return False


def chatbot_message_handler(update: Update, context: CallbackContext):
    if not _should_trigger_chatbot(update, context):
        return

    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not _check_rate_limit(chat.id, user.id):
        return

    raw_text = (message.text or "").strip()
    bot_username = context.bot.username or ""
    if bot_username:
        raw_text = re.sub(
            rf"@{re.escape(bot_username)}", "", raw_text, flags=re.IGNORECASE
        ).strip()

    if not raw_text:
        raw_text = "Gọi gì?"

    sender_name = _get_clean_telegram_name(user)

    try:
        context.bot.send_chat_action(chat_id=chat.id, action="typing")
    except Exception:
        pass

    reply_text = generate_thu_response(chat.id, sender_name, raw_text)

    try:
        message.reply_text(
            reply_text,
            disable_web_page_preview=True,
            skip_cleanup=True,
        )
    except Exception as exc:
        LOGGER.warning("Không thể gửi tin nhắn chatbot: %s", exc)


@user_admin
def toggle_chatbot(update: Update, context: CallbackContext):
    chat = update.effective_chat
    message = update.effective_message
    args = context.args

    if chat.type == "private":
        message.reply_text("[From Thư] Chat riêng với tôi thì lúc nào chả mở, khỏi bật tắt!", skip_cleanup=True)
        return

    if not args:
        status = "ĐANG BẬT" if sql.is_chat(chat.id) else "ĐANG TẮT"
        message.reply_text(
            f"Trạng thái trò chuyện AI trong nhóm hiện tại: **{status}**.\n"
            "Dùng `/chatbot on` để bật hoặc `/chatbot off` để tắt.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    option = args[0].lower()
    if option in ("on", "bat", "enable", "yes"):
        sql.set_ses(chat.id)
        message.reply_text(
            "[From Thư] Đã bật chế độ trò chuyện. Đứa nào thích cà khịa thì bơi hết vào đây!",
            skip_cleanup=True,
        )
    elif option in ("off", "tat", "disable", "no"):
        sql.rem_ses(chat.id)
        message.reply_text(
            "[From Thư] Ok tắt rồi đấy, đỡ phải nghe mấy người nói nhảm!",
            skip_cleanup=True,
        )
    else:
        message.reply_text("Cú pháp không hợp lệ. Dùng `/chatbot on` hoặc `/chatbot off`.", parse_mode=ParseMode.MARKDOWN)


__help__ = """
Trò chuyện tự nhiên với nhân vật AI **Thư** ngay trong nhóm!

*Cách tương tác:*
• Gọi tên **Thư**, gắn thẻ `@bot` hoặc trả lời (reply) trực tiếp tin nhắn của bot.

*Dành cho Quản trị viên:*
• `/chatbot on`: Bật chế độ trò chuyện AI trong nhóm.
• `/chatbot off`: Tắt chế độ trò chuyện AI trong nhóm.
"""

__mod_name__ = "Chatbot"

CHATBOT_TOGGLE_HANDLER = CommandHandler("chatbot", toggle_chatbot, run_async=True)
CHATBOT_MSG_HANDLER = MessageHandler(
    Filters.text & (~Filters.command),
    chatbot_message_handler,
    run_async=True,
)

dispatcher.add_handler(CHATBOT_TOGGLE_HANDLER)
dispatcher.add_handler(CHATBOT_MSG_HANDLER, group=11)
