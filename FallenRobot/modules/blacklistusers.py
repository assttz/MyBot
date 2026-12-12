import html
import time
from typing import Optional, Tuple

from telegram import ParseMode, Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    DispatcherHandlerStop,
    Filters,
    MessageHandler,
)
from telegram.ext.dispatcher import run_async
from telegram.utils.helpers import mention_html

import FallenRobot.modules.sql.blacklistusers_sql as sql
import FallenRobot.modules.sql.users_sql as users_sql
from FallenRobot import LOGGER, OWNER_ID, dispatcher
from FallenRobot.modules.log_channel import gloggable
from FallenRobot.modules.users import get_user_id


def _is_owner_only(user) -> bool:
    return bool(user and OWNER_ID and int(user.id) == int(OWNER_ID))


def _resolve_target_user(
    bot, message, args
) -> Tuple[Optional[int], Optional[str], Optional[str], str]:
    """
    Trích xuất (user_id, username, full_name, reason) từ:
    - Reply tin nhắn
    - Text mention
    - @username (tra cứu DB hoặc get_chat)
    - ID số nguyên trực tiếp (kể cả chưa từng nhắn tin với bot)
    """
    reply = message.reply_to_message
    split_text = (message.text or "").split(None, 1)

    if len(split_text) < 2:
        if reply and reply.from_user:
            u = reply.from_user
            return u.id, u.username, (u.full_name or u.first_name or str(u.id)), ""
        return None, None, None, ""

    raw_arg = split_text[1].strip()
    user_id: Optional[int] = None
    username: Optional[str] = None
    full_name: Optional[str] = None
    reason: str = ""

    # 1. Text mention
    entities = list(message.parse_entities(["text_mention"]))
    if entities:
        ent = entities[0]
        if ent.user:
            user_id = ent.user.id
            username = ent.user.username
            full_name = ent.user.full_name or ent.user.first_name
            reason = message.text[ent.offset + ent.length :].strip()

    # 2. @username
    if user_id is None and args and args[0].startswith("@"):
        uname_clean = args[0].lstrip("@")
        reason = " ".join(args[1:]).strip() if len(args) > 1 else ""
        uid_found = get_user_id(args[0])
        if uid_found:
            user_id = int(uid_found)
            username = uname_clean
        else:
            try:
                chat_obj = bot.get_chat(f"@{uname_clean}")
                if chat_obj.type == "private":
                    user_id = int(chat_obj.id)
                    username = chat_obj.username or uname_clean
                    full_name = chat_obj.full_name or chat_obj.first_name
            except Exception:
                pass

    # 3. ID số nguyên
    if user_id is None and args and args[0].lstrip("-").isdigit():
        user_id = int(args[0])
        reason = " ".join(args[1:]).strip() if len(args) > 1 else ""

    # 4. Reply kèm lý do phía sau lệnh
    if user_id is None and reply and reply.from_user:
        u = reply.from_user
        user_id = u.id
        username = u.username
        full_name = u.full_name or u.first_name
        reason = raw_arg

    if user_id is None:
        return None, None, None, ""

    # Bổ sung thông tin tên/username từ Telegram hoặc DB nếu chưa có
    if not full_name or not username:
        try:
            chat_obj = bot.get_chat(user_id)
            username = username or getattr(chat_obj, "username", None)
            full_name = (
                full_name
                or getattr(chat_obj, "full_name", None)
                or getattr(chat_obj, "first_name", None)
            )
        except Exception:
            db_u = users_sql.get_name_by_userid(user_id)
            if db_u and db_u.username:
                username = username or db_u.username

    return int(user_id), username, (full_name or str(user_id)), reason


def _apply_global_chat_action(bot, target_user_id: int, ban: bool) -> Tuple[int, int]:
    """
    Quét tất cả nhóm bot đang hỗ trợ để chặn (ban) hoặc gỡ chặn (unban) người dùng nếu bot có quyền.
    Trả về (số_nhóm_thành_công, tổng_số_nhóm_quét).
    """
    chats = users_sql.get_all_chats()
    success_count = 0
    total_groups = 0

    for chat_row in chats:
        try:
            cid = int(chat_row.chat_id)
            if cid >= 0:
                continue
            total_groups += 1
            if ban:
                bot.ban_chat_member(chat_id=cid, user_id=target_user_id)
            else:
                bot.unban_chat_member(
                    chat_id=cid, user_id=target_user_id, only_if_banned=True
                )
            success_count += 1
        except (BadRequest, TelegramError):
            continue
        except Exception as exc:
            LOGGER.debug(f"Không thể thực thi ban/unban trên nhóm {chat_row.chat_id}: {exc}")

    return success_count, total_groups


@gloggable
def block_user_cmd(update: Update, context: CallbackContext) -> str:
    message = update.effective_message
    user = update.effective_user
    bot = context.bot
    args = context.args or []

    # Chỉ duy nhất Owner được phép sử dụng
    if not _is_owner_only(user):
        return ""

    target_id, target_uname, target_name, reason = _resolve_target_user(
        bot, message, args
    )

    if not target_id:
        message.reply_text(
            "⚠️ Không xác định được người dùng!\n"
            "Cú pháp: <code>/block @username | user_id | reply [lý do]</code>",
            parse_mode=ParseMode.HTML,
        )
        return ""

    if target_id == bot.id:
        message.reply_text("❌ Không thể tự khóa chính bot.")
        return ""

    if int(target_id) == int(OWNER_ID):
        message.reply_text("❌ Không thể khóa tài khoản Owner.")
        return ""

    sql.blacklist_user(
        user_id=target_id,
        reason=reason,
        username=target_uname,
        full_name=target_name,
    )

    banned_chats, total_chats = _apply_global_chat_action(bot, target_id, ban=True)

    uname_display = f" (@{html.escape(target_uname)})" if target_uname else ""
    target_mention = mention_html(target_id, html.escape(target_name or str(target_id)))
    reason_line = f"\n• Lý do: <i>{html.escape(reason)}</i>" if reason else ""

    reply_text = (
        f"🚫 <b>ĐÃ KHÓA QUYỀN SỬ DỤNG BOT TOÀN CỤC</b>\n\n"
        f"• Đối tượng: {target_mention}{uname_display} (<code>{target_id}</code>){reason_line}\n"
        f"• Trạng thái tương tác: Đã cắt toàn bộ tương tác trên mọi nhóm (kể cả quyền Admin).\n"
        f"• Chặn trên các nhóm bot hỗ trợ: <b>{banned_chats}/{total_chats}</b> nhóm."
    )
    message.reply_text(reply_text, parse_mode=ParseMode.HTML, skip_cleanup=True)

    return (
        f"#GLOBAL_BLOCK\n"
        f"<b>Owner:</b> {mention_html(user.id, html.escape(user.first_name or 'Owner'))}\n"
        f"<b>Đối tượng:</b> {target_mention} (<code>{target_id}</code>)"
        + (f"\n<b>Lý do:</b> {html.escape(reason)}" if reason else "")
    )


@gloggable
def unblock_user_cmd(update: Update, context: CallbackContext) -> str:
    message = update.effective_message
    user = update.effective_user
    bot = context.bot
    args = context.args or []

    if not _is_owner_only(user):
        return ""

    target_id, target_uname, target_name, _ = _resolve_target_user(bot, message, args)

    if not target_id:
        message.reply_text(
            "⚠️ Không xác định được người dùng!\n"
            "Cú pháp: <code>/unblock @username | user_id | reply</code>",
            parse_mode=ParseMode.HTML,
        )
        return ""

    existing = sql.get_blocked_info(target_id)
    if not existing:
        message.reply_text(
            f"ℹ️ Người dùng <code>{target_id}</code> hiện không nằm trong danh sách bị khóa.",
            parse_mode=ParseMode.HTML,
        )
        return ""

    display_name = target_name or existing.get("full_name") or str(target_id)
    display_uname = target_uname or existing.get("username")

    sql.unblacklist_user(target_id)
    unbanned_chats, total_chats = _apply_global_chat_action(bot, target_id, ban=False)

    uname_str = f" (@{html.escape(display_uname)})" if display_uname else ""
    target_mention = mention_html(target_id, html.escape(display_name))

    message.reply_text(
        f"✅ <b>ĐÃ GỠ KHÓA QUYỀN SỬ DỤNG BOT</b>\n\n"
        f"• Đối tượng: {target_mention}{uname_str} (<code>{target_id}</code>)\n"
        f"• Đã mở chặn trên <b>{unbanned_chats}/{total_chats}</b> nhóm bot hỗ trợ.",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    return (
        f"#GLOBAL_UNBLOCK\n"
        f"<b>Owner:</b> {mention_html(user.id, html.escape(user.first_name or 'Owner'))}\n"
        f"<b>Đối tượng:</b> {target_mention} (<code>{target_id}</code>)"
    )


def blocklist_cmd(update: Update, context: CallbackContext):
    message = update.effective_message
    user = update.effective_user

    if not _is_owner_only(user):
        return

    blocked_map = sql.get_all_blocked()
    if not blocked_map:
        message.reply_text("📋 Danh sách bị khóa toàn cục hiện đang trống.")
        return

    lines = [f"🚫 <b>DANH SÁCH BỊ KHÓA SỬ DỤNG BOT ({len(blocked_map)}):</b>\n"]
    sorted_items = sorted(
        blocked_map.items(),
        key=lambda kv: kv[1].get("blocked_at", 0),
        reverse=True,
    )

    for idx, (uid, info) in enumerate(sorted_items, start=1):
        name = info.get("full_name") or str(uid)
        uname = info.get("username")
        reason = info.get("reason")
        blocked_at = info.get("blocked_at", 0)

        uname_part = f" (@{html.escape(uname)})" if uname else ""
        date_part = (
            f" • {time.strftime('%d/%m/%Y', time.localtime(blocked_at))}"
            if blocked_at
            else ""
        )
        reason_part = f"\n   └ Lý do: <i>{html.escape(reason)}</i>" if reason else ""
        lines.append(
            f"{idx}. {mention_html(uid, html.escape(name))}{uname_part} — <code>{uid}</code>{date_part}{reason_part}"
        )

    output = "\n".join(lines)
    if len(output) > 4000:
        output = output[:3950] + "\n\n<i>...và một số người dùng khác.</i>"

    message.reply_text(output, parse_mode=ParseMode.HTML, skip_cleanup=True)


def _block_intercept_all(update: Update, context: CallbackContext):
    """Chặn tuyệt đối mọi update từ người dùng bị /block trước khi chạm tới bất kỳ module nào."""
    user = update.effective_user
    if not user or int(user.id) == int(OWNER_ID):
        return
    if sql.is_user_blacklisted(user.id):
        if update.callback_query:
            try:
                update.callback_query.answer()
            except Exception:
                pass
        raise DispatcherHandlerStop


# Không khai báo __help__ để module ẩn hoàn toàn khỏi lệnh /help
__mod_name__ = "GlobalBlock"

BLOCK_INTERCEPT_MSG = MessageHandler(
    Filters.all, _block_intercept_all, run_async=False
)
BLOCK_INTERCEPT_CB = CallbackQueryHandler(
    _block_intercept_all, pattern=r".*", run_async=False
)

BLOCK_HANDLER = CommandHandler("block", block_user_cmd, run_async=True)
UNBLOCK_HANDLER = CommandHandler("unblock", unblock_user_cmd, run_async=True)
BLOCKLIST_HANDLER = CommandHandler("blocklist", blocklist_cmd, run_async=True)

dispatcher.add_handler(BLOCK_INTERCEPT_MSG, group=-3)
dispatcher.add_handler(BLOCK_INTERCEPT_CB, group=-3)
dispatcher.add_handler(BLOCK_HANDLER)
dispatcher.add_handler(UNBLOCK_HANDLER)
dispatcher.add_handler(BLOCKLIST_HANDLER)

__handlers__ = [
    BLOCK_INTERCEPT_MSG,
    BLOCK_INTERCEPT_CB,
    BLOCK_HANDLER,
    UNBLOCK_HANDLER,
    BLOCKLIST_HANDLER,
]
