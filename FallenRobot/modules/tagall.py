import html
import threading
import time
from typing import Dict, List, Optional, Set

from telegram import ParseMode, Update
from telegram.error import BadRequest, RetryAfter, Unauthorized
from telegram.ext import CallbackContext, CommandHandler, Filters

from FallenRobot import BOT_ID, LOGGER, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin
from FallenRobot.modules.sql import SESSION
from FallenRobot.modules.sql.users_sql import ChatMembers

# ==============================================================================
# CẤU HÌNH TAG ALL RIÊNG TƯ (PM CÁ NHÂN + GHOST PING TỰ XÓA SAU 2 GIÂY)
# ==============================================================================
TAG_BATCH_SIZE = 50              # Gộp tối đa 50 thẻ ẩn nếu cần Ghost Ping
PM_SEND_DELAY = 0.05             # Giãn cách gửi PM (20 tin/giây, an toàn với Flood Limit)
GHOST_PING_DELETE_SECONDS = 2.0  # Tự xóa tin nhắn Ghost Ping trong nhóm sau 2 giây
TAGALL_COOLDOWN_SECONDS = 60.0   # Thời gian hồi chiêu giữa 2 lần dùng /tagall (giây)
MAX_COOLDOWN_ENTRIES = 1000

ACTIVE_TAGALL_CHATS: Set[int] = set()
TAGALL_LOCK = threading.Lock()
TAGALL_COOLDOWN: Dict[int, float] = {}


def _prune_tagall_cooldown(now: float):
    expired = [
        cid for cid, ts in TAGALL_COOLDOWN.items() if (now - ts) >= TAGALL_COOLDOWN_SECONDS
    ]
    for cid in expired:
        TAGALL_COOLDOWN.pop(cid, None)

    if len(TAGALL_COOLDOWN) >= MAX_COOLDOWN_ENTRIES:
        drop_count = max(1, len(TAGALL_COOLDOWN) // 5)
        for cid in list(TAGALL_COOLDOWN.keys())[:drop_count]:
            TAGALL_COOLDOWN.pop(cid, None)


def _delete_messages_job(context: CallbackContext):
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


def _build_message_link(chat, message_id: Optional[int] = None) -> str:
    """Tạo liên kết dẫn thẳng tới nhóm hoặc tin nhắn được reply."""
    if getattr(chat, "username", None):
        if message_id:
            return f"https://t.me/{chat.username}/{message_id}"
        return f"https://t.me/{chat.username}"
    # Siêu nhóm riêng tư (-100xxxxxxxxxx)
    cid_str = str(chat.id)
    if cid_str.startswith("-100") and message_id:
        internal_id = cid_str[4:]
        return f"https://t.me/c/{internal_id}/{message_id}"
    return ""


def _collect_regular_member_ids(chat) -> List[int]:
    """Thu thập ID thành viên thường trong nhóm (loại trừ Admin, Creator, Bots)."""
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

    reply_msg = message.reply_to_message
    reply_to_id = reply_msg.message_id if reply_msg else None
    raw_args = (message.text or "").split(None, 1)
    reason = raw_args[1].strip() if len(raw_args) > 1 else ""

    if not reason and reply_msg:
        reason = (reply_msg.text or reply_msg.caption or "").strip()
    if not reason:
        reason = "Thông báo từ Quản trị viên!"

    # Xóa lệnh /tagall của Admin trong nhóm ngay lập tức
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
    pm_sent_count = 0
    ghost_ping_ids: List[int] = []
    ghost_msg_ids: List[int] = []
    cancelled = False

    try:
        try:
            pm_status_msg = context.bot.send_message(
                chat_id=user.id,
                text="📢 Đang gửi thông báo riêng tư tới các thành viên trong nhóm...",
            )
        except (Unauthorized, BadRequest):
            warn_msg = context.bot.send_message(
                chat_id=chat.id,
                text=(
                    f"⚠️ <a href='tg://user?id={user.id}'>{html.escape(user.first_name)}</a> "
                    f"vui lòng nhắn tin riêng với tôi (/start) trước để sử dụng lệnh này!"
                ),
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            if warn_msg and context.job_queue:
                context.job_queue.run_once(
                    _delete_messages_job,
                    when=10,
                    context={"chat_id": chat.id, "message_ids": [warn_msg.message_id]},
                )
            return
        except Exception:
            return

        member_ids = _collect_regular_member_ids(chat)
        chat_title = html.escape(chat.title or "Nhóm chat")
        msg_link = _build_message_link(chat, reply_to_id)
        link_line = f'\n🔗 <a href="{msg_link}">Nhấn để mở tin nhắn trong nhóm</a>' if msg_link else ""

        pm_payload = (
            f"📢 <b>THÔNG BÁO TỪ NHÓM {chat_title}</b>\n\n"
            f"💬 {html.escape(reason)}{link_line}"
        )

        # 1. Ưu tiên gửi trực tiếp vào PM cá nhân của từng thành viên (ẩn hoàn toàn với người khác)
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
            except BadRequest:
                continue

            try:
                context.bot.send_message(
                    chat_id=uid,
                    text=pm_payload,
                    parse_mode=ParseMode.HTML,
                    disable_web_page_preview=True,
                )
                pm_sent_count += 1
                time.sleep(PM_SEND_DELAY)
            except RetryAfter as e:
                time.sleep(float(e.retry_after) + 0.5)
                try:
                    context.bot.send_message(
                        chat_id=uid,
                        text=pm_payload,
                        parse_mode=ParseMode.HTML,
                        disable_web_page_preview=True,
                    )
                    pm_sent_count += 1
                except Exception:
                    ghost_ping_ids.append(uid)
            except (Unauthorized, BadRequest):
                # Thành viên chưa từng /start với bot -> đưa vào danh sách Ghost Ping tự xóa sau 2 giây
                ghost_ping_ids.append(uid)
            except Exception:
                ghost_ping_ids.append(uid)

        # 2. Với các thành viên chưa mở PM với bot: gửi Ghost Ping tag ẩn và xóa ngay sau 2 giây
        if not cancelled and ghost_ping_ids:
            ghost_mentions = [f'<a href="tg://user?id={uid}">\u2060</a>' for uid in ghost_ping_ids]
            ghost_header = f"📢 <b>{html.escape(reason)}</b>"

            for i in range(0, len(ghost_mentions), TAG_BATCH_SIZE):
                with TAGALL_LOCK:
                    if chat.id not in ACTIVE_TAGALL_CHATS:
                        cancelled = True
                        break

                chunk = ghost_mentions[i : i + TAG_BATCH_SIZE]
                payload = ghost_header + "".join(chunk)
                target_reply = reply_to_id if i == 0 else None

                try:
                    sent = context.bot.send_message(
                        chat_id=chat.id,
                        text=payload,
                        parse_mode=ParseMode.HTML,
                        reply_to_message_id=target_reply,
                        disable_web_page_preview=True,
                        skip_cleanup=True,
                    )
                    if sent:
                        ghost_msg_ids.append(sent.message_id)
                except BadRequest:
                    pass

            if ghost_msg_ids and context.job_queue:
                context.job_queue.run_once(
                    _delete_messages_job,
                    when=GHOST_PING_DELETE_SECONDS,
                    context={"chat_id": chat.id, "message_ids": ghost_msg_ids},
                )

    finally:
        with TAGALL_LOCK:
            ACTIVE_TAGALL_CHATS.discard(chat.id)

    if pm_status_msg:
        try:
            pm_status_msg.delete()
        except Exception:
            pass

    try:
        if cancelled:
            context.bot.send_message(
                chat_id=user.id,
                text="🛑 Đã dừng quá trình gửi thông báo gọi thành viên.",
            )
        elif pm_sent_count == 0 and not ghost_ping_ids:
            context.bot.send_message(
                chat_id=user.id,
                text="ℹ️ Chưa có dữ liệu thành viên thường nào trong nhóm (đã loại trừ Quản trị viên và Bot).",
            )
        else:
            context.bot.send_message(
                chat_id=user.id,
                text=(
                    f"📢 <b>Hoàn tất gọi thành viên riêng tư!</b>\n"
                    f"• Gửi trực tiếp qua PM cá nhân: <b>{pm_sent_count}</b> người\n"
                    f"• Ghost Ping tự xóa sau 2 giây (chưa mở PM): <b>{len(ghost_ping_ids)}</b> người"
                ),
                parse_mode=ParseMode.HTML,
            )
    except Exception:
        pass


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
                    text="✅ Đã dừng quá trình gọi thành viên.",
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
 ❍ /tagall [nội dung]*:* Gửi thông báo riêng tư trực tiếp vào hộp thư cá nhân (PM) của từng thành viên thường (kèm Ghost Ping tự xóa sau 2 giây cho người chưa mở PM), giữ khung chat nhóm sạch hoàn toàn.
 ❍ /cancel*:* Dừng quá trình gọi thành viên đang chạy.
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
