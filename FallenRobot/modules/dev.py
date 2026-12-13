import os
import sys
from contextlib import suppress

from telegram import ParseMode, TelegramError, Update
from telegram.error import Unauthorized
from telegram.ext import CallbackContext, CommandHandler

from FallenRobot import OWNER_ID, dispatcher


def _is_owner(user) -> bool:
    return bool(user and OWNER_ID and int(user.id) == int(OWNER_ID))


def leave(update: Update, context: CallbackContext):
    if not _is_owner(update.effective_user):
        return

    bot = context.bot
    args = context.args or []
    if not args or not args[0].lstrip("-").isdigit():
        update.effective_message.reply_text(
            "Vui lòng nhập ID nhóm hợp lệ (ví dụ: <code>/leave -100123456789</code>).",
            parse_mode=ParseMode.HTML,
        )
        return

    chat_id = int(args[0])
    try:
        bot.leave_chat(chat_id)
    except TelegramError as exc:
        update.effective_message.reply_text(
            f"❌ Không thể rời khỏi nhóm <code>{chat_id}</code> ({exc.message}).",
            parse_mode=ParseMode.HTML,
        )
        return

    with suppress(Unauthorized):
        update.effective_message.reply_text(
            f"✅ Bot đã rời khỏi nhóm <code>{chat_id}</code>.",
            parse_mode=ParseMode.HTML,
        )


def restart(update: Update, context: CallbackContext):
    if not _is_owner(update.effective_user):
        return

    update.effective_message.reply_text("🔄 Đang khởi động lại tiến trình bot...")
    os.execl(sys.executable, sys.executable, "-m", "FallenRobot")


LEAVE_HANDLER = CommandHandler("leave", leave, run_async=True)
RESTART_HANDLER = CommandHandler("reboot", restart, run_async=True)

dispatcher.add_handler(LEAVE_HANDLER)
dispatcher.add_handler(RESTART_HANDLER)

__mod_name__ = "Hệ Thống"
__handlers__ = [LEAVE_HANDLER, RESTART_HANDLER]
