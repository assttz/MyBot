from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CommandHandler
from telegram.utils.helpers import escape_markdown

import FallenRobot.modules.sql.rules_sql as sql
from FallenRobot import dispatcher
from FallenRobot.modules.helper_funcs.chat_status import connection_status, user_admin
from FallenRobot.modules.helper_funcs.string_handling import markdown_parser


@connection_status
def get_rules(update: Update, context: CallbackContext):
    args = context.args
    here = args and args[0] == "here"
    chat_id = update.effective_chat.id
    # connection_status sets update.effective_chat
    real_chat = update.effective_message.chat
    dest_chat = real_chat.id if here else None
    send_rules(update, chat_id, real_chat.type == real_chat.PRIVATE or here, dest_chat)


# Do not async - not from a handler
def send_rules(update, chat_id, from_pm=False, dest_chat=None):
    bot = dispatcher.bot
    user = update.effective_user
    reply_msg = update.message.reply_to_message
    dest_chat = dest_chat or user.id
    try:
        chat = bot.get_chat(chat_id)
    except BadRequest as excp:
        if excp.message == "Chat not found" and from_pm:
            bot.send_message(
                dest_chat,
                "Đường dẫn nội quy của nhóm này chưa được thiết lập đúng! "
                "Vui lòng liên hệ Quản trị viên để kiểm tra lại.",
            )
            return
        else:
            raise

    rules = sql.get_rules(chat_id)
    text = f"Nội quy của nhóm *{escape_markdown(chat.title)}*:\n\n{rules}"

    if from_pm and rules:
        bot.send_message(
            dest_chat,
            text,
            parse_mode=ParseMode.MARKDOWN,
            disable_web_page_preview=True,
        )
    elif from_pm:
        bot.send_message(
            dest_chat,
            "Quản trị viên chưa thiết lập nội quy cho nhóm này.",
        )
    elif rules and reply_msg:
        reply_msg.reply_text(
            "Nhấn vào nút bên dưới để xem nội quy nhóm.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            text="• Nội Quy •",
                            url=f"t.me/{bot.username}?start={chat_id}",
                        ),
                    ],
                ],
            ),
        )
    elif rules:
        update.effective_message.reply_text(
            "Nhấn vào nút bên dưới để xem nội quy nhóm.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            text="• Nội Quy •",
                            url=f"t.me/{bot.username}?start={chat_id}",
                        ),
                    ],
                ],
            ),
        )
    else:
        update.effective_message.reply_text(
            "Quản trị viên chưa thiết lập nội quy cho nhóm này.",
        )


@connection_status
@user_admin
def set_rules(update: Update, context: CallbackContext):
    chat_id = update.effective_chat.id
    msg = update.effective_message
    raw_text = msg.text
    args = raw_text.split(None, 1)
    txt = entities = None
    if len(args) == 2:
        txt = args[1]
        entities = msg.parse_entities()
    elif msg.reply_to_message:
        txt = msg.reply_to_message.text
        entities = msg.reply_to_message.parse_entities()
    if txt:
        offset = len(txt) - len(raw_text)
        markdown_rules = markdown_parser(
            txt,
            entities=entities,
            offset=offset,
        )

        sql.set_rules(chat_id, markdown_rules)
        update.effective_message.reply_text("Đã thiết lập nội quy thành công cho nhóm.")
    else:
        update.effective_message.reply_text("Vui lòng nhập nội dung nội quy hoặc reply một tin nhắn.")


@connection_status
@user_admin
def clear_rules(update: Update, context: CallbackContext):
    chat_id = update.effective_chat.id
    sql.set_rules(chat_id, "")
    update.effective_message.reply_text("Đã xóa nội quy của nhóm thành công!")


def __stats__():
    return f"• {sql.num_chats()} nhóm đã thiết lập nội quy."


def __import_data__(chat_id, data):
    rules = data.get("info", {}).get("rules", "")
    sql.set_rules(chat_id, rules)


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    return f"Nhóm này đã thiết lập nội quy: `{bool(sql.get_rules(chat_id))}`"


__help__ = """
 ❍ `/rules`*:* Xem nội quy của nhóm (gửi qua tin nhắn riêng).
 ❍ `/rules here`*:* Hiển thị nội quy trực tiếp ngay tại nhóm.

*Chỉ dành cho Quản trị viên:*
 ❍ `/setrules <nội dung nội quy>`*:* Thiết lập nội quy cho nhóm (có thể nhập trực tiếp hoặc reply tin nhắn).
 ❍ `/clearrules`*:* Xóa nội quy hiện tại của nhóm.
"""

__mod_name__ = "Rules"

GET_RULES_HANDLER = CommandHandler("rules", get_rules, run_async=True)
SET_RULES_HANDLER = CommandHandler("setrules", set_rules, run_async=True)
RESET_RULES_HANDLER = CommandHandler("clearrules", clear_rules, run_async=True)

dispatcher.add_handler(GET_RULES_HANDLER)
dispatcher.add_handler(SET_RULES_HANDLER)
dispatcher.add_handler(RESET_RULES_HANDLER)
