import atexit
import html
import math
import os
import threading
import time
import unicodedata
import urllib.request
from decimal import Decimal
from io import BytesIO
from typing import Dict, List, Optional, Tuple

from cachetools import TTLCache
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from sqlalchemy import BigInteger, Column, Integer, Numeric, String, text
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import ParseMode, Update
from telegram.error import BadRequest, Unauthorized
from telegram.ext import CallbackContext, CommandHandler, Filters, MessageHandler
from telegram.utils.helpers import mention_html

from FallenRobot import LOGGER, dispatcher, updater
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin
from FallenRobot.modules.helper_funcs.extraction import extract_user_and_text
from FallenRobot.modules.sql import BASE, SESSION
from FallenRobot.modules.sql.approve_sql import is_approved


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL CHO HỆ THỐNG TU TIÊN (XP & CẤP ĐỘ)
# ==============================================================================
class GroupUserRank(BASE):
    __tablename__ = "group_user_ranks"

    chat_id = Column(String(20), primary_key=True)
    user_id = Column(BigInteger, primary_key=True)
    xp = Column(Numeric(precision=1000, scale=0), default=0)
    messages = Column(Integer, default=0)

    def __init__(self, chat_id, user_id, xp=0, messages=0):
        self.chat_id = str(chat_id)
        self.user_id = user_id
        self.xp = xp
        self.messages = messages


GroupUserRank.__table__.create(checkfirst=True)

try:
    SESSION.execute(
        text("ALTER TABLE group_user_ranks ALTER COLUMN xp TYPE NUMERIC(1000, 0);")
    )
    SESSION.commit()
except Exception:
    SESSION.rollback()
finally:
    SESSION.remove()

RANK_DB_LOCK = threading.RLock()
XP_PER_MSG = 15

# ==============================================================================
# BỘ ĐỆM TỐI ƯU HÓA DATABASE (BATCHING XP TRÊN RAM - GHI DB MỖI 30 GIÂY)
# ==============================================================================
BUFFER_LOCK = threading.Lock()
XP_WRITE_BUFFER: Dict[Tuple[str, int], List[int]] = {}
XP_FLUSH_INTERVAL_SECONDS = 30

# ==============================================================================
# CHỐNG SPAM /rank (COOLDOWN 30s DỌN DẸP THEO TTL + GIỚI HẠN 2 LUỒNG VẼ ẢNH)
# ==============================================================================
_RANK_COOLDOWN_LOCK = threading.Lock()
RANK_USER_COOLDOWN: Dict[Tuple[int, int], float] = {}
RANK_COOLDOWN_SECONDS = 30.0
MAX_RANK_COOLDOWN_ENTRIES = 10000
_RANK_RENDER_SEMAPHORE = threading.Semaphore(2)

# ==============================================================================
# CACHE AVATAR ĐÃ RESIZE TRÊN RAM (TTL 15 PHÚT, TỐI ĐA 150 USER ~ 3MB RAM)
# ==============================================================================
_AVATAR_CACHE_LOCK = threading.Lock()
_AVATAR_CACHE: TTLCache = TTLCache(maxsize=150, ttl=900)
_AVATAR_SIZE = 204


def _get_cached_user_avatar(bot, user_id: int) -> Optional[bytes]:
    """
    Lấy avatar dạng JPEG bytes đã resize sẵn 204x204 từ RAM.
    Nếu chưa có trong cache thì tải từ Telegram, thu nhỏ ngay và lưu vào TTLCache.
    """
    with _AVATAR_CACHE_LOCK:
        if user_id in _AVATAR_CACHE:
            return _AVATAR_CACHE[user_id]

    resized_bytes: Optional[bytes] = None
    try:
        photos = bot.get_user_profile_photos(user_id, limit=1)
        if photos.total_count > 0:
            # Chọn kích thước trung bình (~320px) thay vì ảnh gốc siêu lớn để tiết kiệm băng thông & RAM
            photo_sizes = photos.photos[0]
            chosen_photo = photo_sizes[1] if len(photo_sizes) >= 2 else photo_sizes[-1]
            file_obj = bot.get_file(chosen_photo.file_id)
            raw_bytes = bytes(file_obj.download_as_bytearray())

            with Image.open(BytesIO(raw_bytes)) as av_raw:
                av_resized = av_raw.convert("RGB").resize(
                    (_AVATAR_SIZE, _AVATAR_SIZE), Image.LANCZOS
                )
                out_buf = BytesIO()
                av_resized.save(out_buf, format="JPEG", quality=88, optimize=True)
                resized_bytes = out_buf.getvalue()
    except Exception:
        resized_bytes = None

    with _AVATAR_CACHE_LOCK:
        _AVATAR_CACHE[user_id] = resized_bytes

    return resized_bytes


def _prune_rank_cooldown(now: float):
    """Chỉ xóa các mục hồi chiêu đã hết hạn 30s; nếu vẫn đầy thì xóa 20% mục cũ nhất."""
    expired_keys = [
        k for k, ts in RANK_USER_COOLDOWN.items() if (now - ts) >= RANK_COOLDOWN_SECONDS
    ]
    for k in expired_keys:
        RANK_USER_COOLDOWN.pop(k, None)

    if len(RANK_USER_COOLDOWN) >= MAX_RANK_COOLDOWN_ENTRIES:
        drop_count = max(1, len(RANK_USER_COOLDOWN) // 5)
        for k in list(RANK_USER_COOLDOWN.keys())[:drop_count]:
            RANK_USER_COOLDOWN.pop(k, None)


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


def flush_xp_buffer_to_db():
    """Ghi toàn bộ XP & số tin nhắn đang tích lũy trong RAM xuống PostgreSQL trong 1 giao dịch duy nhất."""
    with BUFFER_LOCK:
        if not XP_WRITE_BUFFER:
            return
        batch = XP_WRITE_BUFFER.copy()
        XP_WRITE_BUFFER.clear()

    with RANK_DB_LOCK:
        for attempt in range(2):
            try:
                for (chat_id_str, user_id), (xp_delta, msg_delta) in batch.items():
                    rank_row = (
                        SESSION.query(GroupUserRank)
                        .filter(
                            GroupUserRank.chat_id == chat_id_str,
                            GroupUserRank.user_id == user_id,
                        )
                        .first()
                    )
                    if not rank_row:
                        rank_row = GroupUserRank(
                            chat_id_str, user_id, xp=Decimal(xp_delta), messages=msg_delta
                        )
                        SESSION.add(rank_row)
                    else:
                        rank_row.xp = Decimal(int(rank_row.xp or 0) + xp_delta)
                        rank_row.messages = int(rank_row.messages or 0) + msg_delta
                SESSION.commit()
                break
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
                if attempt == 1:
                    with BUFFER_LOCK:
                        for key, (xp_d, msg_d) in batch.items():
                            if key in XP_WRITE_BUFFER:
                                XP_WRITE_BUFFER[key][0] += xp_d
                                XP_WRITE_BUFFER[key][1] += msg_d
                            else:
                                XP_WRITE_BUFFER[key] = [xp_d, msg_d]
            except Exception as e:
                LOGGER.warning(f"Lỗi khi đồng bộ batch XP xuống DB: {e}")
                SESSION.rollback()
                break
            finally:
                SESSION.remove()


def _xp_flush_job(context: CallbackContext):
    flush_xp_buffer_to_db()


atexit.register(flush_xp_buffer_to_db)


def xp_required_for_level(n: int) -> int:
    """Công thức XP cần để vượt qua cấp n: XP(n) = 100 + 20*(n - 1) + 5*(n - 1)^2"""
    n = max(1, int(n))
    return 100 + 20 * (n - 1) + 5 * ((n - 1) ** 2)


def get_level_info(total_xp: int):
    total_xp = max(0, int(total_xp))

    if total_xp > 10000:
        est = max(1, int((total_xp * 3 / 5) ** (1 / 3)) - 3)
        m = est - 1
        cum = 100 * m + 10 * m * (m - 1) + (5 * (m - 1) * m * (2 * m - 1)) // 6
        if cum <= total_xp:
            level = est
            rem = total_xp - cum
        else:
            level = 1
            rem = total_xp
    else:
        level = 1
        rem = total_xp

    while True:
        req = xp_required_for_level(level)
        if rem < req:
            remaining_xp = req - rem
            remaining_msgs = (remaining_xp + XP_PER_MSG - 1) // XP_PER_MSG
            return level, rem, req, remaining_msgs
        rem -= req
        level += 1


def get_cultivation_realm(level: int) -> str:
    idx = min((max(1, level) - 1) // 10, len(CULTIVATION_REALMS) - 1)
    return CULTIVATION_REALMS[idx]


def format_big_number(val: int) -> str:
    val = int(val)
    if val < 10**15:
        return f"{val:,}"
    s = str(val)
    return f"{s[0]}.{s[1:4]}e+{len(s) - 1}"


def _is_chat_creator(chat, user_id: int) -> bool:
    try:
        member = chat.get_member(user_id)
        return member.status == "creator"
    except Exception:
        return False


def _get_chat_creator_id(chat) -> Optional[int]:
    try:
        for adm in chat.get_administrators():
            if adm.status == "creator" and adm.user:
                return adm.user.id
    except Exception:
        pass
    return None


def _delete_msg_job(context: CallbackContext):
    chat_id, msg_id = context.job.context
    try:
        context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
    except BadRequest:
        pass


# ==============================================================================
# CỘNG XP TƯƠNG TÁC QUA BỘ ĐỆM RAM
# ==============================================================================
def count_xp_activity(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user

    if not chat or not user or user.is_bot or user.id == 777000:
        return

    if chat.type in ("group", "supergroup"):
        key = (str(chat.id), user.id)
        with BUFFER_LOCK:
            if key in XP_WRITE_BUFFER:
                XP_WRITE_BUFFER[key][0] += XP_PER_MSG
                XP_WRITE_BUFFER[key][1] += 1
            else:
                XP_WRITE_BUFFER[key] = [XP_PER_MSG, 1]


# ==============================================================================
# LỆNH ẨN /buffxp (CHỈ CHAT CREATOR SỬ DỤNG, CỘNG x * 100 XP, BÁO KẾT QUẢ QUA PM)
# ==============================================================================
def _send_pm_notice(context: CallbackContext, user_id: int, text: str) -> bool:
    try:
        context.bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode=ParseMode.HTML,
        )
        return True
    except (Unauthorized, BadRequest):
        return False
    except Exception as exc:
        LOGGER.warning(f"Không thể gửi thông báo buffxp qua PM cho {user_id}: {exc}")
        return False


def buffxp_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args or []

    if not chat or not user or not message:
        return

    target_chat = None
    target_chat_id = None
    notify_user_id = None
    target_id = None
    power_str = ""

    if chat.type == "private":
        if len(args) < 3:
            message.reply_text(
                "Cú pháp trong chat riêng:\n"
                "<code>/buffxp &lt;chat_id&gt; &lt;user_id&gt; &lt;x&gt;</code>\n"
                "Hoặc dùng trực tiếp trong nhóm của bạn: <code>/buffxp @username/id x</code> (hoặc reply tin nhắn).\n"
                "<i>(Số XP cộng thêm = x × 100)</i>",
                parse_mode=ParseMode.HTML,
            )
            return

        try:
            target_chat_id = int(args[0])
            target_id = int(args[1])
            power_str = args[2]
        except ValueError:
            message.reply_text(
                "❌ <code>chat_id</code>, <code>user_id</code> và <code>x</code> phải là số nguyên.",
                parse_mode=ParseMode.HTML,
            )
            return

        try:
            target_chat = context.bot.get_chat(target_chat_id)
        except Exception:
            message.reply_text("❌ Không tìm thấy nhóm này hoặc bot chưa có mặt trong nhóm.")
            return

        if target_chat.type not in ("group", "supergroup") or not _is_chat_creator(target_chat, user.id):
            message.reply_text("⛔ Lệnh này chỉ dành cho Chủ sở hữu (Creator) của nhóm đó.")
            return

        notify_user_id = user.id

    elif chat.type in ("group", "supergroup"):
        if user.id == 1087968824:
            creator_id = _get_chat_creator_id(chat)
            if not creator_id:
                return
            notify_user_id = creator_id
        else:
            if not _is_chat_creator(chat, user.id):
                return
            notify_user_id = user.id

        target_chat = chat
        target_chat_id = chat.id
        target_id, power_str = extract_user_and_text(message, args)

        try:
            message.delete()
        except Exception:
            pass

        if not target_id or not power_str:
            _send_pm_notice(
                context,
                notify_user_id,
                "⚠️ Sai cú pháp <code>/buffxp</code>!\n"
                "• Trong nhóm: <code>/buffxp @username_hoặc_id x</code> (hoặc reply tin nhắn + <code>/buffxp x</code>)\n"
                "• Số XP cộng thêm = <code>x × 100</code>.",
            )
            return
    else:
        return

    try:
        x_val = int(power_str.strip().split()[0])
        if x_val <= 0:
            raise ValueError
    except ValueError:
        _send_pm_notice(
            context,
            notify_user_id,
            "❌ Giá trị <code>x</code> phải là số nguyên dương lớn hơn <code>0</code>.",
        )
        return

    added_xp = x_val * 100
    key = (str(target_chat_id), target_id)

    with BUFFER_LOCK:
        pending = XP_WRITE_BUFFER.pop(key, [0, 0])

    with RANK_DB_LOCK:
        for attempt in range(2):
            try:
                rank_row = (
                    SESSION.query(GroupUserRank)
                    .filter(
                        GroupUserRank.chat_id == str(target_chat_id),
                        GroupUserRank.user_id == target_id,
                    )
                    .first()
                )
                if not rank_row:
                    new_total_xp = added_xp + pending[0]
                    rank_row = GroupUserRank(
                        str(target_chat_id),
                        target_id,
                        xp=Decimal(new_total_xp),
                        messages=pending[1],
                    )
                    SESSION.add(rank_row)
                else:
                    new_total_xp = int(rank_row.xp or 0) + added_xp + pending[0]
                    rank_row.xp = Decimal(new_total_xp)
                    rank_row.messages = int(rank_row.messages or 0) + pending[1]
                SESSION.commit()
                break
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
                if attempt == 1:
                    with BUFFER_LOCK:
                        XP_WRITE_BUFFER[key] = pending
                    _send_pm_notice(
                        context,
                        notify_user_id,
                        "❌ Lỗi kết nối database khi cộng XP, vui lòng thử lại!",
                    )
                    return
            except Exception as exc:
                LOGGER.warning(f"Lỗi khi buffxp: {exc}")
                SESSION.rollback()
                SESSION.remove()
                with BUFFER_LOCK:
                    XP_WRITE_BUFFER[key] = pending
                _send_pm_notice(
                    context,
                    notify_user_id,
                    "❌ Không thể ghi XP vào database (giá trị vượt giới hạn lưu trữ).",
                )
                return
            finally:
                SESSION.remove()

    try:
        target_member = target_chat.get_member(target_id)
        target_name = target_member.user.full_name or target_member.user.first_name
    except Exception:
        target_name = str(target_id)

    new_level, _, _, _ = get_level_info(new_total_xp)
    new_realm = get_cultivation_realm(new_level)
    target_mention = mention_html(target_id, html.escape(target_name))
    chat_title = html.escape(target_chat.title or str(target_chat_id))

    report_text = (
        f"⚡ <b>BUFF XP THÀNH CÔNG</b>\n"
        f"• Nhóm: <b>{chat_title}</b> (<code>{target_chat_id}</code>)\n"
        f"• Thành viên: {target_mention} (<code>{target_id}</code>)\n"
        f"• Đã cộng: <b>{x_val:,} × 100</b> = <code>{format_big_number(added_xp)}</code> XP\n"
        f"• Tổng XP hiện tại: <code>{format_big_number(new_total_xp)}</code> XP\n"
        f"• Cảnh giới mới: <b>Level {new_level} — {new_realm}</b>"
    )

    sent_pm = _send_pm_notice(context, notify_user_id, report_text)
    if not sent_pm and chat.type in ("group", "supergroup"):
        warn = context.bot.send_message(
            chat_id=chat.id,
            text="⚠️ Đã buff XP xong nhưng tôi chưa thể nhắn tin riêng cho bạn. Hãy mở chat riêng với bot và bấm /start!",
            skip_cleanup=True,
        )
        if warn and context.job_queue:
            context.job_queue.run_once(
                _delete_msg_job,
                when=10,
                context=(chat.id, warn.message_id),
            )


# ==============================================================================
# VẼ THẺ CẤP ĐỘ TU TIÊN (CACHE RAM + XUẤT ẢNH JPG NHẸ) & LỆNH /rank, /top
# ==============================================================================
FONT_CACHE_DIR = os.path.join("FallenRobot", "resources", "fonts")
FONT_URLS = {
    "NotoSerif-BoldItalic.ttf": "https://github.com/google/fonts/raw/main/ofl/notoserif/NotoSerif%5Bwdth%2Cwght%5D.ttf",
    "NotoSans-Bold.ttf": "https://github.com/google/fonts/raw/main/ofl/notosans/NotoSans%5Bwdth%2Cwght%5D.ttf",
}
_FONT_DOWNLOAD_LOCK = threading.Lock()

_RANK_BG_CACHE_LOCK = threading.Lock()
_CACHED_RANK_BG_IMAGE: Optional[Image.Image] = None
_RANK_BG_CHECKED = False


def _get_cached_rank_bg(width: int, height: int) -> Optional[Image.Image]:
    """Đọc và resize ảnh nền rank_bg (.JPG/.jpg/.PNG/.png) 1 lần duy nhất vào RAM."""
    global _CACHED_RANK_BG_IMAGE, _RANK_BG_CHECKED
    with _RANK_BG_CACHE_LOCK:
        if _RANK_BG_CHECKED:
            return _CACHED_RANK_BG_IMAGE.copy() if _CACHED_RANK_BG_IMAGE is not None else None

        _RANK_BG_CHECKED = True
        res_dir = os.path.join("FallenRobot", "resources")
        found_path = None
        for fname in (
            "rank_bg.JPG",
            "rank_bg.jpg",
            "rank_bg.PNG",
            "rank_bg.png",
            "rank_bg.JPEG",
            "rank_bg.jpeg",
        ):
            candidate = os.path.join(res_dir, fname)
            if os.path.exists(candidate):
                found_path = candidate
                break

        if not found_path and os.path.isdir(res_dir):
            for fname in os.listdir(res_dir):
                if fname.lower() in ("rank_bg.jpg", "rank_bg.jpeg", "rank_bg.png"):
                    found_path = os.path.join(res_dir, fname)
                    break

        if found_path:
            try:
                with Image.open(found_path) as img:
                    _CACHED_RANK_BG_IMAGE = img.convert("RGBA").resize(
                        (width, height), Image.LANCZOS
                    )
            except Exception as e:
                LOGGER.warning(f"Không thể nạp ảnh nền rank_bg: {e}")
                _CACHED_RANK_BG_IMAGE = None

        return _CACHED_RANK_BG_IMAGE.copy() if _CACHED_RANK_BG_IMAGE is not None else None


def _ensure_vietnamese_fonts():
    os.makedirs(FONT_CACHE_DIR, exist_ok=True)
    with _FONT_DOWNLOAD_LOCK:
        for filename, url in FONT_URLS.items():
            dest = os.path.join(FONT_CACHE_DIR, filename)
            if not os.path.exists(dest) or os.path.getsize(dest) < 10000:
                try:
                    urllib.request.urlretrieve(url, dest)
                except Exception as e:
                    LOGGER.warning(f"Không thể tải font {filename}: {e}")


def _normalize_vn_text(text: str) -> str:
    if not text:
        return ""
    return unicodedata.normalize("NFC", str(text)).strip()


def _load_font(size: int, bold: bool = False, italic: bool = False):
    _ensure_vietnamese_fonts()

    if bold and italic:
        candidates = [
            os.path.join(FONT_CACHE_DIR, "NotoSerif-BoldItalic.ttf"),
            "/usr/share/fonts/truetype/noto/NotoSerif-BoldItalic.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-BoldItalic.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-BoldItalic.ttf",
            os.path.join(FONT_CACHE_DIR, "NotoSans-Bold.ttf"),
        ]
    elif italic:
        candidates = [
            os.path.join(FONT_CACHE_DIR, "NotoSerif-BoldItalic.ttf"),
            "/usr/share/fonts/truetype/noto/NotoSerif-Italic.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
            os.path.join(FONT_CACHE_DIR, "NotoSans-Bold.ttf"),
        ]
    elif bold:
        candidates = [
            os.path.join(FONT_CACHE_DIR, "NotoSans-Bold.ttf"),
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
    else:
        candidates = [
            os.path.join(FONT_CACHE_DIR, "NotoSans-Bold.ttf"),
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]

    for path in candidates:
        if os.path.exists(path) and os.path.getsize(path) > 10000:
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue

    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _measure_text_width(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    text = _normalize_vn_text(text)
    try:
        return draw.textlength(text, font=font)
    except Exception:
        bbox = draw.textbbox((0, 0), text, font=font)
        return float(bbox[2] - bbox[0])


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
    text = _normalize_vn_text(text)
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


def _draw_infinity_symbol(
    base_img: Image.Image,
    cx: int,
    cy: int,
    width: int,
    height: int,
    stroke_color: tuple,
    glow_color: tuple,
    stroke_width: int = 6,
):
    pts = []
    steps = 120
    a = width / 2.0
    b = height / 2.0
    for i in range(steps + 1):
        t = (2.0 * math.pi * i) / steps
        x = cx + a * math.cos(t)
        y = cy + b * math.sin(2.0 * t)
        pts.append((x, y))

    glow_layer = Image.new("RGBA", base_img.size, (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow_layer)
    g_draw.line(pts, fill=glow_color, width=stroke_width + 5, joint="curve")
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=6))
    base_img.alpha_composite(glow_layer)

    draw = ImageDraw.Draw(base_img)
    draw.line(pts, fill=stroke_color, width=stroke_width, joint="curve")


def generate_anime_rank_card(
    name: str,
    level: int,
    rank_pos: int,
    cur_xp: int,
    req_xp: int,
    avatar_bytes: Optional[bytes] = None,
    is_creator: bool = False,
) -> BytesIO:
    W, H = 1200, 410
    cached_bg = _get_cached_rank_bg(W, H)
    has_custom_bg = cached_bg is not None

    if has_custom_bg:
        card = cached_bg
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

    av_size = _AVATAR_SIZE
    av_x, av_y = 66, 94

    if not has_custom_bg:
        cx, cy = av_x + av_size // 2, av_y + av_size // 2
        draw.ellipse([cx - 112, cy - 112, cx + 112, cy + 112], outline=(240, 249, 255, 255), width=5)

    clean_name = _normalize_vn_text(name) or "Thành viên"

    avatar_img = None
    if avatar_bytes:
        try:
            with Image.open(BytesIO(avatar_bytes)) as av_raw:
                if av_raw.size != (av_size, av_size):
                    avatar_img = av_raw.convert("RGBA").resize((av_size, av_size), Image.LANCZOS)
                else:
                    avatar_img = av_raw.convert("RGBA")
        except Exception:
            avatar_img = None

    if not avatar_img:
        avatar_img = Image.new("RGBA", (av_size, av_size), (67, 56, 202, 255))
        av_draw = ImageDraw.Draw(avatar_img)
        initial = clean_name[0].upper()
        f_init = _load_font(88, bold=True)
        bbox = av_draw.textbbox((0, 0), initial, font=f_init)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        av_draw.text(((av_size - tw) // 2, (av_size - th) // 2 - 10), initial, fill=(255, 255, 255, 255), font=f_init)

    mask = Image.new("L", (av_size, av_size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, av_size, av_size], fill=255)
    card.paste(avatar_img, (av_x, av_y), mask)

    dot_r = 16
    dot_cx, dot_cy = av_x + av_size - 16, av_y + av_size - 18
    draw.ellipse([dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r], fill=(34, 197, 94, 255))

    font_num = _load_font(56, bold=True)
    font_xp = _load_font(30, bold=True)

    display_name = clean_name if len(clean_name) <= 20 else clean_name[:19] + "…"
    name_x = 315
    max_name_width = 360

    chosen_size = 54
    font_name = _load_font(chosen_size, bold=True, italic=True)
    while chosen_size > 32 and _measure_text_width(draw, display_name, font_name) > max_name_width:
        chosen_size -= 2
        font_name = _load_font(chosen_size, bold=True, italic=True)

    name_y = 178 + (54 - chosen_size) // 2
    _draw_glow_text(
        card,
        (name_x, name_y),
        display_name,
        font_name,
        fill_color=(248, 250, 252, 255),
        glow_color=(147, 197, 253, 200),
    )
    name_w = _measure_text_width(draw, display_name, font_name)
    _draw_detailed_sakura(
        card,
        int(name_x + name_w + 26),
        name_y + int(chosen_size * 0.56),
        22,
        (191, 219, 254, 245),
        (240, 249, 255, 255),
        (96, 165, 250, 255),
        -90,
    )

    if has_custom_bg:
        if is_creator:
            _draw_infinity_symbol(
                card,
                cx=824,
                cy=152,
                width=54,
                height=26,
                stroke_color=(191, 219, 254, 255),
                glow_color=(59, 130, 246, 235),
                stroke_width=6,
            )
            _draw_glow_text(
                card,
                (974, 120),
                "1",
                font_num,
                fill_color=(233, 213, 255, 255),
                glow_color=(168, 85, 247, 225),
            )
            _draw_infinity_symbol(
                card,
                cx=868,
                cy=223,
                width=36,
                height=18,
                stroke_color=(248, 250, 252, 255),
                glow_color=(147, 197, 253, 200),
                stroke_width=4,
            )
            _draw_glow_text(
                card,
                (896, 205),
                "/",
                font_xp,
                fill_color=(248, 250, 252, 255),
                glow_color=(147, 197, 253, 185),
            )
            _draw_infinity_symbol(
                card,
                cx=936,
                cy=223,
                width=36,
                height=18,
                stroke_color=(248, 250, 252, 255),
                glow_color=(147, 197, 253, 200),
                stroke_width=4,
            )
        else:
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

            xp_num_text = f"{format_big_number(cur_xp)} / {format_big_number(req_xp)}"
            w_xp_num = _measure_text_width(draw, xp_num_text, font_xp)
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
        rank_val_str = "1" if is_creator else f"{rank_pos}"
        rank_lbl_str = "RANK "
        lvl_val_str = "   " if is_creator else f"{level}   "
        lvl_lbl_str = "LVL "

        w_rval = _measure_text_width(draw, rank_val_str, font_num)
        w_rlbl = _measure_text_width(draw, rank_lbl_str, font_lbl)
        w_lval = 64 if is_creator else _measure_text_width(draw, lvl_val_str, font_num)
        w_llbl = _measure_text_width(draw, lvl_lbl_str, font_lbl)

        cur_x = right_align_x - (w_llbl + w_lval + w_rlbl + w_rval)
        top_y = 122

        draw.text((cur_x, top_y + 20), lvl_lbl_str, fill=(241, 245, 249, 255), font=font_lbl)
        cur_x += w_llbl
        if is_creator:
            _draw_infinity_symbol(card, int(cur_x + 26), top_y + 30, 50, 24, (191, 219, 254, 255), (59, 130, 246, 225), 5)
        else:
            _draw_glow_text(card, (cur_x, top_y), lvl_val_str, font_num, (191, 219, 254, 255), (59, 130, 246, 225))
        cur_x += w_lval
        draw.text((cur_x, top_y + 20), rank_lbl_str, fill=(241, 245, 249, 255), font=font_lbl)
        cur_x += w_rlbl
        _draw_glow_text(card, (cur_x, top_y), rank_val_str, font_num, (233, 213, 255, 255), (168, 85, 247, 225))

        if is_creator:
            _draw_glow_text(card, (right_align_x - 160, 206), "∞ / ∞ XP", font_xp, (248, 250, 252, 255), (147, 197, 253, 185))
        else:
            xp_text = f"{format_big_number(cur_xp)} / {format_big_number(req_xp)} XP"
            w_xp = _measure_text_width(draw, xp_text, font_xp)
            _draw_glow_text(card, (right_align_x - w_xp, 206), xp_text, font_xp, (248, 250, 252, 255), (147, 197, 253, 185))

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

    if is_creator:
        progress = 1.0
    else:
        progress = min(1.0, max(0.05, cur_xp / max(1, req_xp)))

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

    # Xuất ảnh định dạng JPG tối ưu dung lượng (~60-85KB) thay vì PNG nặng
    bio = BytesIO()
    bio.name = "rank_card.jpg"
    card.convert("RGB").save(bio, format="JPEG", quality=88, optimize=True)
    bio.seek(0)
    return bio


def rank_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if chat.type == "private":
        message.reply_text("Lệnh /rank chỉ sử dụng được trong nhóm chat!")
        return

    target_id = user.id
    is_creator = _is_chat_creator(chat, target_id)

    if not is_creator:
        now = time.time()
        cd_key = (chat.id, target_id)
        with _RANK_COOLDOWN_LOCK:
            last_used = RANK_USER_COOLDOWN.get(cd_key, 0.0)
            elapsed = now - last_used
            if elapsed < RANK_COOLDOWN_SECONDS:
                wait_sec = int(RANK_COOLDOWN_SECONDS - elapsed) + 1
                warn_msg = message.reply_text(
                    f"⏳ Vui lòng đợi <b>{wait_sec} giây</b> nữa mới có thể xem lại thẻ tu vi!",
                    parse_mode=ParseMode.HTML,
                    skip_cleanup=True,
                )
                if context.job_queue:
                    context.job_queue.run_once(
                        _delete_msg_job,
                        when=5,
                        context=(chat.id, warn_msg.message_id),
                    )
                return
            if len(RANK_USER_COOLDOWN) >= MAX_RANK_COOLDOWN_ENTRIES:
                _prune_rank_cooldown(now)
            RANK_USER_COOLDOWN.pop(cd_key, None)
            RANK_USER_COOLDOWN[cd_key] = now

    total_xp = 0
    msg_count = 0
    rank_pos = 1

    key = (str(chat.id), target_id)
    with BUFFER_LOCK:
        pending_xp, pending_msgs = XP_WRITE_BUFFER.get(key, [0, 0])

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
                db_xp = int(row.xp or 0) if row else 0
                db_msgs = int(row.messages or 0) if row else 0

                total_xp = db_xp + pending_xp
                msg_count = db_msgs + pending_msgs

                if is_creator:
                    rank_pos = 1
                else:
                    higher_count = (
                        SESSION.query(GroupUserRank)
                        .filter(
                            GroupUserRank.chat_id == str(chat.id),
                            GroupUserRank.xp > Decimal(total_xp),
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

    if is_creator:
        level = 999
        cur_xp = 1
        req_xp = 1
        realm_title = "Tiên Đế"
        perm_text = "👑 Chủ sở hữu Group (Creator)"
    else:
        level, cur_xp, req_xp, rem_msgs = get_level_info(total_xp)
        realm_title = get_cultivation_realm(level)

        if is_user_admin(chat, target_id):
            perm_text = "🛡️ Quản trị viên (Admin)"
        elif is_approved(chat.id, target_id):
            perm_text = "🛡 Toàn quyền (Whitelist VIP)"
        else:
            perm_text = "👤 Thành viên thường"

    avatar_bytes = _get_cached_user_avatar(context.bot, target_id)
    display_name = user.full_name or user.first_name or str(target_id)

    with _RANK_RENDER_SEMAPHORE:
        card_img = generate_anime_rank_card(
            name=display_name,
            level=level,
            rank_pos=rank_pos,
            cur_xp=cur_xp,
            req_xp=req_xp,
            avatar_bytes=avatar_bytes,
            is_creator=is_creator,
        )

    user_link = mention_html(target_id, html.escape(display_name))
    if is_creator:
        caption = (
            f"🎖 <b>THẺ CẤP ĐỘ TU TIÊN</b>\n"
            f"👤 {user_link} — Level ♾️ — <b>Tiên Đế</b> 👑 (Hạng #1)\n"
            f"✨ XP: <b>♾️ / ♾️ xp</b> ({msg_count:,} tin)\n"
            f"🔓 Quyền: {perm_text}\n\n"
            f"⏱ <i>Thẻ tự xóa sau 15 giây.</i>"
        )
    else:
        caption = (
            f"🎖 <b>THẺ CẤP ĐỘ TU TIÊN</b>\n"
            f"👤 {user_link} — Level {level} — <b>{realm_title}</b> 👑 (Hạng #{rank_pos})\n"
            f"✨ XP: <b>{format_big_number(cur_xp)} / {format_big_number(req_xp)} xp</b> "
            f"({msg_count:,} tin • còn <b>{rem_msgs:,}</b> tin lên Lv.{level + 1})\n"
            f"🔓 Quyền: {perm_text}\n\n"
            f"⏱ <i>Thẻ tự xóa sau 15 giây.</i>"
        )

    sent = context.bot.send_photo(
        chat_id=chat.id,
        photo=card_img,
        caption=caption,
        parse_mode=ParseMode.HTML,
        reply_to_message_id=message.message_id,
        skip_cleanup=True,
    )

    if context.job_queue:
        context.job_queue.run_once(
            _delete_msg_job,
            when=15,
            context=(chat.id, sent.message_id),
        )


def top_rank_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    message = update.effective_message

    if chat.type == "private":
        message.reply_text("Lệnh /top chỉ sử dụng được trong nhóm chat!")
        return

    flush_xp_buffer_to_db()

    with RANK_DB_LOCK:
        try:
            top_rows = (
                SESSION.query(GroupUserRank)
                .filter(GroupUserRank.chat_id == str(chat.id))
                .order_by(GroupUserRank.xp.desc())
                .limit(10)
                .all()
            )
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
            message.reply_text("Lỗi kết nối cơ sở dữ liệu, vui lòng thử lại sau!")
            return
        finally:
            SESSION.remove()

    if not top_rows:
        message.reply_text("Chưa có dữ liệu tu luyện nào trong nhóm này!")
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = [f"🏆 <b>BẢNG XẾP HẠNG TU TIÊN — {html.escape(chat.title or '')}</b>\n"]

    for idx, row in enumerate(top_rows, start=1):
        uid = int(row.user_id)
        xp_val = int(row.xp or 0)
        is_creator = _is_chat_creator(chat, uid)

        try:
            member = chat.get_member(uid)
            u_name = member.user.full_name or member.user.first_name or str(uid)
        except Exception:
            u_name = str(uid)

        prefix = medals[idx - 1] if idx <= 3 else f"<b>#{idx}</b>"
        user_tag = mention_html(uid, html.escape(u_name))

        if is_creator:
            lines.append(f"{prefix} {user_tag} — Level ♾️ (<b>Tiên Đế</b> 👑)")
        else:
            lvl, _, _, _ = get_level_info(xp_val)
            realm = get_cultivation_realm(lvl)
            lines.append(
                f"{prefix} {user_tag} — Lv.{lvl} (<b>{realm}</b>) • <code>{format_big_number(xp_val)} XP</code>"
            )

    lines.append("\n⏱ <i>Bảng xếp hạng tự xóa sau 25 giây.</i>")
    sent = message.reply_text(
        "\n".join(lines),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    if context.job_queue:
        context.job_queue.run_once(
            _delete_msg_job,
            when=25,
            context=(chat.id, sent.message_id),
        )


__help__ = """
*Hệ thống Tu Tiên & Bảng xếp hạng tương tác trong nhóm:*

 ❍ /rank*:* Xem thẻ cấp độ, cảnh giới tu luyện, điểm XP và thứ hạng hiện tại của bạn (tự xóa sau 15 giây).
 ❍ /top*:* Xem Top 10 thành viên có cảnh giới tu luyện cao nhất trong nhóm (tự xóa sau 25 giây).

*Cơ chế tu luyện:*
 • Mỗi tin nhắn hợp lệ trong nhóm nhận được *15 XP*.
 • Lượng XP cần để đột phá cấp $n$: `100 + 20×(n-1) + 5×(n-1)²`.
 • Mỗi 10 cấp độ sẽ bước sang một cảnh giới mới từ *Phàm Nhân* đến *Tiên Đế*.
"""

__mod_name__ = "Tu Tiên"

RANK_HANDLER = CommandHandler(
    "rank", rank_command, filters=Filters.chat_type.groups, run_async=True
)
TOP_RANK_HANDLER = CommandHandler(
    ["top", "bxh"], top_rank_command, filters=Filters.chat_type.groups, run_async=True
)
BUFFXP_HANDLER = CommandHandler(
    "buffxp", buffxp_command, run_async=True
)
XP_TRACKER_HANDLER = MessageHandler(
    Filters.all & ~Filters.status_update,
    count_xp_activity,
    run_async=True,
)

dispatcher.add_handler(RANK_HANDLER)
dispatcher.add_handler(TOP_RANK_HANDLER)
dispatcher.add_handler(BUFFXP_HANDLER)
dispatcher.add_handler(XP_TRACKER_HANDLER, 12)

if updater and updater.job_queue:
    updater.job_queue.run_repeating(
        _xp_flush_job,
        interval=XP_FLUSH_INTERVAL_SECONDS,
        first=XP_FLUSH_INTERVAL_SECONDS,
        name="flush_xp_buffer_job",
    )
