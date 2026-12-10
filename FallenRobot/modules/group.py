import datetime
import html
import math
import os
import random
import re
import threading
import time
from io import BytesIO
from typing import Dict, List, Optional

import pytz
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from sqlalchemy import BigInteger, Column, Integer, String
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

from FallenRobot import LOGGER, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    is_user_admin,
    user_admin,
)
from FallenRobot.modules.helper_funcs.extraction import extract_user_and_text
from FallenRobot.modules.sql import BASE, SESSION
from FallenRobot.modules.sql.approve_sql import is_approved
from FallenRobot.modules.warns import warn

VN_TZ = pytz.timezone("Asia/Ho_Chi_Minh")

# Lưu trữ danh sách Giveaway đang hoạt động và đã kết thúc để hỗ trợ /reroll
ACTIVE_GIVEAWAYS: Dict[str, dict] = {}
FINISHED_GIVEAWAYS: Dict[int, dict] = {}


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL (LỊCH SỬ TÊN/USERNAME & CẤP ĐỘ XP)
# ==============================================================================
class GroupUserHistory(BASE):
    __tablename__ = "group_user_name_history"

    user_id = Column(BigInteger, primary_key=True)
    full_name = Column(String)
    username = Column(String)

    def __init__(self, user_id, full_name, username):
        self.user_id = user_id
        self.full_name = full_name
        self.username = username


class GroupUserRank(BASE):
    __tablename__ = "group_user_ranks"

    chat_id = Column(String(20), primary_key=True)
    user_id = Column(BigInteger, primary_key=True)
    xp = Column(Integer, default=0)
    messages = Column(Integer, default=0)

    def __init__(self, chat_id, user_id, xp=0, messages=0):
        self.chat_id = str(chat_id)
        self.user_id = user_id
        self.xp = xp
        self.messages = messages


GroupUserHistory.__table__.create(checkfirst=True)
GroupUserRank.__table__.create(checkfirst=True)

RANK_DB_LOCK = threading.RLock()
XP_PER_MSG = 15
XP_PER_LEVEL = 6095

CULTIVATION_REALMS = [
    "Phàm Nhân",       # Lv 1 - 10
    "Bàn Huyết",       # Lv 11 - 20
    "Động Thiên",      # Lv 21 - 30
    "Hóa Linh",        # Lv 31 - 40
    "Minh Văn",        # Lv 41 - 50
    "Liệt Trận",       # Lv 51 - 60
    "Tôn Giả",         # Lv 61 - 70
    "Thần Hỏa",        # Lv 71 - 80
    "Chân Nhất",       # Lv 81 - 90
    "Thánh Tế",        # Lv 91 - 100
    "Thiên Thần",      # Lv 101 - 110
    "Hư Đạo",          # Lv 111 - 120
    "Trảm Ngã",        # Lv 121 - 130
    "Độn Nhất",        # Lv 131 - 140
    "Chí Tôn",         # Lv 141 - 150
    "Chân Tiên",       # Lv 151 - 160
    "Tiên Vương",      # Lv 161 - 170
    "Chuẩn Tiên Đế",   # Lv 171 - 180
    "Tiên Đế",         # Lv 181+
]


def get_level_info(xp: int):
    level = (xp // XP_PER_LEVEL) + 1
    next_level_xp = level * XP_PER_LEVEL
    prev_level_xp = (level - 1) * XP_PER_LEVEL
    remaining_xp = max(0, next_level_xp - xp)
    remaining_msgs = (remaining_xp + XP_PER_MSG - 1) // XP_PER_MSG
    return level, prev_level_xp, next_level_xp, remaining_msgs


def get_cultivation_realm(level: int) -> str:
    idx = min((max(1, level) - 1) // 10, len(CULTIVATION_REALMS) - 1)
    return CULTIVATION_REALMS[idx]


# ==============================================================================
# HÀM TIỆN ÍCH CHUNG
# ==============================================================================
def parse_giveaway_endtime(time_str: str) -> Optional[datetime.datetime]:
    """
    Hỗ trợ:
    1. Khoảng thời gian: 30s, 10m, 2h, 1d, 1w, 1mo/1th/1M, 1y
    2. Mốc giờ trong ngày: HH:MM (ví dụ: 20:00)
    3. Mốc giờ + ngày: HH:MM DD/MM hoặc HH:MM DD/MM/YYYY (ví dụ: 20:00 09/11)
    """
    now = datetime.datetime.now(VN_TZ)
    raw = time_str.strip()

    if raw.endswith("M") and raw[:-1].isdigit():
        num = int(raw[:-1])
        unit = "mo"
    else:
        match_dur = re.fullmatch(r"(\d+)(s|m|h|d|w|mo|th|y)", raw.lower())
        if match_dur:
            num = int(match_dur.group(1))
            unit = match_dur.group(2)
        else:
            num = 0
            unit = None

    if unit and num > 0:
        multipliers = {
            "s": 1,
            "m": 60,
            "h": 3600,
            "d": 86400,
            "w": 604800,
            "mo": 2592000,
            "th": 2592000,
            "y": 31536000,
        }
        return now + datetime.timedelta(seconds=num * multipliers[unit])

    match_date = re.fullmatch(
        r"(\d{1,2}):(\d{2})\s+(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", raw
    )
    if match_date:
        hour = int(match_date.group(1))
        minute = int(match_date.group(2))
        day = int(match_date.group(3))
        month = int(match_date.group(4))
        year_str = match_date.group(5)
        if year_str:
            year = int(year_str) if len(year_str) == 4 else 2000 + int(year_str)
        else:
            year = now.year
        try:
            target = VN_TZ.localize(datetime.datetime(year, month, day, hour, minute, 0))
            if not year_str and target <= now:
                target = VN_TZ.localize(
                    datetime.datetime(year + 1, month, day, hour, minute, 0)
                )
            return target
        except ValueError:
            return None

    match_time = re.fullmatch(r"(\d{1,2}):(\d{2})", raw)
    if match_time:
        hour = int(match_time.group(1))
        minute = int(match_time.group(2))
        try:
            target = VN_TZ.localize(
                datetime.datetime(now.year, now.month, now.day, hour, minute, 0)
            )
            if target <= now:
                target += datetime.timedelta(days=1)
            return target
        except ValueError:
            return None

    return None


def format_vn_time(dt: datetime.datetime) -> str:
    return dt.astimezone(VN_TZ).strftime("%H:%M %d/%m/%Y")


def _get_username_or_mention(user) -> str:
    if getattr(user, "username", None):
        return f"@{html.escape(user.username)}"
    return mention_html(user.id, html.escape(user.first_name or str(user.id)))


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
            until_ts = int(time.time()) + 7200  # 2 giờ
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

        # Xóa tin nhắn của người bị report
        try:
            context.bot.delete_message(chat_id=chat_id, message_id=reported_msg_id)
        except BadRequest:
            pass

        # Gửi thông báo quyết định lên nhóm theo đúng mẫu
        group_notice = f"💢 {target_tag} đã bị {admin_tag} {decision_text}"
        context.bot.send_message(
            chat_id=chat_id,
            text=group_notice,
            parse_mode=ParseMode.HTML,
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
# 2. LỆNH /settag (CHỈ DÀNH CHO ADMIN)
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
            "Không xác định được người dùng. Vui lòng nhập ID Telegram, @username hoặc reply tin nhắn của người muốn đặt tag."
        )
        return

    if not tag_text or not tag_text.strip():
        message.reply_text("Vui lòng nhập nội dung tag muốn đặt cho thành viên này.")
        return

    tag_clean = tag_text.strip()[:16]

    try:
        member = chat.get_member(user_id)
    except BadRequest:
        message.reply_text("Không tìm thấy thành viên này trong nhóm.")
        return

    if member.status == "creator":
        message.reply_text("Không thể chỉnh sửa tag của Chủ nhóm.")
        return

    try:
        if member.status != "administrator":
            context.bot.promote_chat_member(
                chat_id=chat.id,
                user_id=user_id,
                can_manage_chat=True,
                can_change_info=False,
                can_delete_messages=False,
                can_invite_users=False,
                can_restrict_members=False,
                can_pin_messages=False,
                can_promote_members=False,
                can_manage_voice_chats=False,
            )
        context.bot.set_chat_administrator_custom_title(
            chat_id=chat.id,
            user_id=user_id,
            custom_title=tag_clean,
        )
        target_mention = mention_html(member.user.id, html.escape(member.user.first_name))
        message.reply_text(
            f"Đã đặt tag thành viên cho {target_mention} thành: <b>{html.escape(tag_clean)}</b>",
            parse_mode=ParseMode.HTML,
        )
    except BadRequest as excp:
        message.reply_text(
            f"Không thể đặt tag cho thành viên này (Bot cần có quyền Thêm quản trị viên mới).\nChi tiết: {excp.message}"
        )


# ==============================================================================
# 3. HỆ THỐNG GIVEAWAY (/giveaway, /huyga, /ganow, /giveaways, /reroll)
# ==============================================================================
def build_giveaway_text(ga: dict) -> str:
    prize = html.escape(ga["prize"])
    host_display = html.escape(ga["host_display"])
    winners_count = ga["winners_count"]
    end_str = format_vn_time(ga["end_time"])
    participants_count = len(ga["participants"])

    return (
        f"🎁 GIVEAWAY: {prize}\n\n"
        f"🏷 Nhà tài trợ: {host_display}\n"
        f"📦 Số lượng: {winners_count}\n"
        f"⏳ Hạn tham gia: {end_str}\n\n"
        f"👥 Đã tham gia: {participants_count}"
    )


def build_giveaway_keyboard(ga_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    text="🎉 Tham gia Giveaway",
                    callback_data=f"ga_join|{ga_id}",
                )
            ]
        ]
    )


def format_user_tag(user_info: dict) -> str:
    if user_info.get("username"):
        return f"@{user_info['username']}"
    return mention_html(user_info["id"], html.escape(user_info["name"]))


def finish_giveaway(bot, ga_id: str, is_reroll: bool = False):
    ga = ACTIVE_GIVEAWAYS.pop(ga_id, None)
    if not ga:
        return

    FINISHED_GIVEAWAYS[ga["target_chat_id"]] = ga
    participants: List[dict] = list(ga["participants"].values())
    winners_count = ga["winners_count"]
    prize = html.escape(ga["prize"])
    host_display = html.escape(ga["host_display"])

    try:
        bot.edit_message_text(
            chat_id=ga["target_chat_id"],
            message_id=ga["message_id"],
            text=build_giveaway_text(ga) + "\n\n🔒 <b>Đã kết thúc!</b>",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        pass

    if not participants:
        bot.send_message(
            chat_id=ga["target_chat_id"],
            text=(
                f"🎁 Phần thưởng: {prize}\n\n"
                f"🍀 Người may mắn: Không có thành viên nào tham gia.\n\n"
                f"Giveaway đã kết thúc mà không có người trúng giải."
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    actual_winners_num = min(winners_count, len(participants))
    winners = random.sample(participants, actual_winners_num)
    winners_str = ", ".join(format_user_tag(w) for w in winners)

    prefix = "🔄 <b>QUAY LẠI GIẢI THƯỞNG (REROLL)</b>\n\n" if is_reroll else ""
    result_text = (
        f"{prefix}"
        f"🎁 Phần thưởng: {prize}\n\n"
        f"🍀 Người may mắn: {winners_str}\n\n"
        f"Vui lòng vào nhắn tin cho {host_display} để nhận giải thưởng nhé!"
    )

    bot.send_message(
        chat_id=ga["target_chat_id"],
        text=result_text,
        parse_mode=ParseMode.HTML,
    )


def _ga_timer_job(context: CallbackContext):
    ga_id = context.job.context
    if ga_id in ACTIVE_GIVEAWAYS:
        finish_giveaway(context.bot, ga_id)


def start_giveaway(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    raw_text = message.text.strip()

    parts_cmd = raw_text.split(None, 1)
    if len(parts_cmd) < 2:
        if chat.type == "private":
            message.reply_text(
                "Cú pháp trong chat riêng:\n"
                "<code>/giveaway @ten_kenh thời_gian số_người_thắng giải_thưởng</code>\n"
                "Ví dụ: <code>/giveaway @kenhcuatoi 20:00 2 Thẻ cào 50k</code>",
                parse_mode=ParseMode.HTML,
            )
        else:
            message.reply_text(
                "Cú pháp trong nhóm:\n"
                "<code>/giveaway thời_gian số_người_thắng giải_thưởng</code>\n"
                "Ví dụ: <code>/giveaway 20:00 2 Thẻ cào 50k</code> hoặc <code>/giveaway 20:00 09/11 1 Nitro</code>",
                parse_mode=ParseMode.HTML,
            )
        return

    rest = parts_cmd[1].strip()

    if chat.type == "private":
        tokens = rest.split(None, 1)
        if len(tokens) < 2:
            message.reply_text("Vui lòng nhập đầy đủ: @tên_kênh, thời gian, số người thắng và giải thưởng.")
            return
        channel_ref, rest = tokens[0], tokens[1].strip()
        try:
            target_chat = context.bot.get_chat(channel_ref)
        except BadRequest:
            message.reply_text("Không tìm thấy kênh/nhóm này hoặc bot chưa được thêm vào kênh.")
            return

        if not is_user_admin(target_chat, user.id):
            message.reply_text("Bạn phải là Quản trị viên của kênh/nhóm đó mới có thể tạo Giveaway!")
            return
        target_chat_id = target_chat.id
    else:
        if not is_user_admin(chat, user.id):
            message.reply_text("Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày")
            try:
                message.delete()
            except BadRequest:
                pass
            return
        target_chat_id = chat.id

    match_two_word_time = re.match(
        r"^(\d{1,2}:\d{2}\s+\d{1,2}/\d{1,2}(?:/\d{2,4})?)\s+(\d+)\s+(.+)$",
        rest,
        re.DOTALL,
    )
    match_one_word_time = re.match(
        r"^(\S+)\s+(\d+)\s+(.+)$",
        rest,
        re.DOTALL,
    )

    if match_two_word_time:
        time_str = match_two_word_time.group(1)
        winners_str = match_two_word_time.group(2)
        prize = match_two_word_time.group(3).strip()
    elif match_one_word_time:
        time_str = match_one_word_time.group(1)
        winners_str = match_one_word_time.group(2)
        prize = match_one_word_time.group(3).strip()
    else:
        message.reply_text(
            "Sai cú pháp! Vui lòng kiểm tra lại thời gian, số người thắng và tên giải thưởng."
        )
        return

    end_time = parse_giveaway_endtime(time_str)
    if not end_time:
        message.reply_text(
            "Định dạng thời gian không hợp lệ!\n"
            "• Ví dụ khoảng thời gian: <code>30m</code>, <code>2h</code>, <code>1d</code>\n"
            "• Ví dụ mốc giờ: <code>20:00</code> hoặc <code>20:00 09/11</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    winners_count = int(winners_str)
    if winners_count <= 0:
        message.reply_text("Số người thắng phải lớn hơn 0.")
        return

    now = datetime.datetime.now(VN_TZ)
    delay_seconds = (end_time - now).total_seconds()
    if delay_seconds < 10:
        message.reply_text("Thời gian kết thúc Giveaway phải cách hiện tại ít nhất 10 giây.")
        return

    host_display = f"@{user.username}" if user.username else user.full_name
    ga_id = f"{target_chat_id}_{int(time.time())}"

    ga_data = {
        "id": ga_id,
        "target_chat_id": target_chat_id,
        "host_id": user.id,
        "host_display": host_display,
        "prize": prize,
        "winners_count": winners_count,
        "end_time": end_time,
        "participants": {},
        "message_id": None,
    }

    try:
        sent_msg = context.bot.send_message(
            chat_id=target_chat_id,
            text=build_giveaway_text(ga_data),
            parse_mode=ParseMode.HTML,
            reply_markup=build_giveaway_keyboard(ga_id),
        )
        ga_data["message_id"] = sent_msg.message_id
        ACTIVE_GIVEAWAYS[ga_id] = ga_data

        context.job_queue.run_once(
            _ga_timer_job,
            when=delay_seconds,
            context=ga_id,
            name=f"ga_{ga_id}",
        )

        if chat.type == "private":
            message.reply_text(
                f"✅ Đã đăng Giveaway lên kênh/nhóm thành công! Kết thúc vào {format_vn_time(end_time)}."
            )
    except BadRequest as excp:
        message.reply_text(
            f"Không thể đăng Giveaway lên kênh/nhóm này (hãy đảm bảo bot là Quản trị viên và có quyền đăng bài).\nChi tiết: {excp.message}"
        )


def giveaway_join_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    user = update.effective_user
    parts = query.data.split("|", 1)
    if len(parts) != 2:
        return

    ga_id = parts[1]
    ga = ACTIVE_GIVEAWAYS.get(ga_id)
    if not ga:
        query.answer("Giveaway này đã kết thúc hoặc bị hủy!", show_alert=True)
        return

    if user.id in ga["participants"]:
        query.answer("Bạn đã đăng ký tham gia Giveaway này rồi!", show_alert=False)
        return

    ga["participants"][user.id] = {
        "id": user.id,
        "username": user.username,
        "name": user.full_name or user.first_name,
    }

    query.answer("🎉 Đăng ký tham gia Giveaway thành công!")
    try:
        query.message.edit_text(
            text=build_giveaway_text(ga),
            parse_mode=ParseMode.HTML,
            reply_markup=build_giveaway_keyboard(ga_id),
        )
    except BadRequest:
        pass


def _get_target_chat_giveaways(chat, user, args) -> Optional[int]:
    if chat.type == "private":
        if not args:
            return None
        try:
            target_chat = dispatcher.bot.get_chat(args[0])
            if not is_user_admin(target_chat, user.id):
                return -1
            return target_chat.id
        except BadRequest:
            return None
    else:
        if not is_user_admin(chat, user.id):
            return -1
        return chat.id


def cancel_giveaway(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args

    target_chat_id = _get_target_chat_giveaways(chat, user, args)
    if target_chat_id == -1:
        if chat.type != "private":
            message.reply_text("Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày")
            try:
                message.delete()
            except BadRequest:
                pass
        else:
            message.reply_text("Bạn không phải Quản trị viên của kênh/nhóm này.")
        return
    if not target_chat_id:
        message.reply_text("Trong chat riêng, vui lòng dùng: /huyga @ten_kenh")
        return

    chat_gas = [gid for gid, g in ACTIVE_GIVEAWAYS.items() if g["target_chat_id"] == target_chat_id]
    if not chat_gas:
        message.reply_text("Hiện không có Giveaway nào đang diễn ra để hủy.")
        return

    for gid in chat_gas:
        ga = ACTIVE_GIVEAWAYS.pop(gid, None)
        for job in context.job_queue.get_jobs_by_name(f"ga_{gid}"):
            job.schedule_removal()
        if ga and ga.get("message_id"):
            try:
                context.bot.edit_message_text(
                    chat_id=target_chat_id,
                    message_id=ga["message_id"],
                    text=build_giveaway_text(ga) + "\n\n❌ <b>Giveaway đã bị hủy!</b>",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass

    context.bot.send_message(
        chat_id=target_chat_id,
        text=(
            "📢 Thông báo: Giveaway đã bị huỷ\n"
            " \n"
            "💭 Xin được chia buồn cùng chư vị"
        ),
    )
    if chat.type == "private":
        message.reply_text("✅ Đã hủy toàn bộ Giveaway đang chạy trên kênh/nhóm.")


def giveaway_now(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args

    target_chat_id = _get_target_chat_giveaways(chat, user, args)
    if target_chat_id == -1:
        if chat.type != "private":
            message.reply_text("Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày")
            try:
                message.delete()
            except BadRequest:
                pass
        else:
            message.reply_text("Bạn không phải Quản trị viên của kênh/nhóm này.")
        return
    if not target_chat_id:
        message.reply_text("Trong chat riêng, vui lòng dùng: /ganow @ten_kenh")
        return

    chat_gas = [gid for gid, g in ACTIVE_GIVEAWAYS.items() if g["target_chat_id"] == target_chat_id]
    if not chat_gas:
        message.reply_text("Hiện không có Giveaway nào đang diễn ra.")
        return

    latest_gid = chat_gas[-1]
    for job in context.job_queue.get_jobs_by_name(f"ga_{latest_gid}"):
        job.schedule_removal()
    finish_giveaway(context.bot, latest_gid)

    if chat.type == "private":
        message.reply_text("✅ Đã quay thưởng Giveaway ngay lập tức!")


def list_giveaways(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args

    target_chat_id = _get_target_chat_giveaways(chat, user, args)
    if target_chat_id == -1:
        if chat.type != "private":
            message.reply_text("Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày")
            try:
                message.delete()
            except BadRequest:
                pass
        else:
            message.reply_text("Bạn không phải Quản trị viên của kênh/nhóm này.")
        return
    if not target_chat_id:
        message.reply_text("Trong chat riêng, vui lòng dùng: /giveaways @ten_kenh")
        return

    chat_gas = [g for g in ACTIVE_GIVEAWAYS.values() if g["target_chat_id"] == target_chat_id]
    if not chat_gas:
        message.reply_text("Hiện không có Giveaway nào đang diễn ra.")
        return

    lines = ["📋 <b>DANH SÁCH GIVEAWAY ĐANG DIỄN RA:</b>\n"]
    for idx, ga in enumerate(chat_gas, start=1):
        lines.append(
            f"{idx}. 🎁 <b>{html.escape(ga['prize'])}</b>\n"
            f"   • Số giải: {ga['winners_count']} | Đã tham gia: {len(ga['participants'])}\n"
            f"   • Kết thúc: {format_vn_time(ga['end_time'])}"
        )

    message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


def reroll_giveaway(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args

    target_chat_id = _get_target_chat_giveaways(chat, user, args)
    if target_chat_id == -1:
        if chat.type != "private":
            message.reply_text("Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày")
            try:
                message.delete()
            except BadRequest:
                pass
        else:
            message.reply_text("Bạn không phải Quản trị viên của kênh/nhóm này.")
        return
    if not target_chat_id:
        message.reply_text("Trong chat riêng, vui lòng dùng: /reroll @ten_kenh")
        return

    last_ga = FINISHED_GIVEAWAYS.get(target_chat_id)
    if not last_ga:
        message.reply_text("Chưa có Giveaway nào đã kết thúc gần đây để quay lại (reroll).")
        return

    ACTIVE_GIVEAWAYS[last_ga["id"]] = last_ga
    finish_giveaway(context.bot, last_ga["id"], is_reroll=True)

    if chat.type == "private":
        message.reply_text("✅ Đã chọn lại danh sách người chiến thắng Giveaway!")


# ==============================================================================
# 4. THEO DÕI ĐỔI TÊN / USERNAME & CỘNG XP MỖI TIN NHẮN (CHỐNG NGẮT SSL DB)
# ==============================================================================
def track_member_activity(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or user.is_bot or user.id == 777000:
        return

    current_name = user.full_name or user.first_name or str(user.id)
    current_username = user.username or ""

    # --- A. Theo dõi đổi tên & đổi username ---
    notices = []
    with RANK_DB_LOCK:
        for attempt in range(2):
            try:
                record = SESSION.query(GroupUserHistory).get(user.id)
                if not record:
                    record = GroupUserHistory(user.id, current_name, current_username)
                    SESSION.add(record)
                    SESSION.commit()
                else:
                    old_name = record.full_name or ""
                    old_username = record.username or ""

                    if old_name != current_name:
                        notices.append(
                            f"{html.escape(old_name)} đã đổi tên thành {html.escape(current_name)}"
                        )
                        record.full_name = current_name

                    if old_username != current_username:
                        if current_username:
                            notices.append(
                                f"{html.escape(current_name)} đặt đổi Username thành @{html.escape(current_username)}"
                            )
                        else:
                            notices.append(
                                f"{html.escape(current_name)} đã gỡ Username"
                            )
                        record.username = current_username

                    if notices:
                        SESSION.commit()
                break
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
                notices.clear()
                if attempt == 1:
                    return
            finally:
                SESSION.remove()

    if notices and chat.type in ("group", "supergroup"):
        try:
            message.reply_text("\n".join(notices), parse_mode=ParseMode.HTML)
        except BadRequest:
            pass

    # --- B. Cộng XP tương tác trong nhóm ---
    if chat.type in ("group", "supergroup"):
        with RANK_DB_LOCK:
            for attempt in range(2):
                try:
                    rank_row = (
                        SESSION.query(GroupUserRank)
                        .filter(
                            GroupUserRank.chat_id == str(chat.id),
                            GroupUserRank.user_id == user.id,
                        )
                        .first()
                    )
                    if not rank_row:
                        rank_row = GroupUserRank(str(chat.id), user.id, xp=XP_PER_MSG, messages=1)
                        SESSION.add(rank_row)
                    else:
                        rank_row.xp += XP_PER_MSG
                        rank_row.messages += 1
                    SESSION.commit()
                    break
                except (OperationalError, PendingRollbackError):
                    SESSION.rollback()
                    SESSION.remove()
                    if attempt == 1:
                        return
                finally:
                    SESSION.remove()


# ==============================================================================
# 5. VẼ THẺ CẤP ĐỘ ANIME XANH TÍM SÁT MẪU GỐC & LỆNH /rank (CHỈ BẢN THÂN)
# ==============================================================================
def _load_font(size: int, bold: bool = False, italic: bool = False):
    if bold and italic:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-BoldItalic.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-BoldItalic.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
        ]
    elif italic:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        ]
    elif bold:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
    else:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _draw_detailed_sakura(
    base_img: Image.Image,
    cx: int,
    cy: int,
    radius: int,
    petal_outer: tuple,
    petal_inner: tuple,
    center_color: tuple,
    angle_offset: float = -90.0,
):
    """Vẽ bông hoa anh đào 5 cánh có rãnh cánh chữ V, nhụy và hào quang mềm mại."""
    size = radius * 3
    flower_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    f_draw = ImageDraw.Draw(flower_layer)
    mid = size // 2

    for i in range(5):
        ang = math.radians(i * 72.0 + angle_offset)
        perp = ang + math.pi / 2.0

        r_tip = radius * 1.02
        r_notch = radius * 0.78
        r_side = radius * 0.62
        spread = radius * 0.44

        p_base = (mid + math.cos(ang) * (radius * 0.12), mid + math.sin(ang) * (radius * 0.12))
        p_left_mid = (
            mid + math.cos(ang) * r_side - math.cos(perp) * spread,
            mid + math.sin(ang) * r_side - math.sin(perp) * spread,
        )
        p_left_tip = (
            mid + math.cos(ang) * r_tip - math.cos(perp) * (spread * 0.55),
            mid + math.sin(ang) * r_tip - math.sin(perp) * (spread * 0.55),
        )
        p_notch = (mid + math.cos(ang) * r_notch, mid + math.sin(ang) * r_notch)
        p_right_tip = (
            mid + math.cos(ang) * r_tip + math.cos(perp) * (spread * 0.55),
            mid + math.sin(ang) * r_tip + math.sin(perp) * (spread * 0.55),
        )
        p_right_mid = (
            mid + math.cos(ang) * r_side + math.cos(perp) * spread,
            mid + math.sin(ang) * r_side + math.sin(perp) * spread,
        )

        f_draw.polygon(
            [p_base, p_left_mid, p_left_tip, p_notch, p_right_tip, p_right_mid],
            fill=petal_outer,
        )
        in_scale = 0.68
        in_pts = [
            (mid + (px - mid) * in_scale, mid + (py - mid) * in_scale)
            for (px, py) in [p_base, p_left_mid, p_left_tip, p_notch, p_right_tip, p_right_mid]
        ]
        f_draw.polygon(in_pts, fill=petal_inner)

        stamen_end = (
            mid + math.cos(ang) * (radius * 0.42),
            mid + math.sin(ang) * (radius * 0.42),
        )
        f_draw.line([p_base, stamen_end], fill=center_color, width=max(1, radius // 14))

    cr = max(3, int(radius * 0.22))
    f_draw.ellipse([mid - cr, mid - cr, mid + cr, mid + cr], fill=center_color)

    glow = flower_layer.filter(ImageFilter.GaussianBlur(radius=3))
    base_img.alpha_composite(glow, (cx - mid, cy - mid))
    base_img.alpha_composite(flower_layer, (cx - mid, cy - mid))


def _draw_glow_text(
    base_img: Image.Image,
    pos: tuple,
    text: str,
    font,
    fill_color: tuple,
    glow_color: tuple,
    blur_radius: int = 7,
):
    glow_layer = Image.new("RGBA", base_img.size, (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow_layer)
    x, y = pos
    for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
        g_draw.text((x + dx, y + dy), text, font=font, fill=(15, 23, 52, 180))
    g_draw.text(pos, text, font=font, fill=glow_color)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    base_img.alpha_composite(glow_layer)

    draw = ImageDraw.Draw(base_img)
    draw.text(pos, text, font=font, fill=fill_color)


def generate_anime_rank_card(
    name: str,
    level: int,
    rank_pos: int,
    xp: int,
    prev_xp: int,
    next_xp: int,
    avatar_bytes: Optional[bytes] = None,
) -> BytesIO:
    W, H = 1200, 410
    custom_bg_path = os.path.join("FallenRobot", "resources", "rank_bg.png")
    has_custom_bg = os.path.exists(custom_bg_path)

    if has_custom_bg:
        card = Image.open(custom_bg_path).convert("RGBA").resize((W, H), Image.LANCZOS)
    else:
        card = Image.new("RGBA", (W, H), (14, 20, 48, 255))
        bg_draw = ImageDraw.Draw(card)
        for y in range(H):
            t = y / H
            r = int(14 + 26 * (t ** 1.2))
            g = int(20 + 36 * (t ** 1.1))
            b = int(54 + 68 * t)
            bg_draw.line([(0, y), (W, y)], fill=(r, g, b, 255))

    draw = ImageDraw.Draw(card)

    # --- 1. Ghép Avatar tròn vào đúng tâm khung hoa bên trái ---
    av_size = 204
    av_x, av_y = 66, 94

    if not has_custom_bg:
        cx, cy = av_x + av_size // 2, av_y + av_size // 2
        draw.ellipse([cx - 112, cy - 112, cx + 112, cy + 112], outline=(240, 249, 255, 255), width=5)

    avatar_img = None
    if avatar_bytes:
        try:
            avatar_img = Image.open(BytesIO(avatar_bytes)).convert("RGBA").resize((av_size, av_size), Image.LANCZOS)
        except Exception:
            avatar_img = None

    if not avatar_img:
        avatar_img = Image.new("RGBA", (av_size, av_size), (67, 56, 202, 255))
        av_draw = ImageDraw.Draw(avatar_img)
        initial = name[0].upper() if name else "U"
        f_init = _load_font(88, bold=True)
        bbox = av_draw.textbbox((0, 0), initial, font=f_init)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        av_draw.text(((av_size - tw) // 2, (av_size - th) // 2 - 10), initial, fill=(255, 255, 255, 255), font=f_init)

    mask = Image.new("L", (av_size, av_size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, av_size, av_size], fill=255)
    card.paste(avatar_img, (av_x, av_y), mask)

    # Chấm xanh trạng thái online góc dưới phải avatar
    dot_r = 16
    dot_cx, dot_cy = av_x + av_size - 16, av_y + av_size - 18
    draw.ellipse([dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r], fill=(34, 197, 94, 255))

    # --- 2. Ghép Tên thành viên + bông hoa anh đào kế bên ---
    font_name = _load_font(54, bold=True, italic=True)
    font_num = _load_font(58, bold=True)
    font_xp = _load_font(31, bold=True)

    display_name = name if len(name) <= 15 else name[:14] + "..."
    name_x, name_y = 315, 178
    _draw_glow_text(
        card,
        (name_x, name_y),
        display_name,
        font_name,
        fill_color=(248, 250, 252, 255),
        glow_color=(147, 197, 253, 200),
    )
    name_w = draw.textlength(display_name, font=font_name)
    _draw_detailed_sakura(
        card,
        int(name_x + name_w + 28),
        name_y + 30,
        22,
        (191, 219, 254, 245),
        (240, 249, 255, 255),
        (96, 165, 250, 255),
        -90,
    )

    # --- 3. Điền số Level & Rank vào đúng khoảng trống sau chữ LVL và RANK ---
    if has_custom_bg:
        _draw_glow_text(
            card,
            (792, 120),
            str(level),
            font_num,
            fill_color=(191, 219, 254, 255),
            glow_color=(59, 130, 246, 225),
        )
        _draw_glow_text(
            card,
            (974, 120),
            str(rank_pos),
            font_num,
            fill_color=(233, 213, 255, 255),
            glow_color=(168, 85, 247, 225),
        )

        # Điền số "xp / next_xp" ngay bên trái chữ "XP" có sẵn trên ảnh
        xp_num_text = f"{xp} / {next_xp}"
        w_xp_num = draw.textlength(xp_num_text, font=font_xp)
        _draw_glow_text(
            card,
            (976 - w_xp_num, 206),
            xp_num_text,
            font_xp,
            fill_color=(248, 250, 252, 255),
            glow_color=(147, 197, 253, 185),
        )
    else:
        font_lbl = _load_font(30, bold=True)
        right_align_x = 1005
        rank_val_str = f"{rank_pos}"
        rank_lbl_str = "RANK "
        lvl_val_str = f"{level}   "
        lvl_lbl_str = "LVL "

        w_rval = draw.textlength(rank_val_str, font=font_num)
        w_rlbl = draw.textlength(rank_lbl_str, font=font_lbl)
        w_lval = draw.textlength(lvl_val_str, font=font_num)
        w_llbl = draw.textlength(lvl_lbl_str, font=font_lbl)

        cur_x = right_align_x - (w_llbl + w_lval + w_rlbl + w_rval)
        top_y = 122

        draw.text((cur_x, top_y + 20), lvl_lbl_str, fill=(241, 245, 249, 255), font=font_lbl)
        cur_x += w_llbl
        _draw_glow_text(card, (cur_x, top_y), lvl_val_str, font_num, (191, 219, 254, 255), (59, 130, 246, 225))
        cur_x += w_lval
        draw.text((cur_x, top_y + 20), rank_lbl_str, fill=(241, 245, 249, 255), font=font_lbl)
        cur_x += w_rlbl
        _draw_glow_text(card, (cur_x, top_y), rank_val_str, font_num, (233, 213, 255, 255), (168, 85, 247, 225))

        xp_text = f"{xp} / {next_xp} XP"
        w_xp = draw.textlength(xp_text, font=font_xp)
        _draw_glow_text(card, (right_align_x - w_xp, 206), xp_text, font_xp, (248, 250, 252, 255), (147, 197, 253, 185))

    # --- 4. Đổ màu gradient thanh tiến trình vào lòng thanh ---
    bar_x1, bar_y1 = 301, 267
    bar_x2, bar_y2 = 1094, 313

    if not has_custom_bg:
        draw.rounded_rectangle(
            [bar_x1, bar_y1, bar_x2, bar_y2],
            radius=24,
            fill=(22, 30, 66, 185),
            outline=(219, 234, 254, 250),
            width=3,
        )

    progress = min(1.0, max(0.05, (xp - prev_xp) / max(1, next_xp - prev_xp)))
    inner_x1, inner_y1 = bar_x1 + 5, bar_y1 + 5
    max_bar_right = bar_x2 - 42
    inner_x2 = inner_x1 + int((max_bar_right - inner_x1) * progress)
    inner_y2 = bar_y2 - 5

    if inner_x2 > inner_x1 + 14:
        grad_w = inner_x2 - inner_x1
        grad_h = inner_y2 - inner_y1
        grad_img = Image.new("RGBA", (grad_w, grad_h), (0, 0, 0, 0))
        g_draw = ImageDraw.Draw(grad_img)
        for gx in range(grad_w):
            t = gx / max(1, grad_w)
            r = int(204 * (1 - t) + 152 * t)
            g = int(184 * (1 - t) + 218 * t)
            b = int(255 * (1 - t) + 255 * t)
            g_draw.line([(gx, 0), (gx, grad_h)], fill=(r, g, b, 245))

        g_mask = Image.new("L", (grad_w, grad_h), 0)
        ImageDraw.Draw(g_mask).rounded_rectangle([0, 0, grad_w, grad_h], radius=18, fill=255)
        card.paste(grad_img, (inner_x1, inner_y1), g_mask)

    bio = BytesIO()
    bio.name = "rank_card.png"
    card.convert("RGB").save(bio, format="PNG")
    bio.seek(0)
    return bio


def _delete_rank_msg_job(context: CallbackContext):
    chat_id, msg_id = context.job.context
    try:
        context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
    except BadRequest:
        pass


def rank_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if chat.type == "private":
        message.reply_text("Lệnh /rank chỉ sử dụng được trong nhóm chat!")
        return

    # Lệnh /rank chỉ áp dụng cho chính bản thân người gọi lệnh
    target_id = user.id
    xp = 0
    msg_count = 0
    rank_pos = 1

    with RANK_DB_LOCK:
        for attempt in range(2):
            try:
                row = (
                    SESSION.query(GroupUserRank)
                    .filter(
                        GroupUserRank.chat_id == str(chat.id),
                        GroupUserRank.user_id == target_id,
                    )
                    .first()
                )
                xp = row.xp if row else 0
                msg_count = row.messages if row else 0

                higher_count = (
                    SESSION.query(GroupUserRank)
                    .filter(
                        GroupUserRank.chat_id == str(chat.id),
                        GroupUserRank.xp > xp,
                    )
                    .count()
                )
                rank_pos = higher_count + 1
                break
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
                if attempt == 1:
                    message.reply_text(
                        "Kết nối cơ sở dữ liệu tạm gián đoạn, vui lòng thử lại sau vài giây!"
                    )
                    return
            finally:
                SESSION.remove()

    level, prev_xp, next_xp, rem_msgs = get_level_info(xp)
    realm_title = get_cultivation_realm(level)

    if is_user_admin(chat, target_id):
        perm_text = "🛡️ Quản trị viên (Admin)"
    elif is_approved(chat.id, target_id):
        perm_text = "🛡 Toàn quyền (Whitelist VIP)"
    else:
        perm_text = "👤 Thành viên thường"

    avatar_bytes = None
    try:
        photos = context.bot.get_user_profile_photos(target_id, limit=1)
        if photos.total_count > 0:
            file_obj = context.bot.get_file(photos.photos[0][-1].file_id)
            avatar_bytes = bytes(file_obj.download_as_bytearray())
    except Exception:
        pass

    display_name = user.full_name or user.first_name or str(target_id)
    card_img = generate_anime_rank_card(
        name=display_name,
        level=level,
        rank_pos=rank_pos,
        xp=xp,
        prev_xp=prev_xp,
        next_xp=next_xp,
        avatar_bytes=avatar_bytes,
    )

    user_link = mention_html(target_id, html.escape(display_name))
    caption = (
        f"🎖 <b>THẺ CẤP ĐỘ THÀNH VIÊN</b>\n"
        f"👤 {user_link} — Level {level} — <b>{realm_title}</b> 👑 (Hạng #{rank_pos})\n"
        f"✨ XP: <b>{xp:,} / {next_xp:,} xp</b> ({msg_count:,} tin • còn <b>{rem_msgs:,}</b> tin lên Lv.{level + 1})\n"
        f"🔓 Quyền: {perm_text}\n\n"
        f"⏱ <i>Thẻ tự xóa sau 15 giây.</i>"
    )

    sent = context.bot.send_photo(
        chat_id=chat.id,
        photo=card_img,
        caption=caption,
        parse_mode=ParseMode.HTML,
        reply_to_message_id=message.message_id,
    )

    context.job_queue.run_once(
        _delete_rank_msg_job,
        when=15,
        context=(chat.id, sent.message_id),
    )


__help__ = """
 ❍ /report*:* Reply một tin nhắn vi phạm để gửi báo cáo trực tiếp đến hộp thư riêng của Quản trị viên.
 ❍ /rank*:* Xem thẻ cấp độ, cảnh giới tu luyện, điểm XP và thứ hạng tương tác của bản thân trong nhóm (tự xóa sau 15 giây).
 ❍ *Tự động theo dõi tên:* Bot tự động thông báo khi thành viên thay đổi tên hiển thị hoặc `@username`.

*Chỉ dành cho Quản trị viên:*
 ❍ /settag <ID / @username / reply> <tag>*:* Đặt danh hiệu (tag) tùy chỉnh cho thành viên trong nhóm.
 ❍ /giveaway <thời gian> <số người thắng> <giải thưởng>*:* Tạo sự kiện Giveaway mới trong nhóm.
   • Trong chat riêng với bot: `/giveaway @ten_kenh <thời gian> <số người thắng> <giải thưởng>`
   • Định dạng thời gian hỗ trợ khoảng thời gian (`30m`, `2h`, `1d`...) hoặc mốc giờ (`20:00`, `20:00 09/11`).
 ❍ /ganow*:* Quay thưởng Giveaway ngay lập tức mà không cần chờ hết thời gian.
 ❍ /giveaways*:* Xem danh sách các Giveaway đang diễn ra.
 ❍ /reroll*:* Chọn lại toàn bộ người chiến thắng của Giveaway gần nhất.
 ❍ /huyga*:* Hủy các Giveaway đang diễn ra.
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
GIVEAWAY_HANDLER = CommandHandler("giveaway", start_giveaway, run_async=True)
GIVEAWAY_JOIN_CALLBACK = CallbackQueryHandler(
    giveaway_join_callback, pattern=r"^ga_join\|", run_async=True
)
CANCEL_GA_HANDLER = CommandHandler("huyga", cancel_giveaway, run_async=True)
GANOW_HANDLER = CommandHandler("ganow", giveaway_now, run_async=True)
LIST_GA_HANDLER = CommandHandler("giveaways", list_giveaways, run_async=True)
REROLL_GA_HANDLER = CommandHandler("reroll", reroll_giveaway, run_async=True)
RANK_HANDLER = CommandHandler(
    "rank", rank_command, filters=Filters.chat_type.groups, run_async=True
)
ACTIVITY_TRACKER_HANDLER = MessageHandler(
    Filters.all & ~Filters.status_update,
    track_member_activity,
    run_async=True,
)

dispatcher.add_handler(REPORT_HANDLER)
dispatcher.add_handler(REPORT_ACTION_CALLBACK)
dispatcher.add_handler(SETTAG_HANDLER)
dispatcher.add_handler(GIVEAWAY_HANDLER)
dispatcher.add_handler(GIVEAWAY_JOIN_CALLBACK)
dispatcher.add_handler(CANCEL_GA_HANDLER)
dispatcher.add_handler(GANOW_HANDLER)
dispatcher.add_handler(LIST_GA_HANDLER)
dispatcher.add_handler(REROLL_GA_HANDLER)
dispatcher.add_handler(RANK_HANDLER)
dispatcher.add_handler(ACTIVITY_TRACKER_HANDLER, 11)
