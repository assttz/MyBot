import re
import random
from datetime import datetime, timedelta, timezone
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ChatPermissions,
)
from telegram.constants import ChatMemberStatus, ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    ContextTypes,
    CommandHandler,
    CallbackQueryHandler,
)

# Múi giờ Việt Nam (UTC+7)
VN_TZ = timezone(timedelta(hours=7))

# Lưu trữ tạm trong bộ nhớ (RAM)
ACTIVE_GIVEAWAYS = {}   # {ga_id: dict}
LAST_GIVEAWAYS = {}     # {chat_id: dict} -> dùng cho /reroll
USER_WARNS = {}         # {(chat_id, user_id): int}


# ==========================================
# HÀM HỖ TRỢ (HELPERS)
# ==========================================

async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE, chat_id: int = None) -> bool:
    """Kiểm tra người gửi lệnh có phải Admin/Creator không."""
    user = update.effective_user
    target_chat = chat_id or update.effective_chat.id
    if not user:
        return False
    try:
        member = await context.bot.get_chat_member(target_chat, user.id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
    except TelegramError:
        return False


async def delete_cmd_msg(update: Update):
    """Tự động xóa tin nhắn lệnh của admin sau khi thực hiện."""
    if update.effective_message:
        try:
            await update.effective_message.delete()
        except TelegramError:
            pass


def format_username(user) -> str:
    """Trả về @username nếu có, ngược lại trả về tên hiển thị."""
    if user.username:
        return f"@{user.username}"
    return user.full_name


def parse_giveaway_time(args: list):
    """
    Phân tích thời gian giveaway từ args:
    - Dạng tương đối: 30s, 15m, 2h, 1d
    - Dạng giờ trong ngày: 20:00
    - Dạng giờ + ngày/tháng: 20:00 09/11
    Trả về: (end_datetime_vn, số_token_đã_dùng) hoặc (None, 0)
    """
    now = datetime.now(VN_TZ)
    if not args:
        return None, 0

    first = args[0].lower()

    # 1. Dạng 10s, 30m, 2h, 1d
    m_rel = re.fullmatch(r"(\d+)([smhd])", first)
    if m_rel:
        val, unit = int(m_rel.group(1)), m_rel.group(2)
        delta_map = {
            "s": timedelta(seconds=val),
            "m": timedelta(minutes=val),
            "h": timedelta(hours=val),
            "d": timedelta(days=val),
        }
        return now + delta_map[unit], 1

    # 2. Dạng HH:MM (và tùy chọn DD/MM ở token tiếp theo)
    m_time = re.fullmatch(r"(\d{1,2}):(\d{2})", first)
    if m_time:
        hour, minute = int(m_time.group(1)), int(m_time.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None, 0

        # Kiểm tra có kèm DD/MM không
        if len(args) >= 2:
            m_date = re.fullmatch(r"(\d{1,2})/(\d{1,2})", args[1])
            if m_date:
                day, month = int(m_date.group(1)), int(m_date.group(2))
                try:
                    target = datetime(now.year, month, day, hour, minute, tzinfo=VN_TZ)
                    if target <= now:
                        target = datetime(now.year + 1, month, day, hour, minute, tzinfo=VN_TZ)
                    return target, 2
                except ValueError:
                    return None, 0

        # Chỉ có HH:MM -> cùng ngày (nếu đã qua giờ thì tính sang ngày mai)
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return target, 1

    return None, 0


# ==========================================
# 1. LỆNH /report & XỬ LÝ NÚT BẤM ADMIN
# ==========================================

async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    msg = update.effective_message

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await msg.reply_text("Lệnh /report chỉ dùng trong nhóm.")
        return

    if not msg.reply_to_message:
        await msg.reply_text("Vui lòng reply tin nhắn cần báo cáo khi dùng lệnh /report.")
        return

    replied = msg.reply_to_message
    target = replied.from_user
    if not target:
        return

    target_username = f"@{target.username}" if target.username else "Không có"
    replied_content = replied.text or replied.caption or "[Tin nhắn media / không có văn bản]"

    admin_text = (
        f"📢 Có báo cáo từ thành viên ({chat.title})\n\n"
        f"👤 {target.full_name} - {target_username} - {target.id}\n"
        f"👉🏻 {replied_content}"
    )

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("⚠️ Cảnh cáo", callback_data=f"rep_warn:{chat.id}:{target.id}"),
            InlineKeyboardButton("🔇 Cấm chat (2h)", callback_data=f"rep_mute:{chat.id}:{target.id}"),
            InlineKeyboardButton("🚫 Ban", callback_data=f"rep_ban:{chat.id}:{target.id}"),
        ]
    ])

    # Gửi báo cáo tới chat riêng của toàn bộ Admin trong nhóm
    try:
        admins = await context.bot.get_chat_administrators(chat.id)
        for admin in admins:
            if admin.user.is_bot:
                continue
            try:
                await context.bot.send_message(
                    chat_id=admin.user.id,
                    text=admin_text,
                    reply_markup=keyboard,
                )
            except TelegramError:
                # Admin chưa /start bot hoặc đã chặn bot
                continue
    except TelegramError:
        pass

    # Phản hồi trên nhóm
    await msg.reply_text(
        "❗️ Báo cáo đã được gửi đến Admins \n"
        "💠 Đang chờ quyết định của Admins"
    )


async def report_action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    parts = query.data.split(":")
    action, chat_id, target_id = parts[0], int(parts[1]), int(parts[2])

    # Kiểm tra lại quyền admin của người bấm nút
    try:
        member = await context.bot.get_chat_member(chat_id, query.from_user.id)
        if member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            await query.answer("Bạn không có quyền quản trị trong nhóm này!", show_alert=True)
            return
    except TelegramError:
        await query.answer("Không thể xác minh quyền quản trị.", show_alert=True)
        return

    try:
        if action == "rep_warn":
            key = (chat_id, target_id)
            USER_WARNS[key] = USER_WARNS.get(key, 0) + 1
            count = USER_WARNS[key]
            result_note = f"⚠️ Đã cảnh cáo người dùng `{target_id}` (Lần {count})."
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ Người dùng có ID `{target_id}` đã bị Admin cảnh cáo (Lần {count}).",
                parse_mode=ParseMode.MARKDOWN,
            )

        elif action == "rep_mute":
            until = datetime.now(timezone.utc) + timedelta(hours=2)
            await context.bot.restrict_chat_member(
                chat_id=chat_id,
                user_id=target_id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until,
            )
            result_note = f"🔇 Đã cấm chat (Mute 2h) người dùng `{target_id}`."
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"🔇 Người dùng có ID `{target_id}` đã bị cấm chat 2 giờ theo quyết định của Admin.",
                parse_mode=ParseMode.MARKDOWN,
            )

        elif action == "rep_ban":
            await context.bot.ban_chat_member(chat_id=chat_id, user_id=target_id)
            result_note = f"🚫 Đã Ban người dùng `{target_id}` khỏi nhóm."
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"🚫 Người dùng có ID `{target_id}` đã bị Ban khỏi nhóm theo quyết định của Admin.",
                parse_mode=ParseMode.MARKDOWN,
            )
        else:
            return

        await query.edit_message_text(
            text=f"{query.message.text}\n\n✅ **Đã xử lý bởi {query.from_user.full_name}:**\n{result_note}",
            parse_mode=ParseMode.MARKDOWN,
        )
    except TelegramError as e:
        await query.answer(f"Lỗi thực thi: {e.message}", show_alert=True)


# ==========================================
# 2. LỆNH /settag (CHỈ ADMIN)
# ==========================================

async def settag_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    msg = update.effective_message

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if not await is_admin(update, context):
        return

    args = context.args
    target_id = None
    tag_text = ""

    # Trường hợp 1: Reply tin nhắn -> /settag <tag>
    if msg.reply_to_message and msg.reply_to_message.from_user:
        target_id = msg.reply_to_message.from_user.id
        tag_text = " ".join(args).strip()
    # Trường hợp 2: Truyền ID hoặc @username -> /settag <id/@user> <tag>
    elif len(args) >= 2:
        raw_target = args[0]
        tag_text = " ".join(args[1:]).strip()
        if raw_target.isdigit():
            target_id = int(raw_target)
        elif raw_target.startswith("@"):
            try:
                # Lưu ý: Bot API chỉ resolve @username trực tiếp nếu có sẵn trong cache/nhóm
                # Nếu bot có database lưu user_id theo username, hãy tra ở đây.
                chat_info = await context.bot.get_chat(raw_target)
                target_id = chat_info.id
            except TelegramError:
                await msg.reply_text("❌ Không tìm thấy người dùng từ @username này. Hãy dùng ID hoặc reply tin nhắn.")
                await delete_cmd_msg(update)
                return

    if not target_id or not tag_text:
        await msg.reply_text("Cú pháp: `/settag <id/@username/reply> <tag>`", parse_mode=ParseMode.MARKDOWN)
        await delete_cmd_msg(update)
        return

    if len(tag_text) > 16:
        await msg.reply_text("❌ Tag (custom title) tối đa 16 ký tự theo giới hạn của Telegram.")
        await delete_cmd_msg(update)
        return

    try:
        member = await context.bot.get_chat_member(chat.id, target_id)
        # Telegram yêu cầu user phải là admin mới đặt được custom title
        if member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            await context.bot.promote_chat_member(
                chat_id=chat.id,
                user_id=target_id,
                can_manage_chat=True,  # Quyền tối thiểu để trở thành admin nhận tag
            )
        await context.bot.set_chat_administrator_custom_title(
            chat_id=chat.id,
            user_id=target_id,
            custom_title=tag_text,
        )
        await context.bot.send_message(
            chat_id=chat.id,
            text=f"✅ Đã cập nhật tag **{tag_text}** cho `{target_id}`.",
            parse_mode=ParseMode.MARKDOWN,
        )
    except TelegramError as e:
        await context.bot.send_message(
            chat_id=chat.id,
            text=f"❌ Không thể đặt tag: {e.message}\n(Đảm bảo bot có quyền Thêm quản trị viên).",
        )

    await delete_cmd_msg(update)


# ==========================================
# 3. HỆ THỐNG GIVEAWAY (CHỈ ADMIN)
# ==========================================

def build_ga_text(ga: dict) -> str:
    end_str = ga["end_time"].strftime("%H:%M %d/%m/%Y")
    return (
        f"🎁 GIVEAWAY: {ga['prize']}\n\n"
        f"🏷 Nhà tài trợ: {ga['sponsor']}\n"
        f"📦 Số lượng: {ga['winners_count']}\n"
        f"⏳ Hạn tham gia: {end_str}\n\n"
        f"👥 Đã tham gia: {len(ga['participants'])}"
    )


def build_ga_keyboard(ga_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎉 Tham gia Giveaway", callback_data=f"ga_join:{ga_id}")]
    ])


async def finish_giveaway(context: ContextTypes.DEFAULT_TYPE, ga_id: str):
    """Kết thúc giveaway, chọn ngẫu nhiên người thắng và công bố."""
    ga = ACTIVE_GIVEAWAYS.pop(ga_id, None)
    if not ga:
        return

    # Hủy job hẹn giờ nếu được gọi sớm từ /ganow
    if ga.get("job"):
        ga["job"].schedule_removal()

    # Xóa nút tham gia trên tin nhắn gốc
    try:
        await context.bot.edit_message_reply_markup(
            chat_id=ga["chat_id"],
            message_id=ga["message_id"],
            reply_markup=None,
        )
    except TelegramError:
        pass

    # Lưu lại để dùng cho /reroll
    LAST_GIVEAWAYS[ga["chat_id"]] = ga

    participants = list(ga["participants"].values())  # danh sách @username hoặc tên
    if not participants:
        await context.bot.send_message(
            chat_id=ga["chat_id"],
            text=f"🎁 GIVEAWAY: {ga['prize']}\n\n😢 Không có ai tham gia giveaway này.",
        )
        return

    win_count = min(ga["winners_count"], len(participants))
    winners = random.sample(participants, win_count)
    winners_str = ", ".join(winners)

    result_text = (
        f"🎁 Phần thưởng: {ga['prize']}\n\n"
        f"🍀 Người may mắn: {winners_str}\n\n"
        f"Vui lòng vào nhắn tin cho {ga['sponsor']} để nhận giải thưởng nhé!"
    )
    await context.bot.send_message(chat_id=ga["chat_id"], text=result_text)


async def ga_timer_job(context: ContextTypes.DEFAULT_TYPE):
    ga_id = context.job.data
    await finish_giveaway(context, ga_id)


async def giveaway_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    msg = update.effective_message
    user = update.effective_user
    args = context.args

    target_chat_id = chat.id

    # Nếu dùng trong chat riêng: /giveaway @tenkenh <thoigian> <songuoithang> <phanthuong>
    if chat.type == ChatType.PRIVATE:
        if len(args) < 4:
            await msg.reply_text(
                "Cú pháp trong chat riêng:\n`/giveaway @tenkenh <thời_gian> <số_người_thắng> <giải_thưởng>`",
                parse_mode=ParseMode.MARKDOWN,
            )
            return
        channel_ref = args[0]
        try:
            target_chat = await context.bot.get_chat(channel_ref)
            target_chat_id = target_chat.id
        except TelegramError:
            await msg.reply_text("❌ Không tìm thấy kênh/nhóm hoặc bot chưa được thêm vào kênh đó.")
            return

        if not await is_admin(update, context, chat_id=target_chat_id):
            await msg.reply_text("❌ Bạn không phải Admin của kênh/nhóm này.")
            return
        args = args[1:]
    else:
        if not await is_admin(update, context):
            return

    end_time, used_tokens = parse_giveaway_time(args)
    if not end_time or len(args) < used_tokens + 2:
        await context.bot.send_message(
            chat_id=chat.id,
            text=(
                "❌ Sai cú pháp.\n"
                "Ví dụ: `/giveaway 2h 3 Nitro` hoặc `/giveaway 20:00 2 Card 50k` hoặc `/giveaway 20:00 09/11 1 VIP`"
            ),
            parse_mode=ParseMode.MARKDOWN,
        )
        await delete_cmd_msg(update)
        return

    try:
        winners_count = int(args[used_tokens])
        if winners_count <= 0:
            raise ValueError
    except ValueError:
        await context.bot.send_message(chat_id=chat.id, text="❌ Số người thắng phải là số nguyên dương.")
        await delete_cmd_msg(update)
        return

    prize = " ".join(args[used_tokens + 1:]).strip()
    sponsor = format_username(user)
    ga_id = f"{target_chat_id}_{int(datetime.now().timestamp())}"

    ga_data = {
        "id": ga_id,
        "chat_id": target_chat_id,
        "message_id": None,
        "prize": prize,
        "sponsor": sponsor,
        "winners_count": winners_count,
        "end_time": end_time,
        "participants": {},  # {user_id: "@username"}
        "job": None,
    }

    try:
        sent = await context.bot.send_message(
            chat_id=target_chat_id,
            text=build_ga_text(ga_data),
            reply_markup=build_ga_keyboard(ga_id),
        )
        ga_data["message_id"] = sent.message_id
    except TelegramError as e:
        await context.bot.send_message(chat_id=chat.id, text=f"❌ Không thể đăng Giveaway: {e.message}")
        await delete_cmd_msg(update)
        return

    delay_seconds = max(1, (end_time - datetime.now(VN_TZ)).total_seconds())
    job = context.job_queue.run_once(ga_timer_job, when=delay_seconds, data=ga_id, name=ga_id)
    ga_data["job"] = job
    ACTIVE_GIVEAWAYS[ga_id] = ga_data

    if chat.type == ChatType.PRIVATE:
        await msg.reply_text(f"✅ Đã tạo Giveaway thành công trên kênh `{target_chat_id}`!", parse_mode=ParseMode.MARKDOWN)

    await delete_cmd_msg(update)


async def ga_join_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = query.from_user
    ga_id = query.data.split(":", 1)[1]

    ga = ACTIVE_GIVEAWAYS.get(ga_id)
    if not ga:
        await query.answer("Giveaway này đã kết thúc hoặc bị hủy!", show_alert=True)
        return

    if user.id in ga["participants"]:
        await query.answer("Bạn đã tham gia Giveaway này rồi!", show_alert=True)
        return

    ga["participants"][user.id] = format_username(user)
    await query.answer("🎉 Bạn đã tham gia Giveaway thành công!")

    try:
        await query.edit_message_text(
            text=build_ga_text(ga),
            reply_markup=build_ga_keyboard(ga_id),
        )
    except TelegramError:
        pass


async def huyga_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type != ChatType.PRIVATE and not await is_admin(update, context):
        return

    # Tìm tất cả GA đang chạy trong chat hiện tại (hoặc tất cả nếu dùng từ DM)
    to_cancel = [
        ga_id for ga_id, ga in ACTIVE_GIVEAWAYS.items()
        if chat.type == ChatType.PRIVATE or ga["chat_id"] == chat.id
    ]

    if not to_cancel:
        await context.bot.send_message(chat_id=chat.id, text="Hiện không có Giveaway nào đang diễn ra.")
        await delete_cmd_msg(update)
        return

    for ga_id in to_cancel:
        ga = ACTIVE_GIVEAWAYS.pop(ga_id)
        if ga.get("job"):
            ga["job"].schedule_removal()
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=ga["chat_id"],
                message_id=ga["message_id"],
                reply_markup=None,
            )
        except TelegramError:
            pass
        await context.bot.send_message(
            chat_id=ga["chat_id"],
            text="📢 Thông báo: Giveaway đã bị huỷ\n \n💭 Xin được chia buồn cùng chư vị",
        )

    await delete_cmd_msg(update)


async def ganow_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type != ChatType.PRIVATE and not await is_admin(update, context):
        return

    target_ids = [
        ga_id for ga_id, ga in ACTIVE_GIVEAWAYS.items()
        if chat.type == ChatType.PRIVATE or ga["chat_id"] == chat.id
    ]

    if not target_ids:
        await context.bot.send_message(chat_id=chat.id, text="Không có Giveaway nào đang chạy để quay ngay.")
        await delete_cmd_msg(update)
        return

    for ga_id in target_ids:
        await finish_giveaway(context, ga_id)

    await delete_cmd_msg(update)


async def giveaways_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type != ChatType.PRIVATE and not await is_admin(update, context):
        return

    items = [
        ga for ga in ACTIVE_GIVEAWAYS.values()
        if chat.type == ChatType.PRIVATE or ga["chat_id"] == chat.id
    ]

    if not items:
        await context.bot.send_message(chat_id=chat.id, text="📭 Hiện không có Giveaway nào đang hoạt động.")
        await delete_cmd_msg(update)
        return

    lines = ["📋 **Danh sách Giveaway đang diễn ra:**\n"]
    for idx, ga in enumerate(items, 1):
        end_str = ga["end_time"].strftime("%H:%M %d/%m")
        lines.append(
            f"{idx}. 🎁 **{ga['prize']}** — SL: `{ga['winners_count']}` — "
            f"Tham gia: `{len(ga['participants'])}` — Hạn: `{end_str}`"
        )

    await context.bot.send_message(
        chat_id=chat.id,
        text="\n".join(lines),
        parse_mode=ParseMode.MARKDOWN,
    )
    await delete_cmd_msg(update)


async def reroll_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type != ChatType.PRIVATE and not await is_admin(update, context):
        return

    ga = LAST_GIVEAWAYS.get(chat.id)
    if not ga and chat.type == ChatType.PRIVATE and LAST_GIVEAWAYS:
        # Nếu gọi từ DM, lấy giveaway kết thúc gần nhất
        ga = list(LAST_GIVEAWAYS.values())[-1]

    if not ga or not ga["participants"]:
        await context.bot.send_message(chat_id=chat.id, text="❌ Không có Giveaway nào gần đây để reroll.")
        await delete_cmd_msg(update)
        return

    participants = list(ga["participants"].values())
    win_count = min(ga["winners_count"], len(participants))
    winners = random.sample(participants, win_count)
    winners_str = ", ".join(winners)

    result_text = (
        f"🎁 Phần thưởng: {ga['prize']}\n\n"
        f"🍀 Người may mắn: {winners_str}\n\n"
        f"Vui lòng vào nhắn tin cho {ga['sponsor']} để nhận giải thưởng nhé!"
    )
    await context.bot.send_message(chat_id=ga["chat_id"], text=result_text)
    await delete_cmd_msg(update)


# ==========================================
# ĐĂNG KÝ HANDLERS & HELP
# ==========================================

def setup(application):
    """Gọi hàm setup(application) từ main.py để nạp module."""
    application.add_handler(CommandHandler("report", report_cmd))
    application.add_handler(CallbackQueryHandler(report_action_callback, pattern=r"^rep_(warn|mute|ban):"))

    application.add_handler(CommandHandler("settag", settag_cmd))

    application.add_handler(CommandHandler("giveaway", giveaway_cmd))
    application.add_handler(CallbackQueryHandler(ga_join_callback, pattern=r"^ga_join:"))
    application.add_handler(CommandHandler("huyga", huyga_cmd))
    application.add_handler(CommandHandler("ganow", ganow_cmd))
    application.add_handler(CommandHandler("giveaways", giveaways_cmd))
    application.add_handler(CommandHandler("reroll", reroll_cmd))


__help__ = """
 ❍ /report (reply)*:* Báo cáo tin nhắn vi phạm đến chat riêng của các Admin.
 ❍ /settag <id/@username/reply> <tag>*:* Đặt tag thành viên (chỉ Admin).
 ❍ /giveaway <thời_gian> <số_người_thắng> <giải_thưởng>*:* Tạo Giveaway (hỗ trợ 2h, 20:00, 20:00 09/11). Trong chat riêng dùng `/giveaway @kenh ...`
 ❍ /giveaways*:* Xem các Giveaway đang diễn ra.
 ❍ /ganow*:* Quay thưởng Giveaway ngay lập tức.
 ❍ /huyga*:* Hủy các Giveaway hiện có.
 ❍ /reroll*:* Chọn lại toàn bộ người chiến thắng của Giveaway gần nhất.
"""

__mod_name__ = "Gʀᴏᴜᴘ"
