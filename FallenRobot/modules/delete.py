import time
from typing import List

import requests
from telegram import ParseMode, Update
from telegram.error import BadRequest, RetryAfter
from telegram.ext import CallbackContext, CommandHandler, Filters

from FallenRobot import LOGGER, TOKEN, dispatcher, is_bot_owner
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    can_delete,
    is_user_admin,
)

MAX_PURGE_COUNT = 1000
DELETE_BATCH_SIZE = 100
NOTICE_AUTO_DELETE_SEC = 5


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


__help__ = """
*Chỉ dành cho Quản trị viên:*
 ❍ /del*:* Xoá tin nhắn được reply.
 ❍ /purge*:* Reply 1 tin nhắn để xoá toàn bộ tin nhắn từ tin nhắn được reply đến lệnh /purge.
"""

__mod_name__ = "Delete"

DEL_HANDLER = CommandHandler(
    "del", del_message, filters=Filters.chat_type.groups, run_async=True
)
PURGE_HANDLER = CommandHandler(
    "purge", purge_messages, filters=Filters.chat_type.groups, run_async=True
)

dispatcher.add_handler(DEL_HANDLER)
dispatcher.add_handler(PURGE_HANDLER)

__handlers__ = [DEL_HANDLER, PURGE_HANDLER]
