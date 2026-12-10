import html
import threading
import time
from typing import Dict

from sqlalchemy import BigInteger, Column, Float, String
from telegram import MessageEntity, ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, Filters, MessageHandler

from FallenRobot import dispatcher
from FallenRobot.modules.disable import DisableAbleCommandHandler
from FallenRobot.modules.sql import BASE, SESSION, afk_sql as sql
from FallenRobot.modules.users import get_user_id

AFK_GROUP = 7
AFK_REPLY_GROUP = 8


# ==============================================================================
# LƯU MỐC THỜI GIAN BẮT ĐẦU AFK (BỀN VỮNG TRÊN POSTGRESQL + CACHE RAM)
# ==============================================================================
class AfkTimeStore(BASE):
    __tablename__ = "afk_start_times"

    user_id = Column(BigInteger, primary_key=True)
    started_at = Column(Float, nullable=False)
    reason = Column(String)

    def __init__(self, user_id, started_at, reason=""):
        self.user_id = user_id
        self.started_at = started_at
        self.reason = reason


AfkTimeStore.__table__.create(checkfirst=True)

AFK_LOCK = threading.RLock()
AFK_START_CACHE: Dict[int, float] = {}


def _set_afk_time(user_id: int, reason: str):
    now_ts = time.time()
    with AFK_LOCK:
        AFK_START_CACHE[user_id] = now_ts
        row = SESSION.query(AfkTimeStore).get(user_id)
        if not row:
            row = AfkTimeStore(user_id, now_ts, reason)
            SESSION.add(row)
        else:
            row.started_at = now_ts
            row.reason = reason
        SESSION.commit()


def _pop_afk_time(user_id: int) -> float:
    with AFK_LOCK:
        started_at = AFK_START_CACHE.pop(user_id, None)
        row = SESSION.query(AfkTimeStore).get(user_id)
        if row:
            if started_at is None:
                started_at = row.started_at
            SESSION.delete(row)
            SESSION.commit()
        return started_at or time.time()


def _get_afk_time(user_id: int) -> float:
    with AFK_LOCK:
        if user_id in AFK_START_CACHE:
            return AFK_START_CACHE[user_id]
        row = SESSION.query(AfkTimeStore).get(user_id)
        if row:
            AFK_START_CACHE[user_id] = row.started_at
            return row.started_at
        return time.time()


def format_afk_duration(seconds: float) -> str:
    total_sec = int(max(0, seconds))
    if total_sec < 60:
        return "một lúc"

    total_minutes = total_sec // 60
    total_hours = total_minutes // 60
    total_days = total_hours // 24

    # >= 1 tháng (30 ngày) -> ... tháng ... ngày
    if total_days >= 30:
        months = total_days // 30
        rem_days = total_days % 30
        return f"{months} tháng {rem_days} ngày" if rem_days > 0 else f"{months} tháng"

    # >= 1 tuần (7 ngày) -> ... tuần ... ngày
    if total_days >= 7:
        weeks = total_days // 7
        rem_days = total_days % 7
        return f"{weeks} tuần {rem_days} ngày" if rem_days > 0 else f"{weeks} tuần"

    # >= 1 ngày (24 giờ) -> ... ngày ... giờ
    if total_days >= 1:
        rem_hours = total_hours % 24
        return f"{total_days} ngày {rem_hours} giờ" if rem_hours > 0 else f"{total_days} ngày"

    # >= 1 giờ (60 phút) -> ... giờ ... phút
    if total_hours >= 1:
        rem_minutes = total_minutes % 60
        return f"{total_hours} giờ {rem_minutes} phút" if rem_minutes > 0 else f"{total_hours} giờ"

    # >= 1 phút và < 1 giờ -> ... phút
    return f"{total_minutes} phút"


# ==============================================================================
# CÁC HÀM XỬ LÝ AFK
# ==============================================================================
def afk(update: Update, context: CallbackContext):
    message = update.effective_message
    user = update.effective_user

    if not user:
        return

    if user.id in [777000, 1087968824]:
        return

    args = message.text.split(None, 1)
    if len(args) >= 2 and args[1].strip():
        reason = args[1].strip()
        if len(reason) > 100:
            reason = reason[:100]
    else:
        reason = ""

    display_reason = reason if reason else "Đang bận"

    sql.set_afk(user.id, reason)
    _set_afk_time(user.id, reason)

    fname = html.escape(user.first_name or str(user.id))
    reply_text = (
        f"💤 {fname} đã bật trạng thái AFK\n"
        f"☕️ Lí do: {html.escape(display_reason)}\n"
        f"👁️‍🗨️ Ai tag hoặc reply, bot sẽ tự trả lời hộ"
    )
    try:
        message.reply_text(reply_text, parse_mode=ParseMode.HTML)
    except BadRequest:
        pass


def no_longer_afk(update: Update, context: CallbackContext):
    user = update.effective_user
    message = update.effective_message

    if not user:
        return

    # Tránh tắt AFK ngay tại tin nhắn người dùng vừa gõ lệnh /afk
    if message.text and message.text.split()[0].lower().startswith("/afk"):
        return

    if message.new_chat_members:
        return

    res = sql.rm_afk(user.id)
    if res:
        started_at = _pop_afk_time(user.id)
        duration_str = format_afk_duration(time.time() - started_at)
        firstname = html.escape(user.first_name or str(user.id))

        reply_text = (
            f"👋🏻 Chào mừng {firstname} đã quay trở lại!\n"
            f"⏰ Bạn đã lặn {duration_str}\n"
            f"🤖 Đã tắt trạng thái AFK"
        )
        try:
            message.reply_text(reply_text, parse_mode=ParseMode.HTML)
        except BadRequest:
            pass


def reply_afk(update: Update, context: CallbackContext):
    bot = context.bot
    message = update.effective_message
    userc = update.effective_user
    if not userc:
        return
    userc_id = userc.id

    chk_users = []

    if message.entities and message.parse_entities(
        [MessageEntity.TEXT_MENTION, MessageEntity.MENTION]
    ):
        entities = message.parse_entities(
            [MessageEntity.TEXT_MENTION, MessageEntity.MENTION]
        )

        for ent in entities:
            if ent.type == MessageEntity.TEXT_MENTION:
                user_id = ent.user.id
                fst_name = ent.user.first_name

                if user_id in chk_users:
                    continue
                chk_users.append(user_id)
                check_afk(update, context, user_id, fst_name, userc_id)

            elif ent.type == MessageEntity.MENTION:
                username_mention = message.text[ent.offset : ent.offset + ent.length]
                user_id = get_user_id(username_mention)
                if not user_id or user_id in chk_users:
                    continue
                chk_users.append(user_id)

                try:
                    chat = bot.get_chat(user_id)
                    fst_name = chat.first_name
                except BadRequest:
                    fst_name = username_mention

                check_afk(update, context, user_id, fst_name, userc_id)

    elif message.reply_to_message and message.reply_to_message.from_user:
        user_id = message.reply_to_message.from_user.id
        fst_name = message.reply_to_message.from_user.first_name
        check_afk(update, context, user_id, fst_name, userc_id)


def check_afk(update, context, user_id, fst_name, userc_id):
    if sql.is_afk(user_id):
        afk_user = sql.check_afk_status(user_id)
        if int(userc_id) == int(user_id):
            return

        display_reason = afk_user.reason if (afk_user and afk_user.reason) else "Đang bận"
        started_at = _get_afk_time(int(user_id))
        duration_str = format_afk_duration(time.time() - started_at)
        safe_name = html.escape(fst_name or str(user_id))

        res = (
            f"💤 {safe_name} đã bật trạng thái AFK\n"
            f"☕️ Lí do: {html.escape(display_reason)}\n"
            f"⏳ Thời gian AFK: {duration_str}"
        )
        try:
            update.effective_message.reply_text(res, parse_mode=ParseMode.HTML)
        except BadRequest:
            pass


__help__ = """
*Tạm vắng mặt (AFK)*
 ❍ /afk [lý do]*:* Bật trạng thái tạm vắng mặt (AFK). Khi có người gắn thẻ (`@username`) hoặc reply tin nhắn của bạn, bot sẽ tự động thông báo lý do và thời gian bạn đã vắng mặt.
"""

AFK_HANDLER = DisableAbleCommandHandler("afk", afk, run_async=True)
NO_AFK_HANDLER = MessageHandler(
    Filters.all & Filters.chat_type.groups, no_longer_afk, run_async=True
)
AFK_REPLY_HANDLER = MessageHandler(
    Filters.all & Filters.chat_type.groups, reply_afk, run_async=True
)

dispatcher.add_handler(AFK_HANDLER, AFK_GROUP)
dispatcher.add_handler(NO_AFK_HANDLER, AFK_GROUP)
dispatcher.add_handler(AFK_REPLY_HANDLER, AFK_REPLY_GROUP)

__mod_name__ = "AFK"
__command_list__ = ["afk"]
__handlers__ = [
    (AFK_HANDLER, AFK_GROUP),
    (NO_AFK_HANDLER, AFK_GROUP),
    (AFK_REPLY_HANDLER, AFK_REPLY_GROUP),
]
