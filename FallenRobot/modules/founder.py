import html
import threading
import time
from typing import List, Set, Tuple

from sqlalchemy import BigInteger, Column
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ParseMode
from telegram.error import TelegramError
from telegram.ext import CallbackContext
from telegram.utils.helpers import mention_html

import FallenRobot.modules.sql.connection_sql as conn_sql
import FallenRobot.modules.sql.users_sql as users_sql
from FallenRobot import (
    BOT_NAME,
    CO_OWNER_IDS,
    LOGGER,
    OWNER_USERNAME,
    PRIMARY_OWNER_ID,
    updater,
)
from FallenRobot.modules.sql import BASE, SESSION

_FOUNDER_LOCK = threading.RLock()


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL LƯU CO-OWNER ĐÃ THÔNG BÁO (CHỐNG SPAM KHI RESTART)
# ==============================================================================
class NotifiedCoOwner(BASE):
    __tablename__ = "notified_co_owners"

    user_id = Column(BigInteger, primary_key=True)

    def __init__(self, user_id: int):
        self.user_id = int(user_id)


NotifiedCoOwner.__table__.create(checkfirst=True)


def _resolve_user_display(
    bot, user_id: int, fallback_username: str = ""
) -> Tuple[str, str]:
    """Lấy (tên hiển thị, @username) của user từ Telegram API."""
    display_name = str(user_id)
    username = (fallback_username or "").lstrip("@")

    if bot and user_id:
        try:
            chat_obj = bot.get_chat(int(user_id))
            full_name = (
                getattr(chat_obj, "full_name", None)
                or getattr(chat_obj, "first_name", None)
                or ""
            ).strip()
            if full_name:
                display_name = full_name
            if getattr(chat_obj, "username", None):
                username = chat_obj.username.lstrip("@")
        except Exception:
            pass

    return display_name, username


def _format_owner_line(bot, user_id: int, fallback_username: str = "") -> str:
    name, uname = _resolve_user_display(bot, user_id, fallback_username)
    safe_name = html.escape(name)
    mention = mention_html(int(user_id), safe_name)
    if uname:
        return f"{mention} (<code>@{html.escape(uname)}</code>)"
    return f"{mention} (<code>{user_id}</code>)"


def build_founder_text(bot) -> str:
    """Nội dung hiển thị khi bấm nút 👑 Founder trên hàng 1 của menu /help."""
    owner_name, owner_uname = _resolve_user_display(
        bot, PRIMARY_OWNER_ID, OWNER_USERNAME or ""
    )
    safe_owner_name = html.escape(owner_name)
    owner_tag = (
        f"@{html.escape(owner_uname)}" if owner_uname else f"ID: {PRIMARY_OWNER_ID}"
    )
    owner_mention = mention_html(PRIMARY_OWNER_ID, safe_owner_name)

    lines: List[str] = [
        f"👑 <b>FOUNDER & PHÁT TRIỂN — {html.escape(BOT_NAME or 'Bot')}</b>\n",
        f"• <b>Chủ sở hữu (Owner):</b> {owner_mention} (<code>{owner_tag}</code>)",
    ]

    co_owners = [
        int(cid)
        for cid in (CO_OWNER_IDS or [])
        if int(cid) != int(PRIMARY_OWNER_ID)
    ]
    if co_owners:
        lines.append("\n🛡 <b>Đồng sở hữu (Co-Owner):</b>")
        for cid in co_owners:
            lines.append(f"  ◦ {_format_owner_line(bot, cid)}")

    lines.append(
        f"\n📜 <b>Thông tin mã nguồn:</b>\n"
        f"<i>Mã nguồn gốc của bot được fork từ <b>FallenRobot</b> — "
        f"chỉnh sửa, tối ưu và phát triển bởi <b>{safe_owner_name}</b> ({owner_tag}).</i>"
    )
    lines.append(
        "\n✨ <i>Cảm ơn bạn đã tin tưởng và sử dụng bot để quản lý cộng đồng của mình!</i>"
    )
    return "\n".join(lines)


def build_founder_keyboard() -> InlineKeyboardMarkup:
    rows = []
    if PRIMARY_OWNER_ID:
        rows.append(
            [
                InlineKeyboardButton(
                    text="💬 Liên hệ Owner",
                    url=f"tg://user?id={PRIMARY_OWNER_ID}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="◁ Quay lại", callback_data="help_back")])
    return InlineKeyboardMarkup(rows)


# ==============================================================================
# TỰ ĐỘNG THÔNG BÁO TỚI CÁC NHÓM ĐÃ /connect KHI CÓ CO-OWNER MỚI
# ==============================================================================
def _announce_new_co_owners_job(context: CallbackContext):
    bot = context.bot
    current_co_owners: Set[int] = {
        int(cid)
        for cid in (CO_OWNER_IDS or [])
        if int(cid) != int(PRIMARY_OWNER_ID)
    }

    new_co_owners: List[int] = []
    with _FOUNDER_LOCK:
        try:
            existing_rows = SESSION.query(NotifiedCoOwner).all()
            existing_ids: Set[int] = {int(r.user_id) for r in existing_rows}

            # Gỡ các ID không còn nằm trong CO_OWNER_IDS
            removed_ids = existing_ids - current_co_owners
            if removed_ids:
                SESSION.query(NotifiedCoOwner).filter(
                    NotifiedCoOwner.user_id.in_(list(removed_ids))
                ).delete(synchronize_session=False)

            # Tìm các Co-Owner mới thêm
            new_ids = current_co_owners - existing_ids
            for uid in sorted(new_ids):
                SESSION.add(NotifiedCoOwner(uid))
                new_co_owners.append(uid)

            if removed_ids or new_ids:
                SESSION.commit()
        except (OperationalError, PendingRollbackError) as exc:
            LOGGER.warning(f"[Founder] Lỗi DB khi kiểm tra Co-Owner mới: {exc}")
            SESSION.rollback()
            return
        except Exception as exc:
            LOGGER.warning(f"[Founder] Lỗi không mong muốn khi kiểm tra Co-Owner: {exc}")
            SESSION.rollback()
            return
        finally:
            SESSION.remove()

    if not new_co_owners:
        return

    # Lấy danh sách tất cả các nhóm đã được duyệt /connect
    try:
        all_chats = users_sql.get_all_chats() or []
    except Exception as exc:
        LOGGER.warning(f"[Founder] Không lấy được danh sách nhóm để thông báo Co-Owner: {exc}")
        return

    approved_group_ids: List[int] = []
    for chat_row in all_chats:
        try:
            cid = int(chat_row.chat_id)
            if cid < 0 and conn_sql.is_chat_connection_approved(cid):
                approved_group_ids.append(cid)
        except Exception:
            continue

    if not approved_group_ids:
        return

    co_owner_lines = [f"• {_format_owner_line(bot, uid)}" for uid in new_co_owners]
    announce_text = (
        f"📢 <b>THÔNG BÁO CẬP NHẬT HỆ THỐNG — {html.escape(BOT_NAME or 'Bot')}</b>\n\n"
        f"🛡 <b>Co-Owner mới vừa được bổ nhiệm:</b>\n"
        + "\n".join(co_owner_lines)
        + "\n\n✨ <i>Co-Owner có đầy đủ quyền hỗ trợ quản trị và phê duyệt kết nối nhóm trên hệ thống.</i>"
    )

    sent_ok = 0
    for gid in approved_group_ids:
        try:
            bot.send_message(
                chat_id=gid,
                text=announce_text,
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            sent_ok += 1
            time.sleep(0.1)
        except TelegramError:
            continue
        except Exception:
            continue

    LOGGER.info(
        f"[Founder] Đã thông báo {len(new_co_owners)} Co-Owner mới tới {sent_ok}/{len(approved_group_ids)} nhóm đã connect."
    )


# Không khai báo __help__ để nút Founder không bị lặp trong lưới 3 cột
__mod_name__ = "Founder"

if updater and updater.job_queue:
    updater.job_queue.run_once(
        _announce_new_co_owners_job,
        when=5,
        name="announce_new_co_owners_job",
    )
