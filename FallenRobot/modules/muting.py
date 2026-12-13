import html
import re
import time
from typing import Optional

from telegram import Bot, Chat, ChatPermissions, ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CommandHandler
from telegram.utils.helpers import mention_html

from FallenRobot import LOGGER, TIGERS, WOLVES, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    can_restrict,
    connection_status,
    is_user_admin,
    user_admin,
)
from FallenRobot.modules.helper_funcs.extraction import (
    extract_user,
    extract_user_and_text,
)
from FallenRobot.modules.log_channel import loggable
from FallenRobot.modules.sql.approve_sql import is_approved


def parse_mute_time(time_val: str) -> Optional[int]:
    """
    Chuyển đổi chuỗi thời gian thành timestamp kết thúc:
    s = giây, m = phút, h = giờ, d = ngày, w = tuần, mo/th/M = tháng (30 ngày), y = năm (365 ngày).
    """
    raw = time_val.strip()
    if raw.endswith("M") and raw[:-1].isdigit():
        num = int(raw[:-1])
        unit = "mo"
    else:
        match = re.fullmatch(r"(\d+)(s|m|h|d|w|mo|th|y)", raw.lower())
        if not match:
            return None
        num = int(match.group(1))
        unit = match.group(2)

    if num <= 0:
        return None

    multipliers = {
        "s": 1,
        "m": 60,
        "h": 3600,
        "d": 86400,
        "w": 604800,
        "mo": 2592000,   # 30 ngày
        "th": 2592000,   # 30 ngày
        "y": 31536000,   # 365 ngày
    }
    return int(time.time()) + num * multipliers[unit]


def check_user(user_id: int, bot: Bot, chat: Chat) -> Optional[str]:
    if not user_id:
        return (
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người cần cấm chat."
        )

    try:
        member = chat.get_member(user_id)
    except BadRequest as excp:
        if excp.message == "User not found":
            return "Không tìm thấy người dùng này trong nhóm."
        else:
            raise

    if user_id == bot.id:
        return "Tôi không thể tự cấm chat chính mình!"

    if (
        is_user_admin(chat, user_id, member)
        or user_id in TIGERS
        or user_id in WOLVES
        or is_approved(chat.id, user_id)
    ):
        return "Không thể cấm chat Quản trị viên hoặc thành viên trong Whitelist."

    return None


@connection_status
@bot_admin
@can_restrict
@user_admin
@loggable
def mute(update: Update, context: CallbackContext) -> str:
    bot = context.bot
    args = context.args

    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    user_id, text_after = extract_user_and_text(message, args)
    reply = check_user(user_id, bot, chat)

    if reply:
        message.reply_text(reply)
        return ""

    member = chat.get_member(user_id)

    time_val = None
    mutetime = None
    reason = ""

    if text_after:
        parts = text_after.split(None, 1)
        potential_time = parts[0]
        parsed = parse_mute_time(potential_time)
        if parsed is not None:
            time_val = potential_time
            mutetime = parsed
            reason = parts[1] if len(parts) > 1 else ""
        else:
            reason = text_after

    if member.can_send_messages is not None and not member.can_send_messages:
        message.reply_text("Người dùng này hiện đã bị cấm chat rồi!")
        return ""

    chat_permissions = ChatPermissions(can_send_messages=False)

    try:
        if mutetime:
            bot.restrict_chat_member(
                chat.id, user_id, chat_permissions, until_date=mutetime
            )
            log = (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"#MUTE\n"
                f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
                f"<b>Thành viên:</b> {mention_html(member.user.id, html.escape(member.user.first_name))}\n"
                f"<b>Thời hạn:</b> {html.escape(time_val)}"
            )
            if reason:
                log += f"\n<b>Lý do:</b> {html.escape(reason)}"

            msg_text = (
                f"Đã cấm chat {mention_html(member.user.id, html.escape(member.user.first_name))} "
                f"trong thời gian <b>{html.escape(time_val)}</b>!"
            )
            if reason:
                msg_text += f"\n<b>Lý do:</b> {html.escape(reason)}"

            bot.sendMessage(chat.id, msg_text, parse_mode=ParseMode.HTML)
            return log
        else:
            bot.restrict_chat_member(chat.id, user_id, chat_permissions)
            log = (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"#MUTE\n"
                f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
                f"<b>Thành viên:</b> {mention_html(member.user.id, html.escape(member.user.first_name))}\n"
                f"<b>Thời hạn:</b> Vĩnh viễn"
            )
            if reason:
                log += f"\n<b>Lý do:</b> {html.escape(reason)}"

            msg_text = (
                f"Đã cấm chat vĩnh viễn {mention_html(member.user.id, html.escape(member.user.first_name))}!"
            )
            if reason:
                msg_text += f"\n<b>Lý do:</b> {html.escape(reason)}"

            bot.sendMessage(chat.id, msg_text, parse_mode=ParseMode.HTML)
            return log

    except BadRequest as excp:
        if excp.message == "Reply message not found":
            duration_note = f"trong {time_val}" if time_val else "vĩnh viễn"
            message.reply_text(f"Đã cấm chat thành viên {duration_note}!", quote=False)
            return ""
        else:
            LOGGER.warning(update)
            LOGGER.exception(
                "ERROR muting user %s in chat %s (%s) due to %s",
                user_id,
                chat.title,
                chat.id,
                excp.message,
            )
            message.reply_text("Đã xảy ra lỗi, không thể cấm chat người dùng này.")

    return ""


@connection_status
@bot_admin
@can_restrict
@user_admin
@loggable
def unmute(update: Update, context: CallbackContext) -> str:
    bot, args = context.bot, context.args
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    user_id = extract_user(message, args)
    if not user_id:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người cần mở chat."
        )
        return ""

    try:
        member = chat.get_member(int(user_id))
    except BadRequest as excp:
        if excp.message == "User not found":
            message.reply_text("Không tìm thấy người dùng này trong nhóm.")
            return ""
        else:
            raise

    if member.status != "kicked" and member.status != "left":
        if (
            member.can_send_messages
            and member.can_send_media_messages
            and member.can_send_other_messages
            and member.can_add_web_page_previews
        ):
            message.reply_text("Người dùng này hiện đã có quyền nhắn tin bình thường.")
        else:
            chat_permissions = ChatPermissions(
                can_send_messages=True,
                can_invite_users=True,
                can_pin_messages=True,
                can_send_polls=True,
                can_change_info=True,
                can_send_media_messages=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            )
            try:
                bot.restrict_chat_member(chat.id, int(user_id), chat_permissions)
            except BadRequest:
                pass
            bot.sendMessage(
                chat.id,
                f"Đã mở quyền nhắn tin cho {mention_html(member.user.id, html.escape(member.user.first_name))}!",
                parse_mode=ParseMode.HTML,
            )
            return (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"#UNMUTE\n"
                f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
                f"<b>Thành viên:</b> {mention_html(member.user.id, html.escape(member.user.first_name))}"
            )
    else:
        message.reply_text(
            "Người dùng này hiện không có mặt trong nhóm nên không thể mở chat."
        )

    return ""


__help__ = """
*Chỉ dành cho Quản trị viên:*

 ❍ /mute <ID / @username / reply> [x] [lý do]*:* Cấm chat thành viên. Nếu bỏ trống `x` sẽ cấm vĩnh viễn.
   • Đơn vị thời gian `x`: `s` (giây), `m` (phút), `h` (giờ), `d` (ngày), `w` (tuần), `mo` / `th` (tháng), `y` (năm).
   • _Ghi chú:_ `x` lớn hơn `30s` và nhỏ hơn `365days` (nếu nằm ngoài khoảng này Telegram sẽ tính là cấm vĩnh viễn).
 ❍ /unmute <ID / @username / reply>*:* Gỡ cấm chat, cho phép thành viên nhắn tin lại bình thường.
"""

MUTE_HANDLER = CommandHandler("mute", mute, run_async=True)
UNMUTE_HANDLER = CommandHandler("unmute", unmute, run_async=True)

dispatcher.add_handler(MUTE_HANDLER)
dispatcher.add_handler(UNMUTE_HANDLER)

__mod_name__ = "Mute"
__handlers__ = [MUTE_HANDLER, UNMUTE_HANDLER]
