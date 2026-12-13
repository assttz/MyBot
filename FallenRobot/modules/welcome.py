import html
import re
import time
from contextlib import suppress
from functools import partial

from telegram import (
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ParseMode,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    Filters,
    MessageHandler,
)
from telegram.utils.helpers import escape_markdown, mention_html, mention_markdown

import FallenRobot
import FallenRobot.modules.sql.welcome_sql as sql
from FallenRobot import (
    DEMONS,
    DEV_USERS,
    DRAGONS,
    EVENT_LOGS,
    LOGGER,
    OWNER_ID,
    TIGERS,
    WOLVES,
    dispatcher,
)
from FallenRobot.modules.helper_funcs.chat_status import (
    is_user_ban_protected,
    user_admin,
)
from FallenRobot.modules.helper_funcs.misc import build_keyboard, revert_buttons
from FallenRobot.modules.helper_funcs.msg_types import get_welcome_type
from FallenRobot.modules.helper_funcs.string_handling import (
    escape_invalid_curly_brackets,
    markdown_parser,
)
from FallenRobot.modules.log_channel import loggable
from FallenRobot.modules.sql.blacklistusers_sql import is_user_blacklisted

CUSTOM_DEFAULT_WELCOME = "Chào mừng bạn đến với nơi tiệm cận trái tim của cô ấy!"

VALID_WELCOME_FORMATTERS = [
    "first",
    "last",
    "fullname",
    "username",
    "id",
    "count",
    "chatname",
    "mention",
]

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

VERIFIED_USER_WAITLIST = {}


def _safe_send_text(
    bot,
    chat_id: int,
    text: str,
    parse_mode=None,
    reply_markup=None,
    reply_to_message_id=None,
):
    """Gửi tin nhắn an toàn, tự động bỏ qua reply_to nếu tin gốc đã bị xóa."""
    kwargs = {"chat_id": chat_id, "text": text}
    if parse_mode:
        kwargs["parse_mode"] = parse_mode
    if reply_markup:
        kwargs["reply_markup"] = reply_markup
    if reply_to_message_id:
        kwargs["reply_to_message_id"] = reply_to_message_id

    try:
        return bot.send_message(**kwargs)
    except BadRequest as excp:
        if "reply message not found" in excp.message.lower() and "reply_to_message_id" in kwargs:
            kwargs.pop("reply_to_message_id", None)
            try:
                return bot.send_message(**kwargs)
            except BadRequest:
                return None
        return None


# do not async
def send(update, message, keyboard, backup_message, reply_to_id=None):
    chat = update.effective_chat
    bot = dispatcher.bot
    msg = None

    send_kwargs = {
        "chat_id": chat.id,
        "text": message,
        "parse_mode": ParseMode.MARKDOWN,
        "reply_markup": keyboard,
    }
    if reply_to_id:
        send_kwargs["reply_to_message_id"] = reply_to_id

    try:
        msg = bot.send_message(**send_kwargs)
    except BadRequest as excp:
        err_msg = excp.message or ""
        if "Reply message not found" in err_msg:
            send_kwargs.pop("reply_to_message_id", None)
            with suppress(BadRequest):
                msg = bot.send_message(**send_kwargs)
        elif err_msg == "Button_url_invalid":
            msg = _safe_send_text(
                bot,
                chat.id,
                markdown_parser(
                    backup_message
                    + "\nLưu ý: Tin nhắn chào mừng hiện tại chứa một đường dẫn (URL) không hợp lệ trong nút bấm. Vui lòng cập nhật lại."
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_to_message_id=reply_to_id,
            )
        elif err_msg == "Unsupported url protocol":
            msg = _safe_send_text(
                bot,
                chat.id,
                markdown_parser(
                    backup_message
                    + "\nLưu ý: Nút bấm trong tin nhắn chào mừng sử dụng giao thức URL không được Telegram hỗ trợ. Vui lòng cập nhật lại."
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_to_message_id=reply_to_id,
            )
        elif err_msg == "Wrong url host":
            msg = _safe_send_text(
                bot,
                chat.id,
                markdown_parser(
                    backup_message
                    + "\nLưu ý: Tin nhắn chào mừng chứa địa chỉ URL bị lỗi. Vui lòng cập nhật lại."
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_to_message_id=reply_to_id,
            )
            LOGGER.warning(message)
            LOGGER.warning(keyboard)
        elif err_msg == "Have no rights to send a message":
            return None
        else:
            msg = _safe_send_text(
                bot,
                chat.id,
                markdown_parser(
                    backup_message
                    + "\nLưu ý: Đã xảy ra lỗi khi gửi tin nhắn chào mừng tùy chỉnh. Vui lòng cập nhật lại."
                ),
                parse_mode=ParseMode.MARKDOWN,
                reply_to_message_id=reply_to_id,
            )
            LOGGER.warning(f"Lỗi gửi tin nhắn welcome/goodbye: {err_msg}")
    return msg


@loggable
def new_member(update: Update, context: CallbackContext):
    bot, job_queue = context.bot, context.job_queue
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not chat or not user or not msg:
        return ""

    should_welc, cust_welcome, cust_content, welc_type = sql.get_welc_pref(chat.id)
    welc_mutes = sql.welcome_mutes(chat.id)
    human_checks = sql.get_human_checks(user.id, chat.id)

    new_members = msg.new_chat_members or []
    if not new_members:
        return ""

    reply_id = msg.message_id
    cleanserv = sql.clean_service(chat.id)
    if cleanserv:
        try:
            bot.delete_message(chat.id, msg.message_id)
        except BadRequest:
            pass
        reply_id = None

    for new_mem in new_members:
        if is_user_blacklisted(new_mem.id):
            continue

        welcome_log = None
        sent = None
        should_mute = True
        welcome_bool = True
        media_wel = False
        chat_title_esc = html.escape(chat.title or "Nhóm chat")

        if should_welc:
            # Chào mừng Chủ sở hữu bot
            if OWNER_ID and int(new_mem.id) == int(OWNER_ID):
                _safe_send_text(
                    bot,
                    chat.id,
                    "Chủ sở hữu bot vừa tham gia nhóm!",
                    reply_to_message_id=reply_id,
                )
                welcome_log = (
                    f"{chat_title_esc}\n"
                    f"#USER_JOINED\n"
                    f"Chủ sở hữu bot vừa tham gia nhóm"
                )
                continue

            # Chào mừng Nhà phát triển bot
            elif new_mem.id in (DEV_USERS or []):
                _safe_send_text(
                    bot,
                    chat.id,
                    "Nhà phát triển bot vừa tham gia nhóm!",
                    reply_to_message_id=reply_id,
                )
                welcome_log = (
                    f"{chat_title_esc}\n"
                    f"#USER_JOINED\n"
                    f"Nhà phát triển bot vừa tham gia nhóm"
                )
                continue

            # Chào mừng Sudo (Dragons)
            elif new_mem.id in (DRAGONS or []):
                _safe_send_text(
                    bot,
                    chat.id,
                    "Quản trị viên cấp cao của hệ thống vừa tham gia nhóm!",
                    reply_to_message_id=reply_id,
                )
                welcome_log = (
                    f"{chat_title_esc}\n"
                    f"#USER_JOINED\n"
                    f"Quản trị viên cấp cao vừa tham gia nhóm"
                )
                continue

            # Chào mừng Đội ngũ hỗ trợ (Demons)
            elif new_mem.id in (DEMONS or []):
                _safe_send_text(
                    bot,
                    chat.id,
                    "Thành viên đội ngũ hỗ trợ bot vừa tham gia nhóm!",
                    reply_to_message_id=reply_id,
                )
                welcome_log = (
                    f"{chat_title_esc}\n"
                    f"#USER_JOINED\n"
                    f"Hỗ trợ viên bot vừa tham gia nhóm"
                )
                continue

            # Chào mừng danh sách ưu tiên (Tigers)
            elif new_mem.id in (TIGERS or []):
                _safe_send_text(
                    bot,
                    chat.id,
                    "Thành viên thuộc danh sách ưu tiên vừa tham gia nhóm!",
                    reply_to_message_id=reply_id,
                )
                welcome_log = (
                    f"{chat_title_esc}\n"
                    f"#USER_JOINED\n"
                    f"Thành viên ưu tiên vừa tham gia nhóm"
                )
                continue

            # Chào mừng danh sách miễn nhiễm (Wolves)
            elif new_mem.id in (WOLVES or []):
                _safe_send_text(
                    bot,
                    chat.id,
                    "Thành viên được miễn trừ vừa tham gia nhóm!",
                    reply_to_message_id=reply_id,
                )
                welcome_log = (
                    f"{chat_title_esc}\n"
                    f"#USER_JOINED\n"
                    f"Thành viên miễn trừ vừa tham gia nhóm"
                )
                continue

            # Khi chính bot được thêm vào nhóm
            elif new_mem.id == bot.id:
                if not FallenRobot.ALLOW_CHATS:
                    with suppress(BadRequest):
                        _safe_send_text(
                            bot,
                            chat.id,
                            f"Tính năng hoạt động trong nhóm hiện đang tắt đối với {bot.first_name}, xin phép rời nhóm.",
                        )
                    bot.leave_chat(chat.id)
                    return ""
                if EVENT_LOGS:
                    with suppress(BadRequest):
                        bot.send_message(
                            EVENT_LOGS,
                            "#NEW_GROUP\n<b>Tên nhóm:</b> {}\n<b>ID:</b> <code>{}</code>\nThêm bởi: {} | <code>{}</code>".format(
                                chat_title_esc,
                                chat.id,
                                html.escape(user.first_name or "Không rõ"),
                                user.id,
                            ),
                            parse_mode=ParseMode.HTML,
                        )
                _safe_send_text(
                    bot,
                    chat.id,
                    CUSTOM_DEFAULT_WELCOME,
                    reply_to_message_id=reply_id,
                )
                continue

            else:
                buttons = sql.get_welc_buttons(chat.id)
                keyb = build_keyboard(buttons)

                if welc_type not in (sql.Types.TEXT, sql.Types.BUTTON_TEXT):
                    media_wel = True

                first_name = new_mem.first_name or "Thành viên mới"

                if cust_welcome and cust_welcome != sql.DEFAULT_WELCOME:
                    if new_mem.last_name:
                        fullname = escape_markdown(f"{first_name} {new_mem.last_name}")
                    else:
                        fullname = escape_markdown(first_name)
                    try:
                        count = chat.get_member_count()
                    except BadRequest:
                        count = 0
                    mention = mention_markdown(new_mem.id, escape_markdown(first_name))
                    if new_mem.username:
                        username = "@" + escape_markdown(new_mem.username)
                    else:
                        username = mention

                    valid_format = escape_invalid_curly_brackets(
                        cust_welcome, VALID_WELCOME_FORMATTERS
                    )
                    res = valid_format.format(
                        first=escape_markdown(first_name),
                        last=escape_markdown(new_mem.last_name or first_name),
                        fullname=escape_markdown(fullname),
                        username=username,
                        mention=mention,
                        count=count,
                        chatname=escape_markdown(chat.title or ""),
                        id=new_mem.id,
                    )
                else:
                    res = CUSTOM_DEFAULT_WELCOME
                    keyb = []

                backup_message = CUSTOM_DEFAULT_WELCOME
                keyboard = InlineKeyboardMarkup(keyb)

        else:
            welcome_bool = False
            res = None
            keyboard = None
            backup_message = None

        # Ngoại lệ welcomemute
        try:
            member_obj = chat.get_member(new_mem.id)
            if is_user_ban_protected(chat, new_mem.id, member_obj) or human_checks:
                should_mute = False
        except BadRequest:
            should_mute = False

        if new_mem.is_bot:
            should_mute = False

        if user.id == new_mem.id and should_mute:
            if welc_mutes == "soft":
                with suppress(BadRequest):
                    bot.restrict_chat_member(
                        chat.id,
                        new_mem.id,
                        permissions=ChatPermissions(
                            can_send_messages=True,
                            can_send_media_messages=False,
                            can_send_other_messages=False,
                            can_invite_users=False,
                            can_pin_messages=False,
                            can_send_polls=False,
                            can_change_info=False,
                            can_add_web_page_previews=False,
                        ),
                        until_date=(int(time.time() + 24 * 60 * 60)),
                    )
            elif welc_mutes == "strong":
                welcome_bool = False
                if not media_wel:
                    VERIFIED_USER_WAITLIST[new_mem.id] = {
                        "should_welc": should_welc,
                        "media_wel": False,
                        "status": False,
                        "update": update,
                        "res": res,
                        "keyboard": keyboard,
                        "backup_message": backup_message,
                    }
                else:
                    VERIFIED_USER_WAITLIST[new_mem.id] = {
                        "should_welc": should_welc,
                        "chat_id": chat.id,
                        "status": False,
                        "media_wel": True,
                        "cust_content": cust_content,
                        "welc_type": welc_type,
                        "res": res,
                        "keyboard": keyboard,
                    }
                new_join_mem = f'<a href="tg://user?id={user.id}">{html.escape(new_mem.first_name or "Thành viên")}</a>'
                verify_msg = _safe_send_text(
                    bot,
                    chat.id,
                    f"{new_join_mem}, vui lòng nhấn nút bên dưới để xác minh bạn không phải người máy.\nBạn có 120 giây.",
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    text="Tôi không phải người máy",
                                    callback_data=f"user_join_({new_mem.id})",
                                )
                            ]
                        ]
                    ),
                    parse_mode=ParseMode.HTML,
                    reply_to_message_id=reply_id,
                )
                with suppress(BadRequest):
                    bot.restrict_chat_member(
                        chat.id,
                        new_mem.id,
                        permissions=ChatPermissions(
                            can_send_messages=False,
                            can_invite_users=False,
                            can_pin_messages=False,
                            can_send_polls=False,
                            can_change_info=False,
                            can_send_media_messages=False,
                            can_send_other_messages=False,
                            can_add_web_page_previews=False,
                        ),
                    )
                if job_queue and verify_msg:
                    job_queue.run_once(
                        partial(check_not_bot, new_mem, chat.id, verify_msg.message_id),
                        120,
                        name=f"welcomemute_{chat.id}_{new_mem.id}",
                    )

        if welcome_bool:
            if media_wel:
                media_kwargs = {
                    "reply_markup": keyboard,
                }
                if reply_id:
                    media_kwargs["reply_to_message_id"] = reply_id
                if welc_type != sql.Types.STICKER.value:
                    media_kwargs["caption"] = res
                    media_kwargs["parse_mode"] = ParseMode.MARKDOWN
                try:
                    sent = ENUM_FUNC_MAP[welc_type](
                        chat.id,
                        cust_content,
                        **media_kwargs,
                    )
                except BadRequest:
                    sent = send(update, res, keyboard, backup_message, reply_to_id=reply_id)
            else:
                sent = send(update, res, keyboard, backup_message, reply_to_id=reply_id)

            prev_welc = sql.get_clean_pref(chat.id)
            if prev_welc:
                with suppress(BadRequest):
                    bot.delete_message(chat.id, prev_welc)
                if sent:
                    sql.set_clean_welcome(chat.id, sent.message_id)

        if welcome_log:
            return welcome_log

        return (
            f"{chat_title_esc}\n"
            f"#USER_JOINED\n"
            f"<b>Thành viên:</b> {mention_html(user.id, html.escape(user.first_name or str(user.id)))}\n"
            f"<b>ID:</b> <code>{user.id}</code>"
        )

    return ""


def check_not_bot(member, chat_id, message_id, context):
    bot = context.bot
    member_dict = VERIFIED_USER_WAITLIST.pop(member.id, None)
    if not member_dict:
        return
    if not member_dict.get("status"):
        with suppress(Exception):
            bot.unban_chat_member(chat_id, member.id)
        with suppress(Exception):
            bot.edit_message_text(
                "Đã mời thành viên rời nhóm do quá thời gian xác minh.",
                chat_id=chat_id,
                message_id=message_id,
            )


def left_member(update: Update, context: CallbackContext):
    bot = context.bot
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg:
        return

    should_goodbye, cust_goodbye, goodbye_type = sql.get_gdbye_pref(chat.id)

    if user.id == bot.id:
        return

    if should_goodbye:
        reply_id = msg.message_id
        cleanserv = sql.clean_service(chat.id)
        if cleanserv:
            with suppress(BadRequest):
                bot.delete_message(chat.id, msg.message_id)
            reply_id = None

        left_mem = msg.left_chat_member
        if left_mem:
            if is_user_blacklisted(left_mem.id):
                return

            if left_mem.id == bot.id:
                return

            first_name = left_mem.first_name or "Thành viên"
            default_vn_goodbye = f"Tạm biệt {escape_markdown(first_name)}!"

            if goodbye_type != sql.Types.TEXT and goodbye_type != sql.Types.BUTTON_TEXT:
                try:
                    ENUM_FUNC_MAP[goodbye_type](chat.id, cust_goodbye)
                except BadRequest:
                    send(update, default_vn_goodbye, None, default_vn_goodbye, reply_to_id=reply_id)
                return

            if cust_goodbye and cust_goodbye != sql.DEFAULT_GOODBYE:
                if left_mem.last_name:
                    fullname = escape_markdown(f"{first_name} {left_mem.last_name}")
                else:
                    fullname = escape_markdown(first_name)
                try:
                    count = chat.get_member_count()
                except BadRequest:
                    count = 0
                mention = mention_markdown(left_mem.id, escape_markdown(first_name))
                if left_mem.username:
                    username = "@" + escape_markdown(left_mem.username)
                else:
                    username = mention

                valid_format = escape_invalid_curly_brackets(
                    cust_goodbye, VALID_WELCOME_FORMATTERS
                )
                res = valid_format.format(
                    first=escape_markdown(first_name),
                    last=escape_markdown(left_mem.last_name or first_name),
                    fullname=escape_markdown(fullname),
                    username=username,
                    mention=mention,
                    count=count,
                    chatname=escape_markdown(chat.title or ""),
                    id=left_mem.id,
                )
                buttons = sql.get_gdbye_buttons(chat.id)
                keyb = build_keyboard(buttons)
            else:
                res = default_vn_goodbye
                keyb = []

            keyboard = InlineKeyboardMarkup(keyb)
            send(update, res, keyboard, default_vn_goodbye, reply_to_id=reply_id)


@user_admin
def welcome(update: Update, context: CallbackContext):
    args = context.args
    chat = update.effective_chat
    if not args or args[0].lower() == "noformat":
        noformat = True
        pref, welcome_m, cust_content, welcome_type = sql.get_welc_pref(chat.id)
        if not welcome_m or welcome_m == sql.DEFAULT_WELCOME:
            welcome_m = CUSTOM_DEFAULT_WELCOME

        update.effective_message.reply_text(
            f"Trạng thái lời chào của nhóm hiện đang đặt là: `{pref}`.\n"
            f"*Nội dung lời chào (chưa thay thế biến {{}}) là:*",
            parse_mode=ParseMode.MARKDOWN,
        )

        if welcome_type == sql.Types.BUTTON_TEXT or welcome_type == sql.Types.TEXT:
            buttons = sql.get_welc_buttons(chat.id)
            if noformat:
                welcome_m += revert_buttons(buttons)
                update.effective_message.reply_text(welcome_m)
            else:
                keyb = build_keyboard(buttons)
                keyboard = InlineKeyboardMarkup(keyb)
                send(update, welcome_m, keyboard, CUSTOM_DEFAULT_WELCOME)
        else:
            buttons = sql.get_welc_buttons(chat.id)
            try:
                if noformat:
                    welcome_m += revert_buttons(buttons)
                    if welcome_type == sql.Types.STICKER.value:
                        ENUM_FUNC_MAP[welcome_type](chat.id, cust_content)
                    else:
                        ENUM_FUNC_MAP[welcome_type](chat.id, cust_content, caption=welcome_m)
                else:
                    keyb = build_keyboard(buttons)
                    keyboard = InlineKeyboardMarkup(keyb)
                    ENUM_FUNC_MAP[welcome_type](
                        chat.id,
                        cust_content,
                        caption=welcome_m,
                        reply_markup=keyboard,
                        parse_mode=ParseMode.MARKDOWN,
                    )
            except BadRequest as excp:
                update.effective_message.reply_text(
                    f"⚠️ Không thể gửi phương tiện lời chào đã lưu ({excp.message}). Hãy dùng /setwelcome để cài đặt lại."
                )

    elif len(args) >= 1:
        if args[0].lower() in ("on", "yes"):
            sql.set_welc_preference(str(chat.id), True)
            update.effective_message.reply_text(
                "Đã bật lời chào khi có thành viên mới tham gia nhóm!"
            )

        elif args[0].lower() in ("off", "no"):
            sql.set_welc_preference(str(chat.id), False)
            update.effective_message.reply_text(
                "Đã tắt lời chào thành viên mới."
            )

        else:
            update.effective_message.reply_text(
                "Chỉ hỗ trợ các giá trị: 'on/yes' hoặc 'off/no'!"
            )


@user_admin
def goodbye(update: Update, context: CallbackContext):
    args = context.args
    chat = update.effective_chat

    if not args or args[0].lower() == "noformat":
        noformat = True
        pref, goodbye_m, goodbye_type = sql.get_gdbye_pref(chat.id)
        if not goodbye_m or goodbye_m == sql.DEFAULT_GOODBYE:
            goodbye_m = "Tạm biệt {first}!"

        update.effective_message.reply_text(
            f"Trạng thái lời tạm biệt của nhóm hiện đang đặt là: `{pref}`.\n"
            f"*Nội dung lời tạm biệt (chưa thay thế biến {{}}) là:*",
            parse_mode=ParseMode.MARKDOWN,
        )

        if goodbye_type in (sql.Types.BUTTON_TEXT, sql.Types.TEXT):
            buttons = sql.get_gdbye_buttons(chat.id)
            if noformat:
                goodbye_m += revert_buttons(buttons)
                update.effective_message.reply_text(goodbye_m)
            else:
                keyb = build_keyboard(buttons)
                keyboard = InlineKeyboardMarkup(keyb)
                send(update, goodbye_m, keyboard, "Tạm biệt {first}!")
        else:
            try:
                if noformat:
                    ENUM_FUNC_MAP[goodbye_type](chat.id, goodbye_m)
                else:
                    ENUM_FUNC_MAP[goodbye_type](
                        chat.id, goodbye_m, parse_mode=ParseMode.MARKDOWN
                    )
            except BadRequest as excp:
                update.effective_message.reply_text(
                    f"⚠️ Không thể gửi phương tiện lời tạm biệt đã lưu ({excp.message}). Hãy dùng /setgoodbye để cài đặt lại."
                )

    elif len(args) >= 1:
        if args[0].lower() in ("on", "yes"):
            sql.set_gdbye_preference(str(chat.id), True)
            update.effective_message.reply_text("Đã bật lời tạm biệt khi thành viên rời nhóm!")

        elif args[0].lower() in ("off", "no"):
            sql.set_gdbye_preference(str(chat.id), False)
            update.effective_message.reply_text("Đã tắt lời tạm biệt thành viên rời nhóm!")

        else:
            update.effective_message.reply_text(
                "Chỉ hỗ trợ các giá trị: 'on/yes' hoặc 'off/no'!"
            )


@user_admin
@loggable
def set_welcome(update: Update, context: CallbackContext) -> str:
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    text, data_type, content, buttons = get_welcome_type(msg)

    if data_type is None:
        msg.reply_text("Vui lòng nhập nội dung hoặc reply tin nhắn/phương tiện muốn đặt làm lời chào!")
        return ""

    sql.set_custom_welcome(chat.id, content, text, data_type, buttons)
    msg.reply_text("Đã thiết lập lời chào tùy chỉnh thành công!")

    return (
        f"<b>{html.escape(chat.title or '')}:</b>\n"
        f"#SET_WELCOME\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
        f"Đã cập nhật lời chào thành viên mới."
    )


@user_admin
@loggable
def reset_welcome(update: Update, context: CallbackContext) -> str:
    chat = update.effective_chat
    user = update.effective_user

    sql.set_custom_welcome(chat.id, None, CUSTOM_DEFAULT_WELCOME, sql.Types.TEXT)
    update.effective_message.reply_text(
        f"Đã đặt lại lời chào về mặc định:\n\"{CUSTOM_DEFAULT_WELCOME}\""
    )

    return (
        f"<b>{html.escape(chat.title or '')}:</b>\n"
        f"#RESET_WELCOME\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
        f"Đã đặt lại lời chào về mặc định."
    )


@user_admin
@loggable
def set_goodbye(update: Update, context: CallbackContext) -> str:
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    text, data_type, content, buttons = get_welcome_type(msg)

    if data_type is None:
        msg.reply_text("Vui lòng nhập nội dung hoặc reply tin nhắn muốn đặt làm lời tạm biệt!")
        return ""

    sql.set_custom_gdbye(chat.id, content or text, data_type, buttons)
    msg.reply_text("Đã thiết lập lời tạm biệt tùy chỉnh thành công!")
    return (
        f"<b>{html.escape(chat.title or '')}:</b>\n"
        f"#SET_GOODBYE\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
        f"Đã cập nhật lời tạm biệt thành viên."
    )


@user_admin
@loggable
def reset_goodbye(update: Update, context: CallbackContext) -> str:
    chat = update.effective_chat
    user = update.effective_user

    sql.set_custom_gdbye(chat.id, "Tạm biệt {first}!", sql.Types.TEXT)
    update.effective_message.reply_text(
        "Đã đặt lại lời tạm biệt về mặc định!"
    )

    return (
        f"<b>{html.escape(chat.title or '')}:</b>\n"
        f"#RESET_GOODBYE\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
        f"Đã đặt lại lời tạm biệt về mặc định."
    )


@user_admin
@loggable
def welcomemute(update: Update, context: CallbackContext) -> str:
    args = context.args
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if len(args) >= 1:
        if args[0].lower() in ("off", "no"):
            sql.set_welcome_mutes(chat.id, False)
            msg.reply_text("Đã tắt tính năng hạn chế thành viên mới tham gia nhóm!")
            return (
                f"<b>{html.escape(chat.title or '')}:</b>\n"
                f"#WELCOME_MUTE\n"
                f"<b>• Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
                f"Đã tắt welcomemute (<b>OFF</b>)."
            )
        elif args[0].lower() == "soft":
            sql.set_welcome_mutes(chat.id, "soft")
            msg.reply_text(
                "Thành viên mới tham gia sẽ bị hạn chế gửi phương tiện/nhãn dán trong 24 giờ đầu."
            )
            return (
                f"<b>{html.escape(chat.title or '')}:</b>\n"
                f"#WELCOME_MUTE\n"
                f"<b>• Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
                f"Đã đặt chế độ welcomemute sang <b>SOFT</b>."
            )
        elif args[0].lower() == "strong":
            sql.set_welcome_mutes(chat.id, "strong")
            msg.reply_text(
                "Thành viên mới tham gia sẽ bị tạm khóa nhắn tin cho đến khi nhấn nút xác minh trong vòng 120 giây."
            )
            return (
                f"<b>{html.escape(chat.title or '')}:</b>\n"
                f"#WELCOME_MUTE\n"
                f"<b>• Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
                f"Đã đặt chế độ welcomemute sang <b>STRONG</b>."
            )
        else:
            msg.reply_text(
                "Vui lòng nhập <code>off</code>/<code>no</code>/<code>soft</code>/<code>strong</code>!",
                parse_mode=ParseMode.HTML,
            )
            return ""
    else:
        curr_setting = sql.welcome_mutes(chat.id)
        reply = (
            f"Vui lòng chọn một chế độ: <code>off</code> / <code>soft</code> / <code>strong</code>!\n"
            f"Chế độ hiện tại: <code>{curr_setting}</code>"
        )
        msg.reply_text(reply, parse_mode=ParseMode.HTML)
        return ""


@user_admin
@loggable
def clean_welcome(update: Update, context: CallbackContext) -> str:
    args = context.args
    chat = update.effective_chat
    user = update.effective_user

    if not args:
        clean_pref = sql.get_clean_pref(chat.id)
        if clean_pref:
            update.effective_message.reply_text(
                "Hiện bot đang tự động xóa các tin nhắn chào mừng cũ."
            )
        else:
            update.effective_message.reply_text(
                "Hiện bot không xóa các tin nhắn chào mừng cũ."
            )
        return ""

    if args[0].lower() in ("on", "yes"):
        sql.set_clean_welcome(str(chat.id), True)
        update.effective_message.reply_text("Đã bật tự động xóa tin nhắn chào mừng cũ!")
        return (
            f"<b>{html.escape(chat.title or '')}:</b>\n"
            f"#CLEAN_WELCOME\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
            f"Đã bật cleanwelcome (<code>ON</code>)."
        )
    elif args[0].lower() in ("off", "no"):
        sql.set_clean_welcome(str(chat.id), False)
        update.effective_message.reply_text("Đã tắt tự động xóa tin nhắn chào mừng cũ.")
        return (
            f"<b>{html.escape(chat.title or '')}:</b>\n"
            f"#CLEAN_WELCOME\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name or 'Admin'))}\n"
            f"Đã tắt cleanwelcome (<code>OFF</code>)."
        )
    else:
        update.effective_message.reply_text("Chỉ hỗ trợ 'on/yes' hoặc 'off/no'!")
        return ""


@user_admin
def cleanservice(update: Update, context: CallbackContext):
    args = context.args
    chat = update.effective_chat
    if chat.type != chat.PRIVATE:
        if len(args) >= 1:
            var = args[0].lower()
            if var in ("no", "off"):
                sql.set_clean_service(chat.id, False)
                update.effective_message.reply_text("Tự động xóa thông báo tham gia/rời nhóm: Tắt (off)")
            elif var in ("yes", "on"):
                sql.set_clean_service(chat.id, True)
                update.effective_message.reply_text("Tự động xóa thông báo tham gia/rời nhóm: Bật (on)")
            else:
                update.effective_message.reply_text(
                    "Tham số không hợp lệ!", parse_mode=ParseMode.HTML
                )
        else:
            update.effective_message.reply_text(
                "Cú pháp: <code>on</code>/<code>yes</code> hoặc <code>off</code>/<code>no</code>",
                parse_mode=ParseMode.HTML,
            )
    else:
        curr = sql.clean_service(chat.id)
        if curr:
            update.effective_message.reply_text(
                "Tự động xóa thông báo dịch vụ hiện đang: <code>bật (on)</code>",
                parse_mode=ParseMode.HTML,
            )
        else:
            update.effective_message.reply_text(
                "Tự động xóa thông báo dịch vụ hiện đang: <code>tắt (off)</code>",
                parse_mode=ParseMode.HTML,
            )


def user_button(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    query = update.callback_query
    bot = context.bot
    match = re.match(r"user_join_\((.+?)\)", query.data or "")
    if not match:
        return
    message = update.effective_message
    join_user = int(match.group(1))

    if join_user == user.id:
        sql.set_human_checks(user.id, chat.id)
        member_dict = VERIFIED_USER_WAITLIST.pop(user.id, None)
        if not member_dict:
            query.answer(text="Phiên xác minh đã hết hạn!")
            return
        query.answer(text="Xác minh thành công! Bạn đã có thể nhắn tin.")
        with suppress(BadRequest):
            bot.restrict_chat_member(
                chat.id,
                user.id,
                permissions=ChatPermissions(
                    can_send_messages=True,
                    can_invite_users=True,
                    can_pin_messages=True,
                    can_send_polls=True,
                    can_change_info=True,
                    can_send_media_messages=True,
                    can_send_other_messages=True,
                    can_add_web_page_previews=True,
                ),
            )
        with suppress(Exception):
            bot.delete_message(chat.id, message.message_id)

        if member_dict["should_welc"]:
            sent = None
            if member_dict["media_wel"]:
                media_kwargs = {"reply_markup": member_dict["keyboard"]}
                if member_dict["welc_type"] != sql.Types.STICKER.value:
                    media_kwargs["caption"] = member_dict["res"]
                    media_kwargs["parse_mode"] = ParseMode.MARKDOWN
                try:
                    sent = ENUM_FUNC_MAP[member_dict["welc_type"]](
                        member_dict["chat_id"],
                        member_dict["cust_content"],
                        **media_kwargs,
                    )
                except BadRequest:
                    pass
            else:
                sent = send(
                    member_dict["update"],
                    member_dict["res"],
                    member_dict["keyboard"],
                    member_dict["backup_message"],
                    reply_to_id=None,
                )

            prev_welc = sql.get_clean_pref(chat.id)
            if prev_welc:
                with suppress(BadRequest):
                    bot.delete_message(chat.id, prev_welc)
                if sent:
                    sql.set_clean_welcome(chat.id, sent.message_id)

    else:
        query.answer(text="Nút xác minh này không dành cho bạn!")


WELC_HELP_TXT = (
    "Bạn có thể cá nhân hóa lời chào mừng và lời tạm biệt của nhóm bằng các biến sau:\n"
    " • `{first}`*:* Tên (First name) của thành viên.\n"
    " • `{last}`*:* Họ (Last name) của thành viên.\n"
    " • `{fullname}`*:* Họ và tên đầy đủ của thành viên.\n"
    " • `{username}`*:* Username của thành viên (nếu không có sẽ tự gắn thẻ tên).\n"
    " • `{mention}`*:* Gắn thẻ (tag) trực tiếp thành viên.\n"
    " • `{id}`*:* ID Telegram của thành viên.\n"
    " • `{count}`*:* Thứ tự thành viên trong nhóm.\n"
    " • `{chatname}`*:* Tên của nhóm hiện tại.\n"
    "\nMỗi biến bắt buộc phải đặt trong dấu ngoặc nhọn `{}`.\n"
    "Tin nhắn chào mừng hỗ trợ định dạng Markdown và nút bấm URL.\n"
    f"Ví dụ tạo nút dẫn tới nội quy nhóm: `[Nội Quy](buttonurl://t.me/{dispatcher.bot.username}?start=group_id)` (thay `group_id` bằng ID nhóm lấy từ lệnh `/id`).\n"
    "Bạn cũng có thể đặt ảnh/GIF/video/voice làm lời chào bằng cách reply vào phương tiện đó rồi gõ `/setwelcome`."
)

WELC_MUTE_HELP_TXT = (
    "Tính năng xác minh thành viên mới giúp ngăn chặn bot spam tràn vào nhóm:\n"
    "• `/welcomemute soft`*:* Hạn chế thành viên mới gửi ảnh/video/nhãn dán trong 24 giờ đầu.\n"
    "• `/welcomemute strong`*:* Khóa nhắn tin của thành viên mới cho đến khi họ nhấn nút xác minh (trong vòng 120 giây, quá hạn sẽ tự mời khỏi nhóm).\n"
    "• `/welcomemute off`*:* Tắt tính năng hạn chế thành viên mới."
)


@user_admin
def welcome_help(update: Update, context: CallbackContext):
    update.effective_message.reply_text(WELC_HELP_TXT, parse_mode=ParseMode.MARKDOWN)


@user_admin
def welcome_mute_help(update: Update, context: CallbackContext):
    update.effective_message.reply_text(
        WELC_MUTE_HELP_TXT, parse_mode=ParseMode.MARKDOWN
    )


def __migrate__(old_chat_id, new_chat_id):
    sql.migrate_chat(old_chat_id, new_chat_id)


def __chat_settings__(chat_id, user_id):
    welcome_pref = sql.get_welc_pref(chat_id)[0]
    goodbye_pref = sql.get_gdbye_pref(chat_id)[0]
    return (
        "Trạng thái chào mừng của nhóm: `{}`.\n"
        "Trạng thái tạm biệt của nhóm: `{}`.".format(welcome_pref, goodbye_pref)
    )


__help__ = """
*Chỉ dành cho Quản trị viên:*
 ❍ /welcome <on/off>*:* Bật hoặc tắt tin nhắn chào mừng thành viên mới.
 ❍ /welcome*:* Xem cài đặt lời chào mừng hiện tại.
 ❍ /welcome noformat*:* Xem nội dung lời chào ở dạng thô không định dạng.
 ❍ /goodbye <on/off>*:* Bật hoặc tắt tin nhắn tạm biệt khi thành viên rời nhóm.
 ❍ /setwelcome <nội dung>*:* Thiết lập lời chào mừng tùy chỉnh (có thể reply ảnh/video/GIF).
 ❍ /setgoodbye <nội dung>*:* Thiết lập lời tạm biệt tùy chỉnh.
 ❍ /resetwelcome*:* Đặt lại lời chào mừng về mặc định.
 ❍ /resetgoodbye*:* Đặt lại lời tạm biệt về mặc định.
 ❍ /cleanwelcome <on/off>*:* Tự động xóa tin nhắn chào mừng cũ khi có thành viên mới vào để tránh loãng nhóm.
 ❍ /welcomemute <off/soft/strong>*:* Bật/tắt chế độ xác minh thành viên mới.
 ❍ /welcomemutehelp*:* Xem hướng dẫn chi tiết về chế độ xác minh thành viên mới.
 ❍ /cleanservice <on/off>*:* Tự động xóa các thông báo hệ thống của Telegram (như *A đã tham gia nhóm*, *B đã rời nhóm*).
 ❍ /welcomehelp*:* Xem hướng dẫn các biến định dạng lời chào và cách tạo nút bấm.
"""

NEW_MEM_HANDLER = MessageHandler(
    Filters.status_update.new_chat_members, new_member, run_async=True
)
LEFT_MEM_HANDLER = MessageHandler(
    Filters.status_update.left_chat_member, left_member, run_async=True
)
WELC_PREF_HANDLER = CommandHandler(
    "welcome", welcome, filters=Filters.chat_type.groups, run_async=True
)
GOODBYE_PREF_HANDLER = CommandHandler(
    "goodbye", goodbye, filters=Filters.chat_type.groups, run_async=True
)
SET_WELCOME = CommandHandler(
    "setwelcome", set_welcome, filters=Filters.chat_type.groups, run_async=True
)
SET_GOODBYE = CommandHandler(
    "setgoodbye", set_goodbye, filters=Filters.chat_type.groups, run_async=True
)
RESET_WELCOME = CommandHandler(
    "resetwelcome", reset_welcome, filters=Filters.chat_type.groups, run_async=True
)
RESET_GOODBYE = CommandHandler(
    "resetgoodbye", reset_goodbye, filters=Filters.chat_type.groups, run_async=True
)
WELCOMEMUTE_HANDLER = CommandHandler(
    "welcomemute", welcomemute, filters=Filters.chat_type.groups, run_async=True
)
CLEAN_SERVICE_HANDLER = CommandHandler(
    "cleanservice", cleanservice, filters=Filters.chat_type.groups, run_async=True
)
CLEAN_WELCOME = CommandHandler(
    "cleanwelcome", clean_welcome, filters=Filters.chat_type.groups, run_async=True
)
WELCOME_HELP = CommandHandler("welcomehelp", welcome_help, run_async=True)
WELCOME_MUTE_HELP = CommandHandler("welcomemutehelp", welcome_mute_help, run_async=True)
BUTTON_VERIFY_HANDLER = CallbackQueryHandler(
    user_button, pattern=r"user_join_", run_async=True
)

dispatcher.add_handler(NEW_MEM_HANDLER)
dispatcher.add_handler(LEFT_MEM_HANDLER)
dispatcher.add_handler(WELC_PREF_HANDLER)
dispatcher.add_handler(GOODBYE_PREF_HANDLER)
dispatcher.add_handler(SET_WELCOME)
dispatcher.add_handler(SET_GOODBYE)
dispatcher.add_handler(RESET_WELCOME)
dispatcher.add_handler(RESET_GOODBYE)
dispatcher.add_handler(CLEAN_WELCOME)
dispatcher.add_handler(WELCOME_HELP)
dispatcher.add_handler(WELCOMEMUTE_HANDLER)
dispatcher.add_handler(CLEAN_SERVICE_HANDLER)
dispatcher.add_handler(BUTTON_VERIFY_HANDLER)
dispatcher.add_handler(WELCOME_MUTE_HELP)

__mod_name__ = "Welcome"
__command_list__ = []
__handlers__ = [
    NEW_MEM_HANDLER,
    LEFT_MEM_HANDLER,
    WELC_PREF_HANDLER,
    GOODBYE_PREF_HANDLER,
    SET_WELCOME,
    SET_GOODBYE,
    RESET_WELCOME,
    RESET_GOODBYE,
    CLEAN_WELCOME,
    WELCOME_HELP,
    WELCOMEMUTE_HANDLER,
    CLEAN_SERVICE_HANDLER,
    BUTTON_VERIFY_HANDLER,
    WELCOME_MUTE_HELP,
]
