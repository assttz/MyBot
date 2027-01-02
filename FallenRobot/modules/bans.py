import html
import time
from typing import List, Optional, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ParseMode, Update
from telegram.error import BadRequest, Unauthorized
from telegram.ext import CallbackContext, CommandHandler, Filters
from telegram.utils.helpers import mention_html

from FallenRobot import (
    DEMONS,
    DEV_USERS,
    DRAGONS,
    LOGGER,
    PRIMARY_OWNER_ID,
    TIGERS,
    WOLVES,
    dispatcher,
    is_bot_owner,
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
from FallenRobot.modules.sql.approve_sql import is_approved


def _get_related_chats(bot, chat) -> List[Tuple[int, str, str]]:
    """
    Trả về danh sách các nhóm/kênh liên quan cần đồng bộ ban/unban:
    Mỗi phần tử: (chat_id, title, label_loại).
    Mặc định tự động phát hiện Kênh liên kết (linked_chat_id) từ Telegram API.
    """
    related: List[Tuple[int, str, str]] = []
    seen_ids = {int(chat.id)}

    try:
        full_chat = bot.get_chat(chat.id)
        linked_id = getattr(full_chat, "linked_chat_id", None)
        if linked_id and int(linked_id) not in seen_ids:
            try:
                linked_obj = bot.get_chat(int(linked_id))
                l_title = linked_obj.title or str(linked_id)
                l_type = "Kênh liên kết" if linked_obj.type == "channel" else "Nhóm liên kết"
                related.append((int(linked_id), l_title, l_type))
                seen_ids.add(int(linked_id))
            except Exception as exc:
                LOGGER.warning(f"[Bans] Không lấy được thông tin kênh/nhóm liên kết {linked_id}: {exc}")
    except Exception as exc:
        LOGGER.warning(f"[Bans] Không kiểm tra được linked_chat_id cho {chat.id}: {exc}")

    return related


def _get_chat_invite_link(bot, chat_id: int) -> Optional[str]:
    """Lấy link mời vào lại nhóm/kênh (ưu tiên username công khai, nếu kín thì tạo invite link dùng 1 lần)."""
    try:
        chat_obj = bot.get_chat(chat_id)
        if getattr(chat_obj, "username", None):
            return f"https://t.me/{chat_obj.username}"
        if getattr(chat_obj, "invite_link", None):
            return chat_obj.invite_link
        # Tạo link mời mới dùng 1 lần (hết hạn sau 24 giờ)
        link_obj = bot.create_chat_invite_link(
            chat_id=chat_id,
            expire_date=int(time.time()) + 86400,
            member_limit=1,
        )
        return link_obj.invite_link
    except Exception as exc:
        LOGGER.warning(f"[Bans] Không tạo/lấy được link mời cho {chat_id}: {exc}")
        return None


def _send_unban_pm_with_links(
    bot,
    user_id: int,
    main_chat_id: int,
    main_chat_title: str,
    related_chats: List[Tuple[int, str, str]],
    reason: str = "",
) -> bool:
    """Gửi tin nhắn riêng (PM) thông báo gỡ cấm kèm nút bấm vào lại nhóm và kênh liên quan."""
    buttons = []

    main_link = _get_chat_invite_link(bot, main_chat_id)
    if main_link:
        buttons.append(
            [InlineKeyboardButton(text=f"🚪 Vào lại nhóm: {main_chat_title[:25]}", url=main_link)]
        )

    for r_id, r_title, r_label in related_chats:
        r_link = _get_chat_invite_link(bot, r_id)
        if r_link:
            icon = "📢" if "Kênh" in r_label else "🚪"
            buttons.append(
                [InlineKeyboardButton(text=f"{icon} Vào lại {r_label}: {r_title[:22]}", url=r_link)]
            )

    text = (
        f"✅ <b>THÔNG BÁO GỠ CẤM</b>\n\n"
        f"Bạn đã được Quản trị viên gỡ cấm tại <b>{html.escape(main_chat_title)}</b>"
    )
    if related_chats:
        rel_names = ", ".join(f"<b>{html.escape(t)}</b>" for _, t, _ in related_chats)
        text += f" và {rel_names}"
    text += "."

    if reason:
        text += f"\n• <b>Lý do:</b> {html.escape(reason)}"

    if buttons:
        text += "\n\n👇 <i>Nhấn các nút bên dưới để tham gia lại (link riêng có hiệu lực 24 giờ):</i>"
    else:
        text += "\n\n<i>Bạn có thể tìm kiếm hoặc xin lại link để tham gia lại.</i>"

    try:
        bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
        )
        return True
    except (Unauthorized, BadRequest):
        return False
    except Exception as exc:
        LOGGER.warning(f"[Bans] Không thể gửi PM unban cho {user_id}: {exc}")
        return False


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
            return log_message

    if user_id == bot.id:
        message.reply_text("Tôi không thể tự cấm chính mình!")
        return log_message

    if is_approved(chat.id, user_id):
        message.reply_text(
            "Người dùng này đang nằm trong Whitelist (miễn nhiễm lệnh cấm)! "
            "Nếu muốn cấm, vui lòng gỡ khỏi Whitelist bằng /unwhitelist trước."
        )
        return log_message

    if is_user_ban_protected(chat, user_id, member) and user.id not in DEV_USERS:
        if is_bot_owner(user_id) or (PRIMARY_OWNER_ID and user_id == int(PRIMARY_OWNER_ID)):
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
            message.reply_text("Người dùng này nằm trong Whitelist (miễn nhiễm lệnh cấm)!")
        else:
            message.reply_text("Người dùng này là Quản trị viên nên không thể bị cấm.")
        return log_message

    cmd_text = message.text.split()[0].lower()
    silent = cmd_text.startswith("/sban")
    delete_msg = cmd_text.startswith("/dban")

    if silent and not can_delete(chat, context.bot.id):
        return ""

    target_name = html.escape(target_user.first_name or str(user_id))
    tag_prefix = "SBAN" if silent else ("DBAN" if delete_msg else "BAN")

    related_chats = _get_related_chats(bot, chat)
    banned_related: List[str] = []

    try:
        chat.ban_member(user_id)

        # Đồng bộ ban/kick khỏi kênh & nhóm liên quan
        for r_id, r_title, r_label in related_chats:
            try:
                bot.ban_chat_member(chat_id=r_id, user_id=user_id)
                banned_related.append(f"{r_label}: {html.escape(r_title)}")
            except Exception as exc:
                LOGGER.warning(f"[Bans] Không thể cấm {user_id} khỏi {r_label} ({r_id}): {exc}")

        log = (
            f"<b>{html.escape(chat.title)}:</b>\n"
            f"#{tag_prefix}\n"
            f"<b>Người thực hiện:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
            f"<b>Người bị cấm:</b> {mention_html(user_id, target_name)} (<code>{user_id}</code>)"
        )
        if banned_related:
            log += f"\n<b>Đồng bộ cấm tại:</b> {', '.join(banned_related)}"
        if reason:
            log += f"\n<b>Lý do:</b> {html.escape(reason)}"

        if silent:
            if message.reply_to_message:
                try:
                    message.reply_to_message.delete()
                except BadRequest:
                    pass
            try:
                message.delete()
            except BadRequest:
                pass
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
        if banned_related:
            reply += f"\n<code> </code><b>• Đã kick khỏi:</b> {', '.join(banned_related)}"
        if reason:
            reply += f"\n<code> </code><b>• Lý do:</b> {html.escape(reason)}"
        bot.sendMessage(chat.id, reply, parse_mode=ParseMode.HTML)
        return log

    except BadRequest as excp:
        if excp.message == "Reply message not found":
            if silent:
                return log_message
            message.reply_text("Đã cấm thành viên khỏi nhóm!", quote=False)
            return log_message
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
            return log_message

    if user_id == bot.id:
        message.reply_text("Tôi không bị cấm nên không thể tự gỡ cấm!")
        return log_message

    if is_user_in_chat(chat, user_id):
        message.reply_text("Người dùng này hiện vẫn đang ở trong nhóm.")
        return log_message

    chat.unban_member(user_id, only_if_banned=True)

    related_chats = _get_related_chats(bot, chat)
    unbanned_related: List[str] = []
    for r_id, r_title, r_label in related_chats:
        try:
            bot.unban_chat_member(chat_id=r_id, user_id=user_id, only_if_banned=True)
            unbanned_related.append(f"{r_label}: {html.escape(r_title)}")
        except Exception as exc:
            LOGGER.warning(f"[Bans] Không thể gỡ cấm {user_id} ở {r_label} ({r_id}): {exc}")

    # Gửi tin nhắn riêng (PM) kèm nút vào lại nhóm và kênh liên quan
    pm_sent = _send_unban_pm_with_links(
        bot=bot,
        user_id=user_id,
        main_chat_id=chat.id,
        main_chat_title=chat.title or str(chat.id),
        related_chats=related_chats,
        reason=reason or "",
    )

    target_name = html.escape(target_user.first_name or str(user_id))
    reply = f"Đã gỡ cấm cho {mention_html(user_id, target_name)}!"
    if unbanned_related:
        reply += f"\n• Đã đồng bộ gỡ cấm tại: {', '.join(unbanned_related)}"
    if pm_sent:
        reply += "\n• Đã gửi tin nhắn riêng kèm link mời vào lại nhóm/kênh."
    else:
        reply += "\n• <i>Chưa thể gửi tin nhắn riêng (người này chưa từng bấm /start với bot).</i>"

    message.reply_text(reply, parse_mode=ParseMode.HTML)

    log = (
        f"<b>{html.escape(chat.title)}:</b>\n"
        f"#UNBAN\n"
        f"<b>Người thực hiện:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Người được gỡ cấm:</b> {mention_html(user_id, target_name)} (<code>{user_id}</code>)"
    )
    if unbanned_related:
        log += f"\n<b>Đồng bộ gỡ cấm tại:</b> {', '.join(unbanned_related)}"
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

    chat.unban_member(user.id, only_if_banned=True)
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
 ❍ /ban <ID / @username / reply> [lý do]*:* Cấm vĩnh viễn thành viên khỏi nhóm và kênh/nhóm liên kết.
 ❍ /dban <ID / @username / reply> [lý do]*:* Cấm thành viên (đồng bộ kênh liên kết) và xóa tin nhắn của họ.
 ❍ /sban <ID / @username / reply>*:* Cấm im lặng (xóa lệnh, xóa tin nhắn được reply và không gửi thông báo).
 ❍ /unban <ID / @username / reply>*:* Gỡ cấm ở nhóm & kênh liên kết, đồng thời gửi tin nhắn riêng kèm nút vào lại.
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
