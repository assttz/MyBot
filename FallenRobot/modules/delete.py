import html
import threading
import time
from typing import Dict, List, Set

import requests
from sqlalchemy import Column, String
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import ParseMode, Update
from telegram.error import BadRequest, RetryAfter
from telegram.ext import CallbackContext, CommandHandler, Filters, MessageHandler

from FallenRobot import LOGGER, TOKEN, dispatcher, is_bot_owner
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    can_delete,
    is_user_admin,
)
from FallenRobot.modules.sql import BASE, SESSION

MAX_PURGE_COUNT = 1000
DELETE_BATCH_SIZE = 100
NOTICE_AUTO_DELETE_SEC = 5


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL & CACHE RAM CHO /delword
# ==============================================================================
class DeleteWordFilter(BASE):
    __tablename__ = "delete_word_filters"

    chat_id = Column(String(20), primary_key=True)
    word = Column(String(128), primary_key=True)

    def __init__(self, chat_id: str, word: str):
        self.chat_id = str(chat_id)
        self.word = word


DeleteWordFilter.__table__.create(checkfirst=True)

_DELWORD_LOCK = threading.RLock()
_DELWORD_CACHE: Dict[str, Set[str]] = {}


def _load_delword_cache():
    with _DELWORD_LOCK:
        try:
            rows = SESSION.query(DeleteWordFilter).all()
            cache: Dict[str, Set[str]] = {}
            for r in rows:
                cid = str(r.chat_id)
                w = (r.word or "").strip().lower()
                if w:
                    cache.setdefault(cid, set()).add(w)
            _DELWORD_CACHE.clear()
            _DELWORD_CACHE.update(cache)
        except Exception as exc:
            LOGGER.warning(f"[Delete] Lỗi nạp cache delword: {exc}")
            SESSION.rollback()
        finally:
            SESSION.remove()


_load_delword_cache()


def _add_delword(chat_id: int, word: str) -> bool:
    cid = str(chat_id)
    w = word.strip().lower()[:128]
    if not w:
        return False
    with _DELWORD_LOCK:
        if w in _DELWORD_CACHE.get(cid, set()):
            return False
        try:
            existing = (
                SESSION.query(DeleteWordFilter)
                .filter(DeleteWordFilter.chat_id == cid, DeleteWordFilter.word == w)
                .first()
            )
            if not existing:
                SESSION.add(DeleteWordFilter(cid, w))
                SESSION.commit()
            _DELWORD_CACHE.setdefault(cid, set()).add(w)
            return True
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
            return False
        finally:
            SESSION.remove()


def _remove_delword(chat_id: int, word: str) -> bool:
    cid = str(chat_id)
    w = word.strip().lower()[:128]
    with _DELWORD_LOCK:
        try:
            row = (
                SESSION.query(DeleteWordFilter)
                .filter(DeleteWordFilter.chat_id == cid, DeleteWordFilter.word == w)
                .first()
            )
            if not row:
                _DELWORD_CACHE.get(cid, set()).discard(w)
                return False
            SESSION.delete(row)
            SESSION.commit()
            if cid in _DELWORD_CACHE:
                _DELWORD_CACHE[cid].discard(w)
                if not _DELWORD_CACHE[cid]:
                    _DELWORD_CACHE.pop(cid, None)
            return True
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
            return False
        finally:
            SESSION.remove()


def _get_chat_delwords(chat_id: int) -> List[str]:
    with _DELWORD_LOCK:
        return sorted(_DELWORD_CACHE.get(str(chat_id), set()))


# ==============================================================================
# CÁC HÀM HỖ TRỢ PHÂN QUYỀN & XOÁ TIN NHẮN
# ==============================================================================
def _auto_delete_job(context: CallbackContext):
    chat_id, msg_id = context.job.context
    try:
        context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
    except BadRequest:
        pass


def _send_temp_notice(context: CallbackContext, chat_id: int, text: str):
    try:
        sent = context.bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
        if sent and context.job_queue:
            context.job_queue.run_once(
                _auto_delete_job,
                when=NOTICE_AUTO_DELETE_SEC,
                context=(chat_id, sent.message_id),
            )
    except Exception:
        pass


def _is_anonymous_group_admin(chat, message, user) -> bool:
    return bool(
        user
        and user.id == 1087968824
        and message
        and message.sender_chat
        and message.sender_chat.id == chat.id
    )


def _get_actor_privilege(chat, message, user) -> tuple:
    """
    Trả về (is_admin, is_supreme):
    - is_supreme = True nếu là Owner/Co-Owner bot hoặc Creator của nhóm.
    - is_admin = True nếu là supreme, Admin nhóm, hoặc Admin ẩn danh.
    """
    if not user:
        return False, False

    if is_bot_owner(user.id):
        return True, True

    if _is_anonymous_group_admin(chat, message, user):
        return True, False

    try:
        member = chat.get_member(user.id)
        if member.status == "creator":
            return True, True
        if member.status == "administrator":
            return True, False
    except Exception:
        pass

    if is_user_admin(chat, user.id):
        return True, False

    return False, False


def _is_target_admin_or_owner(chat, target_msg, actor_id: int, bot_id: int) -> bool:
    """Kiểm tra người gửi tin nhắn bị reply có phải Admin / Creator / Owner / Co-Owner hay không."""
    if target_msg.sender_chat and target_msg.sender_chat.id == chat.id:
        return True

    target_user = target_msg.from_user
    if not target_user:
        return False

    target_id = target_user.id
    if target_id == bot_id:
        return False

    # Cho phép admin tự xoá tin nhắn của chính mình (trừ trường hợp admin ẩn danh dùng chung ID 1087968824)
    if target_id == actor_id and target_id != 1087968824:
        return False

    if is_bot_owner(target_id):
        return True

    try:
        member = chat.get_member(target_id)
        if member.status in ("creator", "administrator"):
            return True
    except BadRequest:
        return False
    except Exception:
        pass

    return is_user_admin(chat, target_id)


def _delete_messages_batch(bot, chat_id: int, msg_ids: List[int]) -> int:
    """
    Gọi trực tiếp Telegram Bot API deleteMessages (xoá tối đa 100 tin nhắn / request).
    Nếu batch lỗi, tự động rơi về xoá lẻ từng tin nhắn để giữ tỷ lệ thành công cao nhất.
    """
    url = f"https://api.telegram.org/bot{TOKEN}/deleteMessages"
    deleted = 0

    for idx in range(0, len(msg_ids), DELETE_BATCH_SIZE):
        batch = msg_ids[idx : idx + DELETE_BATCH_SIZE]
        batch_ok = False

        try:
            resp = requests.post(
                url,
                json={"chat_id": chat_id, "message_ids": batch},
                timeout=15,
            )
            data = resp.json() if resp.content else {}
            if resp.status_code == 200 and data.get("ok"):
                deleted += len(batch)
                batch_ok = True
            elif resp.status_code == 429:
                retry_after = (data.get("parameters") or {}).get("retry_after", 2)
                time.sleep(float(retry_after) + 0.5)
                resp2 = requests.post(
                    url,
                    json={"chat_id": chat_id, "message_ids": batch},
                    timeout=15,
                )
                data2 = resp2.json() if resp2.content else {}
                if resp2.status_code == 200 and data2.get("ok"):
                    deleted += len(batch)
                    batch_ok = True
        except Exception as exc:
            LOGGER.warning(f"[Delete] Lỗi gọi API deleteMessages tại {chat_id}: {exc}")

        if not batch_ok:
            for mid in batch:
                try:
                    bot.delete_message(chat_id=chat_id, message_id=mid)
                    deleted += 1
                except RetryAfter as r_exc:
                    time.sleep(float(r_exc.retry_after) + 0.5)
                    try:
                        bot.delete_message(chat_id=chat_id, message_id=mid)
                        deleted += 1
                    except Exception:
                        pass
                except BadRequest:
                    pass
                except Exception:
                    pass

    return deleted


# ==============================================================================
# CÁC LỆNH /del, /purge, /delword, /undelword, /delwordlist
# ==============================================================================
@bot_admin
def del_message(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not message or chat.type not in ("group", "supergroup"):
        return

    is_admin_actor, is_supreme_actor = _get_actor_privilege(chat, message, user)
    if not is_admin_actor:
        return

    if not can_delete(chat, context.bot.id):
        _send_temp_notice(
            context,
            chat.id,
            "⚠️ Bot chưa có quyền <b>Xoá tin nhắn (Delete Messages)</b> trong nhóm này.",
        )
        return

    reply_msg = message.reply_to_message
    if not reply_msg:
        _send_temp_notice(
            context,
            chat.id,
            "Vui lòng reply tin nhắn bạn muốn xoá.",
        )
        return

    if not is_supreme_actor and _is_target_admin_or_owner(
        chat, reply_msg, user.id, context.bot.id
    ):
        _send_temp_notice(
            context,
            chat.id,
            "⛔ Quản trị viên không thể xoá tin nhắn của Quản trị viên khác.",
        )
        try:
            message.delete()
        except BadRequest:
            pass
        return

    try:
        context.bot.delete_message(chat_id=chat.id, message_id=reply_msg.message_id)
    except BadRequest as exc:
        err_lower = (exc.message or "").lower()
        if "not found" in err_lower:
            _send_temp_notice(context, chat.id, "Không tìm thấy tin nhắn cần xoá.")
        else:
            _send_temp_notice(
                context,
                chat.id,
                "Không thể xoá tin nhắn này (có thể tin nhắn đã quá 48 giờ).",
            )
        return

    try:
        message.delete()
    except BadRequest:
        pass


@bot_admin
def purge_messages(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not message or chat.type not in ("group", "supergroup"):
        return

    is_admin_actor, _ = _get_actor_privilege(chat, message, user)
    if not is_admin_actor:
        return

    if not can_delete(chat, context.bot.id):
        _send_temp_notice(
            context,
            chat.id,
            "⚠️ Bot chưa có quyền <b>Xoá tin nhắn (Delete Messages)</b> trong nhóm này.",
        )
        return

    reply_msg = message.reply_to_message
    if not reply_msg:
        _send_temp_notice(
            context,
            chat.id,
            "Vui lòng reply 1 tin nhắn để xoá toàn bộ từ tin nhắn đó đến lệnh /purge.",
        )
        return

    start_id = reply_msg.message_id
    end_id = message.message_id
    if start_id > end_id:
        start_id, end_id = end_id, start_id

    total_ids = end_id - start_id + 1
    if total_ids > MAX_PURGE_COUNT:
        _send_temp_notice(
            context,
            chat.id,
            f"Không thể xoá quá <b>{MAX_PURGE_COUNT}</b> tin nhắn trong một lần /purge.",
        )
        return

    msg_ids = list(range(start_id, end_id + 1))
    deleted_count = _delete_messages_batch(context.bot, chat.id, msg_ids)

    if deleted_count > 0:
        _send_temp_notice(
            context,
            chat.id,
            f"🧹 Đã xoá <b>{deleted_count}</b> tin nhắn.",
        )
    else:
        _send_temp_notice(
            context,
            chat.id,
            "Không thể xoá các tin nhắn đã chọn (có thể đã quá 48 giờ).",
        )


@bot_admin
def delword_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args or []

    if not chat or not message or chat.type not in ("group", "supergroup"):
        return

    is_admin_actor, _ = _get_actor_privilege(chat, message, user)
    if not is_admin_actor:
        return

    if not can_delete(chat, context.bot.id):
        _send_temp_notice(
            context,
            chat.id,
            "⚠️ Bot chưa có quyền <b>Xoá tin nhắn (Delete Messages)</b> trong nhóm này.",
        )
        return

    raw_word = " ".join(args).strip()
    if not raw_word:
        _send_temp_notice(
            context,
            chat.id,
            "Cú pháp: <code>/delword &lt;từ hoặc cụm từ&gt;</code>",
        )
        return

    added = _add_delword(chat.id, raw_word)
    safe_word = html.escape(raw_word.lower())
    if added:
        message.reply_text(
            f"✅ Đã thêm <code>{safe_word}</code> vào danh sách tự động xoá (áp dụng cho cả thành viên Whitelist).",
            parse_mode=ParseMode.HTML,
        )
    else:
        message.reply_text(
            f"ℹ️ Từ <code>{safe_word}</code> đã có sẵn trong danh sách tự động xoá.",
            parse_mode=ParseMode.HTML,
        )


@bot_admin
def undelword_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args or []

    if not chat or not message or chat.type not in ("group", "supergroup"):
        return

    is_admin_actor, _ = _get_actor_privilege(chat, message, user)
    if not is_admin_actor:
        return

    raw_word = " ".join(args).strip()
    if not raw_word:
        _send_temp_notice(
            context,
            chat.id,
            "Cú pháp: <code>/undelword &lt;từ hoặc cụm từ&gt;</code>",
        )
        return

    removed = _remove_delword(chat.id, raw_word)
    safe_word = html.escape(raw_word.lower())
    if removed:
        message.reply_text(
            f"🗑️ Đã gỡ <code>{safe_word}</code> khỏi danh sách tự động xoá.",
            parse_mode=ParseMode.HTML,
        )
    else:
        message.reply_text(
            f"❌ Không tìm thấy <code>{safe_word}</code> trong danh sách tự động xoá.",
            parse_mode=ParseMode.HTML,
        )


def delwordlist_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not message or chat.type not in ("group", "supergroup"):
        return

    is_admin_actor, _ = _get_actor_privilege(chat, message, user)
    if not is_admin_actor:
        return

    words = _get_chat_delwords(chat.id)
    if not words:
        message.reply_text("📋 Nhóm này hiện chưa cài đặt từ nào trong danh sách tự động xoá.")
        return

    lines = ["📋 <b>DANH SÁCH TỪ TỰ ĐỘNG XOÁ (KỂ CẢ WHITELIST):</b>\n"]
    for w in words:
        lines.append(f"• <code>{html.escape(w)}</code>")
    lines.append("\n<i>Dùng</i> <code>/undelword &lt;từ&gt;</code> <i>để gỡ.</i>")
    message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


def delword_watcher(update: Update, context: CallbackContext):
    """Tự động xoá tin nhắn chứa từ trong danh sách /delword (xoá cả thành viên Whitelist)."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not message or chat.type not in ("group", "supergroup"):
        return

    cid = str(chat.id)
    with _DELWORD_LOCK:
        words = set(_DELWORD_CACHE.get(cid, set()))
    if not words:
        return

    content = (message.text or message.caption or "").strip().lower()
    if not content:
        return

    # Bỏ qua bot và Quản trị viên / Creator / Owner (KHÔNG miễn trừ Whitelist)
    if user and user.is_bot:
        return

    is_admin_actor, _ = _get_actor_privilege(chat, message, user)
    if is_admin_actor:
        return

    if any(w in content for w in words):
        try:
            context.bot.delete_message(chat_id=chat.id, message_id=message.message_id)
        except BadRequest:
            pass
        except Exception as exc:
            LOGGER.warning(f"[Delete] Lỗi tự động xoá tin nhắn theo delword tại {chat.id}: {exc}")


__help__ = """
*Chỉ dành cho Quản trị viên:*
 ❍ /del*:* Xoá tin nhắn được reply.
 ❍ /purge*:* Reply 1 tin nhắn để xoá toàn bộ tin nhắn từ tin nhắn được reply đến lệnh /purge.
 ❍ /delword <từ>*:* Tự động xoá mọi tin nhắn chứa từ này (áp dụng cho cả Whitelist).
 ❍ /undelword <từ>*:* Gỡ từ khỏi danh sách tự động xoá.
 ❍ /delwordlist*:* Xem danh sách các từ đang bị tự động xoá trong nhóm.
"""

__mod_name__ = "Delete"

DEL_HANDLER = CommandHandler(
    "del", del_message, filters=Filters.chat_type.groups, run_async=True
)
PURGE_HANDLER = CommandHandler(
    "purge", purge_messages, filters=Filters.chat_type.groups, run_async=True
)
DELWORD_HANDLER = CommandHandler(
    "delword", delword_command, filters=Filters.chat_type.groups, run_async=True
)
UNDELWORD_HANDLER = CommandHandler(
    "undelword", undelword_command, filters=Filters.chat_type.groups, run_async=True
)
DELWORDLIST_HANDLER = CommandHandler(
    "delwordlist", delwordlist_command, filters=Filters.chat_type.groups, run_async=True
)
DELWORD_WATCHER_HANDLER = MessageHandler(
    Filters.chat_type.groups & (Filters.text | Filters.caption),
    delword_watcher,
    run_async=True,
)

dispatcher.add_handler(DEL_HANDLER)
dispatcher.add_handler(PURGE_HANDLER)
dispatcher.add_handler(DELWORD_HANDLER)
dispatcher.add_handler(UNDELWORD_HANDLER)
dispatcher.add_handler(DELWORDLIST_HANDLER)
# group=-5 để chạy sớm trước các bộ lọc khác
dispatcher.add_handler(DELWORD_WATCHER_HANDLER, -5)

__handlers__ = [
    DEL_HANDLER,
    PURGE_HANDLER,
    DELWORD_HANDLER,
    UNDELWORD_HANDLER,
    DELWORDLIST_HANDLER,
    DELWORD_WATCHER_HANDLER,
]
