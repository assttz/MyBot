import gc
import html
import importlib
import os
import re
import threading
import time
import traceback
from typing import Tuple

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
    TimedOut,
    Unauthorized,
)
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    Filters,
    MessageHandler,
)
from telegram.ext.dispatcher import DispatcherHandlerStop
from telegram.utils.helpers import escape_markdown

import FallenRobot.modules.sql.users_sql as sql
from FallenRobot import (
    BOT_NAME,
    DEV_USERS,
    DRAGONS,
    LOGGER,
    OWNER_IDS,
    PRIMARY_OWNER_ID,
    SUPPORT_CHAT,
    StartTime,
    dispatcher,
    is_bot_owner,
    updater,
)
from FallenRobot.modules import ALL_MODULES
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin
from FallenRobot.modules.helper_funcs.handlers import CustomCommandHandler
from FallenRobot.modules.helper_funcs.misc import EqInlineKeyboardButton, paginate_modules


def get_readable_time(seconds: int) -> str:
    count = 0
    ping_time = ""
    time_list = []
    time_suffix_list = ["giây", "phút", "giờ", "ngày"]

    while count < 4:
        count += 1
        remainder, result = divmod(seconds, 60) if count < 3 else divmod(seconds, 24)
        if seconds == 0 and remainder == 0:
            break
        time_list.append(int(result))
        seconds = int(remainder)

    for x in range(len(time_list)):
        time_list[x] = str(time_list[x]) + " " + time_suffix_list[x]
    if len(time_list) == 4:
        ping_time += time_list.pop() + ", "

    time_list.reverse()
    ping_time += ":".join(time_list)

    return ping_time


def _check_group_admin_live(chat, user_id: int) -> bool:
    """Kiểm tra Admin/Creator trực tiếp qua Telegram API (không bị miss khi ADMIN_CACHE chưa nạp)."""
    try:
        uid_int = int(user_id)
    except Exception:
        return False

    privileged = {
        int(x)
        for x in (list(OWNER_IDS or []) + list(DRAGONS or []) + list(DEV_USERS or []))
        if x
    }
    if is_bot_owner(uid_int) or uid_int in privileged or uid_int == 1087968824:
        return True

    try:
        member = chat.get_member(uid_int)
        if member and member.status in ("administrator", "creator"):
            return True
    except Exception:
        pass

    return is_user_admin(chat, uid_int)


def _is_any_group_admin(bot: Bot, user_id: int) -> bool:
    """Kiểm tra user_id có quyền dùng /start & /help ở PM không."""
    try:
        uid_int = int(user_id)
    except Exception:
        return False

    privileged = {
        int(x)
        for x in (list(OWNER_IDS or []) + list(DRAGONS or []) + list(DEV_USERS or []))
        if x
    }
    if is_bot_owner(uid_int) or uid_int in privileged:
        return True

    try:
        all_chats = sql.get_all_chats()
    except Exception:
        all_chats = []

    if not all_chats:
        return True

    for chat_row in all_chats:
        try:
            cid = int(chat_row.chat_id)
            if cid >= 0:
                continue
            chat_obj = bot.get_chat(cid)
            if _check_group_admin_live(chat_obj, uid_int):
                return True
        except Exception:
            continue

    return False


def build_help_keyboard(page_num: int):
    display_dict = dict(HELPABLE)
    if GAME_MODULES or "games" not in display_dict:
        dummy_games = type("GamesMenuEntry", (), {"__mod_name__": "Games"})()
        display_dict["games"] = dummy_games

    keyboard = paginate_modules(page_num, display_dict, "help")
    for row in keyboard:
        for btn in row:
            if "HOME" in btn.text.upper():
                btn.text = "• Trang Chủ •"
            elif btn.callback_data == "help_module(games)":
                btn.callback_data = "help_games"

    if page_num == 0:
        keyboard.insert(
            0,
            [InlineKeyboardButton(text="👑 Founder", callback_data="help_founder")],
        )

    return InlineKeyboardMarkup(keyboard)


def build_games_menu_keyboard() -> InlineKeyboardMarkup:
    game_buttons = sorted(
        [
            EqInlineKeyboardButton(
                mod.__mod_name__,
                callback_data=f"help_gamemod({mod_key})",
            )
            for mod_key, mod in GAME_MODULES.items()
        ]
    )
    rows = [game_buttons[i : i + 2] for i in range(0, len(game_buttons), 2)]
    rows.append([InlineKeyboardButton(text="◁ Quay lại", callback_data="help_back")])
    return InlineKeyboardMarkup(rows)


PM_START_TEXT = "Xin chào, rất hân hạnh được làm việc cùng bạn"

buttons = [
    [
        InlineKeyboardButton(text="Trợ giúp & Lệnh", callback_data="help_back"),
    ],
]

HELP_STRINGS = f"""
*» Các tính năng của {BOT_NAME}*

➲ /start : Khởi động bot.
➲ /help  : Xem danh sách các lệnh hiện có (chỉ hoạt động trong tin nhắn riêng)."""

IMPORTED = {}
MIGRATEABLE = []
HELPABLE = {}
GAME_MODULES = {}
STATS = []
USER_INFO = []
DATA_IMPORT = []
DATA_EXPORT = []
CHAT_SETTINGS = {}
USER_SETTINGS = {}

GAME_MODULE_FILES = {
    "werewolf",
    "masoi",
}

HIDDEN_HELP = [
    "alive",
    "blacklist_stickers",
    "cleaner",
    "currency_converter",
    "couples",
    "backups",
    "dev",
    "disasters",
    "eval",
    "fonts",
    "fun",
    "get_common_chats",
    "gettime",
    "json",
    "log_channel",
    "misc",
    "modules",
    "nightmode",
    "ping",
    "reactions",
    "remote_cmds",
    "reporting",
    "sed",
    "shell",
    "source",
    "speed_test",
    "stickers",
    "translator",
    "ud",
    "userinfo",
    "users",
    "wiki",
]

CUSTOM_MOD_NAMES = {
    "afk": "AFK",
    "antiflood": "Chống Spam",
    "admin": "Admins",
    "approve": "Whitelist",
    "blacklist": "Blacklist",
    "bans": "Bans",
    "chatbot": "Chatbot",
    "connection": "Connect",
    "disable": "Disable",
    "cust_filters": "Filters",
    "giveaway": "Giveaway",
    "group": "Group",
    "honor": "Vinh Danh",
    "locks": "Locks",
    "muting": "Mute",
    "notes": "Ghi Chú",
    "purge": "Del",
    "ranking": "Tu Tiên",
    "rules": "Rules",
    "social_dl": "Tải Media",
    "tagall": "Tag All",
    "warns": "Warns",
    "welcome": "Welcome",
    "werewolf": "Ma Sói",
}

if not IMPORTED:
    for module_name in ALL_MODULES:
        try:
            imported_module = importlib.import_module("FallenRobot.modules." + module_name)
        except ModuleNotFoundError as err:
            if err.name in ("telethon", "pyrogram"):
                LOGGER.warning(
                    f"Bỏ qua module '{module_name}' do sử dụng thư viện đã tắt ({err.name})."
                )
                continue
            raise

        if not hasattr(imported_module, "__mod_name__"):
            imported_module.__mod_name__ = imported_module.__name__

        if module_name.lower() in CUSTOM_MOD_NAMES:
            imported_module.__mod_name__ = CUSTOM_MOD_NAMES[module_name.lower()]

        if imported_module.__mod_name__.lower() not in IMPORTED:
            IMPORTED[imported_module.__mod_name__.lower()] = imported_module
        else:
            raise Exception(
                "Không thể có hai module trùng tên! Vui lòng đổi tên một module."
            )

        if (
            hasattr(imported_module, "__help__")
            and imported_module.__help__
            and module_name.lower() not in HIDDEN_HELP
        ):
            is_game = (
                module_name.lower() in GAME_MODULE_FILES
                or getattr(imported_module, "__is_game__", False)
            )
            if is_game:
                GAME_MODULES[imported_module.__mod_name__.lower()] = imported_module
            else:
                HELPABLE[imported_module.__mod_name__.lower()] = imported_module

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
            CHAT_SETTINGS[imported_module.__mod_name__.lower()] = imported_module

        if hasattr(imported_module, "__user_settings__"):
            USER_SETTINGS[imported_module.__mod_name__.lower()] = imported_module


def send_help(chat_id, text, keyboard=None):
    if not keyboard:
        keyboard = build_help_keyboard(0)
    dispatcher.bot.send_message(
        chat_id=chat_id,
        text=text,
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=True,
        reply_markup=keyboard,
    )


def start(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    args = context.args or []
    uptime = get_readable_time((time.time() - StartTime))

    if not chat or not user:
        return

    if chat.type == "private":
        if not _is_any_group_admin(context.bot, user.id):
            update.effective_message.reply_text("Bạn đã là thành viên nhóm Nơi Lạnh Nhì")
            return

        if len(args) >= 1:
            if args[0].lower() == "help":
                send_help(chat.id, HELP_STRINGS)
            elif args[0].lower().startswith("ghelp_"):
                mod = args[0].lower().split("_", 1)[1]
                target_mod = HELPABLE.get(mod) or GAME_MODULES.get(mod)
                if not target_mod:
                    return
                back_cb = "help_games" if mod in GAME_MODULES else "help_back"
                send_help(
                    chat.id,
                    target_mod.__help__,
                    InlineKeyboardMarkup(
                        [[InlineKeyboardButton(text="◁ Quay lại", callback_data=back_cb)]]
                    ),
                )

            elif args[0].lower() == "markdownhelp":
                extras_mod = IMPORTED.get("extras") or IMPORTED.get("exᴛʀᴀs")
                if extras_mod:
                    extras_mod.markdown_help_sender(update)
            elif args[0].lower().startswith("stngs_"):
                match = re.match("stngs_(.*)", args[0].lower())
                target_chat = dispatcher.bot.getChat(match.group(1))

                if _check_group_admin_live(target_chat, user.id):
                    send_settings(match.group(1), user.id, False)
                else:
                    send_settings(match.group(1), user.id, True)

            elif args[0][1:].isdigit() and "rules" in IMPORTED:
                IMPORTED["rules"].send_rules(update, args[0], from_pm=True)

        else:
            update.effective_message.reply_text(
                PM_START_TEXT,
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode=ParseMode.MARKDOWN,
                timeout=60,
            )
    else:
        if not _check_group_admin_live(chat, user.id):
            return

        update.effective_message.reply_text(
            f"Đã bị bóc lột {uptime}",
            parse_mode=ParseMode.HTML,
        )


# ==============================================================================
# BÁO LỖI TỰ ĐỘNG VỀ PM OWNER CHÍNH (KHÔNG GỬI CHO CO-OWNER)
# ==============================================================================
_GLOBAL_ERR_LOCK = threading.Lock()
_GLOBAL_ERR_CACHE = {}
_GLOBAL_ERR_COOLDOWN = 300.0


def _detect_faulty_module(tb_frames) -> Tuple[str, str]:
    module_label = "Hệ thống lõi (FallenRobot)"
    location_label = "Không rõ vị trí"

    if not tb_frames:
        return module_label, location_label

    chosen_frame = None
    for frame in reversed(tb_frames):
        norm_path = (frame.filename or "").replace("\\", "/")
        if "/FallenRobot/modules/" in norm_path and not norm_path.endswith("/__init__.py"):
            chosen_frame = frame
            break

    if chosen_frame is None:
        for frame in reversed(tb_frames):
            norm_path = (frame.filename or "").replace("\\", "/")
            if "/FallenRobot/" in norm_path:
                chosen_frame = frame
                break

    if chosen_frame is None:
        chosen_frame = tb_frames[-1]

    norm_path = (chosen_frame.filename or "").replace("\\", "/")
    base_name = os.path.basename(norm_path) or "unknown.py"
    mod_stem = os.path.splitext(base_name)[0]

    if "/FallenRobot/modules/sql/" in norm_path:
        module_label = f"Database SQL ({base_name})"
    elif "/FallenRobot/modules/helper_funcs/" in norm_path:
        module_label = f"Helper ({base_name})"
    elif "/FallenRobot/modules/" in norm_path:
        friendly_name = CUSTOM_MOD_NAMES.get(mod_stem.lower(), mod_stem)
        module_label = f"{friendly_name} ({base_name})"
    else:
        module_label = f"Core ({base_name})"

    location_label = f"{base_name}:{chosen_frame.lineno} trong {chosen_frame.name}()"
    return module_label, location_label


def report_module_error_to_owner(
    bot,
    module_name: str,
    error_detail: str,
    location: str = "",
    chat_info: str = "",
    user_info: str = "",
):
    if not PRIMARY_OWNER_ID or not bot:
        return

    now = time.time()
    dedup_key = f"{module_name}:{error_detail[:120]}"
    with _GLOBAL_ERR_LOCK:
        last_ts = _GLOBAL_ERR_CACHE.get(dedup_key, 0.0)
        if (now - last_ts) < _GLOBAL_ERR_COOLDOWN:
            return
        if len(_GLOBAL_ERR_CACHE) > 200:
            _GLOBAL_ERR_CACHE.clear()
        _GLOBAL_ERR_CACHE[dedup_key] = now

    lines = [
        "🚨 <b>BÁO LỖI HỆ THỐNG BOT</b>",
        f"• <b>Module:</b> <code>{html.escape(module_name)}</code>",
    ]
    if location:
        lines.append(f"• <b>Vị trí:</b> <code>{html.escape(location)}</code>")
    if chat_info:
        lines.append(f"• <b>Nhóm chat:</b> {html.escape(chat_info)}")
    if user_info:
        lines.append(f"• <b>Người dùng:</b> {html.escape(user_info)}")
    lines.append(f"• <b>Chi tiết lỗi:</b>\n<pre>{html.escape(error_detail[:2800])}</pre>")

    text_msg = "\n".join(lines)[:4090]
    try:
        bot.send_message(
            chat_id=int(PRIMARY_OWNER_ID),
            text=text_msg,
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception as send_exc:
        LOGGER.warning(f"Không thể gửi báo lỗi về Owner chính: {send_exc}")


def error_callback(update: Update, context: CallbackContext):
    error = context.error
    if error is None:
        return

    if isinstance(error, (TimedOut, NetworkError)):
        return

    if isinstance(error, ChatMigrated):
        LOGGER.info(f"Chat migrated to: {error}")
        return

    if isinstance(error, Unauthorized):
        LOGGER.debug(f"Unauthorized error: {error}")
        return

    if isinstance(error, BadRequest):
        err_msg_lower = str(error).lower()
        if any(
            ign in err_msg_lower
            for ign in (
                "message is not modified",
                "message to delete not found",
                "message can't be deleted",
                "query is too old",
                "query_id_invalid",
            )
        ):
            LOGGER.debug(f"Ignored benign BadRequest: {error}")
            return

    LOGGER.error(msg="Exception while handling an update:", exc_info=error)

    tb_frames = traceback.extract_tb(error.__traceback__) if error.__traceback__ else []
    module_label, location_label = _detect_faulty_module(tb_frames)

    exc_type = type(error).__name__
    exc_desc = str(error).strip() or repr(error)
    tb_tail = "".join(
        traceback.format_exception(type(error), error, error.__traceback__, limit=5)
    )
    full_error_detail = f"[{exc_type}] {exc_desc}\n\n{tb_tail}".strip()

    chat_info = ""
    user_info = ""
    if isinstance(update, Update):
        if update.effective_chat:
            c_title = update.effective_chat.title or "Chat riêng"
            chat_info = f"{c_title} ({update.effective_chat.id})"
        if update.effective_user:
            u_name = update.effective_user.full_name or update.effective_user.first_name or "User"
            user_info = f"{u_name} ({update.effective_user.id})"

    report_module_error_to_owner(
        bot=context.bot,
        module_name=module_label,
        error_detail=full_error_detail,
        location=location_label,
        chat_info=chat_info,
        user_info=user_info,
    )


def help_button(update, context):
    query = update.callback_query
    user = update.effective_user

    if user and not _is_any_group_admin(context.bot, user.id):
        context.bot.answer_callback_query(
            query.id, "Bạn đã là thành viên nhóm Nơi Lạnh Nhì", show_alert=True
        )
        return

    mod_match = re.match(r"help_module\((.+?)\)", query.data)
    gamemod_match = re.match(r"help_gamemod\((.+?)\)", query.data)
    games_menu_match = query.data == "help_games"
    founder_match = query.data == "help_founder"
    prev_match = re.match(r"help_prev\((.+?)\)", query.data)
    next_match = re.match(r"help_next\((.+?)\)", query.data)
    back_match = re.match(r"help_back", query.data)

    try:
        if founder_match:
            from FallenRobot.modules.founder import (
                build_founder_keyboard,
                build_founder_text,
            )

            query.message.edit_text(
                text=build_founder_text(context.bot),
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
                reply_markup=build_founder_keyboard(),
            )

        elif games_menu_match:
            if not GAME_MODULES:
                text = (
                    "🎮 *Danh sách Games*\n\n"
                    "Hiện chưa có module trò chơi nào được kích hoạt."
                )
            else:
                text = (
                    "🎮 *Danh sách Games*\n\n"
                    "Chọn một trò chơi bên dưới để xem hướng dẫn luật chơi và các lệnh:"
                )
            query.message.edit_text(
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
                reply_markup=build_games_menu_keyboard(),
            )

        elif gamemod_match:
            module = gamemod_match.group(1)
            if module in GAME_MODULES:
                text = (
                    "🎮 *Hướng dẫn trò chơi {}* :\n".format(
                        GAME_MODULES[module].__mod_name__
                    )
                    + GAME_MODULES[module].__help__
                )
                query.message.edit_text(
                    text=text,
                    parse_mode=ParseMode.MARKDOWN,
                    disable_web_page_preview=True,
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton(text="◁ Quay lại", callback_data="help_games")]]
                    ),
                )

        elif mod_match:
            module = mod_match.group(1)
            text = (
                "» *Danh sách lệnh hiện có cho mục* *{}* :\n".format(
                    HELPABLE[module].__mod_name__
                )
                + HELPABLE[module].__help__
            )
            query.message.edit_text(
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton(text="◁ Quay lại", callback_data="help_back")]]
                ),
            )

        elif prev_match:
            curr_page = int(prev_match.group(1))
            query.message.edit_text(
                text=HELP_STRINGS,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=build_help_keyboard(curr_page - 1),
            )

        elif next_match:
            next_page = int(next_match.group(1))
            query.message.edit_text(
                text=HELP_STRINGS,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=build_help_keyboard(next_page + 1),
            )

        elif back_match:
            query.message.edit_text(
                text=HELP_STRINGS,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=build_help_keyboard(0),
            )

        context.bot.answer_callback_query(query.id)

    except BadRequest:
        pass


def Fallen_about_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    if query.data == "fallen_":
        uptime = get_readable_time((time.time() - StartTime))
        query.message.edit_text(
            text=f"*Xin chào,* 🥀\n  *Đây là {BOT_NAME}*"
            "\n*Bot quản lý nhóm Telegram mạnh mẽ giúp bạn điều hành nhóm dễ dàng và bảo vệ nhóm khỏi spam và lừa đảo.*"
            "\n*Được viết bằng Python với cơ sở dữ liệu SQLAlchemy và MongoDB.*"
            "\n\n────────────────────"
            f"\n*➻ Thời gian hoạt động »* {uptime}"
            f"\n*➻ Người dùng »* {sql.num_users()}"
            f"\n*➻ Nhóm chat »* {sql.num_chats()}"
            "\n────────────────────"
            "\n\n➲  Hạn chế và quản lý quyền thành viên."
            "\n➲  Hệ thống chống spam (Anti-Flood) nâng cao."
            "\n➲  Chào mừng thành viên mới tùy chỉnh và thiết lập nội quy nhóm."
            "\n➲  Hệ thống cảnh cáo tự động (cấm chat, chặn, đuổi khỏi nhóm khi đạt giới hạn)."
            "\n➲  Lưu trữ ghi chú, danh sách đen và tự động phản hồi theo từ khóa."
            f"\n\n➻ Nhấn vào các nút bên dưới để xem hướng dẫn và thông tin chi tiết về {BOT_NAME}.",
            parse_mode=ParseMode.MARKDOWN,
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            text="Hỗ trợ", callback_data="fallen_support"
                        ),
                        InlineKeyboardButton(
                            text="Danh sách lệnh", callback_data="help_back"
                        ),
                    ],
                    [
                        InlineKeyboardButton(
                            text="Nhà phát triển", url=f"tg://user?id={PRIMARY_OWNER_ID}"
                        ),
                        InlineKeyboardButton(
                            text="Mã nguồn",
                            callback_data="source_",
                        ),
                    ],
                    [
                        InlineKeyboardButton(text="◁ Quay lại", callback_data="fallen_back"),
                    ],
                ]
            ),
        )
    elif query.data == "fallen_support":
        query.message.edit_text(
            text="*๏ Nhấn vào các nút bên dưới để nhận trợ giúp và thông tin thêm về bot.*"
            f"\n\nNếu bạn phát hiện lỗi của {BOT_NAME} hoặc muốn đóng góp ý kiến, vui lòng báo cáo tại nhóm hỗ trợ.",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            text="Nhóm hỗ trợ", url=f"https://t.me/{SUPPORT_CHAT}"
                        ),
                        InlineKeyboardButton(
                            text="Cập nhật", url=f"https://t.me/{SUPPORT_CHAT}"
                        ),
                    ],
                    [
                        InlineKeyboardButton(
                            text="Nhà phát triển", url=f"tg://user?id={PRIMARY_OWNER_ID}"
                        ),
                        InlineKeyboardButton(
                            text="GitHub",
                            url="https://github.com/AnonymousX1025",
                        ),
                    ],
                    [
                        InlineKeyboardButton(text="◁ Quay lại", callback_data="fallen_"),
                    ],
                ]
            ),
        )
    elif query.data == "fallen_back":
        query.message.edit_text(
            PM_START_TEXT,
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.MARKDOWN,
            timeout=60,
            disable_web_page_preview=True,
        )


def Source_about_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    if query.data == "source_":
        query.message.edit_text(
            text=f"""
*Xin chào,
 Đây là {BOT_NAME},
một bot quản lý nhóm Telegram mã nguồn mở.*

Được viết bằng Python với sự hỗ trợ của : [Python-Telegram-Bot](https://github.com/python-telegram-bot/python-telegram-bot)
và sử dụng cơ sở dữ liệu [SQLAlchemy](https://www.sqlalchemy.org) cùng [MongoDB](https://cloud.mongodb.com).


*Mã nguồn gốc :* [GitHub](https://github.com/AnonymousX1025/FallenRobot)


{BOT_NAME} được cấp phép theo giấy phép [MIT License](https://github.com/AnonymousX1025/FallenRobot/blob/master/LICENSE).
© 2022 - 2023 | [Nhóm hỗ trợ](https://t.me/{SUPPORT_CHAT}), bảo lưu mọi quyền.
""",
            parse_mode=ParseMode.MARKDOWN,
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(text="◁ Quay lại", callback_data="source_back")]]
            ),
        )
    elif query.data == "source_back":
        query.message.edit_text(
            PM_START_TEXT,
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.MARKDOWN,
            timeout=60,
            disable_web_page_preview=True,
        )


def get_help(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    args = update.effective_message.text.split(None, 1)

    if not chat or not user:
        return

    if chat.type != chat.PRIVATE:
        if not _check_group_admin_live(chat, user.id):
            return
        update.effective_message.reply_text(
            "Vui lòng sử dụng lệnh ở chat cá nhân"
        )
        try:
            update.effective_message.delete()
        except Exception:
            pass
        return

    if not _is_any_group_admin(context.bot, user.id):
        update.effective_message.reply_text("Bạn đã là thành viên nhóm Nơi Lạnh Nhì")
        return

    if len(args) >= 2:
        query_name = args[1].lower()
        if query_name == "games":
            text = (
                "🎮 *Danh sách Games*\n\n"
                "Chọn một trò chơi bên dưới để xem hướng dẫn luật chơi và các lệnh:"
            )
            send_help(chat.id, text, build_games_menu_keyboard())
            return
        if query_name in GAME_MODULES:
            text = (
                "🎮 *Hướng dẫn trò chơi {}*:\n".format(
                    GAME_MODULES[query_name].__mod_name__
                )
                + GAME_MODULES[query_name].__help__
            )
            send_help(
                chat.id,
                text,
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton(text="◁ Quay lại", callback_data="help_games")]]
                ),
            )
            return
        if query_name in HELPABLE:
            text = (
                "Đây là hướng dẫn chi tiết cho module *{}*:\n".format(
                    HELPABLE[query_name].__mod_name__
                )
                + HELPABLE[query_name].__help__
            )
            send_help(
                chat.id,
                text,
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton(text="◁ Quay lại", callback_data="help_back")]]
                ),
            )
            return

    send_help(chat.id, HELP_STRINGS)


def send_settings(chat_id, user_id, user=False):
    if user:
        if USER_SETTINGS:
            settings = "\n\n".join(
                "*{}*:\n{}".format(mod.__mod_name__, mod.__user_settings__(user_id))
                for mod in USER_SETTINGS.values()
            )
            dispatcher.bot.send_message(
                user_id,
                "Đây là các cài đặt cá nhân hiện tại của bạn:" + "\n\n" + settings,
                parse_mode=ParseMode.MARKDOWN,
            )

        else:
            dispatcher.bot.send_message(
                user_id,
                "Hiện không có cài đặt cá nhân nào khả dụng.",
                parse_mode=ParseMode.MARKDOWN,
            )

    else:
        if CHAT_SETTINGS:
            chat_name = dispatcher.bot.getChat(chat_id).title
            dispatcher.bot.send_message(
                user_id,
                text="Bạn muốn kiểm tra cài đặt của module nào cho nhóm {}?".format(
                    chat_name
                ),
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(0, CHAT_SETTINGS, "stngs", chat=chat_id)
                ),
            )
        else:
            dispatcher.bot.send_message(
                user_id,
                "Không tìm thấy cài đặt nào cho cuộc trò chuyện này.\nHãy gửi lệnh này "
                "trong nhóm mà bạn làm quản trị viên để xem cài đặt!",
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
            text = "*{}* đang có các cài đặt sau cho module *{}*:\n\n".format(
                escape_markdown(chat.title), CHAT_SETTINGS[module].__mod_name__
            ) + CHAT_SETTINGS[module].__chat_settings__(chat_id, user.id)
            query.message.reply_text(
                text=text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                text="◁ Quay lại",
                                callback_data="stngs_back({})".format(chat_id),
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
                "Xin chào! Nhóm {} có khá nhiều mục cài đặt - hãy chọn mục bạn muốn điều chỉnh.".format(
                    chat.title
                ),
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(
                        curr_page - 1, CHAT_SETTINGS, "stngs", chat=chat_id
                    )
                ),
            )

        elif next_match:
            chat_id = next_match.group(1)
            next_page = int(next_match.group(2))
            chat = bot.get_chat(chat_id)
            query.message.reply_text(
                "Xin chào! Nhóm {} có khá nhiều mục cài đặt - hãy chọn mục bạn muốn điều chỉnh.".format(
                    chat.title
                ),
                reply_markup=InlineKeyboardMarkup(
                    paginate_modules(
                        next_page + 1, CHAT_SETTINGS, "stngs", chat=chat_id
                    )
                ),
            )

        elif back_match:
            chat_id = back_match.group(1)
            chat = bot.get_chat(chat_id)
            query.message.reply_text(
                text="Xin chào! Nhóm {} có khá nhiều mục cài đặt - hãy chọn mục bạn muốn điều chỉnh.".format(
                    escape_markdown(chat.title)
                ),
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
        if _check_group_admin_live(chat, user.id):
            text = "Nhấn vào đây để mở bảng cài đặt của nhóm này và của riêng bạn."
            msg.reply_text(
                text,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                text="Cài đặt",
                                url="t.me/{}?start=stngs_{}".format(
                                    context.bot.username, chat.id
                                ),
                            )
                        ]
                    ]
                ),
            )
        else:
            text = "Nhấn vào đây để kiểm tra cài đặt của bạn."
            msg.reply_text(text)

    else:
        send_settings(chat.id, user.id, True)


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


# ==============================================================================
# TỰ ĐỘNG XÓA LỆNH CŨ CỦA TỪNG ADMIN NẾU DÙNG LỆNH THỨ 2 TRONG VÒNG 5 PHÚT (300s)
# ==============================================================================
ADMIN_LAST_CMD = {}
ADMIN_CMD_WINDOW_SECONDS = 300
MAX_ADMIN_CMD_ENTRIES = 5000


def track_admin_commands(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not chat or not user or not msg or not msg.text:
        return

    if chat.type not in ("group", "supergroup"):
        return

    if user.is_bot:
        return

    text = msg.text.strip()
    if len(text) < 2 or not text.startswith(("/", "!")):
        return

    if not _check_group_admin_live(chat, user.id):
        return

    now = time.time()
    key = (chat.id, user.id)
    prev_entry = ADMIN_LAST_CMD.get(key)

    if prev_entry:
        prev_msg_id, prev_ts = prev_entry
        if prev_msg_id != msg.message_id and (now - prev_ts) <= ADMIN_CMD_WINDOW_SECONDS:
            try:
                context.bot.delete_message(chat_id=chat.id, message_id=prev_msg_id)
            except Exception:
                pass

    if len(ADMIN_LAST_CMD) >= MAX_ADMIN_CMD_ENTRIES:
        expired_cmds = [
            k
            for k, (_, ts) in ADMIN_LAST_CMD.items()
            if (now - ts) > ADMIN_CMD_WINDOW_SECONDS
        ]
        for k in expired_cmds:
            ADMIN_LAST_CMD.pop(k, None)
        if len(ADMIN_LAST_CMD) >= MAX_ADMIN_CMD_ENTRIES:
            for k in list(ADMIN_LAST_CMD.keys())[: len(ADMIN_LAST_CMD) // 5]:
                ADMIN_LAST_CMD.pop(k, None)

    ADMIN_LAST_CMD.pop(key, None)
    ADMIN_LAST_CMD[key] = (msg.message_id, now)


# ==============================================================================
# TỰ ĐỘNG XÓA TIN NHẮN HỆ THỐNG TRƯỚC ĐÓ CỦA BOT
# (BẢO VỆ TUYỆT ĐỐI MỌI TIN NHẮN CỦA BOT BẮT ĐẦU BẰNG "[...]" Ở TẤT CẢ MODULE)
# ==============================================================================
LAST_BOT_MSG = {}
PROTECTED_BRACKET_RE = re.compile(r"^\[[^\]]+\]")
PROTECTED_BOT_MSG_IDS = set()

_orig_bot_send_message = Bot.send_message
_orig_bot_send_photo = Bot.send_photo
_orig_bot_send_video = Bot.send_video
_orig_bot_send_animation = Bot.send_animation
_orig_bot_send_document = Bot.send_document
_orig_bot_delete_message = Bot.delete_message


def _is_protected_bracket_text(text_val) -> bool:
    if not isinstance(text_val, str):
        return False
    stripped = text_val.lstrip()
    return bool(PROTECTED_BRACKET_RE.match(stripped))


def _register_protected_msg(chat_id, sent_msg):
    if sent_msg and isinstance(chat_id, int):
        PROTECTED_BOT_MSG_IDS.add((chat_id, sent_msg.message_id))
        if len(PROTECTED_BOT_MSG_IDS) > 5000:
            PROTECTED_BOT_MSG_IDS.pop()


def _track_and_cleanup_bot_msg(bot_instance, chat_id, sent_msg):
    try:
        if isinstance(chat_id, int) and chat_id < 0 and sent_msg:
            prev_msg_id = LAST_BOT_MSG.get(chat_id)
            if (
                prev_msg_id
                and prev_msg_id != sent_msg.message_id
                and (chat_id, prev_msg_id) not in PROTECTED_BOT_MSG_IDS
            ):
                try:
                    _orig_bot_delete_message(
                        bot_instance, chat_id=chat_id, message_id=prev_msg_id
                    )
                except Exception:
                    pass
            if len(LAST_BOT_MSG) >= 5000:
                for cid in list(LAST_BOT_MSG.keys())[:1000]:
                    LAST_BOT_MSG.pop(cid, None)
            LAST_BOT_MSG.pop(chat_id, None)
            LAST_BOT_MSG[chat_id] = sent_msg.message_id
    except Exception:
        pass


def _wrapped_bot_send_message(self, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    text_val = kwargs.get("text") if "text" in kwargs else (args[1] if len(args) > 1 else None)
    is_protected = _is_protected_bracket_text(text_val)

    sent = _orig_bot_send_message(self, *args, **kwargs)

    chat_id = kwargs.get("chat_id") if "chat_id" in kwargs else (args[0] if args else None)
    if is_protected:
        _register_protected_msg(chat_id, sent)
        return sent

    if not skip_cleanup:
        _track_and_cleanup_bot_msg(self, chat_id, sent)
    return sent


def _wrapped_bot_delete_message(self, *args, **kwargs):
    chat_id = kwargs.get("chat_id") if "chat_id" in kwargs else (args[0] if args else None)
    message_id = (
        kwargs.get("message_id") if "message_id" in kwargs else (args[1] if len(args) > 1 else None)
    )
    if isinstance(chat_id, int) and isinstance(message_id, int):
        if (chat_id, message_id) in PROTECTED_BOT_MSG_IDS:
            return True
    return _orig_bot_delete_message(self, *args, **kwargs)


def _wrapped_bot_send_photo(self, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    caption_val = kwargs.get("caption")
    is_protected = _is_protected_bracket_text(caption_val)

    sent = _orig_bot_send_photo(self, *args, **kwargs)
    chat_id = kwargs.get("chat_id") if "chat_id" in kwargs else (args[0] if args else None)
    if is_protected:
        _register_protected_msg(chat_id, sent)
        return sent

    if not skip_cleanup:
        _track_and_cleanup_bot_msg(self, chat_id, sent)
    return sent


def _wrapped_bot_send_video(self, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    caption_val = kwargs.get("caption")
    is_protected = _is_protected_bracket_text(caption_val)

    sent = _orig_bot_send_video(self, *args, **kwargs)
    chat_id = kwargs.get("chat_id") if "chat_id" in kwargs else (args[0] if args else None)
    if is_protected:
        _register_protected_msg(chat_id, sent)
        return sent

    if not skip_cleanup:
        _track_and_cleanup_bot_msg(self, chat_id, sent)
    return sent


def _wrapped_bot_send_animation(self, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    caption_val = kwargs.get("caption")
    is_protected = _is_protected_bracket_text(caption_val)

    sent = _orig_bot_send_animation(self, *args, **kwargs)
    chat_id = kwargs.get("chat_id") if "chat_id" in kwargs else (args[0] if args else None)
    if is_protected:
        _register_protected_msg(chat_id, sent)
        return sent

    if not skip_cleanup:
        _track_and_cleanup_bot_msg(self, chat_id, sent)
    return sent


def _wrapped_bot_send_document(self, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    caption_val = kwargs.get("caption")
    is_protected = _is_protected_bracket_text(caption_val)

    sent = _orig_bot_send_document(self, *args, **kwargs)
    chat_id = kwargs.get("chat_id") if "chat_id" in kwargs else (args[0] if args else None)
    if is_protected:
        _register_protected_msg(chat_id, sent)
        return sent

    if not skip_cleanup:
        _track_and_cleanup_bot_msg(self, chat_id, sent)
    return sent


Bot.send_message = _wrapped_bot_send_message
Bot.send_photo = _wrapped_bot_send_photo
Bot.send_video = _wrapped_bot_send_video
Bot.send_animation = _wrapped_bot_send_animation
Bot.send_document = _wrapped_bot_send_document
Bot.delete_message = _wrapped_bot_delete_message


# ==============================================================================
# PATCH THÊM CÁC PHƯƠNG THỨC Message.reply_* ĐỂ HỖ TRỢ skip_cleanup=True
# ==============================================================================
_orig_msg_reply_text = Message.reply_text
_orig_msg_reply_photo = Message.reply_photo
_orig_msg_reply_video = Message.reply_video
_orig_msg_reply_animation = Message.reply_animation
_orig_msg_reply_document = Message.reply_document


def _wrapped_msg_reply_text(self, text, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    quote = kwargs.pop("quote", True)
    if quote and "reply_to_message_id" not in kwargs:
        kwargs["reply_to_message_id"] = self.message_id
    return self.bot.send_message(
        chat_id=self.chat_id,
        text=text,
        skip_cleanup=skip_cleanup,
        *args,
        **kwargs,
    )


def _wrapped_msg_reply_photo(self, photo, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    quote = kwargs.pop("quote", True)
    if quote and "reply_to_message_id" not in kwargs:
        kwargs["reply_to_message_id"] = self.message_id
    return self.bot.send_photo(
        chat_id=self.chat_id,
        photo=photo,
        skip_cleanup=skip_cleanup,
        *args,
        **kwargs,
    )


def _wrapped_msg_reply_video(self, video, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    quote = kwargs.pop("quote", True)
    if quote and "reply_to_message_id" not in kwargs:
        kwargs["reply_to_message_id"] = self.message_id
    return self.bot.send_video(
        chat_id=self.chat_id,
        video=video,
        skip_cleanup=skip_cleanup,
        *args,
        **kwargs,
    )


def _wrapped_msg_reply_animation(self, animation, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    quote = kwargs.pop("quote", True)
    if quote and "reply_to_message_id" not in kwargs:
        kwargs["reply_to_message_id"] = self.message_id
    return self.bot.send_animation(
        chat_id=self.chat_id,
        animation=animation,
        skip_cleanup=skip_cleanup,
        *args,
        **kwargs,
    )


def _wrapped_msg_reply_document(self, document, *args, **kwargs):
    skip_cleanup = kwargs.pop("skip_cleanup", False)
    quote = kwargs.pop("quote", True)
    if quote and "reply_to_message_id" not in kwargs:
        kwargs["reply_to_message_id"] = self.message_id
    return self.bot.send_document(
        chat_id=self.chat_id,
        document=document,
        skip_cleanup=skip_cleanup,
        *args,
        **kwargs,
    )


Message.reply_text = _wrapped_msg_reply_text
Message.reply_photo = _wrapped_msg_reply_photo
Message.reply_video = _wrapped_msg_reply_video
Message.reply_animation = _wrapped_msg_reply_animation
Message.reply_document = _wrapped_msg_reply_document


def _memory_cleanup_job(context: CallbackContext):
    gc.collect()


def main():
    start_handler = CustomCommandHandler("start", start, run_async=True)

    help_handler = CustomCommandHandler("help", get_help, run_async=True)
    help_callback_handler = CallbackQueryHandler(
        help_button, pattern=r"help_.*", run_async=True
    )

    settings_handler = CustomCommandHandler("settings", get_settings, run_async=True)
    settings_callback_handler = CallbackQueryHandler(
        settings_button, pattern=r"stngs_", run_async=True
    )

    about_callback_handler = CallbackQueryHandler(
        Fallen_about_callback, pattern=r"fallen_", run_async=True
    )
    source_callback_handler = CallbackQueryHandler(
        Source_about_callback, pattern=r"source_", run_async=True
    )

    migrate_handler = MessageHandler(Filters.status_update.migrate, migrate_chats)

    admin_cmd_tracker = MessageHandler(
        Filters.text & Filters.chat_type.groups & ~Filters.update.edited_message,
        track_admin_commands,
        run_async=True,
    )

    dispatcher.add_handler(admin_cmd_tracker, group=-5)
    dispatcher.add_handler(start_handler)
    dispatcher.add_handler(help_handler)
    dispatcher.add_handler(about_callback_handler)
    dispatcher.add_handler(source_callback_handler)
    dispatcher.add_handler(settings_handler)
    dispatcher.add_handler(help_callback_handler)
    dispatcher.add_handler(settings_callback_handler)
    dispatcher.add_handler(migrate_handler)

    dispatcher.add_error_handler(error_callback)

    if updater and updater.job_queue:
        updater.job_queue.run_repeating(
            _memory_cleanup_job,
            interval=600,
            first=600,
            name="memory_cleanup_job",
        )

    LOGGER.info("Using long polling (PTB-only lightweight mode).")
    updater.start_polling(timeout=15, read_latency=4, drop_pending_updates=True)
    updater.idle()


if __name__ == "__main__":
    LOGGER.info("Successfully loaded modules: " + str(ALL_MODULES))
    main()
