import html
import re
import time
from typing import Optional

import telegram
from telegram import (
    CallbackQuery,
    Chat,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ParseMode,
    Update,
    User,
)
from telegram.error import BadRequest
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    DispatcherHandlerStop,
    Filters,
    MessageHandler,
)
from telegram.utils.helpers import mention_html

from FallenRobot import TIGERS, WOLVES, dispatcher
from FallenRobot.modules.disable import DisableAbleCommandHandler
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    can_restrict,
    is_user_admin,
    user_admin,
    user_admin_no_reply,
)
from FallenRobot.modules.helper_funcs.extraction import (
    extract_text,
    extract_user,
    extract_user_and_text,
)
from FallenRobot.modules.helper_funcs.filters import CustomFilters
from FallenRobot.modules.helper_funcs.misc import split_message
from FallenRobot.modules.helper_funcs.string_handling import split_quotes
from FallenRobot.modules.log_channel import loggable
from FallenRobot.modules.sql import warns_sql as sql
from FallenRobot.modules.sql.approve_sql import is_approved

WARN_HANDLER_GROUP = 9
CURRENT_WARNING_FILTER_STRING = "<b>Danh sách bộ lọc cảnh cáo hiện tại trong nhóm:</b>\n"


def _resolve_target_user(chat: Chat, user_id: int) -> Optional[User]:
    try:
        return chat.get_member(user_id).user
    except BadRequest:
        try:
            return dispatcher.bot.get_chat(user_id)
        except BadRequest:
            return None


def _apply_mute(chat: Chat, user_id: int, duration_seconds: int) -> bool:
    try:
        dispatcher.bot.restrict_chat_member(
            chat.id,
            user_id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=int(time.time()) + duration_seconds,
        )
        return True
    except BadRequest:
        return False


# Not async
def warn(
    user: User,
    chat: Chat,
    reason: str,
    message: Message,
    warner: User = None,
) -> str:
    if is_user_admin(chat, user.id):
        return ""

    if is_approved(chat.id, user.id):
        if warner:
            message.reply_text("Người dùng này nằm trong Whitelist nên không thể bị cảnh cáo.")
        return ""

    if user.id in TIGERS:
        if warner:
            message.reply_text("Người dùng thuộc danh sách ưu tiên, không thể cảnh cáo.")
        else:
            message.reply_text(
                "Người dùng thuộc danh sách ưu tiên đã kích hoạt bộ lọc cảnh cáo tự động (được miễn trừ)."
            )
        return ""

    if user.id in WOLVES:
        if warner:
            message.reply_text("Người dùng này có quyền miễn nhiễm lệnh cảnh cáo.")
        else:
            message.reply_text(
                "Người dùng có quyền miễn nhiễm đã kích hoạt bộ lọc cảnh cáo tự động."
            )
        return ""

    if warner:
        warner_tag = mention_html(warner.id, html.escape(warner.first_name))
    else:
        warner_tag = "Bộ lọc cảnh cáo tự động"

    limit, soft_warn = sql.get_warn_setting(chat.id)
    num_warns, reasons = sql.warn_user(user.id, chat.id, reason)
    target_mention = mention_html(user.id, html.escape(user.first_name or str(user.id)))

    if num_warns >= limit:
        sql.reset_warns(user.id, chat.id)
        if soft_warn:  # strongwarn off -> mute 1d
            _apply_mute(chat, user.id, 86400)
            reply = (
                f"<code>❕</code><b>ĐẠT GIỚI HẠN CẢNH CÁO (CẤM CHAT 1 NGÀY)</b>\n"
                f"<code> </code><b>• Thành viên:</b> {target_mention}\n"
                f"<code> </code><b>• Số lần vi phạm:</b> {limit}/{limit}\n"
                f"<code> </code><b>• Hình phạt:</b> Cấm chat 1 ngày (1d)"
            )
            log_tag = "#WARN_MUTE_1D"
        else:  # strongwarn on -> ban
            chat.ban_member(user.id)
            reply = (
                f"<code>❕</code><b>ĐẠT GIỚI HẠN CẢNH CÁO (CẤM KHỎI NHÓM)</b>\n"
                f"<code> </code><b>• Thành viên:</b> {target_mention}\n"
                f"<code> </code><b>• Số lần vi phạm:</b> {limit}/{limit}\n"
                f"<code> </code><b>• Hình phạt:</b> Cấm vĩnh viễn khỏi nhóm"
            )
            log_tag = "#WARN_BAN"

        for warn_reason in reasons:
            reply += f"\n - {html.escape(warn_reason)}"

        keyboard = None
        log_reason = (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"{log_tag}\n"
            f"<b>Quản trị viên:</b> {warner_tag}\n"
            f"<b>Thành viên:</b> {target_mention}\n"
            f"<b>Lý do:</b> {html.escape(reason or 'Không có')}\n"
            f"<b>Số lần:</b> <code>{num_warns}/{limit}</code>"
        )

    else:
        # Kiểm tra bậc phạt trung gian trước khi chạm mốc limit:
        # num_warns == limit - 2 (ví dụ 2/4, 3/5) -> mute 1h
        # num_warns == limit - 1 (ví dụ 3/4, 4/5) -> mute 1d
        penalty_note = ""
        if num_warns == limit - 2 and num_warns > 0:
            if _apply_mute(chat, user.id, 3600):
                penalty_note = "\n<code> </code><b>• Hình phạt tự động:</b> Cấm chat 1 giờ (1h)"
        elif num_warns == limit - 1 and num_warns > 0:
            if _apply_mute(chat, user.id, 86400):
                penalty_note = "\n<code> </code><b>• Hình phạt tự động:</b> Cấm chat 1 ngày (1d)"

        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "✨ Gỡ cảnh cáo ✨",
                        callback_data="rm_warn({})".format(user.id),
                    ),
                ],
            ],
        )

        reply = (
            f"<code>❕</code><b>CẢNH CÁO THÀNH VIÊN</b>\n"
            f"<code> </code><b>• Thành viên:</b> {target_mention}\n"
            f"<code> </code><b>• Số lần cảnh cáo:</b> {num_warns}/{limit}"
        )
        if reason:
            reply += f"\n<code> </code><b>• Lý do:</b> {html.escape(reason)}"
        if penalty_note:
            reply += penalty_note

        log_reason = (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#WARN\n"
            f"<b>Quản trị viên:</b> {warner_tag}\n"
            f"<b>Thành viên:</b> {target_mention}\n"
            f"<b>Lý do:</b> {html.escape(reason or 'Không có')}\n"
            f"<b>Số lần:</b> <code>{num_warns}/{limit}</code>"
        )

    try:
        message.reply_text(reply, reply_markup=keyboard, parse_mode=ParseMode.HTML)
    except BadRequest as excp:
        if excp.message == "Reply message not found":
            message.reply_text(
                reply,
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
                quote=False,
            )
        else:
            raise
    return log_reason


@user_admin_no_reply
@bot_admin
@loggable
def button(update: Update, context: CallbackContext) -> str:
    query: Optional[CallbackQuery] = update.callback_query
    user: Optional[User] = update.effective_user
    match = re.match(r"rm_warn\((.+?)\)", query.data)
    if match:
        user_id = int(match.group(1))
        chat: Optional[Chat] = update.effective_chat
        res = sql.remove_warn(user_id, chat.id)
        if res:
            update.effective_message.edit_text(
                "Đã gỡ 1 lượt cảnh cáo bởi {}.".format(
                    mention_html(user.id, html.escape(user.first_name))
                ),
                parse_mode=ParseMode.HTML,
            )
            target_user = _resolve_target_user(chat, user_id)
            target_name = html.escape(target_user.first_name) if target_user else str(user_id)
            return (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"#UNWARN\n"
                f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
                f"<b>Thành viên:</b> {mention_html(user_id, target_name)}"
            )
        else:
            update.effective_message.edit_text(
                "Thành viên này hiện không có cảnh cáo nào để gỡ.",
                parse_mode=ParseMode.HTML,
            )

    return ""


@user_admin
@can_restrict
@loggable
def warn_user(update: Update, context: CallbackContext) -> str:
    args = context.args
    message: Optional[Message] = update.effective_message
    chat: Optional[Chat] = update.effective_chat
    warner: Optional[User] = update.effective_user

    user_id, reason = extract_user_and_text(message, args)
    if user_id and not is_approved(chat.id, user_id):
        if message.text.lower().startswith("/dwarn") and message.reply_to_message:
            try:
                message.reply_to_message.delete()
            except BadRequest:
                pass

    if user_id:
        target_user = _resolve_target_user(chat, user_id)
        if not target_user:
            message.reply_text("Không tìm thấy người dùng này.")
            return ""

        if (
            message.reply_to_message
            and message.reply_to_message.from_user
            and message.reply_to_message.from_user.id == user_id
        ):
            return warn(
                message.reply_to_message.from_user,
                chat,
                reason,
                message.reply_to_message,
                warner,
            )
        else:
            return warn(target_user, chat, reason, message, warner)
    else:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người muốn cảnh cáo."
        )
    return ""


@user_admin
@bot_admin
@loggable
def unwarn_user(update: Update, context: CallbackContext) -> str:
    args = context.args
    message: Optional[Message] = update.effective_message
    chat: Optional[Chat] = update.effective_chat
    user: Optional[User] = update.effective_user

    user_id = extract_user(message, args)

    if user_id:
        target_user = _resolve_target_user(chat, user_id)
        target_name = html.escape(target_user.first_name) if target_user else str(user_id)
        sql.reset_warns(user_id, chat.id)
        message.reply_text(
            f"Đã xóa toàn bộ cảnh cáo cho {mention_html(user_id, target_name)}!",
            parse_mode=ParseMode.HTML,
        )
        return (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#UNWARN\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
            f"<b>Thành viên:</b> {mention_html(user_id, target_name)}"
        )
    else:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người cần gỡ cảnh cáo!"
        )
    return ""


def warns(update: Update, context: CallbackContext):
    args = context.args
    message: Optional[Message] = update.effective_message
    chat: Optional[Chat] = update.effective_chat
    user_id = extract_user(message, args) or update.effective_user.id
    result = sql.get_warns(user_id, chat.id)

    if result and result[0] != 0:
        num_warns, reasons = result
        limit, soft_warn = sql.get_warn_setting(chat.id)

        if reasons:
            text = (
                f"Thành viên này hiện có {num_warns}/{limit} lần cảnh cáo với các lý do sau:"
            )
            for reason in reasons:
                text += f"\n • {reason}"

            msgs = split_message(text)
            for msg in msgs:
                update.effective_message.reply_text(msg)
        else:
            update.effective_message.reply_text(
                f"Thành viên này hiện có {num_warns}/{limit} lần cảnh cáo (không ghi lý do)."
            )
    else:
        update.effective_message.reply_text("Thành viên này hiện chưa có cảnh cáo nào!")


# Dispatcher handler stop - do not async
@user_admin
def add_warn_filter(update: Update, context: CallbackContext):
    chat: Optional[Chat] = update.effective_chat
    msg: Optional[Message] = update.effective_message

    args = msg.text.split(None, 1)

    if len(args) < 2:
        msg.reply_text("Vui lòng nhập từ khóa và nội dung cảnh cáo!")
        return

    extracted = split_quotes(args[1])

    if len(extracted) >= 2:
        keyword = extracted[0].lower()
        content = extracted[1]
    else:
        msg.reply_text("Cú pháp không hợp lệ! Ví dụ: `/addwarn \"từ khóa\" Lý do cảnh cáo`")
        return

    for handler in dispatcher.handlers.get(WARN_HANDLER_GROUP, []):
        if handler.filters == (keyword, chat.id):
            dispatcher.remove_handler(handler, WARN_HANDLER_GROUP)

    sql.add_warn_filter(chat.id, keyword, content)

    update.effective_message.reply_text(f"Đã thêm bộ lọc cảnh cáo tự động cho từ khóa '{keyword}'!")
    raise DispatcherHandlerStop


@user_admin
def remove_warn_filter(update: Update, context: CallbackContext):
    chat: Optional[Chat] = update.effective_chat
    msg: Optional[Message] = update.effective_message

    args = msg.text.split(None, 1)

    if len(args) < 2:
        msg.reply_text("Vui lòng nhập từ khóa cảnh cáo bạn muốn xóa!")
        return

    extracted = split_quotes(args[1])

    if len(extracted) < 1:
        return

    to_remove = extracted[0].lower()

    chat_filters = sql.get_chat_warn_triggers(chat.id)

    if not chat_filters:
        msg.reply_text("Nhóm này hiện không có bộ lọc cảnh cáo nào!")
        return

    for filt in chat_filters:
        if filt == to_remove:
            sql.remove_warn_filter(chat.id, to_remove)
            msg.reply_text("Đã tắt bộ lọc cảnh cáo cho từ khóa này.")
            raise DispatcherHandlerStop

    msg.reply_text(
        "Không tìm thấy từ khóa này trong bộ lọc cảnh cáo — dùng /warnlist để xem danh sách hiện tại."
    )


def list_warn_filters(update: Update, context: CallbackContext):
    chat: Optional[Chat] = update.effective_chat
    all_handlers = sql.get_chat_warn_triggers(chat.id)

    if not all_handlers:
        update.effective_message.reply_text("Nhóm này hiện không có bộ lọc cảnh cáo nào!")
        return

    filter_list = CURRENT_WARNING_FILTER_STRING
    for keyword in all_handlers:
        entry = f" - {html.escape(keyword)}\n"
        if len(entry) + len(filter_list) > telegram.MAX_MESSAGE_LENGTH:
            update.effective_message.reply_text(filter_list, parse_mode=ParseMode.HTML)
            filter_list = entry
        else:
            filter_list += entry

    if filter_list != CURRENT_WARNING_FILTER_STRING:
        update.effective_message.reply_text(filter_list, parse_mode=ParseMode.HTML)


@loggable
def reply_filter(update: Update, context: CallbackContext) -> str:
    chat: Optional[Chat] = update.effective_chat
    message: Optional[Message] = update.effective_message
    user: Optional[User] = update.effective_user

    if not user:
        return ""

    if user.id == 777000:
        return ""
    if is_approved(chat.id, user.id):
        return ""
    chat_warn_filters = sql.get_chat_warn_triggers(chat.id)
    to_match = extract_text(message)
    if not to_match:
        return ""

    for keyword in chat_warn_filters:
        pattern = r"( |^|[^\w])" + re.escape(keyword) + r"( |$|[^\w])"
        if re.search(pattern, to_match, flags=re.IGNORECASE):
            warn_filter = sql.get_warn_filter(chat.id, keyword)
            return warn(user, chat, warn_filter.reply, message)
    return ""


@user_admin
@loggable
def set_warn_limit(update: Update, context: CallbackContext) -> str:
    args = context.args
    chat: Optional[Chat] = update.effective_chat
    user: Optional[User] = update.effective_user
    msg: Optional[Message] = update.effective_message

    if args:
        if args[0].isdigit():
            if int(args[0]) < 3:
                msg.reply_text("Giới hạn cảnh cáo tối thiểu là 3!")
            else:
                sql.set_warn_limit(chat.id, int(args[0]))
                msg.reply_text("Đã cập nhật giới hạn cảnh cáo thành {} lần.".format(args[0]))
                return (
                    f"<b>{html.escape(chat.title)}:</b>\n"
                    f"#SET_WARN_LIMIT\n"
                    f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
                    f"Đã đặt giới hạn cảnh cáo thành <code>{args[0]}</code>"
                )
        else:
            msg.reply_text("Vui lòng nhập một con số hợp lệ!")
    else:
        limit, soft_warn = sql.get_warn_setting(chat.id)
        msg.reply_text("Giới hạn cảnh cáo hiện tại của nhóm là {} lần.".format(limit))
    return ""


@user_admin
@loggable
def set_warn_strength(update: Update, context: CallbackContext):
    args = context.args
    chat: Optional[Chat] = update.effective_chat
    user: Optional[User] = update.effective_user
    msg: Optional[Message] = update.effective_message

    if args:
        if args[0].lower() in ("on", "yes"):
            sql.set_warn_strength(chat.id, False)
            msg.reply_text("Đã bật cảnh cáo nghiêm khắc: Chạm giới hạn cảnh cáo sẽ bị Ban khỏi nhóm!")
            return (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
                f"Đã bật chế độ cảnh cáo nghiêm khắc (Ban khi đạt giới hạn)."
            )

        elif args[0].lower() in ("off", "no"):
            sql.set_warn_strength(chat.id, True)
            msg.reply_text(
                "Đã tắt cảnh cáo nghiêm khắc: Chạm giới hạn cảnh cáo sẽ bị cấm chat 1 ngày (1d)."
            )
            return (
                f"<b>{html.escape(chat.title)}:</b>\n"
                f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
                f"Đã tắt chế độ cảnh cáo nghiêm khắc (Mute 1d khi đạt giới hạn)."
            )

        else:
            msg.reply_text("Chỉ hỗ trợ các giá trị: on / yes / off / no!")
    else:
        limit, soft_warn = sql.get_warn_setting(chat.id)
        if soft_warn:
            msg.reply_text(
                "Chế độ hiện tại: Chạm giới hạn cảnh cáo sẽ bị *cấm chat 1 ngày (1d)*.",
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            msg.reply_text(
                "Chế độ hiện tại: Chạm giới hạn cảnh cáo sẽ bị *Ban khỏi nhóm*.",
                parse_mode=ParseMode.MARKDOWN,
            )
    return ""


def __stats__():
    return (
        f"• {sql.num_warns()} lượt cảnh cáo, trên tổng số {sql.num_warn_chats()} nhóm chat.\n"
        f"• {sql.num_warn_filters()} bộ lọc cảnh cáo, trên tổng số {sql.num_warn_filter_chats()} nhóm chat."
    )


def __import_data__(chat_id, data):
    for user_id, count in data.get("warns", {}).items():
        for x in range(int(count)):
            sql.warn_user(user_id, chat_id)


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    num_warn_filters = sql.num_warn_chat_filters(chat_id)
    limit, soft_warn = sql.get_warn_setting(chat_id)
    penalty = "cấm chat 1 ngày (1d)" if soft_warn else "cấm khỏi nhóm (ban)"
    return (
        f"Nhóm này có `{num_warn_filters}` bộ lọc cảnh cáo. "
        f"Thành viên vi phạm đủ `{limit}` lần sẽ bị *{penalty}*."
    )


__help__ = """
 ❍ `/warns <ID / @username / reply>`*:* Kiểm tra số lần và lý do bị cảnh cáo của thành viên.
 ❍ `/warnlist`*:* Xem danh sách các từ khóa cảnh cáo tự động của nhóm.

*Chỉ dành cho Quản trị viên:*
 ❍ `/warn <ID / @username / reply> [lý do]`*:* Cảnh cáo thành viên.
 ❍ `/dwarn <ID / @username / reply> [lý do]`*:* Cảnh cáo thành viên và xóa tin nhắn vi phạm.
 ❍ `/unwarn <ID / @username / reply>`*:* Xóa toàn bộ số lần cảnh cáo của thành viên.
 ❍ `/addwarn <từ khóa> <lý do>`*:* Thiết lập cảnh cáo tự động khi có người gửi từ khóa đó.
   • *Ví dụ:* `/addwarn "chửi bậy" Không sử dụng từ ngữ thiếu văn hóa`
 ❍ `/nowarn <từ khóa>`*:* Tắt bộ lọc cảnh cáo tự động cho từ khóa đó.
 ❍ `/warnlimit <số>`*:* Đặt giới hạn số lần cảnh cáo tối đa (tối thiểu 3).
   • *Cơ chế phạt tự động:* Đạt `limit - 2` lần sẽ bị mute `1h`; đạt `limit - 1` lần sẽ bị mute `1d`.
 ❍ `/strongwarn <on/off>`*:* Chọn hình phạt khi chạm giới hạn (`on` = Ban khỏi nhóm, `off` = Mute `1d`).
"""

__mod_name__ = "Warns"

WARN_HANDLER = CommandHandler(
    ["warn", "dwarn"], warn_user, filters=Filters.chat_type.groups, run_async=True
)
UNWARN_HANDLER = CommandHandler(
    "unwarn",
    unwarn_user,
    filters=Filters.chat_type.groups,
    run_async=True,
)
CALLBACK_QUERY_HANDLER = CallbackQueryHandler(
    button, pattern=r"rm_warn", run_async=True
)
MYWARNS_HANDLER = DisableAbleCommandHandler(
    "warns", warns, filters=Filters.chat_type.groups, run_async=True
)
ADD_WARN_HANDLER = CommandHandler(
    "addwarn", add_warn_filter, filters=Filters.chat_type.groups, run_async=True
)
RM_WARN_HANDLER = CommandHandler(
    ["nowarn", "stopwarn"],
    remove_warn_filter,
    filters=Filters.chat_type.groups,
    run_async=True,
)
LIST_WARN_HANDLER = DisableAbleCommandHandler(
    ["warnlist", "warnfilters"],
    list_warn_filters,
    filters=Filters.chat_type.groups,
    admin_ok=True,
    run_async=True,
)
WARN_FILTER_HANDLER = MessageHandler(
    CustomFilters.has_text & Filters.chat_type.groups,
    reply_filter,
    run_async=True,
)
WARN_LIMIT_HANDLER = CommandHandler(
    "warnlimit", set_warn_limit, filters=Filters.chat_type.groups, run_async=True
)
WARN_STRENGTH_HANDLER = CommandHandler(
    "strongwarn",
    set_warn_strength,
    filters=Filters.chat_type.groups,
    run_async=True,
)

dispatcher.add_handler(WARN_HANDLER)
dispatcher.add_handler(CALLBACK_QUERY_HANDLER)
dispatcher.add_handler(UNWARN_HANDLER)
dispatcher.add_handler(MYWARNS_HANDLER)
dispatcher.add_handler(ADD_WARN_HANDLER)
dispatcher.add_handler(RM_WARN_HANDLER)
dispatcher.add_handler(LIST_WARN_HANDLER)
dispatcher.add_handler(WARN_LIMIT_HANDLER)
dispatcher.add_handler(WARN_STRENGTH_HANDLER)
dispatcher.add_handler(WARN_FILTER_HANDLER, WARN_HANDLER_GROUP)
