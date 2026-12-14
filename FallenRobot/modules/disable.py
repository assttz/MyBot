import importlib
from typing import Union

from telegram import ParseMode, Update
from telegram.ext import (
    CallbackContext,
    CommandHandler,
    Filters,
    MessageHandler,
    RegexHandler,
)
from telegram.utils.helpers import escape_markdown

from FallenRobot import DEV_USERS, DRAGONS, OWNER_ID, dispatcher
from FallenRobot.modules.helper_funcs.handlers import (
    CMD_STARTERS,
    CustomCommandHandler,
    SpamChecker,
    _is_globally_blocked,
    match_custom_filter,
)
from FallenRobot.modules.helper_funcs.misc import is_module_loaded

FILENAME = __name__.rsplit(".", 1)[-1]

if is_module_loaded(FILENAME):
    from FallenRobot.modules.helper_funcs.chat_status import (
        connection_status,
        is_user_admin,
        user_admin,
    )
    from FallenRobot.modules.sql import disable_sql as sql

    DISABLE_CMDS = []
    DISABLE_OTHER = []
    ADMIN_CMDS = []

    class DisableAbleCommandHandler(CustomCommandHandler):
        def __init__(self, command, callback, admin_ok=False, **kwargs):
            super().__init__(command, callback, admin_ok=admin_ok, **kwargs)
            self.admin_ok = admin_ok
            if isinstance(command, str):
                DISABLE_CMDS.append(command.lower())
                if admin_ok:
                    ADMIN_CMDS.append(command.lower())
            else:
                DISABLE_CMDS.extend(c.lower() for c in command)
                if admin_ok:
                    ADMIN_CMDS.extend(c.lower() for c in command)

        def check_update(self, update):
            if not isinstance(update, Update) or not update.effective_message:
                return None

            if not self._allow_edit and update.edited_message:
                return None

            if _is_globally_blocked(update):
                return None

            message = update.effective_message
            if not message.text or len(message.text) < 2:
                return None

            fst_word = message.text.split(None, 1)[0]
            if len(fst_word) < 2 or not any(
                fst_word.startswith(start) for start in CMD_STARTERS
            ):
                return None

            args = message.text.split()[1:]
            command_parts = fst_word[1:].split("@")
            cmd_name = command_parts[0].lower()
            target_bot = (
                command_parts[1].lower()
                if len(command_parts) > 1 and command_parts[1]
                else (message.bot.username or "").lower()
            )
            bot_uname = (message.bot.username or "").lower()

            if cmd_name not in self.command:
                return None
            if bot_uname and target_bot != bot_uname:
                return None

            if not match_custom_filter(self._custom_filters, update):
                return None

            chat = update.effective_chat
            user = update.effective_user
            user_id = chat.id if (user and user.id == 1087968824 and chat) else (user.id if user else None)

            if SpamChecker.check_user(user_id):
                return None

            if chat and sql.is_command_disabled(chat.id, cmd_name):
                privileged = {int(x) for x in ([OWNER_ID] + list(DRAGONS or []) + list(DEV_USERS or [])) if x}
                is_priv = bool(user and (user.id in privileged or user.id == 1087968824))
                can_bypass = cmd_name in ADMIN_CMDS and (
                    is_priv or (user and is_user_admin(chat, user.id))
                )
                if not can_bypass:
                    return None

            return args, True

    class DisableAbleMessageHandler(MessageHandler):
        def __init__(self, filters, callback, friendly, **kwargs):
            super().__init__(filters, callback, **kwargs)
            DISABLE_OTHER.append(friendly)
            self.friendly = friendly
            if filters:
                self.filters = Filters.update.messages & filters
            else:
                self.filters = Filters.update.messages

        def check_update(self, update):
            chat = update.effective_chat
            message = update.effective_message
            filter_result = self.filters(update)

            try:
                args = message.text.split()[1:]
            except Exception:
                args = []

            if super().check_update(update):
                if chat and sql.is_command_disabled(chat.id, self.friendly):
                    return None
                return args, filter_result

    class DisableAbleRegexHandler(RegexHandler):
        def __init__(self, pattern, callback, friendly="", filters=None, **kwargs):
            super().__init__(pattern, callback, filters, **kwargs)
            DISABLE_OTHER.append(friendly)
            self.friendly = friendly

        def check_update(self, update):
            chat = update.effective_chat
            if super().check_update(update):
                if chat and sql.is_command_disabled(chat.id, self.friendly):
                    return None
                return True

    @connection_status
    @user_admin
    def disable(update: Update, context: CallbackContext):
        args = context.args
        chat = update.effective_chat
        if len(args) >= 1:
            disable_cmd = args[0]
            if disable_cmd.startswith(CMD_STARTERS):
                disable_cmd = disable_cmd[1:]

            if disable_cmd.lower() in set(DISABLE_CMDS + DISABLE_OTHER):
                sql.disable_command(chat.id, str(disable_cmd).lower())
                update.effective_message.reply_text(
                    f"Đã vô hiệu hóa lệnh `{disable_cmd}` trong nhóm.",
                    parse_mode=ParseMode.MARKDOWN,
                )
            else:
                update.effective_message.reply_text("Lệnh này không thể vô hiệu hóa.")
        else:
            update.effective_message.reply_text("Vui lòng nhập tên lệnh bạn muốn vô hiệu hóa.")

    @connection_status
    @user_admin
    def disable_module(update: Update, context: CallbackContext):
        args = context.args
        chat = update.effective_chat
        if len(args) >= 1:
            disable_module_name = "FallenRobot.modules." + args[0].rsplit(".", 1)[0]

            try:
                module = importlib.import_module(disable_module_name)
            except Exception:
                update.effective_message.reply_text("Module này không tồn tại!")
                return

            try:
                command_list = module.__command_list__
            except Exception:
                update.effective_message.reply_text(
                    "Module này không có danh sách lệnh hỗ trợ vô hiệu hóa!"
                )
                return

            disabled_cmds = []
            failed_disabled_cmds = []

            for disable_cmd in command_list:
                if disable_cmd.startswith(CMD_STARTERS):
                    disable_cmd = disable_cmd[1:]

                if disable_cmd.lower() in set(DISABLE_CMDS + DISABLE_OTHER):
                    sql.disable_command(chat.id, str(disable_cmd).lower())
                    disabled_cmds.append(disable_cmd)
                else:
                    failed_disabled_cmds.append(disable_cmd)

            if disabled_cmds:
                disabled_cmds_string = ", ".join(disabled_cmds)
                update.effective_message.reply_text(
                    f"Đã vô hiệu hóa các lệnh: `{disabled_cmds_string}`",
                    parse_mode=ParseMode.MARKDOWN,
                )

            if failed_disabled_cmds:
                failed_disabled_cmds_string = ", ".join(failed_disabled_cmds)
                update.effective_message.reply_text(
                    f"Các lệnh `{failed_disabled_cmds_string}` không thể vô hiệu hóa.",
                    parse_mode=ParseMode.MARKDOWN,
                )
        else:
            update.effective_message.reply_text("Vui lòng nhập tên module bạn muốn vô hiệu hóa.")

    @connection_status
    @user_admin
    def enable(update: Update, context: CallbackContext):
        args = context.args
        chat = update.effective_chat
        if len(args) >= 1:
            enable_cmd = args[0]
            if enable_cmd.startswith(CMD_STARTERS):
                enable_cmd = enable_cmd[1:]

            if sql.enable_command(chat.id, enable_cmd.lower()):
                update.effective_message.reply_text(
                    f"Đã kích hoạt lại lệnh `{enable_cmd}`.",
                    parse_mode=ParseMode.MARKDOWN,
                )
            else:
                update.effective_message.reply_text("Lệnh này hiện không bị vô hiệu hóa.")
        else:
            update.effective_message.reply_text("Vui lòng nhập tên lệnh bạn muốn kích hoạt lại.")

    @connection_status
    @user_admin
    def enable_module(update: Update, context: CallbackContext):
        args = context.args
        chat = update.effective_chat

        if len(args) >= 1:
            enable_module_name = "FallenRobot.modules." + args[0].rsplit(".", 1)[0]

            try:
                module = importlib.import_module(enable_module_name)
            except Exception:
                update.effective_message.reply_text("Module này không tồn tại!")
                return

            try:
                command_list = module.__command_list__
            except Exception:
                update.effective_message.reply_text(
                    "Module này không có danh sách lệnh!"
                )
                return

            enabled_cmds = []
            failed_enabled_cmds = []

            for enable_cmd in command_list:
                if enable_cmd.startswith(CMD_STARTERS):
                    enable_cmd = enable_cmd[1:]

                if sql.enable_command(chat.id, enable_cmd.lower()):
                    enabled_cmds.append(enable_cmd)
                else:
                    failed_enabled_cmds.append(enable_cmd)

            if enabled_cmds:
                enabled_cmds_string = ", ".join(enabled_cmds)
                update.effective_message.reply_text(
                    f"Đã kích hoạt lại các lệnh: `{enabled_cmds_string}`",
                    parse_mode=ParseMode.MARKDOWN,
                )

            if failed_enabled_cmds:
                failed_enabled_cmds_string = ", ".join(failed_enabled_cmds)
                update.effective_message.reply_text(
                    f"Các lệnh `{failed_enabled_cmds_string}` vốn chưa bị vô hiệu hóa.",
                    parse_mode=ParseMode.MARKDOWN,
                )
        else:
            update.effective_message.reply_text("Vui lòng nhập tên module bạn muốn kích hoạt lại.")

    @connection_status
    @user_admin
    def list_cmds(update: Update, context: CallbackContext):
        if DISABLE_CMDS + DISABLE_OTHER:
            result = ""
            for cmd in set(DISABLE_CMDS + DISABLE_OTHER):
                result += f" - `{escape_markdown(cmd)}`\n"
            update.effective_message.reply_text(
                f"Danh sách các lệnh có thể bật/tắt:\n{result}",
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            update.effective_message.reply_text("Hiện không có lệnh nào có thể vô hiệu hóa.")

    def build_curr_disabled(chat_id: Union[str, int]) -> str:
        disabled = sql.get_all_disabled(chat_id)
        if not disabled:
            return "Hiện không có lệnh nào bị vô hiệu hóa!"

        result = ""
        for cmd in disabled:
            result += " - `{}`\n".format(escape_markdown(cmd))
        return "Danh sách các lệnh đang bị vô hiệu hóa trong nhóm:\n{}".format(result)

    @connection_status
    def commands(update: Update, context: CallbackContext):
        chat = update.effective_chat
        update.effective_message.reply_text(
            build_curr_disabled(chat.id), parse_mode=ParseMode.MARKDOWN
        )

    def __stats__():
        return f"• {sql.num_disabled()} lệnh bị vô hiệu hóa, trên tổng số {sql.num_chats()} nhóm chat."

    def __migrate__(old_chat_id, new_chat_id):
        sql.migrate_chat(old_chat_id, new_chat_id)

    def __chat_settings__(chat_id, user_id):
        return build_curr_disabled(chat_id)

    DISABLE_HANDLER = CommandHandler("disable", disable, run_async=True)
    DISABLE_MODULE_HANDLER = CommandHandler(
        "disablemodule", disable_module, run_async=True
    )
    ENABLE_HANDLER = CommandHandler("enable", enable, run_async=True)
    ENABLE_MODULE_HANDLER = CommandHandler(
        "enablemodule", enable_module, run_async=True
    )
    COMMANDS_HANDLER = CommandHandler(["cmds", "disabled"], commands, run_async=True)
    TOGGLE_HANDLER = CommandHandler("listcmds", list_cmds, run_async=True)

    dispatcher.add_handler(DISABLE_HANDLER)
    dispatcher.add_handler(DISABLE_MODULE_HANDLER)
    dispatcher.add_handler(ENABLE_HANDLER)
    dispatcher.add_handler(ENABLE_MODULE_HANDLER)
    dispatcher.add_handler(COMMANDS_HANDLER)
    dispatcher.add_handler(TOGGLE_HANDLER)

    __help__ = """
 ❍ /cmds*:* Kiểm tra danh sách các lệnh đang bị vô hiệu hóa trong nhóm.

*Chỉ dành cho Quản trị viên:*
 ❍ /enable <tên lệnh>*:* Kích hoạt lại một lệnh đã tắt.
 ❍ /disable <tên lệnh>*:* Vô hiệu hóa một lệnh đối với thành viên thường.
 ❍ /enablemodule <tên module>*:* Kích hoạt lại toàn bộ lệnh thuộc một module.
 ❍ /disablemodule <tên module>*:* Vô hiệu hóa toàn bộ lệnh thuộc một module.
 ❍ /listcmds*:* Xem danh sách tất cả các lệnh có thể bật/tắt.
"""

    __mod_name__ = "Disable"

else:
    DisableAbleCommandHandler = CustomCommandHandler
    DisableAbleRegexHandler = RegexHandler
    DisableAbleMessageHandler = MessageHandler
