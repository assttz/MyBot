import html
import os

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CommandHandler
from telegram.utils.helpers import mention_html

from FallenRobot import DRAGONS, dispatcher
from FallenRobot.modules.disable import DisableAbleCommandHandler
from FallenRobot.modules.helper_funcs.admin_rights import user_can_changeinfo
from FallenRobot.modules.helper_funcs.alternate import send_message
from FallenRobot.modules.helper_funcs.chat_status import (
    ADMIN_CACHE,
    bot_admin,
    can_pin,
    can_promote,
    connection_status,
    user_admin,
)
from FallenRobot.modules.helper_funcs.extraction import (
    extract_user,
    extract_user_and_text,
)
from FallenRobot.modules.log_channel import loggable


@bot_admin
@user_admin
def set_sticker(update: Update, context: CallbackContext):
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if user_can_changeinfo(chat, user, context.bot.id) is False:
        return msg.reply_text(
            "» Bạn không có quyền thay đổi thông tin của nhóm này!"
        )

    if msg.reply_to_message:
        if not msg.reply_to_message.sticker:
            return msg.reply_text(
                "» Vui lòng reply một nhãn dán (sticker) để đặt làm bộ nhãn dán của nhóm!"
            )
        stkr = msg.reply_to_message.sticker.set_name
        if not stkr:
            return msg.reply_text(
                "» Nhãn dán này không thuộc bộ nhãn dán công khai nào!"
            )
        try:
            context.bot.set_chat_sticker_set(chat.id, stkr)
            msg.reply_text(
                f"» Đã đặt bộ nhãn dán cho nhóm <b>{html.escape(chat.title or '')}</b> thành công!",
                parse_mode=ParseMode.HTML,
            )
        except BadRequest as excp:
            if excp.message == "Participants_too_few":
                return msg.reply_text(
                    "» Nhóm cần có tối thiểu 100 thành viên để thiết lập bộ nhãn dán riêng!"
                )
            msg.reply_text(f"» Lỗi: {excp.message}")
    else:
        msg.reply_text(
            "» Vui lòng reply một nhãn dán (sticker) để đặt làm bộ nhãn dán của nhóm!"
        )


@bot_admin
@user_admin
def setchatpic(update: Update, context: CallbackContext):
    chat = update.effective_chat
    msg = update.effective_message
    user = update.effective_user

    if user_can_changeinfo(chat, user, context.bot.id) is False:
        msg.reply_text("» Bạn không có quyền thay đổi thông tin của nhóm này!")
        return

    if msg.reply_to_message:
        if msg.reply_to_message.photo:
            pic_id = msg.reply_to_message.photo[-1].file_id
        elif msg.reply_to_message.document:
            pic_id = msg.reply_to_message.document.file_id
        else:
            msg.reply_text("» Bạn chỉ có thể đặt hình ảnh làm ảnh đại diện nhóm!")
            return

        temp_file = f"gpic_{chat.id}.png"
        dlmsg = msg.reply_text("» Đang cập nhật ảnh đại diện nhóm...", skip_cleanup=True)
        try:
            tpic = context.bot.get_file(pic_id)
            tpic.download(temp_file)
            with open(temp_file, "rb") as chatp:
                context.bot.set_chat_photo(int(chat.id), photo=chatp)
            msg.reply_text("» Đã cập nhật ảnh đại diện nhóm thành công!")
        except BadRequest as excp:
            msg.reply_text(f"» Lỗi: {excp.message}")
        finally:
            try:
                dlmsg.delete()
            except Exception:
                pass
            if os.path.isfile(temp_file):
                os.remove(temp_file)
    else:
        msg.reply_text(
            "» Vui lòng reply một hình ảnh hoặc tệp ảnh để đặt làm ảnh đại diện nhóm!"
        )


@bot_admin
@user_admin
def rmchatpic(update: Update, context: CallbackContext):
    chat = update.effective_chat
    msg = update.effective_message
    user = update.effective_user

    if user_can_changeinfo(chat, user, context.bot.id) is False:
        msg.reply_text("» Bạn không có quyền thay đổi thông tin của nhóm này!")
        return
    try:
        context.bot.delete_chat_photo(int(chat.id))
        msg.reply_text("» Đã xóa ảnh đại diện của nhóm thành công!")
    except BadRequest as excp:
        msg.reply_text(f"» Lỗi: {excp.message}")


@bot_admin
@user_admin
def set_desc(update: Update, context: CallbackContext):
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if user_can_changeinfo(chat, user, context.bot.id) is False:
        return msg.reply_text(
            "» Bạn không có quyền thay đổi thông tin của nhóm này!"
        )

    tesc = msg.text.split(None, 1)
    if len(tesc) >= 2 and tesc[1].strip():
        desc = tesc[1].strip()
    else:
        return msg.reply_text("» Vui lòng nhập nội dung mô tả muốn đặt cho nhóm!")

    try:
        if len(desc) > 255:
            return msg.reply_text(
                "» Mô tả nhóm không được vượt quá 255 ký tự!"
            )
        context.bot.set_chat_description(chat.id, desc)
        msg.reply_text(
            f"» Đã cập nhật mô tả cho nhóm <b>{html.escape(chat.title or '')}</b> thành công!",
            parse_mode=ParseMode.HTML,
        )
    except BadRequest as excp:
        msg.reply_text(f"» Lỗi: {excp.message}")


@bot_admin
@user_admin
def setchat_title(update: Update, context: CallbackContext):
    chat = update.effective_chat
    msg = update.effective_message
    user = update.effective_user
    args = context.args

    if user_can_changeinfo(chat, user, context.bot.id) is False:
        msg.reply_text("» Bạn không có quyền thay đổi thông tin của nhóm này!")
        return

    title = " ".join(args).strip()
    if not title:
        msg.reply_text("» Vui lòng nhập tên mới muốn đặt cho nhóm!")
        return

    try:
        context.bot.set_chat_title(int(chat.id), str(title))
        msg.reply_text(
            f"» Đã đổi tên nhóm thành <b>{html.escape(title)}</b> thành công!",
            parse_mode=ParseMode.HTML,
        )
    except BadRequest as excp:
        msg.reply_text(f"» Lỗi: {excp.message}")


@connection_status
@bot_admin
@can_promote
@user_admin
@loggable
def promote(update: Update, context: CallbackContext) -> str:
    bot = context.bot
    args = context.args

    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    promoter = chat.get_member(user.id)

    if (
        not (promoter.can_promote_members or promoter.status == "creator")
        and user.id not in DRAGONS
    ):
        message.reply_text("» Bạn không có quyền bổ nhiệm Quản trị viên mới!")
        return ""

    user_id = extract_user(message, args)

    if not user_id:
        message.reply_text(
            "» Không xác định được người dùng. Vui lòng nhập ID, @username hoặc reply tin nhắn của thành viên đó!"
        )
        return ""

    try:
        user_member = chat.get_member(user_id)
    except BadRequest:
        message.reply_text("» Không tìm thấy thành viên này trong nhóm!")
        return ""

    if user_member.status in ("administrator", "creator"):
        message.reply_text("» Thành viên này hiện đã là Quản trị viên của nhóm rồi!")
        return ""

    if user_id == bot.id:
        message.reply_text("» Tôi không thể tự bổ nhiệm chính mình!")
        return ""

    bot_member = chat.get_member(bot.id)

    try:
        bot.promote_chat_member(
            chat.id,
            user_id,
            can_change_info=bot_member.can_change_info,
            can_post_messages=bot_member.can_post_messages,
            can_edit_messages=bot_member.can_edit_messages,
            can_delete_messages=bot_member.can_delete_messages,
            can_invite_users=bot_member.can_invite_users,
            can_manage_voice_chats=bot_member.can_manage_voice_chats,
            can_pin_messages=bot_member.can_pin_messages,
        )
    except BadRequest as err:
        if err.message == "User_not_mutual_contact":
            message.reply_text("» Thành viên này hiện không có mặt trong nhóm.")
        else:
            message.reply_text(
                "» Không thể bổ nhiệm thành viên này (có thể người này đã được Admin khác bổ nhiệm trước đó)."
            )
        return ""

    bot.send_message(
        chat.id,
        f"<b>» Đã bổ nhiệm Quản trị viên tại</b> {html.escape(chat.title or '')}\n\n"
        f"• <b>Thành viên:</b> {mention_html(user_member.user.id, html.escape(user_member.user.first_name))}\n"
        f"• <b>Người bổ nhiệm:</b> {mention_html(user.id, html.escape(user.first_name))}",
        parse_mode=ParseMode.HTML,
    )

    log_message = (
        f"<b>{html.escape(chat.title or '')}:</b>\n"
        f"#PROMOTED\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Thành viên:</b> {mention_html(user_member.user.id, html.escape(user_member.user.first_name))}"
    )

    return log_message


@connection_status
@bot_admin
@can_promote
@user_admin
@loggable
def lowpromote(update: Update, context: CallbackContext) -> str:
    bot = context.bot
    args = context.args

    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    promoter = chat.get_member(user.id)

    if (
        not (promoter.can_promote_members or promoter.status == "creator")
        and user.id not in DRAGONS
    ):
        message.reply_text("» Bạn không có quyền bổ nhiệm Quản trị viên mới!")
        return ""

    user_id = extract_user(message, args)

    if not user_id:
        message.reply_text(
            "» Không xác định được người dùng. Vui lòng nhập ID, @username hoặc reply tin nhắn của thành viên đó!"
        )
        return ""

    try:
        user_member = chat.get_member(user_id)
    except BadRequest:
        message.reply_text("» Không tìm thấy thành viên này trong nhóm!")
        return ""

    if user_member.status in ("administrator", "creator"):
        message.reply_text("» Thành viên này hiện đã là Quản trị viên của nhóm rồi!")
        return ""

    if user_id == bot.id:
        message.reply_text("» Tôi không thể tự bổ nhiệm chính mình!")
        return ""

    bot_member = chat.get_member(bot.id)

    try:
        bot.promote_chat_member(
            chat.id,
            user_id,
            can_delete_messages=bot_member.can_delete_messages,
            can_invite_users=bot_member.can_invite_users,
            can_pin_messages=bot_member.can_pin_messages,
        )
    except BadRequest as err:
        if err.message == "User_not_mutual_contact":
            message.reply_text("» Thành viên này hiện không có mặt trong nhóm.")
        else:
            message.reply_text(
                "» Không thể bổ nhiệm thành viên này (có thể người này đã được Admin khác bổ nhiệm trước đó)."
            )
        return ""

    bot.send_message(
        chat.id,
        f"<b>» Đã bổ nhiệm Quản trị viên (quyền cơ bản) tại</b> {html.escape(chat.title or '')}\n\n"
        f"• <b>Thành viên:</b> {mention_html(user_member.user.id, html.escape(user_member.user.first_name))}\n"
        f"• <b>Người bổ nhiệm:</b> {mention_html(user.id, html.escape(user.first_name))}",
        parse_mode=ParseMode.HTML,
    )

    log_message = (
        f"<b>{html.escape(chat.title or '')}:</b>\n"
        f"#LOWPROMOTED\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Thành viên:</b> {mention_html(user_member.user.id, html.escape(user_member.user.first_name))}"
    )

    return log_message


@connection_status
@bot_admin
@can_promote
@user_admin
@loggable
def fullpromote(update: Update, context: CallbackContext) -> str:
    bot = context.bot
    args = context.args

    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    promoter = chat.get_member(user.id)

    if (
        not (promoter.can_promote_members or promoter.status == "creator")
        and user.id not in DRAGONS
    ):
        message.reply_text("» Bạn không có quyền bổ nhiệm Quản trị viên mới!")
        return ""

    user_id = extract_user(message, args)

    if not user_id:
        message.reply_text(
            "» Không xác định được người dùng. Vui lòng nhập ID, @username hoặc reply tin nhắn của thành viên đó!"
        )
        return ""

    try:
        user_member = chat.get_member(user_id)
    except BadRequest:
        message.reply_text("» Không tìm thấy thành viên này trong nhóm!")
        return ""

    if user_member.status in ("administrator", "creator"):
        message.reply_text("» Thành viên này hiện đã là Quản trị viên của nhóm rồi!")
        return ""

    if user_id == bot.id:
        message.reply_text("» Tôi không thể tự bổ nhiệm chính mình!")
        return ""

    bot_member = chat.get_member(bot.id)

    try:
        bot.promote_chat_member(
            chat.id,
            user_id,
            can_change_info=bot_member.can_change_info,
            can_post_messages=bot_member.can_post_messages,
            can_edit_messages=bot_member.can_edit_messages,
            can_delete_messages=bot_member.can_delete_messages,
            can_invite_users=bot_member.can_invite_users,
            can_promote_members=bot_member.can_promote_members,
            can_restrict_members=bot_member.can_restrict_members,
            can_pin_messages=bot_member.can_pin_messages,
            can_manage_voice_chats=bot_member.can_manage_voice_chats,
        )
    except BadRequest as err:
        if err.message == "User_not_mutual_contact":
            message.reply_text("» Thành viên này hiện không có mặt trong nhóm.")
        else:
            message.reply_text(
                "» Không thể bổ nhiệm thành viên này (có thể người này đã được Admin khác bổ nhiệm trước đó)."
            )
        return ""

    bot.send_message(
        chat.id,
        f"» Đã bổ nhiệm Quản trị viên (toàn quyền) tại <b>{html.escape(chat.title or '')}</b>\n\n"
        f"• <b>Thành viên:</b> {mention_html(user_member.user.id, html.escape(user_member.user.first_name))}\n"
        f"• <b>Người bổ nhiệm:</b> {mention_html(user.id, html.escape(user.first_name))}",
        parse_mode=ParseMode.HTML,
    )

    log_message = (
        f"<b>{html.escape(chat.title or '')}:</b>\n"
        f"#FULLPROMOTED\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
        f"<b>Thành viên:</b> {mention_html(user_member.user.id, html.escape(user_member.user.first_name))}"
    )

    return log_message


@connection_status
@bot_admin
@can_promote
@user_admin
@loggable
def demote(update: Update, context: CallbackContext) -> str:
    bot = context.bot
    args = context.args

    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user

    user_id = extract_user(message, args)
    if not user_id:
        message.reply_text(
            "» Không xác định được người dùng. Vui lòng nhập ID, @username hoặc reply tin nhắn của Quản trị viên đó!"
        )
        return ""

    try:
        user_member = chat.get_member(user_id)
    except BadRequest:
        message.reply_text("» Không tìm thấy thành viên này trong nhóm!")
        return ""

    if user_member.status == "creator":
        message.reply_text("» Không thể bãi nhiệm Chủ sở hữu của nhóm!")
        return ""

    if user_member.status != "administrator":
        message.reply_text("» Thành viên này hiện không phải là Quản trị viên!")
        return ""

    if user_id == bot.id:
        message.reply_text("» Tôi không thể tự bãi nhiệm chính mình!")
        return ""

    try:
        bot.promote_chat_member(
            chat.id,
            user_id,
            can_change_info=False,
            can_post_messages=False,
            can_edit_messages=False,
            can_delete_messages=False,
            can_invite_users=False,
            can_restrict_members=False,
            can_pin_messages=False,
            can_promote_members=False,
            can_manage_voice_chats=False,
        )

        bot.send_message(
            chat.id,
            f"» Đã bãi nhiệm quyền Quản trị viên tại <b>{html.escape(chat.title or '')}</b>\n\n"
            f"• <b>Người bị bãi nhiệm:</b> <b>{mention_html(user_member.user.id, html.escape(user_member.user.first_name))}</b>\n"
            f"• <b>Người thực hiện:</b> {mention_html(user.id, html.escape(user.first_name))}",
            parse_mode=ParseMode.HTML,
        )

        log_message = (
            f"<b>{html.escape(chat.title or '')}:</b>\n"
            f"#DEMOTED\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}\n"
            f"<b>Người bị bãi nhiệm:</b> {mention_html(user_member.user.id, html.escape(user_member.user.first_name))}"
        )

        return log_message
    except BadRequest:
        message.reply_text(
            "» Không thể bãi nhiệm Quản trị viên này (có thể người này không do bot bổ nhiệm)."
        )
        return ""


@user_admin
def refresh_admin(update: Update, _):
    ADMIN_CACHE.pop(update.effective_chat.id, None)
    update.effective_message.reply_text("» Đã làm mới bộ nhớ đệm Quản trị viên!")


@connection_status
@bot_admin
@can_promote
@user_admin
def set_title(update: Update, context: CallbackContext):
    bot = context.bot
    args = context.args

    chat = update.effective_chat
    message = update.effective_message

    user_id, title = extract_user_and_text(message, args)
    if not user_id:
        message.reply_text(
            "» Không xác định được người dùng. Vui lòng nhập ID, @username hoặc reply tin nhắn của Quản trị viên đó!"
        )
        return

    try:
        user_member = chat.get_member(user_id)
    except BadRequest:
        message.reply_text("» Không tìm thấy thành viên này trong nhóm!")
        return

    if user_member.status == "creator":
        message.reply_text("» Không thể chỉnh sửa danh hiệu của Chủ sở hữu nhóm!")
        return

    if user_member.status != "administrator":
        message.reply_text(
            "» Lệnh /title chỉ áp dụng cho Quản trị viên! (Muốn đặt tag cho thành viên thường, hãy dùng /settag)"
        )
        return

    if user_id == bot.id:
        message.reply_text("» Tôi không thể tự đặt danh hiệu cho chính mình!")
        return

    if not title or not title.strip():
        message.reply_text("» Vui lòng nhập nội dung danh hiệu muốn đặt!")
        return

    title_clean = title.strip()
    if len(title_clean) > 16:
        message.reply_text(
            "» Danh hiệu vượt quá 16 ký tự nên sẽ tự động cắt gọn còn 16 ký tự."
        )
        title_clean = title_clean[:16]

    try:
        bot.set_chat_administrator_custom_title(chat.id, user_id, title_clean)
    except BadRequest:
        message.reply_text(
            "» Không thể đặt danh hiệu cho Quản trị viên này (có thể người này không do bot bổ nhiệm hoặc nội dung không hợp lệ)."
        )
        return

    bot.send_message(
        chat.id,
        f"» Đã đặt danh hiệu cho <code>{html.escape(user_member.user.first_name or str(user_id))}</code> "
        f"thành <code>{html.escape(title_clean)}</code>!",
        parse_mode=ParseMode.HTML,
    )


@bot_admin
@can_pin
@user_admin
@loggable
def pin(update: Update, context: CallbackContext) -> str:
    bot, args = context.bot, context.args
    user = update.effective_user
    chat = update.effective_chat
    msg = update.effective_message

    prev_message = msg.reply_to_message
    if prev_message is None:
        msg.reply_text("» Vui lòng reply tin nhắn bạn muốn ghim!")
        return ""

    msg_id = prev_message.message_id
    message_link = None
    if chat.username:
        message_link = f"https://t.me/{chat.username}/{msg_id}"
    elif str(chat.id).startswith("-100"):
        link_chat_id = str(chat.id).replace("-100", "")
        message_link = f"https://t.me/c/{link_chat_id}/{msg_id}"

    is_group = chat.type not in ("private", "channel")
    is_silent = True
    if len(args) >= 1:
        is_silent = args[0].lower() not in ("notify", "loud", "violent")

    if is_group:
        try:
            bot.pin_chat_message(
                chat.id, prev_message.message_id, disable_notification=is_silent
            )
            markup = (
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Xem tin nhắn", url=message_link)]]
                )
                if message_link
                else None
            )
            msg.reply_text(
                "» Đã ghim tin nhắn thành công!",
                reply_markup=markup,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
        except BadRequest as excp:
            if excp.message != "Chat_not_modified":
                raise

        log_message = (
            f"<b>{html.escape(chat.title or '')}:</b>\n"
            f"#PINNED\n"
            f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}"
        )
        return log_message
    return ""


@bot_admin
@can_pin
@user_admin
@loggable
def unpin(update: Update, context: CallbackContext) -> str:
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    unpinner = chat.get_member(user.id)

    if (
        not (unpinner.can_pin_messages or unpinner.status == "creator")
        and user.id not in DRAGONS
    ):
        msg.reply_text("» Bạn không có quyền ghim hoặc bỏ ghim tin nhắn trong nhóm này!")
        return ""

    prev_message = msg.reply_to_message
    msg_id = prev_message.message_id if prev_message else msg.message_id

    message_link = None
    if chat.username:
        message_link = f"https://t.me/{chat.username}/{msg_id}"
    elif str(chat.id).startswith("-100"):
        link_chat_id = str(chat.id).replace("-100", "")
        message_link = f"https://t.me/c/{link_chat_id}/{msg_id}"

    is_group = chat.type not in ("private", "channel")

    if prev_message and is_group:
        try:
            context.bot.unpin_chat_message(chat.id, prev_message.message_id)
            if message_link:
                msg.reply_text(
                    f"» Đã bỏ ghim <a href='{message_link}'>tin nhắn này</a>.",
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
            else:
                msg.reply_text("» Đã bỏ ghim tin nhắn được chọn.")
        except BadRequest as excp:
            if excp.message != "Chat_not_modified":
                raise

    elif not prev_message and is_group:
        try:
            context.bot.unpin_chat_message(chat.id)
            msg.reply_text("» Đã bỏ ghim tin nhắn ghim gần nhất.")
        except BadRequest as excp:
            if excp.message == "Message to unpin not found":
                msg.reply_text(
                    "» Không tìm thấy tin nhắn đã ghim nào để gỡ!"
                )
            else:
                raise

    log_message = (
        f"<b>{html.escape(chat.title or '')}:</b>\n"
        f"#UNPINNED\n"
        f"<b>Quản trị viên:</b> {mention_html(user.id, html.escape(user.first_name))}"
    )

    return log_message


@bot_admin
def pinned(update: Update, context: CallbackContext):
    bot = context.bot
    msg = update.effective_message
    msg_id = (
        msg.reply_to_message.message_id
        if msg.reply_to_message
        else msg.message_id
    )

    chat = bot.get_chat(chat_id=msg.chat.id)
    if chat.pinned_message:
        pinned_id = chat.pinned_message.message_id
        message_link = None
        if msg.chat.username:
            message_link = f"https://t.me/{msg.chat.username}/{pinned_id}"
        elif str(msg.chat.id).startswith("-100"):
            link_chat_id = str(msg.chat.id).replace("-100", "")
            message_link = f"https://t.me/c/{link_chat_id}/{pinned_id}"

        markup = (
            InlineKeyboardMarkup(
                [[InlineKeyboardButton(text="Xem tin nhắn", url=message_link)]]
            )
            if message_link
            else None
        )
        msg.reply_text(
            f"» Tin nhắn đang được ghim tại <b>{html.escape(chat.title or '')}</b>.",
            reply_to_message_id=msg_id,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
            reply_markup=markup,
        )
    else:
        msg.reply_text(
            f"» Hiện không có tin nhắn nào được ghim trong <b>{html.escape(chat.title or '')}</b>!",
            parse_mode=ParseMode.HTML,
        )


@bot_admin
@user_admin
@connection_status
def invite(update: Update, context: CallbackContext):
    bot = context.bot
    chat = update.effective_chat

    if chat.username:
        update.effective_message.reply_text(f"https://t.me/{chat.username}")
    elif chat.type in [chat.SUPERGROUP, chat.CHANNEL]:
        bot_member = chat.get_member(bot.id)
        if bot_member.can_invite_users:
            invitelink = bot.export_chat_invite_link(chat.id)
            update.effective_message.reply_text(invitelink)
        else:
            update.effective_message.reply_text(
                "» Tôi không có quyền tạo hoặc truy cập liên kết mời của nhóm!"
            )
    else:
        update.effective_message.reply_text(
            "» Lệnh này chỉ hỗ trợ cho Siêu nhóm (Supergroup) và Kênh (Channel)!"
        )


@connection_status
def adminlist(update: Update, context: CallbackContext):
    bot = context.bot
    chat = update.effective_chat

    if update.effective_message.chat.type == "private":
        send_message(
            update.effective_message,
            "» Lệnh này chỉ sử dụng được trong nhóm chat!",
        )
        return

    chat_id = chat.id

    try:
        msg = update.effective_message.reply_text(
            "» Đang tải danh sách Quản trị viên...",
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except BadRequest:
        msg = update.effective_message.reply_text(
            "» Đang tải danh sách Quản trị viên...",
            quote=False,
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )

    administrators = bot.get_chat_administrators(chat_id)
    text = "Danh sách Quản trị viên tại <b>{}</b>:".format(
        html.escape(chat.title or "")
    )

    human_admins = []
    for admin in administrators:
        if not admin.user.is_bot:
            human_admins.append(admin)

    for admin in human_admins:
        user = admin.user
        status = admin.status
        custom_title = admin.custom_title

        if not user.first_name:
            name = "☠ Tài khoản đã xóa"
        else:
            name = mention_html(
                user.id,
                html.escape(user.first_name + (" " + user.last_name if user.last_name else "")),
            )

        if status == "creator":
            text += "\n 🥀 <b>Chủ nhóm:</b>"
            text += f"\n<code> • </code>{name}\n"
            if custom_title:
                text += f"<code> ┗━ {html.escape(custom_title)}</code>\n"

    text += "\n💫 <b>Quản trị viên:</b>"

    custom_admin_list = {}
    normal_admin_list = []

    for admin in human_admins:
        user = admin.user
        status = admin.status
        custom_title = admin.custom_title

        if not user.first_name:
            name = "☠ Tài khoản đã xóa"
        else:
            name = mention_html(
                user.id,
                html.escape(user.first_name + (" " + user.last_name if user.last_name else "")),
            )

        if status == "administrator":
            if custom_title:
                custom_admin_list.setdefault(custom_title, []).append(name)
            else:
                normal_admin_list.append(name)

    for admin in normal_admin_list:
        text += f"\n<code> • </code>{admin}"

    for admin_group in list(custom_admin_list.keys()):
        if len(custom_admin_list[admin_group]) == 1:
            text += "\n<code> • </code>{} | <code>{}</code>".format(
                custom_admin_list[admin_group][0],
                html.escape(admin_group),
            )
            custom_admin_list.pop(admin_group)

    text += "\n"
    for admin_group, value in custom_admin_list.items():
        text += f"\n🔮 <code>{html.escape(admin_group)}</code>"
        for admin in value:
            text += f"\n<code> • </code>{admin}"
        text += "\n"

    try:
        msg.edit_text(text, parse_mode=ParseMode.HTML)
    except BadRequest:
        return


__help__ = """
*Lệnh dành cho thành viên:*
 ❍ /admins*:* Xem danh sách Chủ nhóm và Quản trị viên trong nhóm.
 ❍ /pinned*:* Xem tin nhắn đang được ghim hiện tại.

*Chỉ dành cho Quản trị viên:*
 ❍ /pin*:* Reply tin nhắn để ghim im lặng (thêm `notify` hoặc `loud` để gửi thông báo đến mọi người).
 ❍ /unpin*:* Bỏ ghim tin nhắn đang được ghim (hoặc reply tin nhắn cụ thể để bỏ ghim).
 ❍ /invitelink*:* Lấy liên kết mời tham gia nhóm.
 ❍ /promote*:* Bổ nhiệm thành viên làm Quản trị viên (quyền tiêu chuẩn).
 ❍ /lowpromote*:* Bổ nhiệm Quản trị viên với quyền cơ bản.
 ❍ /fullpromote*:* Bổ nhiệm Quản trị viên với toàn bộ quyền hạn.
 ❍ /demote*:* Bãi nhiệm quyền Quản trị viên của thành viên.
 ❍ /title <danh hiệu>*:* Đặt danh hiệu (tối đa 16 ký tự) cho Quản trị viên do bot bổ nhiệm.
 ❍ /admincache*:* Làm mới bộ nhớ đệm danh sách Quản trị viên.
 ❍ /setgtitle <tên mới>*:* Đổi tên nhóm chat.
 ❍ /setgpic*:* Reply hình ảnh để đặt làm ảnh đại diện nhóm.
 ❍ /delgpic*:* Xóa ảnh đại diện hiện tại của nhóm.
 ❍ /setdesc <mô tả>*:* Cập nhật phần giới thiệu/mô tả của nhóm.
 ❍ /setsticker*:* Reply nhãn dán để đặt làm bộ sticker của nhóm.
"""

SET_DESC_HANDLER = CommandHandler("setdesc", set_desc, run_async=True)
SET_STICKER_HANDLER = CommandHandler("setsticker", set_sticker, run_async=True)
SETCHATPIC_HANDLER = CommandHandler("setgpic", setchatpic, run_async=True)
RMCHATPIC_HANDLER = CommandHandler("delgpic", rmchatpic, run_async=True)
SETCHAT_TITLE_HANDLER = CommandHandler("setgtitle", setchat_title, run_async=True)

ADMINLIST_HANDLER = DisableAbleCommandHandler(
    ["admins", "staff"], adminlist, run_async=True
)

PIN_HANDLER = CommandHandler("pin", pin, run_async=True)
UNPIN_HANDLER = CommandHandler("unpin", unpin, run_async=True)
PINNED_HANDLER = CommandHandler("pinned", pinned, run_async=True)

INVITE_HANDLER = DisableAbleCommandHandler("invitelink", invite, run_async=True)

PROMOTE_HANDLER = DisableAbleCommandHandler("promote", promote, run_async=True)
FULLPROMOTE_HANDLER = DisableAbleCommandHandler(
    "fullpromote", fullpromote, run_async=True
)
LOW_PROMOTE_HANDLER = DisableAbleCommandHandler(
    "lowpromote", lowpromote, run_async=True
)
DEMOTE_HANDLER = DisableAbleCommandHandler("demote", demote, run_async=True)

SET_TITLE_HANDLER = CommandHandler("title", set_title, run_async=True)
ADMIN_REFRESH_HANDLER = CommandHandler(
    ["admincache", "reload", "refresh"],
    refresh_admin,
    run_async=True,
)

dispatcher.add_handler(SET_DESC_HANDLER)
dispatcher.add_handler(SET_STICKER_HANDLER)
dispatcher.add_handler(SETCHATPIC_HANDLER)
dispatcher.add_handler(RMCHATPIC_HANDLER)
dispatcher.add_handler(SETCHAT_TITLE_HANDLER)
dispatcher.add_handler(ADMINLIST_HANDLER)
dispatcher.add_handler(PIN_HANDLER)
dispatcher.add_handler(UNPIN_HANDLER)
dispatcher.add_handler(PINNED_HANDLER)
dispatcher.add_handler(INVITE_HANDLER)
dispatcher.add_handler(PROMOTE_HANDLER)
dispatcher.add_handler(FULLPROMOTE_HANDLER)
dispatcher.add_handler(LOW_PROMOTE_HANDLER)
dispatcher.add_handler(DEMOTE_HANDLER)
dispatcher.add_handler(SET_TITLE_HANDLER)
dispatcher.add_handler(ADMIN_REFRESH_HANDLER)

__mod_name__ = "Admins"
__command_list__ = [
    "setdesc",
    "setsticker",
    "setgpic",
    "delgpic",
    "setgtitle",
    "adminlist",
    "admins",
    "invitelink",
    "promote",
    "fullpromote",
    "lowpromote",
    "demote",
    "admincache",
]
__handlers__ = [
    SET_DESC_HANDLER,
    SET_STICKER_HANDLER,
    SETCHATPIC_HANDLER,
    RMCHATPIC_HANDLER,
    SETCHAT_TITLE_HANDLER,
    ADMINLIST_HANDLER,
    PIN_HANDLER,
    UNPIN_HANDLER,
    PINNED_HANDLER,
    INVITE_HANDLER,
    PROMOTE_HANDLER,
    FULLPROMOTE_HANDLER,
    LOW_PROMOTE_HANDLER,
    DEMOTE_HANDLER,
    SET_TITLE_HANDLER,
    ADMIN_REFRESH_HANDLER,
]
