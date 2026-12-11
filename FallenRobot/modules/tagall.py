import html
import threading
import time
from typing import Dict, List, Set

from telegram import ParseMode, Update
from telegram.error import BadRequest, RetryAfter
from telegram.ext import CallbackContext, CommandHandler, Filters
from telegram.utils.helpers import mention_html

from FallenRobot import BOT_ID, LOGGER, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin
from FallenRobot.modules.sql import SESSION
from FallenRobot.modules.sql.users_sql import ChatMembers

ACTIVE_TAGALL_CHATS: Set[int] = set()
TAGALL_LOCK = threading.Lock()
TAGALL_COOLDOWN: Dict[int, float] = {}
TAGALL_COOLDOWN_SECONDS = 60.0


def _collect_group_member_ids(chat) -> List[int]:
    """Thu thập ID thành viên trong nhóm từ Admin và cơ sở dữ liệu PostgreSQL."""
    member_ids: List[int] = []
    seen: Set[int] = set()

    # 1. Lấy danh sách Quản trị viên hiện tại
    try:
        for adm in chat.get_administrators():
            u = adm.user
            if not u.is_bot and u.id not in seen:
                seen.add(u.id)
                member_ids.append(u.id)
    except Exception:
        pass

    # 2. Lấy thêm thành viên đã ghi nhận trong bảng chat_members
    try:
        rows = (
            SESSION.query(ChatMembers)
            .filter(ChatMembers.chat == str(chat.id))
            .all()
        )
        for row in rows:
            uid = int(row.user)
            if uid != BOT_ID and uid != 777000 and uid not in seen:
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

    now = time.time()
    with TAGALL_LOCK:
        if chat.id in ACTIVE_TAGALL_CHATS:
            message.reply_text(
                "⏳ Nhóm đang có một lượt gọi tên diễn ra. Dùng /cancel để dừng lại."
            )
            return

        last_ts = TAGALL_COOLDOWN.get(chat.id, 0.0)
        if (now - last_ts) < TAGALL_COOLDOWN_SECONDS:
            wait = int(TAGALL_COOLDOWN_SECONDS - (now - last_ts)) + 1
            message.reply_text(f"⏳ Vui lòng đợi <b>{wait} giây</b> trước khi dùng lại /tagall.", parse_mode=ParseMode.HTML)
            return

        ACTIVE_TAGALL_CHATS.add(chat.id)
        TAGALL_COOLDOWN[chat.id] = now

    try:
        raw_args = message.text.split(None, 1)
        reason = raw_args[1].strip() if len(raw_args) > 1 else ""
        if not reason and message.reply_to_message:
            reason = (
                message.reply_to_message.text
                or message.reply_to_message.caption
                or "Thông báo từ Quản trị viên"
            )
        if not reason:
            reason = "Thông báo chung cho cả nhóm!"

        header = f"📢 <b>{html.escape(reason)}</b>\n\n"
        member_ids = _collect_group_member_ids(chat)

        if not member_ids:
            message.reply_text("Chưa có dữ liệu thành viên trong nhóm để gắn thẻ.")
            return

        # Chia nhóm 5 thành viên mỗi tin nhắn để tránh giới hạn spam của Telegram
        batch_mentions: List[str] = []
        for uid in member_ids:
            with TAGALL_LOCK:
                if chat.id not in ACTIVE_TAGALL_CHATS:
                    break

            try:
                member = chat.get_member(uid)
                if member.status in ("left", "kicked") or member.user.is_bot:
                    continue
                display = member.user.first_name or str(uid)
                batch_mentions.append(mention_html(uid, html.escape(display)))
            except BadRequest:
                continue

            if len(batch_mentions) == 5:
                try:
                    context.bot.send_message(
                        chat_id=chat.id,
                        text=header + " • ".join(batch_mentions),
                        parse_mode=ParseMode.HTML,
                        skip_cleanup=True,
                    )
                except RetryAfter as e:
                    time.sleep(float(e.retry_after) + 0.5)
                except BadRequest:
                    pass
                batch_mentions.clear()
                time.sleep(1.2)

        with TAGALL_LOCK:
            still_active = chat.id in ACTIVE_TAGALL_CHATS

        if still_active and batch_mentions:
            try:
                context.bot.send_message(
                    chat_id=chat.id,
                    text=header + " • ".join(batch_mentions),
                    parse_mode=ParseMode.HTML,
                    skip_cleanup=True,
                )
            except BadRequest:
                pass
    finally:
        with TAGALL_LOCK:
            ACTIVE_TAGALL_CHATS.discard(chat.id)


def cancel_tagall_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type == "private":
        return

    if not is_user_admin(chat, user.id):
        message.reply_text("Chỉ Quản trị viên mới có quyền dừng lệnh /tagall!")
        return

    with TAGALL_LOCK:
        if chat.id in ACTIVE_TAGALL_CHATS:
            ACTIVE_TAGALL_CHATS.discard(chat.id)
            message.reply_text("✅ Đã dừng quá trình gắn thẻ toàn bộ thành viên.")
        else:
            message.reply_text("Hiện không có lượt /tagall nào đang chạy.")


__help__ = """
*Chỉ dành cho Quản trị viên:*
 ❍ /tagall <nội dung>*:* Gắn thẻ toàn bộ thành viên trong nhóm kèm nội dung thông báo (hoặc reply một tin nhắn).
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
