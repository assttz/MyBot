import html
import threading
import time
from typing import Dict, List, Set

from telegram import ParseMode, Update
from telegram.error import BadRequest, RetryAfter, Unauthorized
from telegram.ext import CallbackContext, CommandHandler, Filters

from FallenRobot import BOT_ID, LOGGER, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin
from FallenRobot.modules.sql import SESSION
from FallenRobot.modules.sql.users_sql import ChatMembers

# ==============================================================================
# CẤU HÌNH TAG ALL (CÓ THỂ ĐIỀU CHỈNH DỄ DÀNG)
# ==============================================================================
TAG_BATCH_SIZE = 5               # Số người được tag mỗi tin nhắn
TAG_BATCH_DELAY = 1.5            # Giãn cách gửi giữa các lượt (giây)
TAGALL_COOLDOWN_SECONDS = 60.0   # Thời gian hồi chiêu giữa 2 lần dùng /tagall (giây)
AUTO_DELETE_TAG_SECONDS = 600    # Tự động xóa các tin nhắn tag sau 10 phút (600 giây)
MAX_COOLDOWN_ENTRIES = 1000

ACTIVE_TAGALL_CHATS: Set[int] = set()
TAGALL_LOCK = threading.Lock()
TAGALL_COOLDOWN: Dict[int, float] = {}


def _prune_tagall_cooldown(now: float):
    """Dọn dẹp các mục cooldown đã quá hạn TTL; nếu vẫn đầy thì xóa 20% mục cũ nhất."""
    expired = [
        cid for cid, ts in TAGALL_COOLDOWN.items() if (now - ts) >= TAGALL_COOLDOWN_SECONDS
    ]
    for cid in expired:
        TAGALL_COOLDOWN.pop(cid, None)

    if len(TAGALL_COOLDOWN) >= MAX_COOLDOWN_ENTRIES:
        drop_count = max(1, len(TAGALL_COOLDOWN) // 5)
        for cid in list(TAGALL_COOLDOWN.keys())[:drop_count]:
            TAGALL_COOLDOWN.pop(cid, None)


def _auto_delete_tag_messages(context: CallbackContext):
    """Tự động xóa toàn bộ các tin nhắn tag trong nhóm sau khi hết thời gian hẹn giờ."""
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


def _collect_regular_member_ids(chat) -> List[int]:
    """
    Thu thập ID các thành viên thường trong nhóm từ cơ sở dữ liệu PostgreSQL.
    Tự động loại bỏ toàn bộ Quản trị viên (Admins/Creator), Bots và hệ thống 777000.
    """
    admin_ids: Set[int] = set()
    try:
        for adm in chat.get_administrators():
            if adm.user:
                admin_ids.add(adm.user.id)
    except Exception:
        pass

    member_ids: List[int] = []
    seen: Set[int] = set()

    try:
        rows = (
            SESSION.query(ChatMembers)
            .filter(ChatMembers.chat == str(chat.id))
            .all()
        )
        for row in rows:
            uid = int(row.user)
            if (
                uid == BOT_ID
                or uid == 777000
                or uid in admin_ids
                or uid in seen
            ):
                continue
            seen.add(uid)
            member_ids.append(uid)
    except Exception as e:
        LOGGER.warning(f"Lỗi truy vấn thành viên cho tagall: {e}")
        SESSION.rollback()
    finally:
        SESSION.remove()

    return member_ids


def tagall_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type == "private":
        message.reply_text("Lệnh /tagall chỉ sử dụng được trong nhóm chat.")
        return

    if not is_user_admin(chat, user.id):
        message.reply_text("Chỉ Quản trị viên mới có quyền sử dụng lệnh /tagall!")
        return

    # Trích xuất nội dung thông báo trước khi xóa tin nhắn lệnh
    raw_args = (message.text or "").split(None, 1)
    reason = raw_args[1].strip() if len(raw_args) > 1 else ""
    if not reason and message.reply_to_message:
        reason = (
            message.reply_to_message.text
            or message.reply_to_message.caption
            or ""
        ).strip()
    if not reason:
        reason = "Thông báo từ Quản trị viên!"

    # Xóa tin nhắn lệnh /tagall của Admin trong nhóm để giữ khung chat sạch sẽ
    try:
        message.delete()
    except Exception:
        pass

    now = time.time()
    with TAGALL_LOCK:
        if chat.id in ACTIVE_TAGALL_CHATS:
            try:
                context.bot.send_message(
                    chat_id=user.id,
                    text="⏳ Nhóm đang có một lượt gọi tên diễn ra. Dùng /cancel trong nhóm để dừng lại.",
                )
            except Exception:
                pass
            return

        _prune_tagall_cooldown(now)
        last_ts = TAGALL_COOLDOWN.get(chat.id, 0.0)
        if (now - last_ts) < TAGALL_COOLDOWN_SECONDS:
            wait = int(TAGALL_COOLDOWN_SECONDS - (now - last_ts)) + 1
            try:
                context.bot.send_message(
                    chat_id=user.id,
                    text=f"⏳ Vui lòng đợi <b>{wait} giây</b> trước khi dùng lại /tagall.",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
            return

        ACTIVE_TAGALL_CHATS.add(chat.id)
        TAGALL_COOLDOWN[chat.id] = now

    pm_status_msg = None
    sent_tag_msg_ids: List[int] = []
    cancelled = False

    try:
        # Gửi thông báo vào chat riêng của Admin dùng lệnh
        try:
            pm_status_msg = context.bot.send_message(
                chat_id=user.id,
                text="📢 Đang tag tất cả thành viên trong nhóm",
            )
        except (Unauthorized, BadRequest):
            # Admin chưa từng nhắn tin riêng (/start) với bot
            warn_msg = context.bot.send_message(
                chat_id=chat.id,
                text=(
                    f"⚠️ <a href='tg://user?id={user.id}'>{html.escape(user.first_name)}</a> "
                    f"vui lòng nhắn tin riêng với tôi (/start) trước để nhận thông báo trạng thái tag!"
                ),
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            if warn_msg and context.job_queue:
                context.job_queue.run_once(
                    _auto_delete_tag_messages,
                    when=15,
                    context={"chat_id": chat.id, "message_ids": [warn_msg.message_id]},
                )
            return
        except Exception:
            return

        member_ids = _collect_regular_member_ids(chat)
        if not member_ids:
            if pm_status_msg:
                try:
                    pm_status_msg.delete()
                except Exception:
                    pass
            try:
                context.bot.send_message(
                    chat_id=user.id,
                    text="ℹ️ Chưa có dữ liệu thành viên thường nào trong nhóm (đã loại trừ Quản trị viên và Bot).",
                )
            except Exception:
                pass
            return

        header = f"📢 <b>{html.escape(reason)}</b>"
        batch_mentions: List[str] = []

        for uid in member_ids:
            with TAGALL_LOCK:
                if chat.id not in ACTIVE_TAGALL_CHATS:
                    cancelled = True
                    break

            try:
                member = chat.get_member(uid)
                if (
                    member.status in ("left", "kicked", "creator", "administrator")
                    or member.user.is_bot
                ):
                    continue
                # Dùng ký tự ẩn \u2060 trong thẻ mention để chỉ người được tag nhận thông báo ping
                batch_mentions.append(f'<a href="tg://user?id={uid}">\u2060</a>')
            except BadRequest:
                continue

            if len(batch_mentions) == TAG_BATCH_SIZE:
                payload = header + "".join(batch_mentions)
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
                except RetryAfter as e:
                    time.sleep(float(e.retry_after) + 0.5)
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
                except BadRequest:
                    pass

                batch_mentions.clear()
                time.sleep(TAG_BATCH_DELAY)

        with TAGALL_LOCK:
            still_active = chat.id in ACTIVE_TAGALL_CHATS
            if not still_active:
                cancelled = True

        if still_active and batch_mentions:
            payload = header + "".join(batch_mentions)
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
            except BadRequest:
                pass

    finally:
        with TAGALL_LOCK:
            ACTIVE_TAGALL_CHATS.discard(chat.id)

    # Xóa tin nhắn thông báo "📢 Đang tag..." trong chat riêng của Admin
    if pm_status_msg:
        try:
            pm_status_msg.delete()
        except Exception:
            pass

    # Gửi thông báo hoàn tất mới vào chat riêng của Admin
    try:
        if cancelled:
            context.bot.send_message(
                chat_id=user.id,
                text="🛑 Đã dừng quá trình tag thành viên trong nhóm.",
            )
        else:
            context.bot.send_message(
                chat_id=user.id,
                text="📢 Đã tag tất cả thành viên trong nhóm thành công",
            )
    except Exception:
        pass

    # Lên lịch tự động xóa toàn bộ tin nhắn tag trong nhóm sau 10 phút (600 giây)
    if sent_tag_msg_ids and context.job_queue:
        context.job_queue.run_once(
            _auto_delete_tag_messages,
            when=AUTO_DELETE_TAG_SECONDS,
            context={
                "chat_id": chat.id,
                "message_ids": sent_tag_msg_ids,
            },
        )


def cancel_tagall_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type == "private":
        return

    if not is_user_admin(chat, user.id):
        message.reply_text("Chỉ Quản trị viên mới có quyền dừng lệnh /tagall!")
        return

    try:
        message.delete()
    except Exception:
        pass

    with TAGALL_LOCK:
        if chat.id in ACTIVE_TAGALL_CHATS:
            ACTIVE_TAGALL_CHATS.discard(chat.id)
            try:
                context.bot.send_message(
                    chat_id=user.id,
                    text="✅ Đã dừng quá trình gắn thẻ toàn bộ thành viên.",
                )
            except Exception:
                pass
        else:
            try:
                context.bot.send_message(
                    chat_id=user.id,
                    text="ℹ️ Hiện không có lượt /tagall nào đang chạy trong nhóm.",
                )
            except Exception:
                pass


__help__ = """
*Chỉ dành cho Quản trị viên:*
 ❍ /tagall <nội dung>*:* Gắn thẻ toàn bộ thành viên thường trong nhóm (bỏ qua Quản trị viên và Bot). Tiến trình được báo qua tin nhắn riêng của Quản trị viên và tin nhắn tag trong nhóm tự động xóa sau 10 phút.
 ❍ /cancel*:* Dừng quá trình gắn thẻ đang chạy.
"""

__mod_name__ = "Tag All"

TAGALL_HANDLER = CommandHandler(
    "tagall", tagall_command, filters=Filters.chat_type.groups, run_async=True
)
CANCEL_TAGALL_HANDLER = CommandHandler(
    "cancel", cancel_tagall_command, filters=Filters.chat_type.groups, run_async=True
)

dispatcher.add_handler(TAGALL_HANDLER)
dispatcher.add_handler(CANCEL_TAGALL_HANDLER)
