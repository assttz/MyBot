import html
import re

from telegram import ChatPermissions, ParseMode
from telegram.error import BadRequest
from telegram.ext import CommandHandler, Filters, MessageHandler
from telegram.utils.helpers import mention_html

import FallenRobot.modules.sql.blacklist_sql as sql
from FallenRobot import LOGGER, dispatcher
from FallenRobot.modules.connection import connected
from FallenRobot.modules.disable import DisableAbleCommandHandler
from FallenRobot.modules.helper_funcs.alternate import send_message, typing_action
from FallenRobot.modules.helper_funcs.chat_status import user_admin, user_not_admin
from FallenRobot.modules.helper_funcs.extraction import extract_text
from FallenRobot.modules.helper_funcs.misc import split_message
from FallenRobot.modules.log_channel import loggable
from FallenRobot.modules.sql.approve_sql import is_approved
from FallenRobot.modules.warns import warn

BLACKLIST_GROUP = 11


def delete_admin_cmd(chat, message):
    """Tự động xóa tin nhắn lệnh của Admin trong nhóm chat sau khi thực thi."""
    if chat.type != "private":
        try:
            message.delete()
        except BadRequest:
            pass


@user_admin
@typing_action
def blacklist(update, context):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    args = context.args

    conn = connected(context.bot, update, chat, user.id, need_admin=False)
    if conn:
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
    else:
        if chat.type == "private":
            return
        chat_id = update.effective_chat.id
        chat_name = chat.title

    header = "Danh sách từ cấm hiện tại trong <b>{}</b>:\n".format(html.escape(chat_name))
    filter_list = header

    all_blacklisted = sql.get_chat_blacklist(chat_id)

    if len(args) > 0 and args[0].lower() == "copy":
        for trigger in all_blacklisted:
            filter_list += "<code>{}</code>\n".format(html.escape(trigger))
    else:
        for trigger in all_blacklisted:
            filter_list += " - <code>{}</code>\n".format(html.escape(trigger))

    if filter_list == header:
        context.bot.send_message(
            chat.id,
            "Chưa có từ cấm nào trong <b>{}</b>!".format(html.escape(chat_name)),
            parse_mode=ParseMode.HTML,
        )
        delete_admin_cmd(chat, msg)
        return

    split_text = split_message(filter_list)
    for text in split_text:
        context.bot.send_message(chat.id, text, parse_mode=ParseMode.HTML)

    delete_admin_cmd(chat, msg)


@user_admin
@typing_action
def add_blacklist(update, context):
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    words = msg.text.split(None, 1)

    conn = connected(context.bot, update, chat, user.id)
    if conn:
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
    else:
        chat_id = update.effective_chat.id
        if chat.type == "private":
            return
        else:
            chat_name = chat.title

    if len(words) > 1:
        text = words[1]
        to_blacklist = list(
            {trigger.strip() for trigger in text.split("\n") if trigger.strip()}
        )
        for trigger in to_blacklist:
            sql.add_to_blacklist(chat_id, trigger.lower())

        if len(to_blacklist) == 1:
            context.bot.send_message(
                chat.id,
                "Đã thêm từ cấm <code>{}</code> vào nhóm <b>{}</b>!".format(
                    html.escape(to_blacklist[0]), html.escape(chat_name)
                ),
                parse_mode=ParseMode.HTML,
            )

        else:
            context.bot.send_message(
                chat.id,
                "Đã thêm <code>{}</code> từ cấm vào nhóm <b>{}</b>!".format(
                    len(to_blacklist), html.escape(chat_name)
                ),
                parse_mode=ParseMode.HTML,
            )

    else:
        context.bot.send_message(
            chat.id,
            "Vui lòng nhập từ hoặc cụm từ bạn muốn thêm vào danh sách cấm.",
        )

    delete_admin_cmd(chat, msg)


@user_admin
@typing_action
def unblacklist(update, context):
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    words = msg.text.split(None, 1)

    conn = connected(context.bot, update, chat, user.id)
    if conn:
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
    else:
        chat_id = update.effective_chat.id
        if chat.type == "private":
            return
        else:
            chat_name = chat.title

    if len(words) > 1:
        text = words[1]
        to_unblacklist = list(
            {trigger.strip() for trigger in text.split("\n") if trigger.strip()}
        )
        successful = 0
        for trigger in to_unblacklist:
            success = sql.rm_from_blacklist(chat_id, trigger.lower())
            if success:
                successful += 1

        if len(to_unblacklist) == 1:
            if successful:
                context.bot.send_message(
                    chat.id,
                    "Đã xóa <code>{}</code> khỏi danh sách cấm trong <b>{}</b>!".format(
                        html.escape(to_unblacklist[0]), html.escape(chat_name)
                    ),
                    parse_mode=ParseMode.HTML,
                )
            else:
                context.bot.send_message(
                    chat.id, "Từ này không nằm trong danh sách cấm!"
                )

        elif successful == len(to_unblacklist):
            context.bot.send_message(
                chat.id,
                "Đã xóa <code>{}</code> từ khỏi danh sách cấm trong <b>{}</b>!".format(
                    successful, html.escape(chat_name)
                ),
                parse_mode=ParseMode.HTML,
            )

        elif not successful:
            context.bot.send_message(
                chat.id,
                "Không có từ nào trong số này tồn tại trong danh sách cấm nên không thể xóa.",
                parse_mode=ParseMode.HTML,
            )

        else:
            context.bot.send_message(
                chat.id,
                "Đã xóa <code>{}</code> từ khỏi danh sách cấm. Có {} từ không tồn tại nên được bỏ qua.".format(
                    successful, len(to_unblacklist) - successful
                ),
                parse_mode=ParseMode.HTML,
            )
    else:
        context.bot.send_message(
            chat.id,
            "Vui lòng nhập từ hoặc cụm từ bạn muốn xóa khỏi danh sách cấm!",
        )

    delete_admin_cmd(chat, msg)


@loggable
@user_admin
@typing_action
def blacklist_mode(update, context):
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
                "Lệnh này chỉ có thể sử dụng trong nhóm chat, không dùng trong tin nhắn riêng.",
            )
            return ""
        chat = update.effective_chat
        chat_id = update.effective_chat.id
        chat_name = msg.chat.title

    if args:
        if args[0].lower() in ["off", "nothing", "no"]:
            settypeblacklist = "không làm gì"
            sql.set_blacklist_strength(chat_id, 0, "0")
        elif args[0].lower() in ["del", "delete"]:
            settypeblacklist = "xóa tin nhắn chứa từ cấm"
            sql.set_blacklist_strength(chat_id, 1, "0")
        elif args[0].lower() == "warn":
            settypeblacklist = "cảnh cáo người gửi"
            sql.set_blacklist_strength(chat_id, 2, "0")
        elif args[0].lower() == "mute":
            settypeblacklist = "cấm chat người gửi"
            sql.set_blacklist_strength(chat_id, 3, "0")
        elif args[0].lower() == "ban":
            settypeblacklist = "cấm người gửi khỏi nhóm"
            sql.set_blacklist_strength(chat_id, 5, "0")
        else:
            context.bot.send_message(
                chat.id,
                "Chỉ hỗ trợ các chế độ: off / del / warn / mute / ban!",
            )
            delete_admin_cmd(chat, msg)
            return ""
        if conn:
            text = "Đã đổi chế độ xử lý từ cấm thành: `{}` trong *{}*!".format(
                settypeblacklist, chat_name
            )
        else:
            text = "Đã đổi chế độ xử lý từ cấm thành: `{}`!".format(settypeblacklist)
        context.bot.send_message(chat.id, text, parse_mode="markdown")
        delete_admin_cmd(chat, msg)
        return (
            "<b>{}:</b>\n"
            "<b>Quản trị viên:</b> {}\n"
            "Đã thay đổi chế độ xử lý từ cấm thành: {}.".format(
                html.escape(chat.title),
                mention_html(user.id, html.escape(user.first_name)),
                settypeblacklist,
            )
        )
    else:
        getmode, _ = sql.get_blacklist_setting(chat.id)
        if getmode == 0:
            settypeblacklist = "không làm gì (off)"
        elif getmode == 1:
            settypeblacklist = "xóa tin nhắn (del)"
        elif getmode == 2:
            settypeblacklist = "cảnh cáo (warn)"
        elif getmode == 3:
            settypeblacklist = "cấm chat (mute)"
        elif getmode == 5:
            settypeblacklist = "cấm khỏi nhóm (ban)"
        else:
            settypeblacklist = "xóa tin nhắn (del)"
        if conn:
            text = "Chế độ xử lý từ cấm hiện tại trong *{}*: *{}*.".format(
                chat_name, settypeblacklist
            )
        else:
            text = "Chế độ xử lý từ cấm hiện tại: *{}*.".format(settypeblacklist)
        context.bot.send_message(chat.id, text, parse_mode=ParseMode.MARKDOWN)
        delete_admin_cmd(chat, msg)
    return ""


def findall(p, s):
    i = s.find(p)
    while i != -1:
        yield i
        i = s.find(p, i + 1)


@user_not_admin
def del_blacklist(update, context):
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user
    bot = context.bot
    to_match = extract_text(message)
    if not to_match:
        return
    if is_approved(chat.id, user.id):
        return
    getmode, _ = sql.get_blacklist_setting(chat.id)

    chat_filters = sql.get_chat_blacklist(chat.id)
    for trigger in chat_filters:
        pattern = r"( |^|[^\w])" + re.escape(trigger) + r"( |$|[^\w])"
        if re.search(pattern, to_match, flags=re.IGNORECASE):
            try:
                if getmode == 0:
                    return
                elif getmode == 1:
                    try:
                        message.delete()
                    except BadRequest:
                        pass
                elif getmode == 2:
                    try:
                        message.delete()
                    except BadRequest:
                        pass
                    warn(
                        update.effective_user,
                        chat,
                        ("Sử dụng từ ngữ bị cấm: {}".format(trigger)),
                        message,
                        update.effective_user,
                    )
                    return
                elif getmode == 3:
                    message.delete()
                    bot.restrict_chat_member(
                        chat.id,
                        update.effective_user.id,
                        permissions=ChatPermissions(can_send_messages=False),
                    )
                    bot.sendMessage(
                        chat.id,
                        f"Đã cấm chat {user.first_name} vì sử dụng từ cấm: {trigger}!",
                    )
                    return
                elif getmode == 5:
                    message.delete()
                    chat.ban_member(user.id)
                    bot.sendMessage(
                        chat.id,
                        f"Đã cấm {user.first_name} khỏi nhóm vì sử dụng từ cấm: {trigger}!",
                    )
                    return
            except BadRequest as excp:
                if excp.message != "Message to delete not found":
                    LOGGER.exception("Error while deleting blacklist message.")
            break


def __import_data__(chat_id, data):
    # set chat blacklist
    blacklist = data.get("blacklist", {})
    for trigger in blacklist:
        sql.add_to_blacklist(chat_id, trigger)


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    blacklisted = sql.num_blacklist_chat_filters(chat_id)
    return "Hiện có {} từ cấm trong nhóm.".format(blacklisted)


def __stats__():
    return "• {} từ cấm, trên tổng số {} nhóm chat.".format(
        sql.num_blacklist_filters(), sql.num_blacklist_filter_chats()
    )


__mod_name__ = "Blacklist"

__help__ = """
Danh sách từ cấm (Blacklist) dùng để ngăn chặn các từ khóa nhạy cảm xuất hiện trong nhóm. Bất cứ khi nào thành viên gửi từ cấm, tin nhắn sẽ bị xóa ngay lập tức.

*LƯU Ý:* Từ cấm không áp dụng đối với Quản trị viên nhóm.

 ❍ /blacklist*:* Xem danh sách các từ cấm hiện có.

*Chỉ dành cho Quản trị viên:*
 ❍ /addblacklist <từ khóa>*:* Thêm từ khóa vào danh sách cấm. Mỗi dòng được tính là một từ khóa, có thể xuống dòng để thêm nhiều từ cùng lúc.
 ❍ /unblacklist <từ khóa>*:* Xóa từ khóa khỏi danh sách cấm (hỗ trợ xuống dòng để xóa nhiều từ cùng lúc).
 ❍ /blacklistmode <off/del/warn/mute/ban>*:* Chọn hình thức xử lý khi thành viên vi phạm từ cấm.
"""

BLACKLIST_HANDLER = DisableAbleCommandHandler(
    "blacklist", blacklist, pass_args=True, admin_ok=True, run_async=True
)
ADD_BLACKLIST_HANDLER = CommandHandler("addblacklist", add_blacklist, run_async=True)
UNBLACKLIST_HANDLER = CommandHandler("unblacklist", unblacklist, run_async=True)
BLACKLISTMODE_HANDLER = CommandHandler(
    "blacklistmode", blacklist_mode, pass_args=True, run_async=True
)
BLACKLIST_DEL_HANDLER = MessageHandler(
    (Filters.text | Filters.command | Filters.sticker | Filters.photo)
    & Filters.chat_type.groups,
    del_blacklist,
    allow_edit=True,
    run_async=True,
)

dispatcher.add_handler(BLACKLIST_HANDLER)
dispatcher.add_handler(ADD_BLACKLIST_HANDLER)
dispatcher.add_handler(UNBLACKLIST_HANDLER)
dispatcher.add_handler(BLACKLISTMODE_HANDLER)
dispatcher.add_handler(BLACKLIST_DEL_HANDLER, group=BLACKLIST_GROUP)

__handlers__ = [
    BLACKLIST_HANDLER,
    ADD_BLACKLIST_HANDLER,
    UNBLACKLIST_HANDLER,
    BLACKLISTMODE_HANDLER,
    (BLACKLIST_DEL_HANDLER, BLACKLIST_GROUP),
]
