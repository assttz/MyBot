import time

from telegram import ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CommandHandler, Filters

from FallenRobot import dispatcher
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    can_delete,
    is_user_admin,
)


@bot_admin
def purge_messages(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not user:
        return

    # Kiểm tra quyền Admin (nếu là thành viên thường -> xóa lệnh + báo donate 500k)
    if not is_user_admin(chat, user.id) and user.id not in [1087968824]:
        msg.reply_text("Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày")
        try:
            msg.delete()
        except BadRequest:
            pass
        return

    if not can_delete(chat, context.bot.id):
        msg.reply_text("Tôi không có quyền xóa tin nhắn tại đây!")
        return

    reply_msg = msg.reply_to_message
    if not reply_msg:
        msg.reply_text("Vui lòng reply một tin nhắn để chọn vị trí bắt đầu xóa.")
        return

    start = time.perf_counter()
    start_id = reply_msg.message_id
    end_id = msg.message_id

    for message_id in range(start_id, end_id + 1):
        try:
            context.bot.delete_message(chat_id=chat.id, message_id=message_id)
        except BadRequest:
            pass

    elapsed = time.perf_counter() - start
    context.bot.send_message(
        chat_id=chat.id,
        text=f"`Đã dọn dẹp tin nhắn thành công trong {elapsed:0.2f} giây.`",
        parse_mode=ParseMode.MARKDOWN,
    )


@bot_admin
def delete_messages(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not user:
        return

    # Kiểm tra quyền Admin (nếu là thành viên thường -> xóa lệnh + báo donate 500k)
    if not is_user_admin(chat, user.id) and user.id not in [1087968824]:
        msg.reply_text("Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày")
        try:
            msg.delete()
        except BadRequest:
            pass
        return

    if not can_delete(chat, context.bot.id):
        msg.reply_text("Tôi không có quyền xóa tin nhắn tại đây!")
        return

    reply_msg = msg.reply_to_message
    if not reply_msg:
        msg.reply_text("Vui lòng reply tin nhắn bạn muốn xóa.")
        return

    try:
        reply_msg.delete()
    except BadRequest:
        pass

    try:
        msg.delete()
    except BadRequest:
        pass


__help__ = """
*Chỉ dành cho Quản trị viên:*

 ❍ /del*:* Xóa tin nhắn bạn đã reply.
 ❍ /purge*:* Xóa toàn bộ tin nhắn từ tin nhắn được reply cho đến tin nhắn lệnh hiện tại.
"""

PURGE_HANDLER = CommandHandler(
    "purge", purge_messages, filters=Filters.chat_type.groups, run_async=True
)
DEL_HANDLER = CommandHandler(
    "del", delete_messages, filters=Filters.chat_type.groups, run_async=True
)

dispatcher.add_handler(PURGE_HANDLER)
dispatcher.add_handler(DEL_HANDLER)

__mod_name__ = "Del"
__command_list__ = ["del", "purge"]
__handlers__ = [PURGE_HANDLER, DEL_HANDLER]
