import random
import re
from html import escape

import telegram
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    DispatcherHandlerStop,
    Filters,
    MessageHandler,
)
from telegram.utils.helpers import escape_markdown, mention_html

from FallenRobot import DRAGONS, LOGGER, dispatcher
from FallenRobot.modules.connection import connected
from FallenRobot.modules.disable import DisableAbleCommandHandler
from FallenRobot.modules.helper_funcs.alternate import send_message, typing_action
from FallenRobot.modules.helper_funcs.chat_status import user_admin
from FallenRobot.modules.helper_funcs.extraction import extract_text
from FallenRobot.modules.helper_funcs.misc import build_keyboard_parser
from FallenRobot.modules.helper_funcs.msg_types import get_filter_type
from FallenRobot.modules.helper_funcs.string_handling import (
    button_markdown_parser,
    escape_invalid_curly_brackets,
    markdown_to_html,
    split_quotes,
)
from FallenRobot.modules.sql import cust_filters_sql as sql

HANDLER_GROUP = 10

ENUM_FUNC_MAP = {
    sql.Types.TEXT.value: dispatcher.bot.send_message,
    sql.Types.BUTTON_TEXT.value: dispatcher.bot.send_message,
    sql.Types.STICKER.value: dispatcher.bot.send_sticker,
    sql.Types.DOCUMENT.value: dispatcher.bot.send_document,
    sql.Types.PHOTO.value: dispatcher.bot.send_photo,
    sql.Types.AUDIO.value: dispatcher.bot.send_audio,
    sql.Types.VOICE.value: dispatcher.bot.send_voice,
    sql.Types.VIDEO.value: dispatcher.bot.send_video,
}


@typing_action
def list_handlers(update, context):
    chat = update.effective_chat
    user = update.effective_user

    conn = connected(context.bot, update, chat, user.id, need_admin=False)
    if conn is not False:
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
        filter_list = "*Danh sách bộ lọc tại {}:*\n"
    else:
        chat_id = update.effective_chat.id
        if chat.type == "private":
            chat_name = "tin nhắn riêng"
            filter_list = "*Danh sách bộ lọc cá nhân:*\n"
        else:
            chat_name = chat.title
            filter_list = "*Danh sách bộ lọc tại {}:*\n"

    all_handlers = sql.get_chat_triggers(chat_id)

    if not all_handlers:
        send_message(
            update.effective_message, "Chưa có bộ lọc nào được lưu tại {}!".format(chat_name)
        )
        return

    for keyword in all_handlers:
        entry = " • `{}`\n".format(escape_markdown(keyword))
        if len(entry) + len(filter_list) > telegram.MAX_MESSAGE_LENGTH:
            send_message(
                update.effective_message,
                filter_list.format(chat_name),
                parse_mode=telegram.ParseMode.MARKDOWN,
            )
            filter_list = entry
        else:
            filter_list += entry

    send_message(
        update.effective_message,
        filter_list.format(chat_name),
        parse_mode=telegram.ParseMode.MARKDOWN,
    )


# NOT ASYNC BECAUSE DISPATCHER HANDLER RAISED
@user_admin
@typing_action
def filters(update, context):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    args = msg.text.split(None, 1)

    conn = connected(context.bot, update, chat, user.id)
    if conn is not False:
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
    else:
        chat_id = update.effective_chat.id
        if chat.type == "private":
            chat_name = "tin nhắn riêng"
        else:
            chat_name = chat.title

    if not msg.reply_to_message and len(args) < 2:
        send_message(
            update.effective_message,
            "Vui lòng nhập từ khóa và nội dung phản hồi cho bộ lọc này!",
        )
        return

    if msg.reply_to_message:
        if len(args) < 2:
            send_message(
                update.effective_message,
                "Vui lòng nhập từ khóa kích hoạt cho bộ lọc này!",
            )
            return
        extracted_kw = split_quotes(args[1])
        keyword = (extracted_kw[0] if extracted_kw else args[1]).strip().lower()
    else:
        extracted = split_quotes(args[1])
        if len(extracted) < 1:
            return
        keyword = extracted[0].strip().lower()

    if not keyword:
        send_message(
            update.effective_message,
            "Từ khóa kích hoạt không hợp lệ!",
        )
        return

    for handler in dispatcher.handlers.get(HANDLER_GROUP, []):
        if handler.filters == (keyword, chat_id):
            dispatcher.remove_handler(handler, HANDLER_GROUP)

    text, file_type, file_id = get_filter_type(msg)
    buttons = []

    if not msg.reply_to_message and len(extracted) >= 2:
        offset = len(extracted[1]) - len(msg.text)
        text, buttons = button_markdown_parser(
            extracted[1], entities=msg.parse_entities(), offset=offset
        )
        text = text.strip()
        if not text:
            send_message(
                update.effective_message,
                "Thiếu nội dung văn bản — bạn không thể chỉ tạo nút bấm mà không có nội dung đi kèm!",
            )
            return

    elif msg.reply_to_message and len(args) >= 2:
        if msg.reply_to_message.text:
            text_to_parsing = msg.reply_to_message.text
        elif msg.reply_to_message.caption:
            text_to_parsing = msg.reply_to_message.caption
        else:
            text_to_parsing = ""
        offset = len(text_to_parsing)
        text, buttons = button_markdown_parser(
            text_to_parsing,
            entities=msg.reply_to_message.parse_entities(),
            offset=offset,
        )
        text = text.strip()

    elif not text and not file_type:
        send_message(
            update.effective_message,
            "Vui lòng nhập nội dung phản hồi cho bộ lọc này!",
        )
        return

    else:
        send_message(update.effective_message, "Cú pháp bộ lọc không hợp lệ!")
        return

    add = addnew_filter(update, chat_id, keyword, text, file_type, file_id, buttons)

    if add is True:
        send_message(
            update.effective_message,
            "Đã lưu bộ lọc '{}' tại *{}*!".format(escape_markdown(keyword), chat_name),
            parse_mode=telegram.ParseMode.MARKDOWN,
        )
    raise DispatcherHandlerStop


# NOT ASYNC BECAUSE DISPATCHER HANDLER RAISED
@user_admin
@typing_action
def stop_filter(update, context):
    chat = update.effective_chat
    user = update.effective_user
    args = update.effective_message.text.split(None, 1)

    conn = connected(context.bot, update, chat, user.id)
    if conn is not False:
        chat_id = conn
        chat_name = dispatcher.bot.getChat(conn).title
    else:
        chat_id = update.effective_chat.id
        if chat.type == "private":
            chat_name = "tin nhắn riêng"
        else:
            chat_name = chat.title

    if len(args) < 2:
        send_message(update.effective_message, "Vui lòng nhập tên bộ lọc bạn muốn dừng!")
        return

    chat_filters = sql.get_chat_triggers(chat_id)

    if not chat_filters:
        send_message(update.effective_message, "Hiện không có bộ lọc nào đang hoạt động tại đây!")
        return

    extracted_kw = split_quotes(args[1])
    target_kw = (extracted_kw[0] if extracted_kw else args[1]).strip().lower()

    for keyword in chat_filters:
        if keyword.lower() == target_kw:
            sql.remove_filter(chat_id, keyword)
            send_message(
                update.effective_message,
                "Đã tắt bộ lọc `{}` tại *{}*.".format(escape_markdown(keyword), chat_name),
                parse_mode=telegram.ParseMode.MARKDOWN,
            )
            raise DispatcherHandlerStop

    send_message(
        update.effective_message,
        "Không tìm thấy bộ lọc này — dùng lệnh /filters để xem danh sách các bộ lọc hiện có.",
    )


def reply_filter(update, context):
    chat = update.effective_chat
    message = update.effective_message

    if not chat or not message:
        return
    if update.effective_user and (update.effective_user.is_bot or update.effective_user.id == 777000):
        return

    to_match = (extract_text(message) or message.text or message.caption or "").strip()
    if not to_match:
        return

    # Bỏ qua các lệnh quản trị filter để tránh tự kích hoạt khi admin gõ /filter hoặc /stop
    if re.match(r"^[!/](?:filter|stop)(?:@\w+)?(?:\s|$)", to_match, flags=re.IGNORECASE):
        return

    chat_filters = sql.get_chat_triggers(chat.id)
    if not chat_filters:
        return

    for keyword in chat_filters:
        clean_kw = (keyword or "").strip()
        if not clean_kw:
            continue
        pattern = r"(?:^|\s|[^\w])" + re.escape(clean_kw) + r"(?:$|\s|[^\w])"
        if re.search(pattern, to_match, flags=re.IGNORECASE):
            filt = sql.get_filter(chat.id, keyword)
            if not filt:
                continue

            if filt.reply == "there is should be a new reply":
                buttons = sql.get_buttons(chat.id, filt.keyword)
                keyb = build_keyboard_parser(context.bot, chat.id, buttons)
                keyboard = InlineKeyboardMarkup(keyb)

                VALID_WELCOME_FORMATTERS = [
                    "first",
                    "last",
                    "fullname",
                    "username",
                    "id",
                    "chatname",
                    "mention",
                ]
                if filt.reply_text:
                    if "%%%" in filt.reply_text:
                        split = filt.reply_text.split("%%%")
                        if all(split):
                            text = random.choice(split)
                        else:
                            text = filt.reply_text
                    else:
                        text = filt.reply_text
                    if text.startswith("~!") and text.endswith("!~"):
                        sticker_id = text.replace("~!", "").replace("!~", "")
                        try:
                            context.bot.send_sticker(
                                chat.id,
                                sticker_id,
                                reply_to_message_id=message.message_id,
                            )
                            return
                        except BadRequest as excp:
                            if (
                                excp.message
                                == "Wrong remote file identifier specified: wrong padding in the string"
                            ):
                                context.bot.send_message(
                                    chat.id,
                                    "Không thể gửi tin nhắn, ID nhãn dán (sticker) không hợp lệ.",
                                    skip_cleanup=True,
                                )
                                return
                            else:
                                LOGGER.exception("Error in filters: " + excp.message)
                                return
                    valid_format = escape_invalid_curly_brackets(
                        text, VALID_WELCOME_FORMATTERS
                    )
                    if valid_format and message.from_user:
                        filtext = valid_format.format(
                            first=escape(message.from_user.first_name),
                            last=escape(
                                message.from_user.last_name
                                or message.from_user.first_name
                            ),
                            fullname=" ".join(
                                [
                                    escape(message.from_user.first_name),
                                    escape(message.from_user.last_name),
                                ]
                                if message.from_user.last_name
                                else [escape(message.from_user.first_name)]
                            ),
                            username=(
                                "@" + escape(message.from_user.username)
                                if message.from_user.username
                                else mention_html(
                                    message.from_user.id, message.from_user.first_name
                                )
                            ),
                            mention=mention_html(
                                message.from_user.id, message.from_user.first_name
                            ),
                            chatname=(
                                escape(message.chat.title)
                                if message.chat.type != "private"
                                else escape(message.from_user.first_name)
                            ),
                            id=message.from_user.id,
                        )
                    else:
                        filtext = text
                else:
                    filtext = ""

                if filt.file_type in (sql.Types.BUTTON_TEXT, sql.Types.TEXT):
                    try:
                        context.bot.send_message(
                            chat.id,
                            markdown_to_html(filtext),
                            reply_to_message_id=message.message_id,
                            parse_mode=ParseMode.HTML,
                            disable_web_page_preview=True,
                            reply_markup=keyboard,
                            skip_cleanup=True,
                        )
                    except BadRequest as excp:
                        error_catch = get_exception(excp, filt, chat)
                        if error_catch == "noreply":
                            try:
                                context.bot.send_message(
                                    chat.id,
                                    markdown_to_html(filtext),
                                    parse_mode=ParseMode.HTML,
                                    disable_web_page_preview=True,
                                    reply_markup=keyboard,
                                    skip_cleanup=True,
                                )
                            except BadRequest as excp:
                                LOGGER.exception("Error in filters: " + excp.message)
                                send_message(
                                    update.effective_message,
                                    get_exception(excp, filt, chat),
                                )
                        else:
                            try:
                                send_message(
                                    update.effective_message,
                                    get_exception(excp, filt, chat),
                                )
                            except BadRequest as excp:
                                LOGGER.exception(
                                    "Failed to send message: " + excp.message
                                )
                elif ENUM_FUNC_MAP[filt.file_type] == dispatcher.bot.send_sticker:
                    try:
                        ENUM_FUNC_MAP[filt.file_type](
                            chat.id,
                            filt.file_id,
                            reply_to_message_id=message.message_id,
                            reply_markup=keyboard,
                        )
                    except BadRequest:
                        send_message(
                            message,
                            "Tôi không có quyền gửi nội dung của bộ lọc này.",
                        )
                else:
                    try:
                        ENUM_FUNC_MAP[filt.file_type](
                            chat.id,
                            filt.file_id,
                            caption=markdown_to_html(filtext),
                            reply_to_message_id=message.message_id,
                            parse_mode=ParseMode.HTML,
                            reply_markup=keyboard,
                            skip_cleanup=True,
                        )
                    except BadRequest:
                        send_message(
                            message,
                            "Tôi không có quyền gửi nội dung của bộ lọc này.",
                        )
                break
            else:
                if filt.is_sticker:
                    message.reply_sticker(filt.reply)
                elif filt.is_document:
                    message.reply_document(filt.reply, skip_cleanup=True)
                elif filt.is_image:
                    message.reply_photo(filt.reply, skip_cleanup=True)
                elif filt.is_audio:
                    message.reply_audio(filt.reply)
                elif filt.is_voice:
                    message.reply_voice(filt.reply)
                elif filt.is_video:
                    message.reply_video(filt.reply, skip_cleanup=True)
                elif filt.has_markdown:
                    buttons = sql.get_buttons(chat.id, filt.keyword)
                    keyb = build_keyboard_parser(context.bot, chat.id, buttons)
                    keyboard = InlineKeyboardMarkup(keyb)

                    try:
                        send_message(
                            update.effective_message,
                            filt.reply,
                            parse_mode=ParseMode.MARKDOWN,
                            disable_web_page_preview=True,
                            reply_markup=keyboard,
                            skip_cleanup=True,
                        )
                    except BadRequest as excp:
                        if excp.message == "Unsupported url protocol":
                            try:
                                send_message(
                                    update.effective_message,
                                    "Đường dẫn (URL) sử dụng giao thức không được hỗ trợ. "
                                    "Telegram không hỗ trợ nút bấm cho một số giao thức như tg://. Vui lòng thử lại.",
                                )
                            except BadRequest as excp:
                                LOGGER.exception("Error in filters: " + excp.message)
                        elif excp.message == "Reply message not found":
                            try:
                                context.bot.send_message(
                                    chat.id,
                                    filt.reply,
                                    parse_mode=ParseMode.MARKDOWN,
                                    disable_web_page_preview=True,
                                    reply_markup=keyboard,
                                    skip_cleanup=True,
                                )
                            except BadRequest as excp:
                                LOGGER.exception("Error in filters: " + excp.message)
                        else:
                            try:
                                send_message(
                                    update.effective_message,
                                    "Không thể gửi tin nhắn này do lỗi định dạng.",
                                )
                            except BadRequest as excp:
                                LOGGER.exception("Error in filters: " + excp.message)
                            LOGGER.warning(
                                "Message %s could not be parsed", str(filt.reply)
                            )
                            LOGGER.exception(
                                "Could not parse filter %s in chat %s",
                                str(filt.keyword),
                                str(chat.id),
                            )

                else:
                    try:
                        send_message(
                            update.effective_message, filt.reply, skip_cleanup=True
                        )
                    except BadRequest as excp:
                        LOGGER.exception("Error in filters: " + excp.message)
                break


def rmall_filters(update, context):
    chat = update.effective_chat
    user = update.effective_user
    member = chat.get_member(user.id)
    if member.status != "creator" and user.id not in DRAGONS:
        update.effective_message.reply_text(
            "Chỉ chủ nhóm mới có quyền xóa toàn bộ bộ lọc cùng lúc."
        )
    else:
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        text="Xóa tất cả bộ lọc", callback_data="filters_rmall"
                    )
                ],
                [InlineKeyboardButton(text="Hủy", callback_data="filters_cancel")],
            ]
        )
        update.effective_message.reply_text(
            f"Bạn có chắc chắn muốn xóa TOÀN BỘ bộ lọc trong nhóm {chat.title} không? Hành động này không thể hoàn tác.",
            reply_markup=buttons,
            parse_mode=ParseMode.MARKDOWN,
        )


def rmall_callback(update, context):
    query = update.callback_query
    chat = update.effective_chat
    msg = update.effective_message
    member = chat.get_member(query.from_user.id)
    if query.data == "filters_rmall":
        if member.status == "creator" or query.from_user.id in DRAGONS:
            allfilters = sql.get_chat_triggers(chat.id)
            if not allfilters:
                msg.edit_text("Nhóm này hiện không có bộ lọc nào để xóa!")
                return

            count = 0
            filterlist = []
            for x in allfilters:
                count += 1
                filterlist.append(x)

            for i in filterlist:
                sql.remove_filter(chat.id, i)

            msg.edit_text(f"Đã xóa toàn bộ {count} bộ lọc trong nhóm {chat.title}.")

        if member.status == "administrator":
            query.answer("Chỉ chủ nhóm mới có thể thực hiện thao tác này.")

        if member.status == "member":
            query.answer("Bạn cần là Quản trị viên để thực hiện thao tác này.")
    elif query.data == "filters_cancel":
        if member.status == "creator" or query.from_user.id in DRAGONS:
            msg.edit_text("Đã hủy thao tác xóa toàn bộ bộ lọc.")
            return
        if member.status == "administrator":
            query.answer("Chỉ chủ nhóm mới có thể thực hiện thao tác này.")
        if member.status == "member":
            query.answer("Bạn cần là Quản trị viên để thực hiện thao tác này.")


# NOT ASYNC NOT A HANDLER
def get_exception(excp, filt, chat):
    if excp.message == "Unsupported url protocol":
        return "Đường dẫn (URL) sử dụng giao thức không được hỗ trợ. Telegram không hỗ trợ nút bấm cho một số giao thức như tg://. Vui lòng thử lại!"
    elif excp.message == "Reply message not found":
        return "noreply"
    else:
        LOGGER.warning("Message %s could not be parsed", str(filt.reply))
        LOGGER.exception(
            "Could not parse filter %s in chat %s", str(filt.keyword), str(chat.id)
        )
        return "Không thể gửi dữ liệu này vì bị sai định dạng."


# NOT ASYNC NOT A HANDLER
def addnew_filter(update, chat_id, keyword, text, file_type, file_id, buttons):
    msg = update.effective_message
    totalfilt = sql.get_chat_triggers(chat_id)
    if len(totalfilt) >= 150:
        msg.reply_text("Nhóm này đã đạt giới hạn tối đa 150 bộ lọc.")
        return False
    else:
        sql.new_add_filter(chat_id, keyword, text, file_type, file_id, buttons)
        return True


def __stats__():
    return "• {} bộ lọc, trên tổng số {} nhóm chat.".format(sql.num_filters(), sql.num_chats())


def __import_data__(chat_id, data):
    filters = data.get("filters", {})
    for trigger in filters:
        sql.add_to_blacklist(chat_id, trigger)


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    cust_filters = sql.get_chat_triggers(chat_id)
    return "Hiện có `{}` bộ lọc tùy chỉnh trong nhóm.".format(len(cust_filters))


__help__ = """
 ❍ /filters*:* Xem danh sách tất cả các bộ lọc đang hoạt động trong nhóm.

*Chỉ dành cho Quản trị viên:*
 ❍ /filter <từ khóa> <nội dung phản hồi>*:* Thêm một bộ lọc mới. Bot sẽ tự động trả lời bằng nội dung đã cài đặt mỗi khi có người nhắc đến từ khóa đó. Nếu bạn reply vào một nhãn dán (sticker) kèm từ khóa, bot sẽ trả lời bằng nhãn dán đó.
   • *Lưu ý:* Mọi từ khóa bộ lọc đều được lưu ở dạng chữ thường. Nếu từ khóa là một cụm từ hoặc cả câu, hãy đặt trong dấu ngoặc kép (ví dụ: `/filter "xin chào" Chào mừng bạn đến với nhóm!`).
   • Có thể ngăn cách nhiều câu trả lời bằng ký hiệu `%%%` để bot chọn ngẫu nhiên:
   *Ví dụ:*
   `/filter "chào"
   Xin chào bạn!
   %%%
   Chào buổi tốt lành!
   %%%
   Rất vui được gặp bạn!`
 ❍ /stop <từ khóa>*:* Tắt và xóa bộ lọc tương ứng.

*Chỉ dành cho Chủ nhóm:*
 ❍ /removeallfilters*:* Xóa toàn bộ bộ lọc của nhóm cùng lúc.
"""

__mod_name__ = "Filters"

FILTER_HANDLER = CommandHandler("filter", filters, run_async=True)
STOP_HANDLER = CommandHandler("stop", stop_filter, run_async=True)
RMALLFILTER_HANDLER = CommandHandler(
    "removeallfilters", rmall_filters, filters=Filters.chat_type.groups, run_async=True
)
RMALLFILTER_CALLBACK = CallbackQueryHandler(
    rmall_callback, pattern=r"filters_.*", run_async=True
)
LIST_HANDLER = DisableAbleCommandHandler(
    "filters", list_handlers, admin_ok=True, run_async=True
)
CUST_FILTER_HANDLER = MessageHandler(
    (Filters.text | Filters.caption) & ~Filters.update.edited_message,
    reply_filter,
    run_async=True,
)

dispatcher.add_handler(FILTER_HANDLER)
dispatcher.add_handler(STOP_HANDLER)
dispatcher.add_handler(LIST_HANDLER)
dispatcher.add_handler(CUST_FILTER_HANDLER, HANDLER_GROUP)
dispatcher.add_handler(RMALLFILTER_HANDLER)
dispatcher.add_handler(RMALLFILTER_CALLBACK)

__handlers__ = [
    FILTER_HANDLER,
    STOP_HANDLER,
    LIST_HANDLER,
    (CUST_FILTER_HANDLER, HANDLER_GROUP, RMALLFILTER_HANDLER),
]
