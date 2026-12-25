import html
import threading
import time
from typing import Dict, Tuple

import requests
from sqlalchemy import BigInteger, Column, String
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import (
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ParseMode,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    Filters,
    MessageHandler,
)
from telegram.utils.helpers import mention_html

from FallenRobot import LOGGER, TOKEN, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    is_user_admin,
    user_admin,
)
from FallenRobot.modules.helper_funcs.extraction import extract_user_and_text
from FallenRobot.modules.sql import BASE, SESSION
from FallenRobot.modules.warns import warn


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL (THEO DÕI LỊCH SỬ TÊN & USERNAME)
# ==============================================================================
class GroupUserHistory(BASE):
    """Bảng lịch sử chung cũ (giữ lại để kế thừa dữ liệu cũ & làm mốc cho nhóm mới)."""

    __tablename__ = "group_user_name_history"

    user_id = Column(BigInteger, primary_key=True)
    full_name = Column(String)
    username = Column(String)

    def __init__(self, user_id, full_name, username):
        self.user_id = user_id
        self.full_name = full_name
        self.username = username


class GroupChatUserHistory(BASE):
    """Bảng lịch sử theo từng nhóm (chat_id, user_id) để mọi nhóm đều nhận được thông báo độc lập."""

    __tablename__ = "group_chat_user_name_history"

    chat_id = Column(String(20), primary_key=True)
    user_id = Column(BigInteger, primary_key=True)
    full_name = Column(String)
    username = Column(String)

    def __init__(self, chat_id, user_id, full_name, username):
        self.chat_id = str(chat_id)
        self.user_id = user_id
        self.full_name = full_name
        self.username = username


GroupUserHistory.__table__.create(checkfirst=True)
GroupChatUserHistory.__table__.create(checkfirst=True)

HISTORY_DB_LOCK = threading.RLock()
# {(chat_id_str, user_id): (full_name, username, cached_timestamp)}
USER_HISTORY_CACHE: Dict[Tuple[str, int], Tuple[str, str, float]] = {}
USER_HISTORY_TTL = 900.0  # 15 phút
MAX_HISTORY_CACHE_SIZE = 20000


def _prune_history_cache(now: float):
    """Chỉ xóa các mục cache lịch sử tên đã quá hạn 15 phút; nếu vẫn đầy thì xóa 20% mục cũ nhất."""
    expired = [
        key
        for key, (_, _, ts) in USER_HISTORY_CACHE.items()
        if (now - ts) >= USER_HISTORY_TTL
    ]
    for key in expired:
        USER_HISTORY_CACHE.pop(key, None)

    if len(USER_HISTORY_CACHE) >= MAX_HISTORY_CACHE_SIZE:
        drop_count = max(1, len(USER_HISTORY_CACHE) // 5)
        for key in list(USER_HISTORY_CACHE.keys())[:drop_count]:
            USER_HISTORY_CACHE.pop(key, None)


def _get_username_or_mention(user) -> str:
    if getattr(user, "username", None):
        return f"@{html.escape(user.username)}"
    return mention_html(user.id, html.escape(user.first_name or str(user.id)))


def _call_set_chat_member_tag(chat_id: int, user_id: int, tag: str = "") -> Tuple[bool, str]:
    """
    Gọi trực tiếp Telegram Bot API setChatMemberTag (hỗ trợ gắn tag xám cho thành viên thường
    mà không cần phong Admin). Truyền tag="" để gỡ tag hiện tại.
    """
    url = f"https://api.telegram.org/bot{TOKEN}/setChatMemberTag"
    payload = {
        "chat_id": chat_id,
        "user_id": user_id,
        "tag": tag,
    }
    try:
        resp = requests.post(url, json=payload, timeout=10)
        data = resp.json()
        if resp.status_code == 200 and data.get("ok"):
            return True, ""
        return False, data.get("description", f"HTTP {resp.status_code}")
    except Exception as exc:
        return False, str(exc)


# ==============================================================================
# 1. LỆNH /report (REPLY TIN NHẮN)
# ==============================================================================
def report_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    message = update.effective_message

    if chat.type == "private":
        message.reply_text("Lệnh /report chỉ sử dụng được trong nhóm chat.")
        return

    reply_msg = message.reply_to_message
    if not reply_msg or not reply_msg.from_user:
        message.reply_text("Vui lòng reply tin nhắn bạn muốn báo cáo cho Quản trị viên.")
        return

    target = reply_msg.from_user
    if target.id == context.bot.id:
        message.reply_text("Không thể báo cáo chính bot.")
        return

    if is_user_admin(chat, target.id):
        message.reply_text("Không thể báo cáo Quản trị viên của nhóm.")
        return

    reported_content = (
        reply_msg.text
        or reply_msg.caption
        or "[Phương tiện / Nhãn dán / Tệp tin]"
    )
    if len(reported_content) > 500:
        reported_content = reported_content[:500] + "..."

    target_name = html.escape(target.full_name or target.first_name)
    target_username = f"@{target.username}" if target.username else "Không có username"
    chat_title = html.escape(chat.title or "Nhóm chat")

    admin_text = (
        f"📢 Có báo cáo từ thành viên (<b>{chat_title}</b>)\n\n"
        f"👤 {target_name} - {html.escape(target_username)} - <code>{target.id}</code>\n"
        f"👉🏻 {html.escape(reported_content)}"
    )

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    text="✅ Phê duyệt",
                    callback_data=f"rep_act|approve|{chat.id}|{target.id}|{reply_msg.message_id}",
                ),
                InlineKeyboardButton(
                    text="⚠️ Cảnh cáo",
                    callback_data=f"rep_act|warn|{chat.id}|{target.id}|{reply_msg.message_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔇 Cấm chat (2h)",
                    callback_data=f"rep_act|mute|{chat.id}|{target.id}|{reply_msg.message_id}",
                ),
                InlineKeyboardButton(
                    text="🚫 Ban",
                    callback_data=f"rep_act|ban|{chat.id}|{target.id}|{reply_msg.message_id}",
                ),
            ],
        ]
    )

    try:
        admins = chat.get_administrators()
        for admin in admins:
            if admin.user.is_bot:
                continue
            try:
                context.bot.send_message(
                    chat_id=admin.user.id,
                    text=admin_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                    skip_cleanup=True,
                )
            except BadRequest:
                pass
    except Exception as e:
        LOGGER.warning(f"Lỗi khi gửi báo cáo đến Admin: {e}")

    message.reply_text(
        "❗️ Báo cáo đã được gửi đến Admins \n"
        "💠 Đang chờ quyết định của Admins"
    )


def report_action_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    admin_user = update.effective_user
    data = query.data.split("|")
    if len(data) != 5:
        return

    _, action, chat_id_str, target_id_str, msg_id_str = data
    chat_id = int(chat_id_str)
    target_id = int(target_id_str)
    reported_msg_id = int(msg_id_str)

    try:
        chat = context.bot.get_chat(chat_id)
        if not is_user_admin(chat, admin_user.id):
            query.answer("Bạn không còn là Quản trị viên của nhóm này!", show_alert=True)
            return

        admin_tag = _get_username_or_mention(admin_user)

        if action == "approve":
            context.bot.send_message(
                chat_id=chat_id,
                text=f"✅ Tin nhắn đã được phê duyệt bởi {admin_tag}",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            query.answer("Đã phê duyệt tin nhắn!")
            query.message.edit_text(
                text=query.message.text_html
                + f"\n\n✅ Tin nhắn đã được phê duyệt bởi {admin_tag}",
                parse_mode=ParseMode.HTML,
            )
            return

        member = chat.get_member(target_id)
        target_user = member.user
        target_tag = _get_username_or_mention(target_user)

        if action == "warn":
            warn(
                target_user,
                chat,
                "Vi phạm nội quy (Xử lý qua báo cáo thành viên)",
                query.message,
                admin_user,
            )
            decision_text = "cảnh cáo"
        elif action == "mute":
            until_ts = int(time.time()) + 7200
            context.bot.restrict_chat_member(
                chat_id,
                target_id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until_ts,
            )
            decision_text = "cấm chat 2h"
        elif action == "ban":
            chat.ban_member(target_id)
            decision_text = "ban khỏi nhóm"
        else:
            return

        try:
            context.bot.delete_message(chat_id=chat_id, message_id=reported_msg_id)
        except BadRequest:
            pass

        group_notice = f"💢 {target_tag} đã bị {admin_tag} {decision_text}"
        context.bot.send_message(
            chat_id=chat_id,
            text=group_notice,
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )

        query.answer("Đã xử lý báo cáo!")
        query.message.edit_text(
            text=query.message.text_html + f"\n\n{group_notice}",
            parse_mode=ParseMode.HTML,
        )
    except BadRequest as excp:
        query.answer(f"Không thể thực hiện: {excp.message}", show_alert=True)
    except Exception as e:
        LOGGER.warning(f"Lỗi xử lý nút báo cáo: {e}")
        query.answer("Đã xảy ra lỗi khi xử lý.", show_alert=True)


# ==============================================================================
# 2. LỆNH /settag (ĐẶT THẺ THÀNH VIÊN / TAG XÁM — KHÔNG PHONG ADMIN)
# ==============================================================================
@bot_admin
@user_admin
def set_member_tag(update: Update, context: CallbackContext):
    chat = update.effective_chat
    message = update.effective_message
    args = context.args

    if chat.type == "private":
        message.reply_text("Lệnh này chỉ sử dụng trong nhóm chat.")
        return

    user_id, tag_text = extract_user_and_text(message, args)
    if not user_id:
        message.reply_text(
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của thành viên muốn đặt thẻ."
        )
        return

    if not tag_text or not tag_text.strip():
        message.reply_text(
            "Vui lòng nhập nội dung thẻ thành viên (tối đa 16 ký tự, không chứa emoji) hoặc nhập <code>clear</code> để gỡ thẻ.",
            parse_mode=ParseMode.HTML,
        )
        return

    raw_tag = tag_text.strip()
    is_clear = raw_tag.lower() in ("clear", "xoa", "xóa", "none", "off", "-")
    tag_clean = "" if is_clear else raw_tag[:16]

    try:
        member = chat.get_member(user_id)
    except BadRequest:
        message.reply_text("Không tìm thấy thành viên này trong nhóm.")
        return

    if member.status in ("creator", "administrator"):
        message.reply_text(
            "Lệnh /settag chỉ dùng để gắn thẻ thành viên thường (tag xám). Với Quản trị viên, hãy dùng lệnh /title."
        )
        return

    ok, err_desc = _call_set_chat_member_tag(chat.id, user_id, tag_clean)
    target_mention = mention_html(member.user.id, html.escape(member.user.first_name or str(user_id)))

    if ok:
        if is_clear:
            message.reply_text(
                f"Đã gỡ thẻ thành viên của {target_mention}.",
                parse_mode=ParseMode.HTML,
            )
        else:
            message.reply_text(
                f"Đã đặt thẻ thành viên (tag xám) cho {target_mention} thành: <b>{html.escape(tag_clean)}</b>",
                parse_mode=ParseMode.HTML,
            )
    else:
        message.reply_text(
            f"Không thể cập nhật thẻ thành viên (Bot cần được bật quyền <b>Quản lý thẻ / Manage Tags</b> trong nhóm và thẻ không được chứa emoji).\n"
            f"Chi tiết: <code>{html.escape(err_desc)}</code>",
            parse_mode=ParseMode.HTML,
        )


# ==============================================================================
# 3. THEO DÕI ĐỔI TÊN & USERNAME (CHẠY SỚM Ở GROUP -10, TÁCH RIÊNG TỪNG NHÓM)
# ==============================================================================
def _build_change_notices(
    user_id: int,
    old_name: str,
    current_name: str,
    old_username: str,
    current_username: str,
):
    notices = []
    safe_cur_name = html.escape(current_name)
    user_link = mention_html(user_id, safe_cur_name)

    if old_name != current_name:
        if old_name:
            notices.append(
                f"📝 <b>{html.escape(old_name)}</b> đã đổi tên thành {user_link}"
            )
        else:
            notices.append(f"📝 {user_link} đã đặt tên mới")

    if old_username != current_username:
        if current_username and old_username:
            notices.append(
                f"🆔 {user_link} đã đổi Username từ @{html.escape(old_username)} thành @{html.escape(current_username)}"
            )
        elif current_username:
            notices.append(
                f"🆔 {user_link} đã đặt Username thành @{html.escape(current_username)}"
            )
        elif old_username:
            notices.append(
                f"🆔 {user_link} đã gỡ Username (@{html.escape(old_username)})"
            )

    return notices


def track_member_name_change(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or not message:
        return
    # Chỉ theo dõi và cập nhật trong nhóm (không để tin nhắn PM nuốt mất thay đổi)
    if chat.type not in ("group", "supergroup"):
        return
    if user.is_bot or user.id in (777000, 1087968824, 136817688):
        return

    chat_id_str = str(chat.id)
    cache_key = (chat_id_str, user.id)
    current_name = (user.full_name or user.first_name or str(user.id)).strip()
    current_username = (user.username or "").strip().lstrip("@")

    notices = []
    need_db_sync = False
    now = time.time()

    with HISTORY_DB_LOCK:
        cached = USER_HISTORY_CACHE.get(cache_key)
        if cached is not None:
            old_name, old_username, cached_ts = cached
            if (
                old_name != current_name
                or old_username != current_username
                or (now - cached_ts) >= USER_HISTORY_TTL
            ):
                need_db_sync = True
        else:
            need_db_sync = True

        if need_db_sync:
            for attempt in range(2):
                try:
                    chat_rec = (
                        SESSION.query(GroupChatUserHistory)
                        .filter(
                            GroupChatUserHistory.chat_id == chat_id_str,
                            GroupChatUserHistory.user_id == user.id,
                        )
                        .first()
                    )
                    global_rec = SESSION.query(GroupUserHistory).get(user.id)

                    if not chat_rec:
                        if global_rec:
                            old_name = (global_rec.full_name or "").strip()
                            old_username = (global_rec.username or "").strip().lstrip("@")
                            notices = _build_change_notices(
                                user.id,
                                old_name,
                                current_name,
                                old_username,
                                current_username,
                            )
                            if notices:
                                global_rec.full_name = current_name
                                global_rec.username = current_username
                        else:
                            SESSION.add(
                                GroupUserHistory(user.id, current_name, current_username)
                            )

                        SESSION.add(
                            GroupChatUserHistory(
                                chat_id_str, user.id, current_name, current_username
                            )
                        )
                        SESSION.commit()
                    else:
                        old_name = (chat_rec.full_name or "").strip()
                        old_username = (chat_rec.username or "").strip().lstrip("@")
                        notices = _build_change_notices(
                            user.id,
                            old_name,
                            current_name,
                            old_username,
                            current_username,
                        )
                        if notices:
                            chat_rec.full_name = current_name
                            chat_rec.username = current_username
                            if global_rec:
                                global_rec.full_name = current_name
                                global_rec.username = current_username
                            else:
                                SESSION.add(
                                    GroupUserHistory(user.id, current_name, current_username)
                                )
                            SESSION.commit()
                        elif not global_rec:
                            SESSION.add(
                                GroupUserHistory(user.id, current_name, current_username)
                            )
                            SESSION.commit()

                    if len(USER_HISTORY_CACHE) >= MAX_HISTORY_CACHE_SIZE:
                        _prune_history_cache(now)
                    USER_HISTORY_CACHE.pop(cache_key, None)
                    USER_HISTORY_CACHE[cache_key] = (current_name, current_username, now)
                    break
                except (OperationalError, PendingRollbackError) as db_exc:
                    LOGGER.warning(
                        f"[Group] Lỗi kết nối DB khi theo dõi tên user {user.id} (lần {attempt + 1}): {db_exc}"
                    )
                    SESSION.rollback()
                    SESSION.remove()
                    notices.clear()
                except Exception as exc:
                    LOGGER.warning(
                        f"[Group] Lỗi theo dõi đổi tên/username cho user {user.id}: {exc}"
                    )
                    SESSION.rollback()
                    notices.clear()
                    break
                finally:
                    SESSION.remove()

    if notices:
        notice_text = "\n".join(notices)
        try:
            message.reply_text(
                notice_text,
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
        except BadRequest:
            try:
                context.bot.send_message(
                    chat_id=chat.id,
                    text=notice_text,
                    parse_mode=ParseMode.HTML,
                    skip_cleanup=True,
                )
            except Exception as send_exc:
                LOGGER.warning(
                    f"[Group] Không gửi được thông báo đổi tên tại nhóm {chat.id}: {send_exc}"
                )


__help__ = """
 ❍ /report*:* Reply một tin nhắn vi phạm để gửi báo cáo trực tiếp đến hộp thư riêng của Quản trị viên.
 ❍ *Tự động theo dõi tên:* Bot tự động thông báo khi thành viên thay đổi tên hiển thị hoặc `@username`.

*Chỉ dành cho Quản trị viên:*
 ❍ /settag <ID / @username / reply> <tag>*:* Đặt thẻ thành viên (tag xám, tối đa 16 ký tự, không emoji) mà không cần phong Admin. Dùng `clear` để gỡ thẻ.
"""

__mod_name__ = "Group"

REPORT_HANDLER = CommandHandler(
    "report", report_command, filters=Filters.chat_type.groups, run_async=True
)
REPORT_ACTION_CALLBACK = CallbackQueryHandler(
    report_action_callback, pattern=r"^rep_act\|", run_async=True
)
SETTAG_HANDLER = CommandHandler(
    "settag", set_member_tag, filters=Filters.chat_type.groups, run_async=True
)
NAME_TRACKER_HANDLER = MessageHandler(
    Filters.chat_type.groups & Filters.all & ~Filters.status_update,
    track_member_name_change,
    run_async=True,
)

dispatcher.add_handler(REPORT_HANDLER)
dispatcher.add_handler(REPORT_ACTION_CALLBACK)
dispatcher.add_handler(SETTAG_HANDLER)
# group=-10 để chạy trước social_dl (-4), werewolf (-3, -2), bộ lọc/lệnh (0) và chatbot (1)
dispatcher.add_handler(NAME_TRACKER_HANDLER, -10)
