import html

from telegram import ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CommandHandler, Filters
from telegram.utils.helpers import mention_html

from FallenRobot import (
    DEMONS,
    DEV_USERS,
    DRAGONS,
    LOGGER,
    OWNER_ID,
    TIGERS,
    WOLVES,
    dispatcher,
)
from FallenRobot.modules.disable import DisableAbleCommandHandler
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    can_delete,
    can_restrict,
    connection_status,
    is_user_admin,
    is_user_ban_protected,
    is_user_in_chat,
    user_admin,
    user_can_ban,
)
from FallenRobot.modules.helper_funcs.extraction import extract_user_and_text
from FallenRobot.modules.log_channel import gloggable, loggable


def delete_admin_cmd(chat, message):
    """Tự động xóa tin nhắn lệnh của Admin trong nhóm chat sau khi thực thi."""
    if chat.type != "private":
        try:
            message.delete()
        except BadRequest:
            pass


@connection_status
@bot_admin
@can_restrict
@user_admin
@user_can_ban
@loggable
def ban(update: Update, context: CallbackContext) -> str:
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    log_message = ""
    bot = context.bot
    args = context.args
    user_id, reason = extract_user_and_text(message, args)

    if not user_id:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người cần cấm."
        )
        delete_admin_cmd(chat, message)
        return log_message

    target_user = None
    member = None
    try:
        member = chat.get_member(user_id)
        target_user = member.user
    except BadRequest as excp:
        if excp.message != "User not found":
            raise
        try:
            target_user = bot.get_chat(user_id)
        except BadRequest:
            message.reply_text("Không tìm thấy người dùng này.")
            delete_admin_cmd(chat, message)
            return log_message

    if user_id == bot.id:
        message.reply_text("Tôi không thể tự cấm chính mình!")
        delete_admin_cmd(chat, message)
        return log_message

    if member and is_user_ban_protected(chat, user_id, member) and user.id not in DEV_USERS:
        if user_id == OWNER_ID:
            message.reply_text("Không thể cấm chủ sở hữu bot!")
        elif user_id in DEV_USERS:
            message.reply_text("Không thể cấm nhà phát triển bot.")
        elif user_id in DRAGONS:
            message.reply_text("Người dùng này thuộc cấp quản trị cao nhất, không thể cấm.")
        elif user_id in DEMONS:
            message.reply_text("Người dùng này thuộc đội ngũ hỗ trợ, không thể cấm.")
        elif user_id in TIGERS:
            message.reply_text("Người dùng này thuộc danh sách ưu tiên, không thể cấm.")
        elif user_id in WOLVES:
            message.reply_text("Người dùng này có quyền miễn nhiễm lệnh cấm!")
        else:
            message.reply_text("Người dùng này là Quản trị viên nên không thể bị cấm.")
        delete_admin_cmd(chat, message)
        return log_message

    cmd_text = message.text.split()[0].lower()
    silent = cmd_text.startswith("/sban")
    delete_msg = cmd_text.startswith("/dban")

    if silent and not can_delete(chat, context.bot.id):
        return ""

    target_name = html.escape(target_user.first_name or str(user_id))
    tag_prefix = "SBAN" if silent else ("DBAN" if delete_msg else "BAN")

    log = (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#{tag_prefix}\n"
        f"<b>Người thực hiện:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Người bị cấm:</b> {mention_html(user_id, target_name)} (<code>{user_id}</code>)"
    )
    if reason:
        log += f"\n<b>Lý do:</b> {html.escape(reason)}"

    try:
        chat.ban_member(user_id)

        if silent:
            if message.reply_to_message:
                try:
                    message.reply_to_message.delete()
                except BadRequest:
                    pass
            delete_admin_cmd(chat, message)
            return log

        if delete_msg and can_delete(chat, context.bot.id):
            if message.reply_to_message:
                try:
                    message.reply_to_message.delete()
                except BadRequest:
                    pass

        reply = (
            f"<code>❕</code><b>ĐÃ CẤM THÀNH VIÊN</b>\n"
            f"<code> </code><b>• Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
            f"<code> </code><b>• Thành viên:</b> {mention_html(user_id, target_name)} (<code>{user_id}</code>)"
        )
        if reason:
            reply += f"\n<code> </code><b>• Lý do:</b> {html.escape(reason)}"
        bot.sendMessage(chat.id, reply, parse_mode=ParseMode.HTML)
        delete_admin_cmd(chat, message)
        return log

    except BadRequest as excp:
        if excp.message == "Reply message not found":
            if silent:
                return log
            message.reply_text("Đã cấm thành viên khỏi nhóm!", quote=False)
            delete_admin_cmd(chat, message)
            return log
        else:
            LOGGER.warning(update)
            LOGGER.exception(
                "ERROR banning user %s in chat %s (%s) due to %s",
                user_id,
                chat.title,
                chat.id,
                excp.message,
            )
            message.reply_text("Đã xảy ra lỗi, không thể cấm người dùng này.")
            delete_admin_cmd(chat, message)

    return log_message


@bot_admin
@can_restrict
def kickme(update: Update, context: CallbackContext):
    user_id = update.effective_message.from_user.id
    if is_user_admin(update.effective_chat, user_id):
        update.effective_message.reply_text("Bạn là Quản trị viên nên tôi không thể mời bạn rời nhóm.")
        return

    res = update.effective_chat.unban_member(user_id)
    if res:
        update.effective_message.reply_text("Đã mời bạn rời khỏi nhóm theo yêu cầu.")
    else:
        update.effective_message.reply_text("Không thể thực hiện yêu cầu này.")


@connection_status
@bot_admin
@can_restrict
@user_admin
@user_can_ban
@loggable
def unban(update: Update, context: CallbackContext) -> str:
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    log_message = ""
    bot, args = context.bot, context.args
    user_id, reason = extract_user_and_text(message, args)

    if not user_id:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn."
        )
        delete_admin_cmd(chat, message)
        return log_message

    target_user = None
    try:
        member = chat.get_member(user_id)
        target_user = member.user
    except BadRequest as excp:
        if excp.message != "User not found":
            raise
        try:
            target_user = bot.get_chat(user_id)
        except BadRequest:
            message.reply_text("Không tìm thấy người dùng này.")
            delete_admin_cmd(chat, message)
            return log_message

    if user_id == bot.id:
        message.reply_text("Tôi không bị cấm nên không thể tự gỡ cấm!")
        delete_admin_cmd(chat, message)
        return log_message

    if is_user_in_chat(chat, user_id):
        message.reply_text("Người dùng này hiện vẫn đang ở trong nhóm.")
        delete_admin_cmd(chat, message)
        return log_message

    chat.unban_member(user_id)
    target_name = html.escape(target_user.first_name or str(user_id))
    bot.sendMessage(
        chat.id,
        f"Đã gỡ cấm cho {mention_html(user_id, target_name)}! Người này có thể tham gia lại nhóm.",
        parse_mode=ParseMode.HTML,
    )
    delete_admin_cmd(chat, message)

    log = (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#UNBAN\n"
        f"<b>Người thực hiện:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Người được gỡ cấm:</b> {mention_html(user_id, target_name)} (<code>{user_id}</code>)"
    )
    if reason:
        log += f"\n<b>Lý do:</b> {html.escape(reason)}"

    return log


@connection_status
@bot_admin
@can_restrict
@gloggable
def selfunban(context: CallbackContext, update: Update) -> str:
    message = update.effective_message
    user = update.effective_user
    bot, args = context.bot, context.args
    if user.id not in DRAGONS and user.id not in TIGERS:
        return

    try:
        chat_id = int(args[0])
    except Exception:
        message.reply_text("Vui lòng nhập ID nhóm hợp lệ.")
        return

    chat = bot.get_chat(chat_id)

    try:
        member = chat.get_member(user.id)
    except BadRequest as excp:
        if excp.message == "User not found":
            message.reply_text("Không tìm thấy thông tin của bạn trong nhóm này.")
            return
        else:
            raise

    if is_user_in_chat(chat, user.id):
        message.reply_text("Bạn hiện đã ở trong nhóm rồi.")
        return

    chat.unban_member(user.id)
    message.reply_text("Đã gỡ cấm cho bạn thành công.")

    log = (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#UNBAN\n"
        f"<b>Người thực hiện:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Người được gỡ cấm:</b> {mention_html(member.user.id, html.escape(member.user.first_name))}"
    )

    return log


__help__ = """
 ❍ /kickme*:* Tự rời khỏi nhóm hiện tại.

*Chỉ dành cho Quản trị viên:*
 ❍ /ban <ID / @username / reply> [lý do]*:* Cấm vĩnh viễn thành viên khỏi nhóm.
 ❍ /dban <ID / @username / reply> [lý do]*:* Cấm thành viên và xóa tin nhắn của họ.
 ❍ /sban <ID / @username / reply>*:* Cấm im lặng (xóa lệnh, xóa tin nhắn được reply và không gửi thông báo).
 ❍ /unban <ID / @username / reply>*:* Gỡ cấm cho thành viên để họ có thể tham gia lại nhóm.
"""

BAN_HANDLER = CommandHandler(["ban", "sban", "dban"], ban, run_async=True)
UNBAN_HANDLER = CommandHandler("unban", unban, run_async=True)
ROAR_HANDLER = CommandHandler("roar", selfunban, run_async=True)
KICKME_HANDLER = DisableAbleCommandHandler(
    "kickme", kickme, filters=Filters.chat_type.groups, run_async=True
)

dispatcher.add_handler(BAN_HANDLER)
dispatcher.add_handler(UNBAN_HANDLER)
dispatcher.add_handler(ROAR_HANDLER)
dispatcher.add_handler(KICKME_HANDLER)

__mod_name__ = "Bans"
__handlers__ = [
    BAN_HANDLER,
    UNBAN_HANDLER,
    ROAR_HANDLER,
    KICKME_HANDLER,
]
