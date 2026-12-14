import telegram.ext as tg
import telegram.ext.commandhandler as tg_cmd
import telegram.ext.messagehandler as tg_msg
import telegram.ext.regexhandler as tg_regex
from pyrate_limiter import BucketFullException, Duration, Limiter, Rate
from telegram import Update
from telegram.ext import CommandHandler, Filters, MessageHandler, RegexHandler

import FallenRobot.modules.sql.blacklistusers_sql as sql
from FallenRobot import ALLOW_EXCL, DEMONS, DEV_USERS, DRAGONS, OWNER_ID, TIGERS, WOLVES

if ALLOW_EXCL:
    CMD_STARTERS = ("/", "!")
else:
    CMD_STARTERS = "/"


class AntiSpam:
    def __init__(self):
        self.whitelist = {
            x
            for x in (
                [OWNER_ID]
                + (DEV_USERS or [])
                + (DRAGONS or [])
                + (WOLVES or [])
                + (DEMONS or [])
                + (TIGERS or [])
            )
            if x is not None
        }
        Duration.CUSTOM = 15
        self.sec_limit = Rate(6, Duration.CUSTOM)
        self.min_limit = Rate(20, Duration.MINUTE)
        self.hour_limit = Rate(100, Duration.HOUR)
        self.daily_limit = Rate(1000, Duration.DAY)
        self.rates = [self.sec_limit, self.min_limit, self.hour_limit, self.daily_limit]
        self.limiter = Limiter(self.rates)

    def check_user(self, user) -> bool:
        """Trả về True nếu user bị giới hạn tần suất spam."""
        if user is None or user in self.whitelist:
            return False
        try:
            self.limiter.try_acquire(str(user))
            return False
        except BucketFullException:
            return True
        except Exception:
            return False


SpamChecker = AntiSpam()
MessageHandlerChecker = AntiSpam()


def _is_globally_blocked(update: Update) -> bool:
    """Kiểm tra người gửi có nằm trong danh sách /block toàn cục của Owner không."""
    try:
        user = update.effective_user
        if not user or user.id == OWNER_ID:
            return False
        return sql.is_user_blacklisted(user.id)
    except Exception:
        return False


class CustomCommandHandler(CommandHandler):
    def __init__(self, command, callback, admin_ok=False, allow_edit=False, **kwargs):
        raw_filters = kwargs.pop("filters", None)
        super().__init__(command, callback, **kwargs)
        self._allow_edit = allow_edit
        self._custom_filters = raw_filters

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

        # Kiểm tra filter nhóm / chat riêng trực tiếp (khắc phục lỗi Filters.chat_type.groups trên PTB 13.15)
        if self._custom_filters is not None:
            if self._custom_filters is Filters.chat_type.groups:
                chat = update.effective_chat
                if not chat or chat.type not in ("group", "supergroup"):
                    return None
            elif self._custom_filters is Filters.chat_type.private:
                chat = update.effective_chat
                if not chat or chat.type != "private":
                    return None
            else:
                try:
                    if not self._custom_filters(update):
                        return None
                except Exception:
                    pass

        user_id = update.effective_user.id if update.effective_user else None
        if user_id == 1087968824 and update.effective_chat:
            user_id = update.effective_chat.id

        if SpamChecker.check_user(user_id):
            return None

        return args, True

    def handle_update(self, update, dispatcher, check_result, context=None):
        if context:
            self.collect_additional_context(context, update, dispatcher, check_result)
            return self.callback(update, context)
        else:
            optional_args = self.collect_optional_args(dispatcher, update, check_result)
            return self.callback(dispatcher.bot, update, **optional_args)

    def collect_additional_context(self, context, update, dispatcher, check_result):
        if isinstance(check_result, bool):
            context.args = update.effective_message.text.split()[1:]
        else:
            context.args = check_result[0]
            if isinstance(check_result[1], dict):
                context.update(check_result[1])


class CustomRegexHandler(RegexHandler):
    def __init__(self, pattern, callback, friendly="", **kwargs):
        super().__init__(pattern, callback, **kwargs)

    def check_update(self, update):
        if isinstance(update, Update) and _is_globally_blocked(update):
            return None
        return super().check_update(update)


class CustomMessageHandler(MessageHandler):
    def __init__(self, filters, callback, friendly="", allow_edit=False, **kwargs):
        super().__init__(filters, callback, **kwargs)
        self._allow_edit = allow_edit

    def check_update(self, update):
        if not isinstance(update, Update) or not update.effective_message:
            return None
        if not self._allow_edit and update.edited_message:
            return None
        if _is_globally_blocked(update):
            return None
        return self.filters(update)


# Tự động ánh xạ toàn bộ import `from telegram.ext import CommandHandler / MessageHandler / RegexHandler`
# sang các Custom*Handler đã sửa lỗi ngay khi handlers.py được nạp
tg.CommandHandler = CustomCommandHandler
tg.MessageHandler = CustomMessageHandler
tg.RegexHandler = CustomRegexHandler

tg_cmd.CommandHandler = CustomCommandHandler
tg_msg.MessageHandler = CustomMessageHandler
tg_regex.RegexHandler = CustomRegexHandler
