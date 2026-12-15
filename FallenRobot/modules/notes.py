import datetime
import html
import os
import threading
import time
import urllib.parse
from io import BytesIO
from typing import Dict, List, Optional, Tuple

import requests
from PIL import Image, ImageDraw, ImageFont
from requests.adapters import HTTPAdapter
from telegram import ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CommandHandler, Filters

from FallenRobot import LOGGER, OWNER_ID, dispatcher
from FallenRobot.modules.ranking import (
    CLOUDFLARE_ACCOUNT_ID,
    CLOUDFLARE_API_KEY,
    HUGGINGFACE_API_KEY,
    POLLINATIONS_API_KEY,
    _get_cached_user_avatar,
    _load_font,
    _measure_text_width,
    _normalize_vn_text,
)

# ==============================================================================
# CẤU HÌNH RENDER STICKER /qnote (CHUẨN BONG BÓNG TIN NHẮN TELEGRAM DARK MODE)
# ==============================================================================
# Đặt True nếu muốn dùng AI tạo vân nền nhẹ; False để dùng màu bong bóng Telegram Dark thuần chuẩn 100%
USE_AI_BUBBLE_TEXTURE = False

_QNOTE_API_LOCK = threading.Lock()
_QNOTE_API_INDEX = 0
_QNOTE_ERR_REPORT_TS: Dict[str, float] = {}
_QNOTE_ERR_COOLDOWN = 900.0

_QNOTE_CD_LOCK = threading.Lock()
_QNOTE_USER_COOLDOWN: Dict[Tuple[int, int], float] = {}
QNOTE_COOLDOWN_SECONDS = 6.0
_QNOTE_SEMAPHORE = threading.Semaphore(2)

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=6, pool_maxsize=12, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)

# Bảng màu tên người gửi đặc trưng của Telegram Dark Mode
TELEGRAM_NAME_COLORS = [
    (167, 139, 250, 255),  # Tím pastel (giống ảnh mẫu)
    (96, 165, 250, 255),   # Xanh dương sáng
    (52, 211, 153, 255),   # Xanh ngọc
    (251, 146, 60, 255),   # Cam dịu
    (244, 114, 182, 255),  # Hồng phấn
    (56, 189, 248, 255),   # Xanh da trời
    (250, 204, 21, 255),   # Vàng ấm
]


def _report_qnote_api_error_to_owner(bot, provider_name: str, detail: str):
    """Gửi thông báo lỗi API key tạo ảnh về chat riêng với Owner."""
    if not OWNER_ID or not bot:
        return

    now = time.time()
    err_key = f"qnote:{provider_name}"
    with _QNOTE_API_LOCK:
        last_ts = _QNOTE_ERR_REPORT_TS.get(err_key, 0.0)
        if (now - last_ts) < _QNOTE_ERR_COOLDOWN:
            return
        if len(_QNOTE_ERR_REPORT_TS) > 50:
            _QNOTE_ERR_REPORT_TS.clear()
        _QNOTE_ERR_REPORT_TS[err_key] = now

    safe_detail = html.escape((detail or "Không có phản hồi / Timeout")[:280])
    msg_text = (
        f"⚠️ <b>CẢNH BÁO LỖI API KEY — MODULE QNOTE (STICKER QUOTE)</b>\n\n"
        f"• <b>Nhà cung cấp:</b> {html.escape(provider_name)}\n"
        f"• <b>Chi tiết lỗi:</b> <code>{safe_detail}</code>\n"
        f"• <b>Xử lý:</b> Bot đã tự động xoay vòng sang API tạo ảnh khác hoặc dùng bộ vẽ chuẩn Telegram."
    )
    try:
        bot.send_message(
            chat_id=int(OWNER_ID),
            text=msg_text,
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        LOGGER.warning(f"Không thể gửi báo lỗi API QNote về Owner: {exc}")


def _check_qnote_cooldown(chat_id: int, user_id: int) -> float:
    now = time.time()
    key = (chat_id, user_id)
    with _QNOTE_CD_LOCK:
        last_ts = _QNOTE_USER_COOLDOWN.get(key, 0.0)
        elapsed = now - last_ts
        if elapsed < QNOTE_COOLDOWN_SECONDS:
            return QNOTE_COOLDOWN_SECONDS - elapsed
        if len(_QNOTE_USER_COOLDOWN) > 3000:
            expired = [
                k for k, ts in _QNOTE_USER_COOLDOWN.items() if (now - ts) >= QNOTE_COOLDOWN_SECONDS
            ]
            for k in expired:
                _QNOTE_USER_COOLDOWN.pop(k, None)
        _QNOTE_USER_COOLDOWN[key] = now
        return 0.0


def _try_generate_ai_sticker_bg(bot) -> Optional[Image.Image]:
    """
    Xoay vòng 3 API tạo ảnh đã cập nhật model mới nhất (Pollinations, Cloudflare Flux-1-Schnell,
    HuggingFace FLUX.1-schnell) nếu bật USE_AI_BUBBLE_TEXTURE.
    """
    global _QNOTE_API_INDEX

    prompt_desc = (
        "Subtle dark slate navy chat bubble texture, smooth matte dark blue-gray #212936, "
        "minimalist, no text, no watermark, 512x512"
    )

    def _call_pollinations() -> Tuple[Optional[bytes], Optional[str]]:
        if not POLLINATIONS_API_KEY:
            return None, "Thiếu POLLINATIONS_API_KEY"
        try:
            encoded_prompt = urllib.parse.quote(prompt_desc)
            url = (
                f"https://gen.pollinations.ai/image/{encoded_prompt}"
                f"?model=flux&width=512&height=512&nologo=true"
            )
            resp = _HTTP_SESSION.get(
                url,
                headers={"Authorization": f"Bearer {POLLINATIONS_API_KEY}"},
                timeout=14,
            )
            if resp.status_code != 200 or not resp.content:
                return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
            if "image" not in resp.headers.get("Content-Type", ""):
                return None, f"Phản hồi không phải ảnh: {resp.text[:140]}"
            return resp.content, None
        except Exception as exc:
            return None, str(exc)

    def _call_cloudflare_img() -> Tuple[Optional[bytes], Optional[str]]:
        if not CLOUDFLARE_API_KEY or not CLOUDFLARE_ACCOUNT_ID:
            return None, "Thiếu CLOUDFLARE_API_KEY hoặc CLOUDFLARE_ACCOUNT_ID"
        # Cập nhật sang model mới của Cloudflare (thay thế sdxl-base-1.0 đã ngừng hỗ trợ)
        cf_models = [
            "@cf/black-forest-labs/flux-1-schnell",
            "@cf/bytedance/stable-diffusion-xl-lightning",
        ]
        last_err = ""
        for model_id in cf_models:
            try:
                url = (
                    f"https://api.cloudflare.com/client/v4/accounts/"
                    f"{CLOUDFLARE_ACCOUNT_ID}/ai/run/{model_id}"
                )
                resp = _HTTP_SESSION.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {CLOUDFLARE_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={"prompt": prompt_desc},
                    timeout=16,
                )
                if resp.status_code != 200 or not resp.content:
                    last_err = f"{model_id} -> HTTP {resp.status_code}: {resp.text[:140]}"
                    continue
                if "image" not in resp.headers.get("Content-Type", ""):
                    # Cloudflare Flux trả JSON chứa base64 {"result": {"image": "..."}}
                    try:
                        import base64

                        b64_str = (resp.json().get("result") or {}).get("image")
                        if b64_str:
                            return base64.b64decode(b64_str), None
                    except Exception:
                        pass
                    last_err = f"{model_id} -> Phản hồi không chứa ảnh"
                    continue
                return resp.content, None
            except Exception as exc:
                last_err = f"{model_id} -> {exc}"
        return None, last_err

    def _call_huggingface_img() -> Tuple[Optional[bytes], Optional[str]]:
        if not HUGGINGFACE_API_KEY:
            return None, "Thiếu HUGGINGFACE_API_KEY"
        hf_models = [
            "black-forest-labs/FLUX.1-schnell",
            "stabilityai/stable-diffusion-3.5-large-turbo",
        ]
        last_err = ""
        for model_id in hf_models:
            try:
                url = f"https://router.huggingface.co/hf-inference/models/{model_id}"
                resp = _HTTP_SESSION.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {HUGGINGFACE_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={"inputs": prompt_desc},
                    timeout=16,
                )
                if resp.status_code != 200 or not resp.content:
                    last_err = f"{model_id} -> HTTP {resp.status_code}: {resp.text[:140]}"
                    continue
                if "image" not in resp.headers.get("Content-Type", ""):
                    last_err = f"{model_id} -> Phản hồi không phải ảnh"
                    continue
                return resp.content, None
            except Exception as exc:
                last_err = f"{model_id} -> {exc}"
        return None, last_err

    providers = [
        ("Pollinations AI", _call_pollinations),
        ("Cloudflare Image AI", _call_cloudflare_img),
        ("HuggingFace Image API", _call_huggingface_img),
    ]

    with _QNOTE_API_LOCK:
        start_idx = _QNOTE_API_INDEX % len(providers)
        _QNOTE_API_INDEX += 1

    ordered = providers[start_idx:] + providers[:start_idx]
    for label, fn in ordered:
        img_bytes, err = fn()
        if img_bytes:
            try:
                with Image.open(BytesIO(img_bytes)) as raw_bg:
                    return raw_bg.convert("RGBA")
            except Exception:
                continue
        if err and not err.startswith("Thiếu "):
            _report_qnote_api_error_to_owner(bot, label, err)

    return None


def _sanitize_display_name(raw_name: str) -> str:
    """Làm sạch tên hiển thị, loại bỏ ký tự Unicode toán học dễ gây lỗi ô vuông font."""
    normalized = _normalize_vn_text(raw_name)
    # Chuyển đổi các ký tự chữ cái toán học (Mathematical Alphanumeric Symbols) về ASCII thường
    cleaned_chars = []
    for ch in normalized:
        code = ord(ch)
        if 0x1D400 <= code <= 0x1D7FF:
            import unicodedata

            decomposed = unicodedata.normalize("NFKC", ch)
            cleaned_chars.append(decomposed)
        else:
            cleaned_chars.append(ch)
    res = "".join(cleaned_chars).strip()
    return res or "Thành viên"


def _wrap_text_lines(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int, max_lines: int = 9
) -> List[str]:
    """Ngắt dòng văn bản tiếng Việt thông minh theo chiều rộng khung."""
    lines: List[str] = []
    paragraphs = text.splitlines() or [text]

    for para in paragraphs:
        words = para.split()
        if not words:
            if lines:
                lines.append("")
            continue

        current_line = ""
        for word in words:
            candidate = f"{current_line} {word}".strip() if current_line else word
            if _measure_text_width(draw, candidate, font) <= max_width:
                current_line = candidate
            else:
                if current_line:
                    lines.append(current_line)
                    if len(lines) >= max_lines:
                        lines[-1] = lines[-1].rstrip(".,;:") + "…"
                        return lines
                if _measure_text_width(draw, word, font) > max_width:
                    chunk = ""
                    for ch in word:
                        if _measure_text_width(draw, chunk + ch, font) <= max_width:
                            chunk += ch
                        else:
                            lines.append(chunk)
                            if len(lines) >= max_lines:
                                lines[-1] = lines[-1].rstrip(".,;:") + "…"
                                return lines
                            chunk = ch
                    current_line = chunk
                else:
                    current_line = word

        if current_line:
            lines.append(current_line)
            if len(lines) >= max_lines:
                if para != paragraphs[-1]:
                    lines[-1] = lines[-1].rstrip(".,;:") + "…"
                return lines

    return lines[:max_lines]


def render_quote_sticker_webp(
    bot,
    sender_name: str,
    sender_id: int,
    quote_text: str,
    msg_time_str: str,
    avatar_bytes: Optional[bytes] = None,
) -> BytesIO:
    """
    Render tin nhắn được reply thành Sticker chuẩn Telegram Dark Mode (.webp):
    - Nền trong suốt ngoài bong bóng.
    - Avatar tròn đặt ở góc dưới bên trái ngang đáy bong bóng.
    - Bong bóng bo góc mềm (#212936), đuôi bong bóng ở góc dưới trái.
    - Tên người gửi màu tím/xanh đặc trưng Telegram, nội dung trắng sắc nét, giờ góc dưới phải.
    """
    MAX_W = 512
    clean_name = _sanitize_display_name(sender_name)
    if len(clean_name) > 26:
        clean_name = clean_name[:25] + "…"

    clean_quote = _normalize_vn_text(quote_text) or "[Tin nhắn đính kèm]"
    if len(clean_quote) > 300:
        clean_quote = clean_quote[:297].rstrip() + "…"

    font_name = _load_font(22, bold=True)
    font_text = _load_font(22, bold=False)
    font_time = _load_font(15, bold=False)

    dummy_img = Image.new("RGBA", (MAX_W, 512), (0, 0, 0, 0))
    dummy_draw = ImageDraw.Draw(dummy_img)

    # Kích thước và khoảng cách chuẩn Telegram Mobile
    av_size = 56
    av_x = 8
    gap_av_bubble = 10
    bubble_x1 = av_x + av_size + gap_av_bubble
    max_bubble_x2 = MAX_W - 8
    pad_left = 18
    pad_right = 18
    pad_top = 12
    pad_bottom = 13
    max_inner_w = (max_bubble_x2 - bubble_x1) - (pad_left + pad_right)

    wrapped_lines = _wrap_text_lines(dummy_draw, clean_quote, font_text, max_inner_w, max_lines=9)
    if not wrapped_lines:
        wrapped_lines = [clean_quote]

    # Tính chiều rộng thực tế của bong bóng để ôm gọn nội dung (không bị bè thừa nếu tin ngắn)
    name_w = _measure_text_width(dummy_draw, clean_name, font_name)
    time_w = _measure_text_width(dummy_draw, msg_time_str, font_time)
    line_widths = [_measure_text_width(dummy_draw, ln, font_text) for ln in wrapped_lines]
    max_line_w = max(line_widths) if line_widths else 0.0
    last_line_w = line_widths[-1] if line_widths else 0.0

    # Nếu dòng cuối cùng còn đủ chỗ đặt timestamp cùng hàng thì đặt cùng hàng; ngược lại xuống dòng
    same_line_time_gap = 14
    can_fit_time_same_line = (last_line_w + same_line_time_gap + time_w) <= max_inner_w

    needed_inner_w = max(
        name_w + 8,
        max_line_w,
        (last_line_w + same_line_time_gap + time_w) if can_fit_time_same_line else (time_w + 10),
    )
    bubble_w = int(min(max_bubble_x2 - bubble_x1, max(165, needed_inner_w + pad_left + pad_right)))
    bubble_x2 = bubble_x1 + bubble_w

    line_height = 28
    name_block_h = 28
    extra_time_h = 0 if can_fit_time_same_line else 18
    bubble_h = max(72, pad_top + name_block_h + len(wrapped_lines) * line_height + extra_time_h + pad_bottom)
    H = min(512, bubble_h + 16)

    W = bubble_x2 + 8
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    bubble_y1 = (H - bubble_h) // 2
    bubble_y2 = bubble_y1 + bubble_h
    # Avatar đặt ngang hàng với đáy bong bóng giống Telegram thật
    av_y = bubble_y2 - av_size

    # 1. Vẽ Avatar tròn
    avatar_img = None
    if avatar_bytes:
        try:
            with Image.open(BytesIO(avatar_bytes)) as raw_av:
                avatar_img = raw_av.convert("RGBA").resize((av_size, av_size), Image.LANCZOS)
        except Exception:
            avatar_img = None

    if not avatar_img:
        bg_col = TELEGRAM_NAME_COLORS[abs(sender_id) % len(TELEGRAM_NAME_COLORS)]
        avatar_img = Image.new("RGBA", (av_size, av_size), (bg_col[0], bg_col[1], bg_col[2], 230))
        av_draw = ImageDraw.Draw(avatar_img)
        initial = clean_name[0].upper()
        f_init = _load_font(26, bold=True)
        bbox = av_draw.textbbox((0, 0), initial, font=f_init)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        av_draw.text(
            ((av_size - tw) // 2, (av_size - th) // 2 - 3),
            initial,
            fill=(255, 255, 255, 255),
            font=f_init,
        )

    av_mask = Image.new("L", (av_size, av_size), 0)
    ImageDraw.Draw(av_mask).ellipse([0, 0, av_size, av_size], fill=255)
    canvas.paste(avatar_img, (av_x, av_y), av_mask)

    # 2. Vẽ bong bóng tin nhắn Telegram Dark Mode (#212936) kèm đuôi nhỏ góc dưới trái
    bubble_color = (33, 41, 54, 252)
    bw = bubble_x2 - bubble_x1
    bh = bubble_y2 - bubble_y1

    ai_bg = _try_generate_ai_sticker_bg(bot) if USE_AI_BUBBLE_TEXTURE else None
    if ai_bg is not None:
        bg_resized = ai_bg.resize((bw, bh), Image.LANCZOS)
        tint = Image.new("RGBA", (bw, bh), (33, 41, 54, 225))
        bubble_fill = Image.alpha_composite(bg_resized, tint)
    else:
        bubble_fill = Image.new("RGBA", (bw, bh), bubble_color)

    bubble_mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(bubble_mask).rounded_rectangle([0, 0, bw, bh], radius=22, fill=255)
    canvas.paste(bubble_fill, (bubble_x1, bubble_y1), bubble_mask)

    draw = ImageDraw.Draw(canvas)
    # Đuôi bong bóng nhỏ hướng về phía Avatar ở góc dưới trái
    tail_pts = [
        (bubble_x1 + 2, bubble_y2 - 16),
        (bubble_x1 - 6, bubble_y2 - 2),
        (bubble_x1 + 14, bubble_y2),
    ]
    draw.polygon(tail_pts, fill=bubble_color)

    # 3. Vẽ Tên người gửi (màu tím/xanh Telegram) + Nội dung trắng + Thời gian (HH:MM)
    name_color = TELEGRAM_NAME_COLORS[abs(sender_id) % len(TELEGRAM_NAME_COLORS)]
    text_x = bubble_x1 + pad_left
    cur_y = bubble_y1 + pad_top

    draw.text((text_x, cur_y), clean_name, font=font_name, fill=name_color)
    cur_y += name_block_h

    for line in wrapped_lines:
        if cur_y + line_height > bubble_y2 - 6:
            break
        draw.text((text_x, cur_y), line, font=font_text, fill=(248, 250, 252, 255))
        cur_y += line_height

    # Vẽ giờ tin nhắn góc dưới bên phải bong bóng
    time_x = bubble_x2 - pad_right - time_w
    time_y = bubble_y2 - pad_bottom - 14
    draw.text((time_x, time_y), msg_time_str, font=font_time, fill=(148, 163, 184, 230))

    out_bio = BytesIO()
    out_bio.name = "qnote.webp"
    canvas.save(out_bio, format="WEBP", quality=94, method=6)
    out_bio.seek(0)
    return out_bio


# ==============================================================================
# LỆNH /qnote: REPLY TIN NHẮN TRONG NHÓM ĐỂ TẠO STICKER QUOTE
# ==============================================================================
def qnote_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or not message:
        return

    if chat.type not in ("group", "supergroup"):
        message.reply_text("Lệnh /qnote chỉ sử dụng được trong nhóm chat!")
        return

    reply_msg = message.reply_to_message
    if not reply_msg:
        message.reply_text(
            "Vui lòng <b>Reply (trả lời) trực tiếp một tin nhắn</b> trong nhóm kèm lệnh <code>/qnote</code> để tạo sticker!",
            parse_mode=ParseMode.HTML,
        )
        return

    wait_sec = _check_qnote_cooldown(chat.id, user.id)
    if wait_sec > 0:
        message.reply_text(
            f"⏳ Vui lòng đợi <b>{int(wait_sec) + 1} giây</b> nữa trước khi tạo tiếp sticker <code>/qnote</code>!",
            parse_mode=ParseMode.HTML,
        )
        return

    target_user = reply_msg.from_user
    if target_user:
        sender_name = target_user.full_name or target_user.first_name or str(target_user.id)
        target_uid = target_user.id
    elif reply_msg.sender_chat:
        sender_name = reply_msg.sender_chat.title or "Kênh ẩn danh"
        target_uid = reply_msg.sender_chat.id
    else:
        sender_name = "Thành viên"
        target_uid = 0

    # Lấy giờ gửi tin nhắn gốc theo múi giờ Việt Nam (UTC+7)
    vn_tz = datetime.timezone(datetime.timedelta(hours=7))
    if reply_msg.date:
        msg_dt = reply_msg.date.astimezone(vn_tz)
    else:
        msg_dt = datetime.datetime.now(vn_tz)
    msg_time_str = msg_dt.strftime("%H:%M")

    quote_content = (reply_msg.text or reply_msg.caption or "").strip()
    if not quote_content:
        if reply_msg.sticker:
            quote_content = f"[Nhãn dán {reply_msg.sticker.emoji or ''}]".strip()
        elif reply_msg.photo:
            quote_content = "[Hình ảnh]"
        elif reply_msg.video or reply_msg.animation:
            quote_content = "[Video / GIF]"
        elif reply_msg.voice or reply_msg.audio:
            quote_content = "[Tin nhắn thoại / Âm thanh]"
        elif reply_msg.document:
            quote_content = f"[Tệp: {reply_msg.document.file_name or 'Tài liệu'}]"
        else:
            message.reply_text("Tin nhắn này không có nội dung văn bản để tạo sticker!")
            return

    if not _QNOTE_SEMAPHORE.acquire(blocking=False):
        message.reply_text("⏳ Bot đang bận render sticker khác, bạn thử lại sau vài giây nhé!")
        return

    try:
        try:
            context.bot.send_chat_action(chat.id, action="choose_sticker")
        except Exception:
            pass

        avatar_bytes = _get_cached_user_avatar(context.bot, target_uid) if target_uid > 0 else None
        sticker_bio = render_quote_sticker_webp(
            bot=context.bot,
            sender_name=sender_name,
            sender_id=target_uid,
            quote_text=quote_content,
            msg_time_str=msg_time_str,
            avatar_bytes=avatar_bytes,
        )

        # Xóa tin nhắn lệnh /qnote để khung chat gọn gàng
        try:
            message.delete()
        except Exception:
            pass

        try:
            context.bot.send_sticker(
                chat_id=chat.id,
                sticker=sticker_bio,
                reply_to_message_id=reply_msg.message_id,
            )
        except BadRequest:
            sticker_bio.seek(0)
            context.bot.send_sticker(
                chat_id=chat.id,
                sticker=sticker_bio,
            )
        finally:
            sticker_bio.close()
    except Exception as exc:
        LOGGER.exception(f"Lỗi khi tạo sticker /qnote: {exc}")
        message.reply_text("Không thể tạo sticker từ tin nhắn này, vui lòng thử lại sau!")
    finally:
        _QNOTE_SEMAPHORE.release()


def __stats__():
    return "• Tính năng tạo Sticker Quote (/qnote) đang hoạt động."


def __migrate__(old_chat_id, new_chat_id):
    pass


def __chat_settings__(chat_id, user_id):
    return "Dùng lệnh `/qnote` (reply tin nhắn trong nhóm) để biến tin nhắn thành sticker."


__help__ = """
*Biến tin nhắn trong nhóm thành Sticker trích dẫn (Quote Sticker chuẩn Telegram):*

 ❍ /qnote*:* Reply trực tiếp một tin nhắn bất kỳ trong nhóm để bot render lại thành sticker bong bóng chat Telegram kèm tên, giờ gửi và ảnh đại diện.
"""

__mod_name__ = "Ghi Chú"

QNOTE_HANDLER = CommandHandler(
    "qnote", qnote_command, filters=Filters.chat_type.groups, run_async=True
)

dispatcher.add_handler(QNOTE_HANDLER)

__handlers__ = [QNOTE_HANDLER]
