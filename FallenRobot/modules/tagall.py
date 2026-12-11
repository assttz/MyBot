import html
import time
from telegram import ParseMode, Update
from telegram.error import BadRequest, RetryAfter, TelegramError, Unauthorized
from telegram.ext import CallbackContext, CommandHandler

from FallenRobot import dispatcher
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    can_delete,
    user_admin,
)
from FallenRobot.modules.sql.users_sql import get_chat_members

# ==============================================================================
# CẤU HÌNH TAG ALL
# ==============================================================================
CHUNK_SIZE = 5                # Số người được tag mỗi tin nhắn
TAG_DELAY_SECONDS = 2.0       # Giãn cách giữa các lượt gửi tránh flood Telegram
AUTO_DELETE_TAG_SECONDS = 600 # Tự động xóa toàn bộ tin nhắn tag sau 10 phút (600s)

# Lưu trạng thái các nhóm đang chạy tagall: {chat_id: True}
ACTIVE_TAGALL_CHATS = set()


def _auto_delete_tag_messages(context: CallbackContext):
    """Job tự động xóa các tin nhắn tag sau 10 phút."""
    job_data = context.job.context or {}
    chat_id = job_data.get("chat_id")
    message_ids = job_data.get("message_ids", [])

    if not chat_id or not message_ids:
        return

    for msg_id in message_ids:
        try:
            context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass


@bot_admin
@user_admin
def tagall_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or not message:
        return

    if chat.type == "private":
        message.reply_text("Lệnh này chỉ sử dụng được trong nhóm.")
        return

    if chat.id in ACTIVE_TAGALL_CHATS:
        try:
            message.delete()
        except Exception:
            pass
        try:
            context.bot.send_message(
                chat_id=user.id,
                text="⚠️ Nhóm này đang trong quá trình tag tất cả thành viên rồi. Dùng /cancel trong nhóm nếu muốn dừng.",
            )
        except Exception:
            pass
        return

    # Lấy nội dung lời nhắn đi kèm lệnh (nếu có)
    custom_text = ""
    if message.text:
        parts = message.text.split(None, 1)
        if len(parts) > 1:
            custom_text = parts[1].strip()
    elif message.reply_to_message:
        custom_text = (
            message.reply_to_message.text
            or message.reply_to_message.caption
            or ""
        ).strip()

    # Xóa ngay tin nhắn lệnh /tagall của admin trong nhóm
    try:
        message.delete()
    except Exception:
        pass

    # Gửi thông báo vào tin nhắn riêng (PM) của admin gọi lệnh
    pm_status_msg = None
    try:
        pm_status_msg = context.bot.send_message(
            chat_id=user.id,
            text="📢 Đang tag tất cả thành viên trong nhóm",
        )
    except (Unauthorized, BadRequest):
        # Admin chưa từng nhắn tin riêng (/start) cho bot
        warn = context.bot.send_message(
            chat_id=chat.id,
            text=f"⚠️ <a href='tg://user?id={user.id}'>{html.escape(user.first_name)}</a> vui lòng mở chat riêng với tôi và bấm /start để nhận thông báo trạng thái tag.",
            parse_mode=ParseMode.HTML,
        )
        context.job_queue.run_once(
            _auto_delete_tag_messages,
            when=15,
            context={"chat_id": chat.id, "message_ids": [warn.message_id]},
        )
        return
    except Exception:
        return

    # Lấy danh sách Admin hiện tại của nhóm để loại trừ
    admin_ids = set()
    try:
        admins = chat.get_administrators()
        for adm in admins:
            if adm.user:
                admin_ids.add(adm.user.id)
    except Exception:
        pass

    # Lấy danh sách thành viên đã lưu trong DB của nhóm
    db_members = get_chat_members(chat.id)
    target_user_ids = []
    seen_ids = set()

    for member in db_members:
        uid = getattr(member, "user", None)
        if not uid or uid in seen_ids:
            continue
        seen_ids.add(uid)

        # Bỏ qua toàn bộ Admin và chính Bot
        if uid in admin_ids or uid == context.bot.id:
            continue

        # Kiểm tra thêm xem người dùng còn trong nhóm và có phải bot không
        try:
            chat_member = chat.get_member(uid)
            if chat_member.user.is_bot:
                continue
            if chat_member.status in ("left", "kicked"):
                continue
            if chat_member.status in ("creator", "administrator"):
                continue
        except BadRequest:
            continue
        except Exception:
            pass

        target_user_ids.append(uid)

    if not target_user_ids:
        if pm_status_msg:
            try:
                pm_status_msg.delete()
            except Exception:
                pass
        try:
            context.bot.send_message(
                chat_id=user.id,
                text="ℹ️ Không tìm thấy thành viên thường nào (đã loại trừ Admin và Bot) để tag trong nhóm.",
            )
        except Exception:
            pass
        return

    ACTIVE_TAGALL_CHATS.add(chat.id)
    sent_tag_msg_ids = []
    cancelled = False

    header_text = (
        html.escape(custom_text)
        if custom_text
        else "📢 <b>Thông báo triệu tập thành viên!</b>"
    )

    try:
        for i in range(0, len(target_user_ids), CHUNK_SIZE):
            if chat.id not in ACTIVE_TAGALL_CHATS:
                cancelled = True
                break

            batch = target_user_ids[i : i + CHUNK_SIZE]
            # Dùng ký tự ẩn \u2060 trong thẻ mention để ping đúng người được tag mà không lộ danh sách tên dài dòng
            mentions = "".join(
                f'<a href="tg://user?id={uid}">\u2060</a>' for uid in batch
            )
            payload = f"{header_text}{mentions}"

            try:
                sent = context.bot.send_message(
                    chat_id=chat.id,
                    text=payload,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                    skip_cleanup=True,
                )
                if sent:
                    sent_tag_msg_ids.append(sent.message_id)
            except RetryAfter as exc:
                time.sleep(float(exc.retry_after) + 1.0)
                try:
                    sent = context.bot.send_message(
                        chat_id=chat.id,
                        text=payload,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                        skip_cleanup=True,
                    )
                    if sent:
                        sent_tag_msg_ids.append(sent.message_id)
                except Exception:
                    pass
            except TelegramError:
                pass

            if i + CHUNK_SIZE < len(target_user_ids):
                time.sleep(TAG_DELAY_SECONDS)

    finally:
        ACTIVE_TAGALL_CHATS.discard(chat.id)

    # Xóa thông báo "Đang tag..." trong chat riêng của admin
    if pm_status_msg:
        try:
            pm_status_msg.delete()
        except Exception:
            pass

    # Gửi thông báo hoàn tất vào chat riêng của admin
    try:
        if cancelled:
            context.bot.send_message(
                chat_id=user.id,
                text="🛑 Đã dừng quá trình tag thành viên theo lệnh /cancel.",
            )
        else:
            context.bot.send_message(
                chat_id=user.id,
                text="📢 Đã tag tất cả thành viên trong nhóm thành công",
            )
    except Exception:
        pass

    # Lên lịch tự động xóa toàn bộ tin nhắn tag sau 10 phút (600 giây)
    if sent_tag_msg_ids and context.job_queue:
        context.job_queue.run_once(
            _auto_delete_tag_messages,
            when=AUTO_DELETE_TAG_SECONDS,
            context={
                "chat_id": chat.id,
                "message_ids": sent_tag_msg_ids,
            },
        )


@bot_admin
@user_admin
def cancel_tagall_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    message = update.effective_message

    if not chat or not message:
        return

    try:
        message.delete()
    except Exception:
        pass

    if chat.id in ACTIVE_TAGALL_CHATS:
        ACTIVE_TAGALL_CHATS.discard(chat.id)


__help__ = """
*Dành cho Quản trị viên:*
• `/tagall <nội dung>`: Triệu tập toàn bộ thành viên thường trong nhóm (tự động bỏ qua Quản trị viên và Bot).
  - Tin nhắn lệnh trong nhóm sẽ được ẩn ngay, tiến trình được báo riêng qua tin nhắn cá nhân của Quản trị viên.
  - Toàn bộ tin nhắn tag trong nhóm sẽ tự động xóa sau 10 phút.
• `/cancel`: Dừng ngay quá trình `/tagall` đang chạy.
"""

__mod_name__ = "Tag All"

TAGALL_HANDLER = CommandHandler(
    ["tagall", "all"], tagall_command, run_async=True
)
CANCEL_TAGALL_HANDLER = CommandHandler(
    "cancel", cancel_tagall_command, run_async=True
)

dispatcher.add_handler(TAGALL_HANDLER)
dispatcher.add_handler(CANCEL_TAGALL_HANDLER)
