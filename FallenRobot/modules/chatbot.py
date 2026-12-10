import html
import os
import re
import threading
import time
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

import requests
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

# Các model đa ngôn ngữ hỗ trợ tiếng Việt tốt trên OpenRouter & Cloudflare
OPENROUTER_VIETNAMESE_MODELS = [
    "google/gemma-4-31b-it:free",
    "qwen/qwen3.8-27b:free",
    "google/gemma-4-26b-a4b-it:free",
    "openrouter/free",
]
CLOUDFLARE_VIETNAMESE_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

SYSTEM_PROMPT = (
    "Bạn tên là Thư, một trợ lý ảo kiêm thành viên siêu hài hước, lầy lội, thân thiện "
    "và bắt trend cực nhanh trong nhóm chat Telegram. "
    "Hãy trò chuyện tự nhiên như một người bạn thân thiết ngoài đời: xưng 'Thư' hoặc 'tui', "
    "gọi mọi người bằng tên của họ hoặc 'bạn/ông/bà' tùy ngữ cảnh. "
    "Trả lời bằng tiếng Việt tự nhiên, dí dỏm, có duyên, đôi lúc trêu đùa nhẹ nhàng cho vui cửa vui nhà "
    "nhưng vẫn nhiệt tình giúp đỡ khi được hỏi nghiêm túc. "
    "Giữ câu trả lời ngắn gọn, súc tích (khoảng 1-4 câu) như tin nhắn chat thông thường, không viết dài dòng như văn mẫu."
)

# Lưu lịch sử 18 tin nhắn gần nhất cho từng chat_id
MAX_HISTORY_MESSAGES = 18
CHAT_HISTORIES: Dict[int, Deque[dict]] = {}
HISTORY_LOCK = threading.RLock()

# Bộ đếm luân phiên cho key chính và key phụ
TURN_LOCK = threading.Lock()
PRIMARY_TURN_COUNTER = 0
BACKUP_TURN_COUNTER = 0

# Trạng thái cảnh báo chuyển sang API phụ (tránh spam tin nhắn liên tục tới Admin)
USING_BACKUP_MODE = False
LAST_ADMIN_NOTIFY_TS = 0.0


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


def _get_history(chat_id: int) -> List[dict]:
    with HISTORY_LOCK:
        if chat_id not in CHAT_HISTORIES:
            CHAT_HISTORIES[chat_id] = deque(maxlen=MAX_HISTORY_MESSAGES)
        return list(CHAT_HISTORIES[chat_id])


def _append_history(chat_id: int, role: str, content: str):
    with HISTORY_LOCK:
        if chat_id not in CHAT_HISTORIES:
            CHAT_HISTORIES[chat_id] = deque(maxlen=MAX_HISTORY_MESSAGES)
        CHAT_HISTORIES[chat_id].append({"role": role, "content": content})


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

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={api_key}"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "generationConfig": {
            "temperature": 0.85,
            "maxOutputTokens": 450,
        },
    }

    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.status_code != 200:
            is_limit = _is_limit_error(resp.status_code, resp.text)
            LOGGER.warning(
                f"Gemini API trả về mã {resp.status_code}: {resp.text[:200]}"
            )
            return None, is_limit
        data = resp.json()
        candidates = data.get("candidates", [])
        if not candidates:
            return None, False
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        return (text or None), False
    except Exception as e:
        LOGGER.warning(f"Lỗi khi gọi Gemini API: {e}")
        return None, False


def _call_groq(history: List[dict], api_key: str) -> Tuple[Optional[str], bool]:
    if not api_key:
        return None, True

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "llama-3.3-70b-versatile",
        "messages": messages,
        "temperature": 0.85,
        "max_tokens": 450,
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=15)
        if resp.status_code != 200:
            is_limit = _is_limit_error(resp.status_code, resp.text)
            LOGGER.warning(f"Groq API trả về mã {resp.status_code}: {resp.text[:200]}")
            return None, is_limit
        data = resp.json()
        choices = data.get("choices", [])
        if not choices:
            return None, False
        text = choices[0].get("message", {}).get("content", "").strip()
        return (text or None), False
    except Exception as e:
        LOGGER.warning(f"Lỗi khi gọi Groq API: {e}")
        return None, False


def _call_openrouter(history: List[dict]) -> Optional[str]:
    if not BACKUP_OPENROUTER_KEY:
        return None

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {BACKUP_OPENROUTER_KEY}",
        "Content-Type": "application/json",
        "X-Title": BOT_NAME or "Telegram Chatbot",
    }

    for model_name in OPENROUTER_VIETNAMESE_MODELS:
        payload = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.85,
            "max_tokens": 450,
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=18)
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
        "max_tokens": 450,
    }

    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=18)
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
    """
    Gửi thông báo vào chat riêng của các Admin khi cả 2 API Key chính chạm limit.
    """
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
    bot, chat_id: int, sender_name: str, user_text: str
) -> Optional[str]:
    global USING_BACKUP_MODE

    formatted_user_msg = f"[{sender_name}]: {user_text}"
    _append_history(chat_id, "user", formatted_user_msg)
    history = _get_history(chat_id)

    # 1. Luân phiên 2 API Key chính (Gemini & Groq)
    primary = _get_next_primary_provider()
    if primary == "gemini":
        reply, gem_limited = _call_gemini(history, PRIMARY_GEMINI_KEY)
        if reply:
            USING_BACKUP_MODE = False
            _append_history(chat_id, "assistant", reply)
            return reply
        reply, groq_limited = _call_groq(history, PRIMARY_GROQ_KEY)
        if reply:
            USING_BACKUP_MODE = False
            _append_history(chat_id, "assistant", reply)
            return reply
    else:
        reply, groq_limited = _call_groq(history, PRIMARY_GROQ_KEY)
        if reply:
            USING_BACKUP_MODE = False
            _append_history(chat_id, "assistant", reply)
            return reply
        reply, gem_limited = _call_gemini(history, PRIMARY_GEMINI_KEY)
        if reply:
            USING_BACKUP_MODE = False
            _append_history(chat_id, "assistant", reply)
            return reply

    # 2. Cả 2 API Key chính đều chạm limit / lỗi -> thông báo Admin & luân phiên OpenRouter / Cloudflare
    if gem_limited or groq_limited:
        _notify_admins_backup_switched(bot, chat_id)

    backup_first = _get_next_backup_provider()
    if backup_first == "openrouter":
        reply = _call_openrouter(history) or _call_cloudflare(history)
    else:
        reply = _call_cloudflare(history) or _call_openrouter(history)

    if reply:
        _append_history(chat_id, "assistant", reply)
        return reply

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
        query.answer("Đã tắt Chatbot AI!")
        update.effective_message.edit_text(
            "Đã <b>tắt</b> chế độ trò chuyện AI của Thư bởi {}.".format(
                mention_html(user.id, html.escape(user.first_name))
            ),
            parse_mode=ParseMode.HTML,
        )
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#CHATBOT_DISABLED\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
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
                mention_html(user.id, html.escape(user.first_name))
            ),
            parse_mode=ParseMode.HTML,
        )
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#CHATBOT_ENABLED\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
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

    # 1. Nhắc đến từ "Thư" (không phân biệt hoa thường)
    if re.search(r"(?:^|\W)thư(?:$|\W)", text, flags=re.IGNORECASE):
        return True

    # 2. Tag @username của bot
    bot_uname = (BOT_USERNAME or context.bot.username or "").lstrip("@").lower()
    if bot_uname and f"@{bot_uname}" in text.lower():
        return True

    # 3. Reply tin nhắn của bot
    reply_msg = message.reply_to_message
    if reply_msg and reply_msg.from_user:
        bot_id = BOT_ID or context.bot.id
        if reply_msg.from_user.id == bot_id:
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

        context.bot.send_chat_action(chat.id, action="typing")
        sender_name = user.full_name or user.first_name or "Bạn"
        reply = _generate_ai_reply(context.bot, chat.id, sender_name, message.text)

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
*{BOT_NAME} (Thư) có khả năng trò chuyện AI hài hước, thân thiện và nhớ ngữ cảnh cuộc trò chuyện:*

 ❍ Khi nào Thư trả lời?
   • Nhắc đến tên *"Thư"* trong tin nhắn.
   • Gắn thẻ `@{BOT_USERNAME}` trong tin nhắn.
   • Reply trực tiếp tin nhắn của bot.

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
