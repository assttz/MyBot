import html
import re
import time
from typing import Optional

from telegram import ChatPermissions, Update
from telegram.error import BadRequest
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    Filters,
    MessageHandler,
)
from telegram.utils.helpers import mention_html

from FallenRobot import TIGERS, WOLVES, dispatcher
from FallenRobot.modules.connection import connected
from FallenRobot.modules.helper_funcs.alternate import send_message
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    is_user_admin,
    user_admin,
    user_admin_no_reply,
)
from FallenRobot.modules.log_channel import loggable
from FallenRobot.modules.sql import antiflood_sql as sql
from FallenRobot.modules.sql.approve_sql import is_approved

FLOOD_GROUP = 3


def delete_admin_cmd(chat, message):
    """Tự động xóa tin nhắn lệnh của Admin trong nhóm chat sau khi thực thi."""
    if chat.type != "private":
        try:
            message.delete()
        except BadRequest:
            pass


def parse_flood_time(time_val: str) -> Optional[int]:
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


@loggable
def check_flood(update, context) -> str:
    user = update.effective_user
    chat = update.effective_chat
    msg = update.effective_message
    if not user:  # Bỏ qua tin nhắn từ kênh (channel)
        return ""

    # Bỏ qua quản trị viên và người dùng ưu tiên
    if is_user_admin(chat, user.id) or user.id in WOLVES or user.id in TIGERS:
        sql.update_flood(chat.id, None)
        return ""
    # Bỏ qua thành viên trong Whitelist
    if is_approved(chat.id, user.id):
        sql.update_flood(chat.id, None)
        return ""

    should_ban = sql.update_flood(chat.id, user.id)
    if not should_ban:
        return ""

    try:
        getmode, getvalue = sql.get_flood_setting(chat.id)
        if getmode == 1:
            chat.ban_member(user.id)
            execstrings = "Đã cấm khỏi nhóm"
            tag = "BANNED"
        elif getmode == 5 and getvalue and getvalue != "0":
            mutetime = parse_flood_time(getvalue)
            if mutetime:
                context.bot.restrict_chat_member(
                    chat.id,
                    user.id,
                    until_date=mutetime,
                    permissions=ChatPermissions(can_send_messages=False),
                )
                execstrings = f"Đã cấm chat trong {getvalue}"
                tag = "MUTED"
            else:
                context.bot.restrict_chat_member(
                    chat.id, user.id, permissions=ChatPermissions(can_send_messages=False)
                )
                execstrings = "Đã cấm chat"
                tag = "MUTED"
        else:
            context.bot.restrict_chat_member(
                chat.id, user.id, permissions=ChatPermissions(can_send_messages=False)
            )
            execstrings = "Đã cấm chat"
            tag = "MUTED"

        context.bot.send_message(
            chat.id,
            f"Phát hiện spam tin nhắn liên tục!\n{execstrings} thành viên {mention_html(user.id, html.escape(user.first_name))}!",
            parse_mode="HTML",
        )

        return (
            "<b>{}:</b>"
            "\n#{}"
            "\n<b>Thành viên:</b> {}"
            "\nĐã spam tin nhắn liên tục trong nhóm.".format(
                html.escape(chat.title),
                tag,
                mention_html(user.id, html.escape(user.first_name)),
            )
        )

    except BadRequest:
        context.bot.send_message(
            chat.id,
            "Tôi không có quyền hạn chế thành viên tại đây, vui lòng cấp quyền cho tôi trước! Tạm thời hệ thống chống spam sẽ được tắt.",
        )
        sql.set_flood(chat.id, 0)
        return (
            "<b>{}:</b>"
            "\n#INFO"
            "\nKhông đủ quyền hạn chế thành viên nên đã tự động tắt tính năng chống spam.".format(
                html.escape(chat.title)
            )
        )


@user_admin_no_reply
@bot_admin
def flood_button(update: Update, context: CallbackContext):
    bot = context.bot
    query = update.callback_query
    user = update.effective_user
    match = re.match(r"unmute_flooder\((.+?)\)", query.data)
    if match:
        user_id = match.group(1)
        chat = update.effective_chat.id
        try:
            bot.restrict_chat_member(
                chat,
                int(user_id),
                permissions=ChatPermissions(
                    can_send_messages=True,
                    can_send_media_messages=True,
                    can_send_other_messages=True,
                    can_add_web_page_previews=True,
                ),
            )
            update.effective_message.edit_text(
                f"Đã mở quyền nhắn tin bởi {mention_html(user.id, html.escape(user.first_name))}.",
                parse_mode="HTML",
            )
        except Exception:
            pass


@user_admin
@loggable
def set_flood(update, context) -> str:
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args

    conn = connected(context.bot, update, chat, user.id, need_admin=True)
    if conn:
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
    else:
        if message.chat.type == "private":
            send_message(
                message,
                "Lệnh này chỉ sử dụng trong nhóm chat, không dùng trong tin nhắn riêng.",
            )
            return ""
        chat_id = update.effective_chat.id
        chat_name = message.chat.title

    if len(args) >= 1:
        val = args[0].lower()
        if val in ["off", "no", "0"]:
            sql.set_flood(chat_id, 0)
            if conn:
                context.bot.send_message(
                    chat.id, "Đã tắt tính năng chống spam trong {}.".format(chat_name)
                )
            else:
                context.bot.send_message(chat.id, "Đã tắt tính năng chống spam.")
            delete_admin_cmd(chat, message)

        elif val.isdigit():
            amount = int(val)
            if amount <= 0:
                sql.set_flood(chat_id, 0)
                if conn:
                    context.bot.send_message(
                        chat.id,
                        "Đã tắt tính năng chống spam trong {}.".format(chat_name),
                    )
                else:
                    context.bot.send_message(chat.id, "Đã tắt tính năng chống spam.")
                delete_admin_cmd(chat, message)
                return (
                    "<b>{}:</b>"
                    "\n#SETFLOOD"
                    "\n<b>Quản trị viên:</b> {}"
                    "\nĐã tắt tính năng chống spam.".format(
                        html.escape(chat_name),
                        mention_html(user.id, html.escape(user.first_name)),
                    )
                )

            elif amount <= 3:
                context.bot.send_message(
                    chat.id,
                    "Giới hạn chống spam phải là 0 (tắt) hoặc một số lớn hơn 3!",
                )
                delete_admin_cmd(chat, message)
                return ""

            else:
                sql.set_flood(chat_id, amount)
                if conn:
                    context.bot.send_message(
                        chat.id,
                        "Đã đặt giới hạn chống spam thành {} tin nhắn liên tiếp trong nhóm: {}".format(
                            amount, chat_name
                        ),
                    )
                else:
                    context.bot.send_message(
                        chat.id,
                        "Đã cập nhật giới hạn chống spam thành {} tin nhắn liên tiếp!".format(
                            amount
                        ),
                    )
                delete_admin_cmd(chat, message)
                return (
                    "<b>{}:</b>"
                    "\n#SETFLOOD"
                    "\n<b>Quản trị viên:</b> {}"
                    "\nĐã đặt giới hạn chống spam thành <code>{}</code>.".format(
                        html.escape(chat_name),
                        mention_html(user.id, html.escape(user.first_name)),
                        amount,
                    )
                )

        else:
            context.bot.send_message(
                chat.id,
                "Tham số không hợp lệ, vui lòng nhập một con số, 'off' hoặc 'no'.",
            )
            delete_admin_cmd(chat, message)
    else:
        context.bot.send_message(
            chat.id,
            "Sử dụng `/setflood <số tin nhắn>` để bật chống spam.\nHoặc dùng `/setflood off` để tắt tính năng này.",
            parse_mode="markdown",
        )
        delete_admin_cmd(chat, message)
    return ""


def flood(update, context):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    conn = connected(context.bot, update, chat, user.id, need_admin=False)
    if conn:
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
    else:
        if msg.chat.type == "private":
            send_message(
                msg,
                "Lệnh này chỉ sử dụng trong nhóm chat, không dùng trong tin nhắn riêng.",
            )
            return
        chat_id = update.effective_chat.id
        chat_name = msg.chat.title

    limit = sql.get_flood_limit(chat_id)
    if limit == 0:
        if conn:
            msg.reply_text(
                "Hiện không bật kiểm soát spam trong nhóm {}!".format(chat_name)
            )
        else:
            msg.reply_text("Hiện không bật kiểm soát spam trong nhóm này!")
    else:
        if conn:
            msg.reply_text(
                "Hiện bot sẽ hạn chế thành viên nếu gửi quá {} tin nhắn liên tiếp trong nhóm {}.".format(
                    limit, chat_name
                )
            )
        else:
            msg.reply_text(
                "Hiện bot sẽ hạn chế thành viên nếu gửi quá {} tin nhắn liên tiếp.".format(
                    limit
                )
            )


@user_admin
@loggable
def set_flood_mode(update, context):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    args = context.args

    conn = connected(context.bot, update, chat, user.id, need_admin=True)
    if conn:
        chat = dispatcher.bot.getChat(conn)
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
    else:
        if msg.chat.type == "private":
            send_message(
                msg,
                "Lệnh này chỉ sử dụng trong nhóm chat, không dùng trong tin nhắn riêng.",
            )
            return ""
        chat = update.effective_chat
        chat_id = update.effective_chat.id
        chat_name = msg.chat.title

    if args:
        mode = args[0].lower()
        if mode == "ban":
            settypeflood = "cấm khỏi nhóm (ban)"
            sql.set_flood_strength(chat_id, 1, "0")
        elif mode == "mute":
            if len(args) >= 2:
                time_val = args[1]
                if parse_flood_time(time_val) is None:
                    context.bot.send_message(
                        chat.id,
                        "Giá trị thời gian không hợp lệ! Ví dụ: `30s`, `5m`, `2h`, `1d`, `1w`, `1mo`, `1y`.",
                        parse_mode="markdown",
                    )
                    delete_admin_cmd(chat, msg)
                    return ""
                settypeflood = f"cấm chat trong {time_val}"
                sql.set_flood_strength(chat_id, 5, str(time_val))
            else:
                settypeflood = "cấm chat vĩnh viễn (mute)"
                sql.set_flood_strength(chat_id, 3, "0")
        else:
            context.bot.send_message(
                chat.id, "Tôi chỉ hỗ trợ hai chế độ: ban hoặc mute!"
            )
            delete_admin_cmd(chat, msg)
            return ""
        if conn:
            context.bot.send_message(
                chat.id,
                "Vượt quá giới hạn tin nhắn liên tiếp sẽ bị {} trong {}!".format(
                    settypeflood, chat_name
                ),
            )
        else:
            context.bot.send_message(
                chat.id,
                "Vượt quá giới hạn tin nhắn liên tiếp sẽ bị {}!".format(settypeflood),
            )
        delete_admin_cmd(chat, msg)
        return (
            "<b>{}:</b>\n"
            "<b>Quản trị viên:</b> {}\n"
            "Đã thay đổi chế độ chống spam thành: {}.".format(
                html.escape(chat.title),
                mention_html(user.id, html.escape(user.first_name)),
                settypeflood,
            )
        )
    else:
        getmode, getvalue = sql.get_flood_setting(chat.id)
        if getmode == 1:
            settypeflood = "cấm khỏi nhóm (ban)"
        elif getmode == 5 and getvalue and getvalue != "0":
            settypeflood = f"cấm chat trong {getvalue}"
        else:
            settypeflood = "cấm chat vĩnh viễn (mute)"
        if conn:
            context.bot.send_message(
                chat.id,
                "Gửi quá giới hạn tin nhắn liên tiếp sẽ bị {} trong {}.".format(
                    settypeflood, chat_name
                ),
            )
        else:
            context.bot.send_message(
                chat.id,
                "Gửi quá giới hạn tin nhắn liên tiếp sẽ bị {}.".format(settypeflood),
            )
        delete_admin_cmd(chat, msg)
    return ""


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    limit = sql.get_flood_limit(chat_id)
    if limit == 0:
        return "Hiện đang tắt kiểm soát spam."
    else:
        return "Giới hạn chống spam đang đặt ở mức `{}` tin nhắn.".format(limit)


__help__ = """
*Chống Spam* giúp bạn tự động xử lý các thành viên gửi quá nhiều tin nhắn liên tiếp trong nhóm (bỏ qua Quản trị viên, Whitelist và bot).

 ❍ /flood*:* Xem cấu hình chống spam hiện tại của nhóm.

*Chỉ dành cho Quản trị viên:*
 ❍ /setflood <số lượng/'no'/'off'>*:* Bật hoặc tắt tính năng chống spam (số lượng phải lớn hơn 3).
   • *Ví dụ:* `/setflood 10`
 ❍ /setfloodmode <ban/mute>*:* Chọn hình thức xử phạt khi thành viên vượt quá giới hạn tin nhắn liên tiếp (`ban` = cấm khỏi nhóm, `mute` = cấm chat).

*Ghi chú:*
 • Có thể sử dụng lệnh `/setfloodmode mute x`
 • Với `x` là thời gian tương tự như lệnh `/mute`
"""

__mod_name__ = "Chống Spam"

FLOOD_BAN_HANDLER = MessageHandler(
    Filters.all & ~Filters.status_update & Filters.chat_type.groups,
    check_flood,
    run_async=True,
)
SET_FLOOD_HANDLER = CommandHandler(
    "setflood", set_flood, filters=Filters.chat_type.groups, run_async=True
)
SET_FLOOD_MODE_HANDLER = CommandHandler(
    "setfloodmode", set_flood_mode, pass_args=True, run_async=True
)
FLOOD_QUERY_HANDLER = CallbackQueryHandler(
    flood_button, pattern=r"unmute_flooder", run_async=True
)
FLOOD_HANDLER = CommandHandler(
    "flood", flood, filters=Filters.chat_type.groups, run_async=True
)

dispatcher.add_handler(FLOOD_BAN_HANDLER, FLOOD_GROUP)
dispatcher.add_handler(FLOOD_QUERY_HANDLER)
dispatcher.add_handler(SET_FLOOD_HANDLER)
dispatcher.add_handler(SET_FLOOD_MODE_HANDLER)
dispatcher.add_handler(FLOOD_HANDLER)

__handlers__ = [
    (FLOOD_BAN_HANDLER, FLOOD_GROUP),
    SET_FLOOD_HANDLER,
    FLOOD_HANDLER,
    SET_FLOOD_MODE_HANDLER,
]
