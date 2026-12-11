import gc
import html
import importlib
import json
import logging
import re
import time
import traceback
from collections import OrderedDict
from sys import argv
from typing import Optional

from telegram import (
    Bot,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ParseMode,
    Update,
)
from telegram.error import (
    BadRequest,
    ChatMigrated,
    NetworkError,
    TelegramError,
    TimedOut,
    Unauthorized,
)
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    Filters,
    MessageHandler,
)
from telegram.ext.dispatcher import DispatcherHandlerStop
from telegram.utils.helpers import escape_markdown

from FallenRobot import (
    ALLOW_EXCL,
    CERT_PATH,
    DONATION_LINK,
    LOGGER,
    OWNER_ID,
    PORT,
    SUPPORT_CHAT,
    TOKEN,
    URL,
    WEBHOOK,
    StartTime,
    dispatcher,
    updater,
)
from FallenRobot.modules import ALL_MODULES
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin
from FallenRobot.modules.helper_funcs.misc import paginate_modules

# ==============================================================================
# CƠ CHẾ TỰ ĐỘNG XÓA TIN NHẮN CŨ CỦA BOT & BẢO VỆ TIN NHẮN QUAN TRỌNG
# ==============================================================================
LAST_BOT_MSG_IDS = OrderedDict()
MAX_TRACKED_CHATS = 1000

# Tập lưu trữ ID tin nhắn của Chatbot ([From Thư]) để bảo vệ tuyệt đối
PROTECTED_CHATBOT_MSG_IDS = OrderedDict()
MAX_PROTECTED_MSGS = 3000

# Hàng đợi tin nhắn Admin cần dọn dẹp sau 5 phút: (chat_id, msg_id, delete_at_timestamp)
ADMIN_CLEANUP_QUEUE = []
ADMIN_CMD_TTL = 300  # 5 phút


def _track_last_bot_msg(chat_id: int, msg_id: int):
    LAST_BOT_MSG_IDS[chat_id] = msg_id
    LAST_BOT_MSG_IDS.move_to_end(chat_id)
    while len(LAST_BOT_MSG_IDS) > MAX_TRACKED_CHATS:
        LAST_BOT_MSG_IDS.popitem(last=False)


def _protect_chatbot_msg(chat_id: int, msg_id: int):
    key = (chat_id, msg_id)
    PROTECTED_CHATBOT_MSG_IDS[key] = True
    PROTECTED_CHATBOT_MSG_IDS.move_to_end(key)
    while len(PROTECTED_CHATBOT_MSG_IDS) > MAX_PROTECTED_MSGS:
        PROTECTED_CHATBOT_MSG_IDS.popitem(last=False)


def _is_protected_msg(chat_id: int, msg_id: int) -> bool:
    return (chat_id, msg_id) in PROTECTED_CHATBOT_MSG_IDS


def _cleanup_previous_bot_msg(bot: Bot, chat_id: int):
    prev_id = LAST_BOT_MSG_IDS.get(chat_id)
    if not prev_id:
        return
    if _is_protected_msg(chat_id, prev_id):
        return
    try:
        bot.delete_message(chat_id=chat_id, message_id=prev_id)
    except Exception:
        pass


def _handle_sent_message(bot: Bot, sent_msg, skip_cleanup: bool = False):
    if not sent_msg or not getattr(sent_msg, "chat", None):
        return sent_msg
    chat = sent_msg.chat
    if chat.type not in ("group", "supergroup"):
        return sent_msg

    text_content = getattr(sent_msg, "text", None) or getattr(sent_msg, "caption", None) or ""
    is_chatbot_msg = text_content.strip().startswith("[From Thư]")

    if is_chatbot_msg:
        _protect_chatbot_msg(chat.id, sent_msg.message_id)
        return sent_msg

    if not skip_cleanup:
        _track_last_bot_msg(chat.id, sent_msg.message_id)
    return sent_msg


def _patch_bot_methods():
    orig_send_message = Bot.send_message
    orig_send_photo = Bot.send_photo
    orig_send_video = Bot.send_video
    orig_send_animation = Bot.send_animation
    orig_send_document = Bot.send_document

    def wrapped_send_message(self, chat_id, text, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        is_chatbot = isinstance(text, str) and text.strip().startswith("[From Thư]")
        if not skip_cleanup and not is_chatbot and isinstance(chat_id, int) and chat_id < 0:
            _cleanup_previous_bot_msg(self, chat_id)
        msg = orig_send_message(self, chat_id, text, *args, **kwargs)
        return _handle_sent_message(self, msg, skip_cleanup=skip_cleanup)

    def wrapped_send_photo(self, chat_id, photo, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        caption = kwargs.get("caption", "")
        is_chatbot = isinstance(caption, str) and caption.strip().startswith("[From Thư]")
        if not skip_cleanup and not is_chatbot and isinstance(chat_id, int) and chat_id < 0:
            _cleanup_previous_bot_msg(self, chat_id)
        msg = orig_send_photo(self, chat_id, photo, *args, **kwargs)
        return _handle_sent_message(self, msg, skip_cleanup=skip_cleanup)

    def wrapped_send_video(self, chat_id, video, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        if not skip_cleanup and isinstance(chat_id, int) and chat_id < 0:
            _cleanup_previous_bot_msg(self, chat_id)
        msg = orig_send_video(self, chat_id, video, *args, **kwargs)
        return _handle_sent_message(self, msg, skip_cleanup=skip_cleanup)

    def wrapped_send_animation(self, chat_id, animation, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        if not skip_cleanup and isinstance(chat_id, int) and chat_id < 0:
            _cleanup_previous_bot_msg(self, chat_id)
        msg = orig_send_animation(self, chat_id, animation, *args, **kwargs)
        return _handle_sent_message(self, msg, skip_cleanup=skip_cleanup)

    def wrapped_send_document(self, chat_id, document, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        if not skip_cleanup and isinstance(chat_id, int) and chat_id < 0:
            _cleanup_previous_bot_msg(self, chat_id)
        msg = orig_send_document(self, chat_id, document, *args, **kwargs)
        return _handle_sent_message(self, msg, skip_cleanup=skip_cleanup)

    Bot.send_message = wrapped_send_message
    Bot.send_photo = wrapped_send_photo
    Bot.send_video = wrapped_send_video
    Bot.send_animation = wrapped_send_animation
    Bot.send_document = wrapped_send_document

    # Patch thêm các phương thức Message.reply_* để hỗ trợ skip_cleanup=True
    orig_reply_text = Message.reply_text
    orig_reply_photo = Message.reply_photo
    orig_reply_video = Message.reply_video
    orig_reply_animation = Message.reply_animation
    orig_reply_document = Message.reply_document

    def wrapped_reply_text(self, text, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        kwargs.setdefault("quote", True)
        reply_to = self.message_id if kwargs.pop("quote") else None
        return self.bot.send_message(
            chat_id=self.chat_id,
            text=text,
            reply_to_message_id=reply_to,
            skip_cleanup=skip_cleanup,
            *args,
            **kwargs,
        )

    def wrapped_reply_photo(self, photo, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        kwargs.setdefault("quote", True)
        reply_to = self.message_id if kwargs.pop("quote") else None
        return self.bot.send_photo(
            chat_id=self.chat_id,
            photo=photo,
            reply_to_message_id=reply_to,
            skip_cleanup=skip_cleanup,
            *args,
            **kwargs,
        )

    def wrapped_reply_video(self, video, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        kwargs.setdefault("quote", True)
        reply_to = self.message_id if kwargs.pop("quote") else None
        return self.bot.send_video(
            chat_id=self.chat_id,
            video=video,
            reply_to_message_id=reply_to,
            skip_cleanup=skip_cleanup,
            *args,
            **kwargs,
        )

    def wrapped_reply_animation(self, animation, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        kwargs.setdefault("quote", True)
        reply_to = self.message_id if kwargs.pop("quote") else None
        return self.bot.send_animation(
            chat_id=self.chat_id,
            animation=animation,
            reply_to_message_id=reply_to,
            skip_cleanup=skip_cleanup,
            *args,
            **kwargs,
        )

    def wrapped_reply_document(self, document, *args, **kwargs):
        skip_cleanup = kwargs.pop("skip_cleanup", False)
        kwargs.setdefault("quote", True)
        reply_to = self.message_id if kwargs.pop("quote") else None
        return self.bot.send_document(
            chat_id=self.chat_id,
            document=document,
            reply_to_message_id=reply_to,
            skip_cleanup=skip_cleanup,
            *args,
            **kwargs,
        )

    Message.reply_text = wrapped_reply_text
    Message.reply_photo = wrapped_reply_photo
    Message.reply_video = wrapped_reply_video
    Message.reply_animation = wrapped_reply_animation
    Message.reply_document = wrapped_reply_document


_patch_bot_methods()


def track_admin_command(update: Update, context: CallbackContext):
    """Ghi nhận lệnh của Admin trong nhóm để tự xóa sau 5 phút."""
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user:
        return
    if chat.type not in ("group", "supergroup"):
        return
    if not msg.text or not msg.text.startswith(("/", "!")):
        return
    # Không xóa các lệnh có nội dung quan trọng như /giveaway, /report, /settag
    cmd_root = msg.text.split()[0].lstrip("/!").split("@")[0].lower()
    if cmd_root in ("giveaway", "ganow", "reroll", "report", "settag"):
        return
    try:
        if is_user_admin(chat, user.id):
            ADMIN_CLEANUP_QUEUE.append((chat.id, msg.message_id, time.time() + ADMIN_CMD_TTL))
            if len(ADMIN_CLEANUP_QUEUE) > 2000:
                del ADMIN_CLEANUP_QUEUE[:400]
    except Exception:
        pass


def job_clean_admin_commands(context: CallbackContext):
    """Dọn dẹp các tin nhắn lệnh của Admin đã quá 5 phút."""
    if not ADMIN_CLEANUP_QUEUE:
        return
    now = time.time()
    remaining = []
    for chat_id, msg_id, expire_at in ADMIN_CLEANUP_QUEUE:
        if now >= expire_at:
            if not _is_protected_msg(chat_id, msg_id):
                try:
                    context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
                except Exception:
                    pass
        else:
            remaining.append((chat_id, msg_id, expire_at))
    ADMIN_CLEANUP_QUEUE[:] = remaining


def job_periodic_gc(context: CallbackContext):
    """Thu gom rác bộ nhớ định kỳ mỗi 10 phút giúp tối ưu RAM trên Render."""
    gc.collect()


# ==============================================================================
# CẤU HÌNH HIỂN THỊ MENU TRỢ GIÚP TIẾNG VIỆT
# ==============================================================================
CUSTOM_MOD_NAMES = {
    "Admin": "Quản Trị",
    "AFK": "Treo Máy (AFK)",
    "AntiFlood": "Chống Spam",
    "Approve": "Phê Duyệt",
    "Backups": "Sao Lưu",
    "Bans": "Cấm & Đuổi",
    "Blacklist": "Từ Cấm",
    "Blacklist Users": "Chặn Người Dùng",
    "Chatbot": "Trò Chuyện AI",
    "Cleaner": "Dọn Lệnh",
    "Connection": "Kết Nối Nhóm",
    "Cust Filters": "Phản Hồi Tự Động",
    "Disasters": "Cấp Bậc Quản Lý",
    "Disable": "Tắt/Bật Lệnh",
    "Giveaway": "Giveaway",
    "Global Bans": "Cấm Toàn Cục",
    "Group": "Tiện Ích Nhóm",
    "Locks": "Khóa Nội Dung",
    "Log Channel": "Kênh Nhật Ký",
    "Muting": "Tắt Tiếng (Mute)",
    "Notes": "Ghi Chú",
    "Purge": "Xóa Tin Nhắn",
    "Reporting": "Báo Cáo",
    "Rules": "Nội Quy",
    "Tag All": "Gọi Tất Cả",
    "Tu Tiên": "Tu Tiên",
    "Users": "Thành Viên",
    "Warns": "Cảnh Cáo",
    "Welcome": "Chào Mừng",
}

HIDDEN_HELP = {
    "Devs",
    "Errors",
    "Users",
    "Disasters",
    "Global Bans",
    "Blacklist Users",
}


def get_readable_time(seconds: int) -> str:
    count = 0
    ping_time = ""
    time_list = []
    time_suffix_list = ["s", "m", "h", "d"]

    while count < 4:
        count += 1
        remainder, result = divmod(seconds, 60) if count < 3 else divmod(seconds, 24)
        if seconds == 0 and remainder == 0:
            break
        time_list.append(int(result))
        seconds = int(remainder)

    for x in range(len(time_list)):
        time_list[x] = str(time_list[x]) + time_suffix_list[x]
    if len(time_list) == 4:
        ping_time += time_list.pop() + ", "

    time_list.reverse()
    ping_time += ":".join(time_list)

    return ping_time


PM_START_TEXT = """
Xin chào {}, tôi là **{}**!
Trợ lý quản lý nhóm thông minh, tích hợp hệ thống Tu Tiên, Giveaway tự động và AI trò chuyện.

• Dùng lệnh /help để xem toàn bộ danh sách tính năng.
• Thêm tôi vào nhóm và cấp quyền Quản trị viên để bắt đầu vận hành!
"""

buttons = [
    [
        InlineKeyboardButton(
            text="➕ Thêm tôi vào nhóm",
            url=f"https://t.me/{dispatcher.bot.username}?startgroup=true",
        ),
    ],
    [
        InlineKeyboardButton(text="📚 Danh sách lệnh", callback_data="help_back"),
        InlineKeyboardButton(
            text="💬 Hỗ trợ",
            url=f"https://t.me/{SUPPORT_CHAT}",
        ),
    ],
]

HELP_STRINGS = """
Chọn một danh mục bên dưới để xem chi tiết cách sử dụng các lệnh:
"""

IMPORTED = {}
MIGRATEABLE = []
HELPABLE = {}
STATS = []
USER_INFO = []
DATA_IMPORT = []
DATA_EXPORT = []
CHAT_SETTINGS = {}
USER_SETTINGS = {}

for module_name in ALL_MODULES:
    try:
        imported_module = importlib.import_module("FallenRobot.modules." + module_name)
    except ModuleNotFoundError as exc:
        LOGGER.warning(
            "Bỏ qua module '%s' do thiếu thư viện (PTB-only mode): %s",
            module_name,
            exc,
        )
        continue
    except Exception as exc:
        LOGGER.exception("Lỗi khi nạp module '%s': %s", module_name, exc)
        continue

    if not hasattr(imported_module, "__mod_name__"):
        imported_module.__mod_name__ = imported_module.__name__

    display_name = CUSTOM_MOD_NAMES.get(
        imported_module.__mod_name__, imported_module.__mod_name__
    )

    if display_name.lower() not in IMPORTED:
        IMPORTED[display_name.lower()] = imported_module
    else:
        raise Exception("Can't have two modules with the same name! Please change one")

    if hasattr(imported_module, "__help__") and imported_module.__help__:
        if imported_module.__mod_name__ not in HIDDEN_HELP:
            HELPABLE[display_name.lower()] = imported_module

    if hasattr(imported_module, "__migrate__"):
        MIGRATEABLE.append(imported_module)

    if hasattr(imported_module, "__stats__"):
        STATS.append(imported_module)

    if hasattr(imported_module, "__user_info__"):
        USER_INFO.append(imported_module)

    if hasattr(imported_module, "__import_data__"):
        DATA_IMPORT.append(imported_module)

    if hasattr(imported_module, "__export_data__"):
        DATA_EXPORT.append(imported_module)

    if hasattr(imported_module, "__chat_settings__"):
        CHAT_SETTINGS[display_name.lower()] = imported_module

    if hasattr(imported_module, "__user_settings__"):
        USER_SETTINGS[display_name.lower()] = imported_module


def send_help(chat_id, text, keyboard=None):
    if not keyboard:
        keyboard = InlineKeyboardMarkup(paginate_modules(0, HELPABLE, "help"))
    dispatcher.bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=True,
        reply_markup=keyboard,
    )


def test(update: Update, context: CallbackContext):
    update.effective_message.reply_text("Bot đang hoạt động bình thường!")


def start(update: Update, context: CallbackContext):
    args = context.args
    uptime = get_readable_time((time.time() - StartTime))
    if update.effective_chat.type == "private":
        if len(args) >= 1:
            if args[0].lower() == "help":
                send_help(update.effective_chat.id, HELP_STRINGS)
            elif args[0].lower().startswith("ghelp_"):
                mod = args[0].lower().split("_", 1)[1]
                if not HELPABLE.get(mod, False):
                    return
                mod_display = CUSTOM_MOD_NAMES.get(
                    HELPABLE[mod].__mod_name__, HELPABLE[mod].__mod_name__
                )
                send_help(
                    update.effective_chat.id,
                    f"📖 **Hướng dẫn mục {mod_display}:**\n\n" + HELPABLE[mod].__help__,
                    InlineKeyboardMarkup(
                        [[InlineKeyboardButton(text="⬅️ Quay lại", callback_data="help_back")]]
                    ),
                )

            elif args[0].lower().startswith("stngs_"):
                match = re.match("stngs_(.*)", args[0].lower())
                chat = dispatcher.bot.getChat(match.group(1))

                if is_user_admin(chat, update.effective_user.id):
                    send_settings(match.group(1), update.effective_user.id, False)
                else:
                    send_settings(match.group(1), update.effective_user.id, True)

            elif args[0][1:].isdigit() and "rules" in IMPORTED:
                IMPORTED["rules"].send_rules(update, args[0], from_pm=True)

        else:
            first_name = update.effective_user.first_name
            update.effective_message.reply_text(
                PM_START_TEXT.format(
                    escape_markdown(first_name),
                    escape_markdown(context.bot.first_name),
                ),
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
    else:
        update.effective_message.reply_text(
            f"Tôi vẫn đang trực tuyến!\nThời gian hoạt động: `{uptime}`",
            parse_mode=ParseMode.MARKDOWN,
        )


def error_handler(update, context):
    LOGGER.error(msg="Exception while handling an update:", exc_info=context.error)

    tb_list = traceback.format_exception(
        None, context.error, context.error.__traceback__
    )
    tb = "".join(tb_list)

    message = (
        "An exception was raised while handling an update\n"
        "<pre>update = {}</pre>\n\n"
        "<pre>{}</pre>"
    ).format(
        html.escape(json.dumps(update.to_dict(), indent=2, ensure_ascii=False))
        if update
        else "None",
        html.escape(tb),
    )

    if len(message) >= 4096:
        message = message[:4096]
    if OWNER_ID:
        try:
            context.bot.send_message(
                chat_id=OWNER_ID,
                text=message,
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
        except Exception:
            pass


def error_callback(update: Update, context: CallbackContext):
    error = context.error
    try:
        raise error
    except Unauthorized:
        LOGGER.warning("Unauthorized error: %s", error)
    except BadRequest:
        LOGGER.warning("BadRequest error: %s", error)
    except TimedOut:
        LOGGER.warning("TimedOut error: %s", error)
    except NetworkError:
        LOGGER.warning("NetworkError: %s", error)
    except ChatMigrated as e:
        LOGGER.warning("ChatMigrated: %s", e)
    except TelegramError:
        LOGGER.warning("TelegramError: %s", error)


def help_button(update, context):
    query = update.callback_query
    mod_match = re.match(r"help_module\((.+?)\)", query.data)
    prev_match = re.match(r"help_prev\((.+?)\)", query.data)
    next_match = re.match(r"help_next\((.+?)\)", query.data)
    back_match = re.match(r"help_back", query.data)

    try:
        if mod_match:
            module = mod_match.group(1)
            mod_display = CUSTOM_MOD_NAMES.get(
                HELPABLE[module].__mod_name__, HELPABLE[module].__mod_name__
            )
            text = (
                f"📖 **Hướng dẫn mục {mod_display}:**\n\n"
                + HELPABLE[module].__help__
            )
            query.message.edit_text(
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton(text="⬅️ Quay lại", callback_data="help_back")]]
                ),
            )

        elif prev_match:
            curr_page = int(prev_match.group(1))
            query.message.edit_text(
                text=HELP_STRINGS,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(curr_page - 1, HELPABLE, "help")
                ),
            )

        elif next_match:
            next_page = int(next_match.group(1))
            query.message.edit_text(
                text=HELP_STRINGS,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(next_page + 1, HELPABLE, "help")
                ),
            )

        elif back_match:
            query.message.edit_text(
                text=HELP_STRINGS,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(0, HELPABLE, "help")
                ),
            )

        context.bot.answer_callback_query(query.id)

    except BadRequest:
        pass


def get_help(update: Update, context: CallbackContext):
    chat = update.effective_chat
    args = update.effective_message.text.split(None, 1)

    if chat.type != chat.PRIVATE:
        if len(args) >= 2 and any(args[1].lower() == x for x in HELPABLE):
            module = args[1].lower()
            mod_display = CUSTOM_MOD_NAMES.get(
                HELPABLE[module].__mod_name__, HELPABLE[module].__mod_name__
            )
            update.effective_message.reply_text(
                f"Nhấn nút bên dưới để xem hướng dẫn mục **{mod_display}**:",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                text="📖 Mở hướng dẫn",
                                url=f"t.me/{context.bot.username}?start=ghelp_{module}",
                            )
                        ]
                    ]
                ),
            )
            return
        update.effective_message.reply_text(
            "Nhắn tin riêng cho tôi để xem danh sách đầy đủ các lệnh hỗ trợ.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            text="📚 Mở danh sách lệnh",
                            url=f"https://t.me/{context.bot.username}?start=help",
                        )
                    ]
                ]
            ),
        )
        return

    elif len(args) >= 2 and any(args[1].lower() == x for x in HELPABLE):
        module = args[1].lower()
        mod_display = CUSTOM_MOD_NAMES.get(
            HELPABLE[module].__mod_name__, HELPABLE[module].__mod_name__
        )
        text = (
            f"📖 **Hướng dẫn mục {mod_display}:**\n\n"
            + HELPABLE[module].__help__
        )
        send_help(
            chat.id,
            text,
            InlineKeyboardMarkup(
                [[InlineKeyboardButton(text="⬅️ Quay lại", callback_data="help_back")]]
            ),
        )

    else:
        send_help(chat.id, HELP_STRINGS)


def send_settings(chat_id, user_id, user=False):
    if user:
        if USER_SETTINGS:
            settings = "\n\n".join(
                f"**{CUSTOM_MOD_NAMES.get(mod.__mod_name__, mod.__mod_name__)}**:\n{mod.__user_settings__(user_id)}"
                for mod in USER_SETTINGS.values()
            )
            dispatcher.bot.send_message(
                user_id,
                "Đây là cài đặt cá nhân hiện tại của bạn:\n\n" + settings,
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            dispatcher.bot.send_message(
                user_id,
                "Hiện chưa có tùy chọn cài đặt cá nhân nào khả dụng.",
                parse_mode=ParseMode.MARKDOWN,
            )
    else:
        if CHAT_SETTINGS:
            chat_name = dispatcher.bot.getChat(chat_id).title
            dispatcher.bot.send_message(
                user_id,
                text=f"Chọn mục bạn muốn cấu hình cho nhóm **{chat_name}**:",
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(0, CHAT_SETTINGS, "stngs", chat=chat_id)
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            dispatcher.bot.send_message(
                user_id,
                "Hiện chưa có cài đặt nhóm nào khả dụng. Hãy gửi lệnh /settings ngay trong nhóm quản lý!",
                parse_mode=ParseMode.MARKDOWN,
            )


def settings_button(update: Update, context: CallbackContext):
    query = update.callback_query
    user = update.effective_user
    bot = context.bot
    mod_match = re.match(r"stngs_module\((.+?),(.+?)\)", query.data)
    prev_match = re.match(r"stngs_prev\((.+?),(.+?)\)", query.data)
    next_match = re.match(r"stngs_next\((.+?),(.+?)\)", query.data)
    back_match = re.match(r"stngs_back\((.+?)\)", query.data)
    try:
        if mod_match:
            chat_id = mod_match.group(1)
            module = mod_match.group(2)
            chat = bot.get_chat(chat_id)
            text = f"⚙️ Cài đặt **{CUSTOM_MOD_NAMES.get(CHAT_SETTINGS[module].__mod_name__, CHAT_SETTINGS[module].__mod_name__)}** cho nhóm **{escape_markdown(chat.title)}**:\n\n" + CHAT_SETTINGS[
                module
            ].__chat_settings__(
                chat_id, user.id
            )
            query.message.reply_text(
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                text="⬅️ Quay lại",
                                callback_data=f"stngs_back({chat_id})",
                            )
                        ]
                    ]
                ),
            )

        elif prev_match:
            chat_id = prev_match.group(1)
            curr_page = int(prev_match.group(2))
            chat = bot.get_chat(chat_id)
            query.message.reply_text(
                f"Chọn mục bạn muốn cấu hình cho nhóm **{chat.title}**:",
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(
                        curr_page - 1, CHAT_SETTINGS, "stngs", chat=chat_id
                    )
                ),
                parse_mode=ParseMode.MARKDOWN,
            )

        elif next_match:
            chat_id = next_match.group(1)
            next_page = int(next_match.group(2))
            chat = bot.get_chat(chat_id)
            query.message.reply_text(
                f"Chọn mục bạn muốn cấu hình cho nhóm **{chat.title}**:",
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(
                        next_page + 1, CHAT_SETTINGS, "stngs", chat=chat_id
                    )
                ),
                parse_mode=ParseMode.MARKDOWN,
            )

        elif back_match:
            chat_id = back_match.group(1)
            chat = bot.get_chat(chat_id)
            query.message.reply_text(
                text=f"Chọn mục bạn muốn cấu hình cho nhóm **{escape_markdown(chat.title)}**:",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(0, CHAT_SETTINGS, "stngs", chat=chat_id)
                ),
            )

        bot.answer_callback_query(query.id)
        query.message.delete()
    except BadRequest as excp:
        if excp.message not in [
            "Message is not modified",
            "Query_id_invalid",
            "Message can't be deleted",
        ]:
            LOGGER.exception("Exception in settings buttons. %s", str(query.data))


def get_settings(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if chat.type != chat.PRIVATE:
        if is_user_admin(chat, user.id):
            text = "Nhấn nút bên dưới để mở bảng cài đặt nhóm trong tin nhắn riêng."
            msg.reply_text(
                text,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                text="⚙️ Cài đặt nhóm",
                                url=f"t.me/{context.bot.username}?start=stngs_{chat.id}",
                            )
                        ]
                    ]
                ),
            )
        else:
            text = "Chỉ Quản trị viên mới có quyền thay đổi cài đặt nhóm."
            msg.reply_text(text)

    else:
        send_settings(chat.id, user.id, True)


def donate(update: Update, context: CallbackContext):
    user = update.effective_message.from_user
    chat = update.effective_chat
    bot = context.bot
    if chat.type == "private":
        update.effective_message.reply_text(
            "Cảm ơn bạn đã quan tâm và ủng hộ dự án!",
            parse_mode=ParseMode.MARKDOWN,
            disable_web_page_preview=True,
        )
        if OWNER_ID != 254318997 and DONATION_LINK:
            update.effective_message.reply_text(
                f"Bạn có thể ủng hộ duy trì máy chủ tại đây: [Link ủng hộ]({DONATION_LINK})",
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
    else:
        try:
            bot.send_message(
                user.id,
                "Cảm ơn bạn đã quan tâm và ủng hộ dự án!",
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
            update.effective_message.reply_text(
                "Tôi đã gửi thông tin vào tin nhắn riêng cho bạn!"
            )
        except Unauthorized:
            update.effective_message.reply_text(
                "Hãy nhắn tin riêng cho tôi trước để nhận thông tin nhé."
            )


def migrate_chats(update: Update, context: CallbackContext):
    msg = update.effective_message
    if msg.migrate_to_chat_id:
        old_chat = update.effective_chat.id
        new_chat = msg.migrate_to_chat_id
    elif msg.migrate_from_chat_id:
        old_chat = msg.migrate_from_chat_id
        new_chat = update.effective_chat.id
    else:
        return

    LOGGER.info("Migrating from %s, to %s", str(old_chat), str(new_chat))
    for mod in MIGRATEABLE:
        mod.__migrate__(old_chat, new_chat)

    LOGGER.info("Successfully migrated!")
    raise DispatcherHandlerStop


def main():
    test_handler = CommandHandler("test", test, run_async=True)
    start_handler = CommandHandler("start", start, run_async=True)

    help_handler = CommandHandler("help", get_help, run_async=True)
    help_callback_handler = CallbackQueryHandler(
        help_button, pattern=r"help_.*", run_async=True
    )

    settings_handler = CommandHandler("settings", get_settings, run_async=True)
    settings_callback_handler = CallbackQueryHandler(
        settings_button, pattern=r"stngs_", run_async=True
    )

    donate_handler = CommandHandler("donate", donate, run_async=True)
    migrate_handler = MessageHandler(
        Filters.status_update.migrate, migrate_chats, run_async=True
    )

    admin_cmd_tracker = MessageHandler(
        Filters.chat_type.groups & Filters.command,
        track_admin_command,
        run_async=True,
    )

    dispatcher.add_handler(test_handler)
    dispatcher.add_handler(start_handler)
    dispatcher.add_handler(help_handler)
    dispatcher.add_handler(settings_handler)
    dispatcher.add_handler(help_callback_handler)
    dispatcher.add_handler(settings_callback_handler)
    dispatcher.add_handler(migrate_handler)
    dispatcher.add_handler(donate_handler)
    dispatcher.add_handler(admin_cmd_tracker, group=-10)

    dispatcher.add_error_handler(error_callback)

    # Các tác vụ nền định kỳ
    updater.job_queue.run_repeating(job_clean_admin_commands, interval=30, first=30)
    updater.job_queue.run_repeating(job_periodic_gc, interval=600, first=600)

    if WEBHOOK:
        LOGGER.info("Using webhooks.")
        updater.start_webhook(listen="0.0.0.0", port=PORT, url_path=TOKEN)

        if CERT_PATH:
            updater.bot.set_webhook(url=URL + TOKEN, certificate=open(CERT_PATH, "rb"))
        else:
            updater.bot.set_webhook(url=URL + TOKEN)

    else:
        LOGGER.info("Using long polling.")
        updater.start_polling(timeout=15, read_latency=4, drop_pending_updates=True)

    if len(argv) not in (1, 3, 4):
        updater.bot.disconnect()
    else:
        updater.idle()


if __name__ == "__main__":
    LOGGER.info("Successfully loaded modules: " + str(ALL_MODULES))
    main()
