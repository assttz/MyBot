import datetime
import html
import random
import re
import time
from typing import Dict, List, Optional

import pytz
from telegram import (
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ParseMode,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CallbackQueryHandler, CommandHandler, Filters
from telegram.utils.helpers import mention_html

from FallenRobot import LOGGER, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import (
    bot_admin,
    is_user_admin,
    user_admin,
)
from FallenRobot.modules.helper_funcs.extraction import extract_user_and_text
from FallenRobot.modules.warns import warn

VN_TZ = pytz.timezone("Asia/Ho_Chi_Minh")

# Lưu trữ danh sách Giveaway đang hoạt động và đã kết thúc để hỗ trợ /reroll
ACTIVE_GIVEAWAYS: Dict[str, dict] = {}
FINISHED_GIVEAWAYS: Dict[int, dict] = {}


def parse_giveaway_endtime(time_str: str) -> Optional[datetime.datetime]:
    """
    Hỗ trợ:
    1. Khoảng thời gian: 30s, 10m, 2h, 1d, 1w, 1mo/1th/1M, 1y
    2. Mốc giờ trong ngày: HH:MM (ví dụ: 20:00)
    3. Mốc giờ + ngày: HH:MM DD/MM hoặc HH:MM DD/MM/YYYY (ví dụ: 20:00 09/11)
    """
    now = datetime.datetime.now(VN_TZ)
    raw = time_str.strip()

    # Kiểm tra dạng khoảng thời gian (giống /mute)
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

    # Kiểm tra dạng HH:MM DD/MM(/YYYY)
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

    # Kiểm tra dạng HH:MM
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

    tag_clean = tag_text.strip()[:16]  # Giới hạn tối đa 16 ký tự của Telegram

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

    # Gỡ nút tham gia ở tin nhắn gốc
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

    # Trường hợp 1: Gọi trong chat riêng -> tham số đầu phải là @tenkenh hoặc ID kênh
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
        # Trường hợp 2: Gọi trong nhóm -> kiểm tra Admin nhóm
        if not is_user_admin(chat, user.id):
            message.reply_text("Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày")
            try:
                message.delete()
            except BadRequest:
                pass
            return
        target_chat_id = chat.id

    # Tách thời gian (hỗ trợ cả dạng 1 từ như "20:00", "2h" và dạng 2 từ như "20:00 09/11")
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
    """Xác định chat_id mục tiêu (nhóm hiện tại hoặc @channel nếu gọi từ chat riêng)."""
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


__help__ = """
 ❍ /report*:* Reply một tin nhắn vi phạm để gửi báo cáo trực tiếp đến hộp thư riêng của Quản trị viên.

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

dispatcher.add_handler(REPORT_HANDLER)
dispatcher.add_handler(REPORT_ACTION_CALLBACK)
dispatcher.add_handler(SETTAG_HANDLER)
dispatcher.add_handler(GIVEAWAY_HANDLER)
dispatcher.add_handler(GIVEAWAY_JOIN_CALLBACK)
dispatcher.add_handler(CANCEL_GA_HANDLER)
dispatcher.add_handler(GANOW_HANDLER)
dispatcher.add_handler(LIST_GA_HANDLER)
dispatcher.add_handler(REROLL_GA_HANDLER)
