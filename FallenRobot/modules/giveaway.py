import atexit
import datetime
import html
import json
import random
import re
import threading
import time
from typing import Dict, List, Optional, Set

import pytz
from sqlalchemy import BigInteger, Boolean, Column, Integer, String, Text
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CallbackQueryHandler, CommandHandler
from telegram.utils.helpers import mention_html

from FallenRobot import LOGGER, dispatcher, updater
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin
from FallenRobot.modules.sql import BASE, SESSION

VN_TZ = pytz.timezone("Asia/Ho_Chi_Minh")
GA_LOCK = threading.RLock()


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL CHO GIVEAWAY (KHÔI PHỤC SAU KHI RESTART SERVER)
# ==============================================================================
class GroupGiveaway(BASE):
    __tablename__ = "group_giveaways"

    ga_id = Column(String(64), primary_key=True)
    target_chat_id = Column(BigInteger, index=True, nullable=False)
    host_id = Column(BigInteger, nullable=False)
    host_display = Column(String(255), nullable=False)
    prize = Column(Text, nullable=False)
    winners_count = Column(Integer, default=1)
    end_ts = Column(BigInteger, nullable=False)
    message_id = Column(BigInteger, nullable=True)
    participants_json = Column(Text, default="{}")
    is_active = Column(Boolean, default=True, index=True)

    def __init__(
        self,
        ga_id: str,
        target_chat_id: int,
        host_id: int,
        host_display: str,
        prize: str,
        winners_count: int,
        end_ts: int,
        message_id: Optional[int] = None,
        participants_json: str = "{}",
        is_active: bool = True,
    ):
        self.ga_id = ga_id
        self.target_chat_id = target_chat_id
        self.host_id = host_id
        self.host_display = host_display
        self.prize = prize
        self.winners_count = winners_count
        self.end_ts = end_ts
        self.message_id = message_id
        self.participants_json = participants_json
        self.is_active = is_active


GroupGiveaway.__table__.create(checkfirst=True)

ACTIVE_GIVEAWAYS: Dict[str, dict] = {}
FINISHED_GIVEAWAYS: Dict[int, dict] = {}
DIRTY_GIVEAWAYS: Set[str] = set()
GA_FLUSH_INTERVAL_SECONDS = 10


def _row_to_dict(row: GroupGiveaway) -> dict:
    try:
        raw_parts = json.loads(row.participants_json or "{}")
        participants = {int(k): v for k, v in raw_parts.items()}
    except Exception:
        participants = {}

    end_time = datetime.datetime.fromtimestamp(int(row.end_ts), tz=VN_TZ)
    return {
        "id": row.ga_id,
        "target_chat_id": int(row.target_chat_id),
        "host_id": int(row.host_id),
        "host_display": row.host_display,
        "prize": row.prize,
        "winners_count": int(row.winners_count),
        "end_time": end_time,
        "participants": participants,
        "message_id": int(row.message_id) if row.message_id else None,
    }


def _save_giveaway_db(ga: dict, is_active: bool = True):
    with GA_LOCK:
        for attempt in range(2):
            try:
                parts_str = json.dumps(
                    {str(k): v for k, v in ga["participants"].items()},
                    ensure_ascii=False,
                )
                end_ts = int(ga["end_time"].timestamp())
                row = SESSION.query(GroupGiveaway).get(ga["id"])
                if not row:
                    row = GroupGiveaway(
                        ga_id=ga["id"],
                        target_chat_id=ga["target_chat_id"],
                        host_id=ga["host_id"],
                        host_display=ga["host_display"],
                        prize=ga["prize"],
                        winners_count=ga["winners_count"],
                        end_ts=end_ts,
                        message_id=ga.get("message_id"),
                        participants_json=parts_str,
                        is_active=is_active,
                    )
                    SESSION.add(row)
                else:
                    row.message_id = ga.get("message_id")
                    row.participants_json = parts_str
                    row.is_active = is_active
                SESSION.commit()
                break
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
            except Exception as e:
                LOGGER.warning(f"Lỗi khi lưu Giveaway xuống DB: {e}")
                SESSION.rollback()
                break
            finally:
                SESSION.remove()


def flush_dirty_giveaways():
    """Đồng bộ các Giveaway vừa có người tham gia mới xuống PostgreSQL theo lô."""
    with GA_LOCK:
        if not DIRTY_GIVEAWAYS:
            return
        dirty_ids = list(DIRTY_GIVEAWAYS)
        DIRTY_GIVEAWAYS.clear()

    for gid in dirty_ids:
        with GA_LOCK:
            ga = ACTIVE_GIVEAWAYS.get(gid)
        if ga:
            _save_giveaway_db(ga, is_active=True)


def _ga_flush_job(context: CallbackContext):
    flush_dirty_giveaways()


atexit.register(flush_dirty_giveaways)


# ==============================================================================
# HÀM TIỆN ÍCH THỜI GIAN & HIỂN THỊ
# ==============================================================================
def parse_giveaway_endtime(time_str: str) -> Optional[datetime.datetime]:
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


def build_giveaway_text(ga: dict) -> str:
    prize = html.escape(ga["prize"])
    host_display = html.escape(ga["host_display"])
    winners_count = ga["winners_count"]
    end_str = format_vn_time(ga["end_time"])
    participants_count = len(ga["participants"])

    return (
        f"🎁 <b>GIVEAWAY: {prize}</b>\n\n"
        f"🏷 Nhà tài trợ: {host_display}\n"
        f"📦 Số lượng giải: <b>{winners_count}</b>\n"
        f"⏳ Hạn tham gia: <code>{end_str}</code>\n\n"
        f"👥 Đã tham gia: <b>{participants_count}</b>"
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
        return f"@{html.escape(user_info['username'])}"
    return mention_html(user_info["id"], html.escape(user_info["name"]))


# ==============================================================================
# XỬ LÝ KẾT THÚC & KHÔI PHỤC GIVEAWAY
# ==============================================================================
def finish_giveaway(bot, ga_id: str, is_reroll: bool = False):
    with GA_LOCK:
        DIRTY_GIVEAWAYS.discard(ga_id)
        ga = ACTIVE_GIVEAWAYS.pop(ga_id, None)
    if not ga:
        return

    FINISHED_GIVEAWAYS[ga["target_chat_id"]] = ga
    _save_giveaway_db(ga, is_active=False)

    participants: List[dict] = list(ga["participants"].values())
    winners_count = ga["winners_count"]
    prize = html.escape(ga["prize"])
    host_display = html.escape(ga["host_display"])

    if ga.get("message_id"):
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
                f"🎁 <b>Phần thưởng:</b> {prize}\n\n"
                f"🍀 <b>Người may mắn:</b> Không có thành viên nào tham gia.\n\n"
                f"Giveaway đã kết thúc mà không có người trúng giải."
            ),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
        return

    actual_winners_num = min(winners_count, len(participants))
    winners = random.sample(participants, actual_winners_num)
    winners_str = ", ".join(format_user_tag(w) for w in winners)

    prefix = "🔄 <b>QUAY LẠI GIẢI THƯỞNG (REROLL)</b>\n\n" if is_reroll else ""
    result_text = (
        f"{prefix}"
        f"🎁 <b>Phần thưởng:</b> {prize}\n\n"
        f"🍀 <b>Người may mắn:</b> {winners_str}\n\n"
        f"Vui lòng nhắn tin cho {host_display} để nhận giải thưởng nhé!"
    )

    bot.send_message(
        chat_id=ga["target_chat_id"],
        text=result_text,
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def _ga_timer_job(context: CallbackContext):
    ga_id = context.job.context
    if ga_id in ACTIVE_GIVEAWAYS:
        finish_giveaway(context.bot, ga_id)


def restore_active_giveaways():
    """Khôi phục các Giveaway chưa kết thúc từ PostgreSQL sau khi bot khởi động lại."""
    if not updater or not updater.job_queue:
        return

    with GA_LOCK:
        try:
            rows = (
                SESSION.query(GroupGiveaway)
                .filter(GroupGiveaway.is_active.is_(True))
                .all()
            )
            now = datetime.datetime.now(VN_TZ)
            for row in rows:
                ga = _row_to_dict(row)
                ACTIVE_GIVEAWAYS[ga["id"]] = ga
                delay = (ga["end_time"] - now).total_seconds()
                if delay <= 2:
                    updater.job_queue.run_once(
                        _ga_timer_job,
                        when=3,
                        context=ga["id"],
                        name=f"ga_{ga['id']}",
                    )
                else:
                    updater.job_queue.run_once(
                        _ga_timer_job,
                        when=delay,
                        context=ga["id"],
                        name=f"ga_{ga['id']}",
                    )
            if rows:
                LOGGER.info(f"Đã khôi phục {len(rows)} Giveaway đang hoạt động từ Database.")
        except Exception as e:
            LOGGER.warning(f"Lỗi khi khôi phục Giveaway từ DB: {e}")
            SESSION.rollback()
        finally:
            SESSION.remove()


# ==============================================================================
# CÁC LỆNH GIVEAWAY (/giveaway, /huyga, /ganow, /giveaways, /reroll)
# ==============================================================================
def start_giveaway(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    raw_text = (message.text or "").strip()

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
            message.reply_text(
                "Vui lòng nhập đầy đủ: @tên_kênh, thời gian, số người thắng và giải thưởng."
            )
            return
        channel_ref, rest = tokens[0], tokens[1].strip()
        try:
            target_chat = context.bot.get_chat(channel_ref)
        except BadRequest:
            message.reply_text(
                "Không tìm thấy kênh/nhóm này hoặc bot chưa được thêm vào kênh."
            )
            return

        if not is_user_admin(target_chat, user.id):
            message.reply_text(
                "Bạn phải là Quản trị viên của kênh/nhóm đó mới có thể tạo Giveaway!"
            )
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
        message.reply_text(
            "Thời gian kết thúc Giveaway phải cách hiện tại ít nhất 10 giây."
        )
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
            skip_cleanup=True,
        )
        ga_data["message_id"] = sent_msg.message_id
        with GA_LOCK:
            ACTIVE_GIVEAWAYS[ga_id] = ga_data
        _save_giveaway_db(ga_data, is_active=True)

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
    with GA_LOCK:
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
            "name": user.full_name or user.first_name or str(user.id),
        }
        DIRTY_GIVEAWAYS.add(ga_id)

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

    with GA_LOCK:
        chat_gas = [
            gid
            for gid, g in ACTIVE_GIVEAWAYS.items()
            if g["target_chat_id"] == target_chat_id
        ]

    if not chat_gas:
        message.reply_text("Hiện không có Giveaway nào đang diễn ra để hủy.")
        return

    for gid in chat_gas:
        with GA_LOCK:
            DIRTY_GIVEAWAYS.discard(gid)
            ga = ACTIVE_GIVEAWAYS.pop(gid, None)
        for job in context.job_queue.get_jobs_by_name(f"ga_{gid}"):
            job.schedule_removal()
        if ga:
            _save_giveaway_db(ga, is_active=False)
            if ga.get("message_id"):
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
            "📢 <b>Thông báo:</b> Giveaway đã bị huỷ\n\n"
            "💭 Xin được chia buồn cùng chư vị"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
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

    with GA_LOCK:
        chat_gas = [
            gid
            for gid, g in ACTIVE_GIVEAWAYS.items()
            if g["target_chat_id"] == target_chat_id
        ]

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

    with GA_LOCK:
        chat_gas = [
            g
            for g in ACTIVE_GIVEAWAYS.values()
            if g["target_chat_id"] == target_chat_id
        ]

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
        with GA_LOCK:
            try:
                row = (
                    SESSION.query(GroupGiveaway)
                    .filter(
                        GroupGiveaway.target_chat_id == target_chat_id,
                        GroupGiveaway.is_active.is_(False),
                    )
                    .order_by(GroupGiveaway.end_ts.desc())
                    .first()
                )
                if row:
                    last_ga = _row_to_dict(row)
            except Exception:
                SESSION.rollback()
            finally:
                SESSION.remove()

    if not last_ga:
        message.reply_text(
            "Chưa có Giveaway nào đã kết thúc gần đây để quay lại (reroll)."
        )
        return

    with GA_LOCK:
        ACTIVE_GIVEAWAYS[last_ga["id"]] = last_ga
    finish_giveaway(context.bot, last_ga["id"], is_reroll=True)

    if chat.type == "private":
        message.reply_text("✅ Đã chọn lại danh sách người chiến thắng Giveaway!")


__help__ = """
*Chỉ dành cho Quản trị viên:*
 ❍ /giveaway <thời gian> <số người thắng> <giải thưởng>*:* Tạo sự kiện Giveaway mới trong nhóm.
   • Trong chat riêng với bot: `/giveaway @ten_kenh <thời gian> <số người thắng> <giải thưởng>`
   • Định dạng thời gian hỗ trợ khoảng thời gian (`30m`, `2h`, `1d`...) hoặc mốc giờ (`20:00`, `20:00 09/11`).
 ❍ /ganow*:* Quay thưởng Giveaway ngay lập tức mà không cần chờ hết thời gian.
 ❍ /giveaways*:* Xem danh sách các Giveaway đang diễn ra.
 ❍ /reroll*:* Chọn lại toàn bộ người chiến thắng của Giveaway gần nhất.
 ❍ /huyga*:* Hủy các Giveaway đang diễn ra.
"""

__mod_name__ = "Giveaway"

GIVEAWAY_HANDLER = CommandHandler("giveaway", start_giveaway, run_async=True)
GIVEAWAY_JOIN_CALLBACK = CallbackQueryHandler(
    giveaway_join_callback, pattern=r"^ga_join\|", run_async=True
)
CANCEL_GA_HANDLER = CommandHandler("huyga", cancel_giveaway, run_async=True)
GANOW_HANDLER = CommandHandler("ganow", giveaway_now, run_async=True)
LIST_GA_HANDLER = CommandHandler("giveaways", list_giveaways, run_async=True)
REROLL_GA_HANDLER = CommandHandler("reroll", reroll_giveaway, run_async=True)

dispatcher.add_handler(GIVEAWAY_HANDLER)
dispatcher.add_handler(GIVEAWAY_JOIN_CALLBACK)
dispatcher.add_handler(CANCEL_GA_HANDLER)
dispatcher.add_handler(GANOW_HANDLER)
dispatcher.add_handler(LIST_GA_HANDLER)
dispatcher.add_handler(REROLL_GA_HANDLER)

if updater and updater.job_queue:
    updater.job_queue.run_repeating(
        _ga_flush_job,
        interval=GA_FLUSH_INTERVAL_SECONDS,
        first=GA_FLUSH_INTERVAL_SECONDS,
        name="flush_giveaway_db_job",
    )

restore_active_giveaways()
