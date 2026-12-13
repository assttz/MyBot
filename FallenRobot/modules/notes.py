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
# CẤU HÌNH RENDER STICKER /qnote (DÙNG CHUNG 3 API ẢNH VỚI MODULE RANKING)
# ==============================================================================
_QNOTE_API_LOCK = threading.Lock()
_QNOTE_API_INDEX = 0
_QNOTE_ERR_REPORT_TS: Dict[str, float] = {}
_QNOTE_ERR_COOLDOWN = 900.0

_QNOTE_CD_LOCK = threading.Lock()
_QNOTE_USER_COOLDOWN: Dict[Tuple[int, int], float] = {}
QNOTE_COOLDOWN_SECONDS = 8.0
_QNOTE_SEMAPHORE = threading.Semaphore(2)

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=6, pool_maxsize=12, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)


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
        f"• <b>Xử lý:</b> Bot đã tự động xoay vòng sang API tạo ảnh khác hoặc dùng bộ vẽ dự phòng."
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


def _try_generate_ai_sticker_bg(bot, quote_text: str, author_name: str) -> Optional[Image.Image]:
    """
    Xoay vòng 3 API tạo ảnh dùng chung với ranking.py (Pollinations AI, Cloudflare Workers AI,
    HuggingFace Inference) để tạo nền nghệ thuật tinh tế cho bong bóng quote sticker.
    """
    global _QNOTE_API_INDEX

    prompt_desc = (
        f"Minimalist dark aesthetic chat bubble background gradient, soft glowing indigo and crimson mist, "
        f"clean smooth center space, no text, no watermark, high contrast, 512x512"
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
        try:
            url = (
                f"https://api.cloudflare.com/client/v4/accounts/"
                f"{CLOUDFLARE_ACCOUNT_ID}/ai/run/@cf/stabilityai/stable-diffusion-xl-base-1.0"
            )
            resp = _HTTP_SESSION.post(
                url,
                headers={
                    "Authorization": f"Bearer {CLOUDFLARE_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "prompt": prompt_desc,
                    "num_steps": 12,
                },
                timeout=16,
            )
            if resp.status_code != 200 or not resp.content:
                return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
            if "image" not in resp.headers.get("Content-Type", ""):
                return None, f"Phản hồi không phải ảnh: {resp.text[:140]}"
            return resp.content, None
        except Exception as exc:
            return None, str(exc)

    def _call_huggingface_img() -> Tuple[Optional[bytes], Optional[str]]:
        if not HUGGINGFACE_API_KEY:
            return None, "Thiếu HUGGINGFACE_API_KEY"
        try:
            url = "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell"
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
                return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
            if "image" not in resp.headers.get("Content-Type", ""):
                return None, f"Phản hồi không phải ảnh: {resp.text[:140]}"
            return resp.content, None
        except Exception as exc:
            return None, str(exc)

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


def _wrap_text_lines(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int, max_lines: int = 8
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
                # Nếu 1 từ quá dài vượt max_width, cắt từng ký tự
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
    sender_tag: str,
    quote_text: str,
    avatar_bytes: Optional[bytes] = None,
) -> BytesIO:
    """
    Render tin nhắn được reply thành Sticker Telegram chuẩn .webp (chiều rộng 512px,
    chiều cao tự co giãn <= 512px, nền ngoài trong suốt, dùng chung 3 API ảnh với ranking.py).
    """
    W = 512
    clean_name = _normalize_vn_text(sender_name) or "Thành viên"
    if len(clean_name) > 24:
        clean_name = clean_name[:23] + "…"

    clean_quote = _normalize_vn_text(quote_text) or "[Tin nhắn đính kèm]"
    if len(clean_quote) > 260:
        clean_quote = clean_quote[:257].rstrip() + "…"

    font_name = _load_font(23, bold=True)
    font_sub = _load_font(16, italic=True)
    font_text = _load_font(22, bold=False)

    dummy_img = Image.new("RGBA", (W, 512), (0, 0, 0, 0))
    dummy_draw = ImageDraw.Draw(dummy_img)

    # Bố cục: [Avatar 68x68 bên trái] + [Bong bóng tin nhắn bo góc bên phải]
    av_size = 68
    av_x = 12
    bubble_x1 = av_x + av_size + 12
    bubble_x2 = W - 12
    pad_x = 18
    pad_y = 14
    max_text_w = (bubble_x2 - bubble_x1) - pad_x * 2

    wrapped_lines = _wrap_text_lines(dummy_draw, clean_quote, font_text, max_text_w, max_lines=8)
    line_height = 29
    header_h = 32 if not sender_tag else 46
    bubble_h = max(84, pad_y * 2 + header_h + len(wrapped_lines) * line_height)
    H = min(512, bubble_h + 24)

    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bubble_y1 = (H - bubble_h) // 2
    bubble_y2 = bubble_y1 + bubble_h
    av_y = bubble_y1 + 2

    # 1. Vẽ Avatar tròn của người nhắn
    avatar_img = None
    if avatar_bytes:
        try:
            with Image.open(BytesIO(avatar_bytes)) as raw_av:
                avatar_img = raw_av.convert("RGBA").resize((av_size, av_size), Image.LANCZOS)
        except Exception:
            avatar_img = None

    if not avatar_img:
        avatar_img = Image.new("RGBA", (av_size, av_size), (136, 19, 55, 255))
        av_draw = ImageDraw.Draw(avatar_img)
        initial = clean_name[0].upper()
        f_init = _load_font(32, bold=True)
        bbox = av_draw.textbbox((0, 0), initial, font=f_init)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        av_draw.text(
            ((av_size - tw) // 2, (av_size - th) // 2 - 4),
            initial,
            fill=(255, 255, 255, 255),
            font=f_init,
        )

    av_mask = Image.new("L", (av_size, av_size), 0)
    ImageDraw.Draw(av_mask).ellipse([0, 0, av_size, av_size], fill=255)
    canvas.paste(avatar_img, (av_x, av_y), av_mask)

    draw = ImageDraw.Draw(canvas)
    draw.ellipse(
        [av_x - 1, av_y - 1, av_x + av_size + 1, av_y + av_size + 1],
        outline=(245, 158, 11, 210),
        width=2,
    )

    # 2. Tạo nền bong bóng (ưu tiên AI background xoay vòng 3 API, fallback gradient mặc nhiễm)
    bw = bubble_x2 - bubble_x1
    bh = bubble_y2 - bubble_y1
    ai_bg = _try_generate_ai_sticker_bg(bot, clean_quote, clean_name)

    if ai_bg is not None:
        bg_cropped = ai_bg.resize((bw, bh), Image.LANCZOS)
        # Phủ lớp tối bán trong suốt để chữ trắng luôn nổi bật sắc nét
        dark_overlay = Image.new("RGBA", (bw, bh), (15, 18, 30, 195))
        bubble_fill = Image.alpha_composite(bg_cropped, dark_overlay)
    else:
        bubble_fill = Image.new("RGBA", (bw, bh), (24, 26, 38, 245))
        b_draw = ImageDraw.Draw(bubble_fill)
        for y in range(bh):
            t = y / max(1, bh)
            r = int(28 + 14 * t)
            g = int(26 + 10 * t)
            b = int(42 + 18 * t)
            b_draw.line([(0, y), (bw, y)], fill=(r, g, b, 248))

    bubble_mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(bubble_mask).rounded_rectangle([0, 0, bw, bh], radius=22, fill=255)
    canvas.paste(bubble_fill, (bubble_x1, bubble_y1), bubble_mask)

    # Viền vàng kim / đỏ đô tinh tế quanh bong bóng quote
    draw.rounded_rectangle(
        [bubble_x1, bubble_y1, bubble_x2, bubble_y2],
        radius=22,
        outline=(217, 119, 6, 200),
        width=2,
    )

    # Thanh nhấn bên trái trong bong bóng
    accent_x = bubble_x1 + 10
    draw.rounded_rectangle(
        [accent_x, bubble_y1 + 14, accent_x + 4, bubble_y2 - 14],
        radius=2,
        fill=(245, 158, 11, 240),
    )

    # 3. Vẽ Tên người gửi & Nội dung tin nhắn
    text_x = bubble_x1 + pad_x + 4
    cur_y = bubble_y1 + pad_y

    draw.text((text_x, cur_y), clean_name, font=font_name, fill=(251, 191, 36, 255))
    cur_y += 26

    if sender_tag:
        draw.text((text_x, cur_y), sender_tag, font=font_sub, fill=(156, 163, 175, 235))
        cur_y += 20
    else:
        cur_y += 4

    for line in wrapped_lines:
        if cur_y + line_height > bubble_y2 - 8:
            break
        draw.text((text_x, cur_y), line, font=font_text, fill=(248, 250, 252, 255))
        cur_y += line_height

    out_bio = BytesIO()
    out_bio.name = "qnote.webp"
    canvas.save(out_bio, format="WEBP", quality=92, method=6)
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
        sender_tag = f"@{target_user.username}" if target_user.username else ""
        target_uid = target_user.id
    elif reply_msg.sender_chat:
        sender_name = reply_msg.sender_chat.title or "Kênh ẩn danh"
        sender_tag = ""
        target_uid = 0
    else:
        sender_name = "Thành viên"
        sender_tag = ""
        target_uid = 0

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

        avatar_bytes = _get_cached_user_avatar(context.bot, target_uid) if target_uid else None
        sticker_bio = render_quote_sticker_webp(
            bot=context.bot,
            sender_name=sender_name,
            sender_tag=sender_tag,
            quote_text=quote_content,
            avatar_bytes=avatar_bytes,
        )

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
*Biến tin nhắn trong nhóm thành Sticker trích dẫn (Quote Sticker):*

 ❍ /qnote*:* Reply trực tiếp một tin nhắn bất kỳ trong nhóm để bot render lại thành sticker Telegram kèm tên và ảnh đại diện của người gửi.
"""

__mod_name__ = "Ghi Chú"

QNOTE_HANDLER = CommandHandler(
    "qnote", qnote_command, filters=Filters.chat_type.groups, run_async=True
)

dispatcher.add_handler(QNOTE_HANDLER)

__handlers__ = [QNOTE_HANDLER]
