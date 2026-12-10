from io import BytesIO
from time import sleep

from telegram import TelegramError, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CommandHandler, Filters, MessageHandler

import FallenRobot.modules.sql.users_sql as sql
from FallenRobot import DEV_USERS, LOGGER, OWNER_ID, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import dev_plus, sudo_plus
from FallenRobot.modules.sql.users_sql import get_all_users

USERS_GROUP = 4
CHAT_GROUP = 5
if int(OWNER_ID) not in DEV_USERS:
    DEV_USERS.append(int(OWNER_ID))


def get_user_id(username):
    # Đảm bảo username hợp lệ
    if not username or len(username) <= 5:
        return None

    if username.startswith("@"):
        username = username[1:]

    users = sql.get_userid_by_name(username)

    if not users:
        return None

    elif len(users) == 1:
        return users[0].user_id

    else:
        for user_obj in users:
            try:
                userdat = dispatcher.bot.get_chat(user_obj.user_id)
                if userdat.username == username:
                    return userdat.id

            except BadRequest as excp:
                if excp.message == "Chat not found":
                    pass
                else:
                    LOGGER.exception("Lỗi khi trích xuất ID người dùng")

    return None


@dev_plus
def broadcast(update: Update, context: CallbackContext):
    to_send = update.effective_message.text.split(None, 1)

    if len(to_send) >= 2:
        cmd = to_send[0].lower().split("@")[0]
        to_group = False
        to_user = False

        if cmd == "/broadcastgroups":
            to_group = True
        elif cmd == "/broadcastusers":
            to_user = True
        else:
            to_group = True
            to_user = True

        chats = sql.get_all_chats() or []
        users = get_all_users() or []
        failed = 0
        failed_user = 0

        if to_group:
            for chat in chats:
                try:
                    context.bot.sendMessage(
                        int(chat.chat_id),
                        to_send[1],
                        parse_mode="MARKDOWN",
                        disable_web_page_preview=True,
                    )
                    sleep(0.1)
                except TelegramError:
                    failed += 1

        if to_user:
            for user in users:
                try:
                    context.bot.sendMessage(
                        int(user.user_id),
                        to_send[1],
                        parse_mode="MARKDOWN",
                        disable_web_page_preview=True,
                    )
                    sleep(0.1)
                except TelegramError:
                    failed_user += 1

        update.effective_message.reply_text(
            f"Hoàn tất phát thông báo.\n"
            f"• Nhóm gửi thất bại: {failed}\n"
            f"• Người dùng gửi thất bại: {failed_user}"
        )


def log_user(update: Update, context: CallbackContext):
    chat = update.effective_chat
    msg = update.effective_message

    if not chat or not msg:
        return

    if msg.from_user:
        sql.update_user(msg.from_user.id, msg.from_user.username, chat.id, chat.title)

    if msg.reply_to_message and msg.reply_to_message.from_user:
        sql.update_user(
            msg.reply_to_message.from_user.id,
            msg.reply_to_message.from_user.username,
            chat.id,
            chat.title,
        )

    if msg.forward_from:
        sql.update_user(msg.forward_from.id, msg.forward_from.username)


@sudo_plus
def chats(update: Update, context: CallbackContext):
    all_chats = sql.get_all_chats() or []
    chatfile = "Danh sách các nhóm chat của bot.\nSTT. Tên nhóm | ID nhóm | Số thành viên\n"
    P = 1
    for chat in all_chats:
        try:
            curr_chat = context.bot.get_chat(chat.chat_id)
            curr_chat.get_member(context.bot.id)
            chat_members = curr_chat.get_member_count()
            chatfile += "{}. {} | {} | {}\n".format(
                P, chat.chat_name, chat.chat_id, chat_members
            )
            P += 1
        except TelegramError:
            pass

    with BytesIO(str.encode(chatfile)) as output:
        output.name = "danh_sach_nhom.txt"
        update.effective_message.reply_document(
            document=output,
            filename="danh_sach_nhom.txt",
            caption="Đây là danh sách các nhóm hiện có trong cơ sở dữ liệu.",
        )


def chat_checker(update: Update, context: CallbackContext):
    bot = context.bot
    chat = update.effective_chat
    if not chat:
        return
    try:
        if chat.get_member(bot.id).can_send_messages is False:
            bot.leave_chat(chat.id)
    except TelegramError:
        pass


def __user_info__(user_id):
    if user_id in [777000, 1087968824]:
        return """<b>➻ Nhóm chung:</b> <code>???</code>"""
    if user_id == dispatcher.bot.id:
        return """<b>➻ Nhóm chung:</b> <code>???</code>"""
    num_chats = sql.get_user_num_chats(user_id)
    return f"""<b>➻ Nhóm chung:</b> <code>{num_chats}</code>"""


def __stats__():
    return f"• {sql.num_users()} người dùng, trên {sql.num_chats()} nhóm chat"


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


__help__ = ""  # Ẩn khỏi menu trợ giúp

BROADCAST_HANDLER = CommandHandler(
    ["broadcastall", "broadcastusers", "broadcastgroups"], broadcast, run_async=True
)
USER_HANDLER = MessageHandler(
    Filters.all & Filters.chat_type.groups, log_user, run_async=True
)
CHAT_CHECKER_HANDLER = MessageHandler(
    Filters.all & Filters.chat_type.groups, chat_checker, run_async=True
)
CHATLIST_HANDLER = CommandHandler("groups", chats, run_async=True)

dispatcher.add_handler(USER_HANDLER, USERS_GROUP)
dispatcher.add_handler(BROADCAST_HANDLER)
dispatcher.add_handler(CHATLIST_HANDLER)
dispatcher.add_handler(CHAT_CHECKER_HANDLER, CHAT_GROUP)

__mod_name__ = "Users"
__handlers__ = [(USER_HANDLER, USERS_GROUP), BROADCAST_HANDLER, CHATLIST_HANDLER]
