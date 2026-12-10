import html
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CallbackQueryHandler, Filters
from telegram.utils.helpers import escape_markdown, mention_html

import FallenRobot.modules.sql.approve_sql as sql
from FallenRobot import DRAGONS, dispatcher
from FallenRobot.modules.disable import DisableAbleCommandHandler
from FallenRobot.modules.helper_funcs.chat_status import user_admin
from FallenRobot.modules.helper_funcs.extraction import extract_user
from FallenRobot.modules.log_channel import loggable


def _resolve_user_info(chat, user_id: int) -> tuple[Optional[str], Optional[str]]:
    """
    Trả về (first_name, status) của người dùng từ chat hoặc bot API.
    """
    try:
        member = chat.get_member(user_id)
        return (member.user.first_name or str(user_id)), member.status
    except BadRequest:
        try:
            user_obj = dispatcher.bot.get_chat(user_id)
            return (user_obj.first_name or str(user_id)), None
        except BadRequest:
            return None, None


@loggable
@user_admin
def whitelist_user(update: Update, context: CallbackContext):
    message = update.effective_message
    chat_title = message.chat.title
    chat = update.effective_chat
    args = context.args
    user = update.effective_user

    user_id = extract_user(message, args)
    if not user_id:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người cần thêm vào Whitelist!"
        )
        return ""

    target_name, status = _resolve_user_info(chat, user_id)
    if not target_name:
        message.reply_text("Không tìm thấy người dùng này.")
        return ""

    if status in ("administrator", "creator"):
        message.reply_text(
            "Người dùng này đã là Quản trị viên — các giới hạn khóa (Locks), từ cấm (Blacklist) và chống spam (AntiFlood) vốn đã không áp dụng với họ."
        )
        return ""

    if sql.is_approved(message.chat_id, user_id):
        message.reply_text(
            f"[{escape_markdown(target_name)}](tg://user?id={user_id}) đã có mặt trong danh sách Whitelist của *{escape_markdown(chat_title)}* rồi!",
            parse_mode=ParseMode.MARKDOWN,
        )
        return ""

    sql.approve(message.chat_id, user_id)
    message.reply_text(
        f"Đã thêm [{escape_markdown(target_name)}](tg://user?id={user_id}) vào danh sách Whitelist của *{escape_markdown(chat_title)}*!\n"
        f"Từ nay các bộ lọc tự động như Khóa (Locks), Từ cấm (Blacklist) và Chống Spam (AntiFlood) sẽ bỏ qua thành viên này.",
        parse_mode=ParseMode.MARKDOWN,
    )
    log_message = (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#WHITELIST\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Thành viên:</b> {mention_html(user_id, html.escape(target_name))}"
    )

    return log_message


@loggable
@user_admin
def unwhitelist_user(update: Update, context: CallbackContext):
    message = update.effective_message
    chat_title = message.chat.title
    chat = update.effective_chat
    args = context.args
    user = update.effective_user

    user_id = extract_user(message, args)
    if not user_id:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người cần xóa khỏi Whitelist!"
        )
        return ""

    target_name, status = _resolve_user_info(chat, user_id)
    if not target_name:
        target_name = str(user_id)

    if status in ("administrator", "creator"):
        message.reply_text("Người dùng này là Quản trị viên nên không thể thao tác lệnh này.")
        return ""

    if not sql.is_approved(message.chat_id, user_id):
        message.reply_text(f"{target_name} hiện không nằm trong danh sách Whitelist!")
        return ""

    sql.disapprove(message.chat_id, user_id)
    message.reply_text(
        f"Đã xóa {target_name} khỏi danh sách Whitelist của {chat_title}."
    )
    log_message = (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#UNWHITELIST\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Thành viên:</b> {mention_html(user_id, html.escape(target_name))}"
    )

    return log_message


@user_admin
def list_whitelists(update: Update, context: CallbackContext):
    message = update.effective_message
    chat_title = message.chat.title
    chat = update.effective_chat

    approved_users = sql.list_approved(message.chat_id)
    if not approved_users:
        message.reply_text(f"Chưa có thành viên nào trong danh sách Whitelist của {chat_title}.")
        return ""

    msg = f"*Danh sách thành viên Whitelist tại {escape_markdown(chat_title)}:*\n"
    for i in approved_users:
        uid = int(i.user_id)
        target_name, _ = _resolve_user_info(chat, uid)
        display_name = escape_markdown(target_name) if target_name else "Người dùng ẩn"
        msg += f"- `{uid}`: {display_name}\n"

    message.reply_text(msg, parse_mode=ParseMode.MARKDOWN)


@user_admin
def check_whitelist(update: Update, context: CallbackContext):
    message = update.effective_message
    chat = update.effective_chat
    args = context.args

    user_id = extract_user(message, args)
    if not user_id:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người cần kiểm tra!"
        )
        return ""

    target_name, status = _resolve_user_info(chat, user_id)
    if not target_name:
        target_name = str(user_id)

    if status in ("administrator", "creator"):
        message.reply_text(
            f"{target_name} là Quản trị viên nên mặc định được miễn trừ mọi bộ lọc tự động."
        )
        return ""

    if sql.is_approved(message.chat_id, user_id):
        message.reply_text(
            f"✅ {target_name} đang nằm trong danh sách Whitelist. Các tính năng Khóa (Locks), Chống Spam (AntiFlood) và Từ cấm (Blacklist) sẽ không áp dụng với người này."
        )
    else:
        message.reply_text(
            f"❌ {target_name} chưa có trong danh sách Whitelist. Người này vẫn chịu sự kiểm soát của các bộ lọc tự động trong nhóm."
        )


def unwhitelist_all(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    member = chat.get_member(user.id)
    if member.status != "creator" and user.id not in DRAGONS:
        update.effective_message.reply_text(
            "Chỉ chủ nhóm mới có quyền xóa toàn bộ danh sách Whitelist cùng lúc."
        )
    else:
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        text="Xóa toàn bộ Whitelist", callback_data="unapproveall_user"
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="Hủy", callback_data="unapproveall_cancel"
                    )
                ],
            ]
        )
        update.effective_message.reply_text(
            f"Bạn có chắc chắn muốn xóa TOÀN BỘ thành viên khỏi danh sách Whitelist của *{escape_markdown(chat.title)}* không? Hành động này không thể hoàn tác.",
            reply_markup=buttons,
            parse_mode=ParseMode.MARKDOWN,
        )


def unwhitelist_all_btn(update: Update, context: CallbackContext):
    query = update.callback_query
    chat = update.effective_chat
    message = update.effective_message
    member = chat.get_member(query.from_user.id)
    if query.data == "unapproveall_user":
        if member.status == "creator" or query.from_user.id in DRAGONS:
            approved_users = sql.list_approved(chat.id)
            users = [int(i.user_id) for i in approved_users]
            for user_id in users:
                sql.disapprove(chat.id, user_id)
            message.edit_text("Đã xóa toàn bộ thành viên khỏi danh sách Whitelist của nhóm.")
            return ""

        if member.status == "administrator":
            query.answer("Chỉ chủ nhóm mới có thể thực hiện thao tác này.")

        if member.status == "member":
            query.answer("Bạn cần là Quản trị viên để thực hiện thao tác này.")
    elif query.data == "unapproveall_cancel":
        if member.status == "creator" or query.from_user.id in DRAGONS:
            message.edit_text("Đã hủy thao tác xóa toàn bộ danh sách Whitelist.")
            return ""
        if member.status == "administrator":
            query.answer("Chỉ chủ nhóm mới có thể thực hiện thao tác này.")
        if member.status == "member":
            query.answer("Bạn cần là Quản trị viên để thực hiện thao tác này.")


__help__ = """
Tính năng **Whitelist** cho phép bạn cấp quyền tin cậy cho một số thành viên nhất định trong nhóm (mà không cần thăng chức Quản trị viên). Thành viên trong Whitelist sẽ được miễn trừ khỏi các bộ lọc tự động như Khóa (Locks), Từ cấm (Blacklist) và Chống Spam (AntiFlood).

*Chỉ dành cho Quản trị viên:*
 ❍ /checkwhitelist <ID / @username / reply>*:* Kiểm tra trạng thái Whitelist của thành viên trong nhóm.
 ❍ /whitelist <ID / @username / reply>*:* Thêm thành viên vào danh sách Whitelist.
 ❍ /unwhitelist <ID / @username / reply>*:* Xóa thành viên khỏi danh sách Whitelist.
 ❍ /whitelists*:* Xem danh sách tất cả thành viên đang nằm trong Whitelist của nhóm.

*Chỉ dành cho Chủ nhóm:*
 ❍ /unwnhitelistall*:* Xóa toàn bộ thành viên khỏi danh sách Whitelist của nhóm cùng lúc.
"""

WHITELIST_HANDLER = DisableAbleCommandHandler(
    "whitelist", whitelist_user, filters=Filters.chat_type.groups, run_async=True
)
UNWHITELIST_HANDLER = DisableAbleCommandHandler(
    "unwhitelist", unwhitelist_user, filters=Filters.chat_type.groups, run_async=True
)
WHITELISTS_HANDLER = DisableAbleCommandHandler(
    "whitelists", list_whitelists, filters=Filters.chat_type.groups, run_async=True
)
CHECKWHITELIST_HANDLER = DisableAbleCommandHandler(
    "checkwhitelist", check_whitelist, filters=Filters.chat_type.groups, run_async=True
)
UNWHITELISTALL_HANDLER = DisableAbleCommandHandler(
    ["unwnhitelistall", "unwhitelistall"],
    unwhitelist_all,
    filters=Filters.chat_type.groups,
    run_async=True,
)
UNWHITELISTALL_BTN = CallbackQueryHandler(
    unwhitelist_all_btn, pattern=r"unapproveall_.*", run_async=True
)

dispatcher.add_handler(WHITELIST_HANDLER)
dispatcher.add_handler(UNWHITELIST_HANDLER)
dispatcher.add_handler(WHITELISTS_HANDLER)
dispatcher.add_handler(CHECKWHITELIST_HANDLER)
dispatcher.add_handler(UNWHITELISTALL_HANDLER)
dispatcher.add_handler(UNWHITELISTALL_BTN)

__mod_name__ = "Whitelist"
__command_list__ = [
    "whitelist",
    "unwhitelist",
    "whitelists",
    "checkwhitelist",
    "unwnhitelistall",
]
__handlers__ = [
    WHITELIST_HANDLER,
    UNWHITELIST_HANDLER,
    WHITELISTS_HANDLER,
    CHECKWHITELIST_HANDLER,
]
