import html
import os
import random
import re
import threading
import time
from collections import deque
from io import BytesIO
from typing import Dict, List, Optional, Tuple

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    ParseMode,
    Update,
)
from telegram.error import BadRequest
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    Filters,
)

try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFont
except ImportError:
    Image = None
    ImageDraw = None
    ImageEnhance = None
    ImageFont = None

from FallenRobot import LOGGER, dispatcher, updater

# ==============================================================================
# CẤU HÌNH GAME — DRUNKEN REM: THE ETERNAL GOBLET
# ==============================================================================
GAME_TITLE = "DRUNKEN REM: THE ETERNAL GOBLET"
GAME_PREFIX = "[Drunken Rem]"

OVERKILL_THRESHOLD = 10
MAX_HAND_SIZE = 5
FREE_REROLLS_PER_TURN = 1
REROLL_COST = 50
RULE_REROLL_COST = 100
RULE_CHANGE_INTERVAL = 3
DOUBLE_RULE_TURN = 10
TURN_TIMEOUT_SEC = 45

DIFFICULTIES: Dict[str, dict] = {
    "de": {
        "name": "🟢 Dễ",
        "bot_range": (40, 60),
        "player_range": (28, 36),
        "scale": 0.50,
        "card_lv2": 12,
        "card_lv3": 22,
        "start_coins": 100,
        "turn_coins": 25,
        "reward_mult": 1.0,
    },
    "trung_binh": {
        "name": "🟡 Trung bình",
        "bot_range": (90, 140),
        "player_range": (36, 44),
        "scale": 0.65,
        "card_lv2": 16,
        "card_lv3": 28,
        "start_coins": 120,
        "turn_coins": 30,
        "reward_mult": 1.5,
    },
    "kho": {
        "name": "🟠 Khó",
        "bot_range": (200, 320),
        "player_range": (44, 52),
        "scale": 0.75,
        "card_lv2": 20,
        "card_lv3": 35,
        "start_coins": 150,
        "turn_coins": 35,
        "reward_mult": 2.5,
    },
    "dia_nguc": {
        "name": "🔴 Địa ngục",
        "bot_range": (450, 700),
        "player_range": (52, 60),
        "scale": 0.90,
        "card_lv2": 23,
        "card_lv3": 40,
        "start_coins": 180,
        "turn_coins": 40,
        "reward_mult": 4.0,
    },
    "thien_dang": {
        "name": "⚪ Thiên đàng",
        "bot_range": (999, 999),
        "player_range": (64, 64),
        "scale": 1.00,
        "card_lv2": 25,
        "card_lv3": 45,
        "start_coins": 200,
        "turn_coins": 50,
        "reward_mult": 10.0,
    },
}

# 11 loại đồ uống (group: light / mid / heavy)
DRINKS: Dict[str, dict] = {
    "water": {"name": "💧 Water (Nước lọc)", "base": -5, "card": None, "group": "light"},
    "beer": {"name": "🍺 Beer (Bia)", "base": 5, "card": "check", "group": "light"},
    "highball": {"name": "🥂 Highball / Cider", "base": 10, "card": "reset", "group": "light"},
    "wine": {"name": "🍷 Wine (Vang)", "base": 15, "card": "cooloff", "group": "light"},
    "sake": {"name": "🍶 Sake / Soju", "base": 20, "card": "doping", "group": "mid"},
    "tequila": {"name": "🥃 Tequila", "base": 30, "card": "breakthrough", "group": "mid"},
    "vodka": {"name": "🍸 Vodka / Gin", "base": 40, "card": "doublefist", "group": "mid"},
    "whiskey": {"name": "🥃 Whiskey", "base": 45, "card": "bell", "group": "mid"},
    "bloodlust": {"name": "🩸 Blood of Lust", "base": 50, "card": "pukeykiss", "group": "heavy"},
    "absinthe": {"name": "🧪 Absinthe", "base": 60, "card": "blessing", "group": "heavy"},
    "hellspirytus": {"name": "🔥 Hellspirytus", "base": 96, "card": "heavenhell", "group": "heavy"},
}

LIGHT_DRINKS = [k for k, v in DRINKS.items() if v["group"] == "light"]
MID_DRINKS = [k for k, v in DRINKS.items() if v["group"] == "mid"]
HEAVY_DRINKS = [k for k, v in DRINKS.items() if v["group"] == "heavy"]

# 10 thẻ chính + 2 thẻ đặc biệt
CARDS: Dict[str, dict] = {
    "check": {
        "name": "Check (Soi ly)",
        "short": "👁 Check",
        "req": 0,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_check",
        "desc": "Soi điểm say của 1 / 2 / cả 3 ly qua popup riêng tư.",
    },
    "reset": {
        "name": "Resetting Shot (Đổi bài)",
        "short": "🔄 Reset",
        "req": 0,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_reset",
        "desc": "Đổi 1 / 2 / toàn bộ lá bài sang thẻ ngẫu nhiên mới.",
    },
    "cooloff": {
        "name": "Cool Off (Giải rượu)",
        "short": "❄️ Cool Off",
        "req": 10,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_cooloff",
        "desc": "Giảm -10 / -18 / -25 điểm say bản thân, nhưng giảm -5 giới hạn tối đa.",
    },
    "doping": {
        "name": "Doping (Bổ gan)",
        "short": "💊 Doping",
        "req": 10,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_doping",
        "desc": "Tạo 1 / 2 lá Demon's Liver. Lv.3: Tự giảm 15 điểm cho ly sắp uống.",
    },
    "breakthrough": {
        "name": "Breakthrough (Đập ly)",
        "short": "👊 Break [END]",
        "req": 15,
        "end": True,
        "needs_glass": True,
        "passive": False,
        "asset": "card_breakthrough",
        "desc": "Đập vỡ 1 ly, lượt này bạn không uống. Lv.2: +5 điểm Rem. Lv.3: Đập 2 ly, ép Rem uống ly cuối.",
    },
    "blessing": {
        "name": "Demon's Blessing (Nhân cồn)",
        "short": "😈 Blessing",
        "req": 15,
        "end": False,
        "needs_glass": True,
        "passive": False,
        "asset": "card_blessing",
        "desc": "Chọn 1 ly nhân điểm say x1.5 / x2 / x3 (cộng dồn được).",
    },
    "doublefist": {
        "name": "Double-Fist (Chơi lớn)",
        "short": "🍻 Double [END]",
        "req": 20,
        "end": True,
        "needs_glass": False,
        "passive": False,
        "asset": "card_doublefist",
        "desc": "Uống 2 ly trong lượt này (nhận 2 thẻ). Lv.2: -10 tổng điểm. Lv.3: -20 tổng điểm.",
    },
    "bell": {
        "name": "Bell of Confusion (Ép rượu)",
        "short": "🔔 Bell [END]",
        "req": 25,
        "end": True,
        "needs_glass": True,
        "passive": False,
        "asset": "card_bell",
        "desc": "Chọn 1 ly cho mình, ép Rem uống cả 2 ly còn lại. Lv.2: Rem +15 điểm. Lv.3: Khóa phòng thủ Rem.",
    },
    "heavenhell": {
        "name": "Heaven or Hell (50/50)",
        "short": "🪙 50/50",
        "req": 25,
        "end": False,
        "needs_glass": True,
        "passive": False,
        "asset": "card_heavenhell",
        "desc": "Biến 1 ly thành Water hoặc Hellspirytus. Lv.2: 65% ra Hellspirytus. Lv.3: Xem trước kết quả.",
    },
    "pukeykiss": {
        "name": "Pukey Kiss (Nụ hôn say)",
        "short": "💋 Kiss [END]",
        "req": 30,
        "end": True,
        "needs_glass": False,
        "passive": False,
        "asset": "card_pukeykiss",
        "desc": "Chuyển 15 / 30 / toàn bộ điểm say của bạn sang Rem (tối đa 1 lần/ván).",
    },
    "liver": {
        "name": "Demon's Liver (Gan Quỷ)",
        "short": "🛡 Liver",
        "req": 0,
        "end": False,
        "needs_glass": False,
        "passive": True,
        "asset": "card_liver",
        "desc": "Bị động: Tự kích hoạt khi uống rượu để giảm 50% điểm say của ly đó.",
    },
    "badbuzz": {
        "name": "Bad Buzz (Say Sẩm)",
        "short": "🤢 Bad Buzz",
        "req": 0,
        "end": False,
        "needs_glass": False,
        "passive": True,
        "asset": "card_badbuzz",
        "desc": "Thẻ rác sinh ra từ luật Hangover, chỉ chiếm ô tay bài.",
    },
}

MAIN_CARD_KEYS = [k for k, v in CARDS.items() if not v["passive"]]

# 15 Luật Bẻ Luật (Demonic Rule Changes)
RULES: Dict[str, dict] = {
    "double": {"name": "Double (Gấp đôi)", "desc": "Toàn bộ điểm say của 3 ly đều bị x2 (thưởng thắng cũng x2)."},
    "brain_fog": {"name": "Brain Fog (Sương mù)", "desc": "Req Điểm của mọi thẻ bài tăng thêm +10 (nhân theo Scale)."},
    "hangover": {"name": "Hangover (Nôn nao)", "desc": "Biến ngẫu nhiên 1 thẻ bài trên tay mỗi bên thành thẻ rác Bad Buzz."},
    "silence": {"name": "Silence (Cấm thuật)", "desc": "Không ai được phép sử dụng thẻ bài trong chu kỳ này."},
    "blindfold": {"name": "Blindfold (Bịt mắt)", "desc": "Đầu lượt không công khai 3 loại đồ uống — phải chọn mù hoàn toàn."},
    "reverse_turn": {"name": "Reverse Turn (Đảo lượt)", "desc": "Rem được quyền chọn ly trước bạn."},
    "heavy_pour": {"name": "Heavy Pour (Rót đầy)", "desc": "Bàn rượu không bao giờ xuất hiện Water và Beer."},
    "lightweight": {"name": "Lightweight (Tửu lượng kém)", "desc": "Giới hạn say tối đa của cả hai tạm thời giảm -8 điểm."},
    "taxation": {"name": "Taxation (Thuế rượu)", "desc": "Mỗi lần đánh 1 thẻ bài, người dùng tự cộng thêm +3 điểm say."},
    "russian_roulette": {"name": "Russian Roulette (Cò quay)", "desc": "Bàn luôn cố định gồm 2 ly Water và 1 ly Hellspirytus."},
    "card_theft": {"name": "Card Theft (Trộm bài)", "desc": "Khi uống rượu, thay vì rút thẻ mới, bạn cướp ngẫu nhiên 1 thẻ của Rem."},
    "no_reroll": {"name": "No Reroll (Khóa bàn)", "desc": "Khóa nút Đổi bàn (Change), bắt buộc chơi 3 ly đầu tiên."},
    "glass_swap": {"name": "Glass Swap (Đổi ly)", "desc": "Sau khi cả hai chọn xong ly, hệ thống bất ngờ tráo đổi ly trước khi uống."},
    "hydration": {"name": "Hydration (Giải khát)", "desc": "Mọi ly Water trừ thẳng -20 điểm say (nhân theo Scale)."},
    "sudden_death": {"name": "Sudden Death (Tử chiến)", "desc": "Vô hiệu hóa mọi hiệu ứng giảm say (Water = 0); mọi ly rượu cộng thêm +10 điểm."},
}

# ==============================================================================
# NẠP TÀI NGUYÊN HÌNH ẢNH (.JPG VIẾT HOA) & GHÉP BẢNG ĐIỂM / TAY BÀI BẰNG PILLOW
# ==============================================================================
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DGR_RES_DIR = os.path.join(_BASE_DIR, "resources", "drunken_rem")

SCENE_W, SCENE_H = 800, 450
CARD_W, CARD_H = 140, 210
_RESAMPLE = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1) if Image else 1

_SCENE_IMG_CACHE: Dict[str, "Image.Image"] = {}
_CARD_IMG_CACHE: Dict[str, "Image.Image"] = {}
_CARD_DIM_CACHE: Dict[str, "Image.Image"] = {}
_SCOREBOARD_RGBA: Optional["Image.Image"] = None
_STATIC_FILE_ID_CACHE: Dict[str, str] = {}

SCOREBOARD_SCENES = {
    "bot_wait_3cups",
    "bot_drunk_idle",
    "both_hold",
    "both_drink",
    "bot_drink_strong",
    "bot_drink_light",
    "bot_drunk_drink_strong",
    "bot_accept_rule",
    "bot_drunk_accept_rule",
    "bot_puke_1",
    "bot_puke_2",
}


def _find_asset_path(stem: str) -> Optional[str]:
    if not os.path.isdir(DGR_RES_DIR):
        return None
    for ext in (".JPG", ".jpg", ".JPEG", ".jpeg", ".PNG", ".png"):
        p = os.path.join(DGR_RES_DIR, f"{stem}{ext}")
        if os.path.isfile(p):
            return p
    return None


def _remove_outer_white_bg(im_rgba: "Image.Image", threshold: int = 236) -> "Image.Image":
    """Lọc nền trắng bao quanh khung scoreboard.JPG bằng flood-fill từ 4 viền ngoài."""
    w, h = im_rgba.size
    pix = im_rgba.load()
    visited = bytearray(w * h)
    q: deque = deque()

    def _is_white(x: int, y: int) -> bool:
        r, g, b, a = pix[x, y]
        return a > 0 and r >= threshold and g >= threshold and b >= threshold

    for x in range(w):
        if _is_white(x, 0):
            visited[x] = 1
            q.append((x, 0))
        if _is_white(x, h - 1):
            visited[(h - 1) * w + x] = 1
            q.append((x, h - 1))
    for y in range(h):
        if _is_white(0, y):
            visited[y * w] = 1
            q.append((0, y))
        if _is_white(w - 1, y):
            visited[y * w + (w - 1)] = 1
            q.append((w - 1, y))

    while q:
        cx, cy = q.popleft()
        pix[cx, cy] = (0, 0, 0, 0)
        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            if 0 <= nx < w and 0 <= ny < h:
                idx = ny * w + nx
                if not visited[idx] and _is_white(nx, ny):
                    visited[idx] = 1
                    q.append((nx, ny))
    return im_rgba


def _load_font(size: int):
    if ImageFont is None:
        return None
    font_candidates = [
        os.path.join(_BASE_DIR, "resources", "fonts", "NotoSerif-BoldItalic.ttf"),
        os.path.join(_BASE_DIR, "resources", "fonts", "NotoSans-Bold.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
    ]
    for fp in font_candidates:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _load_dgr_assets():
    global _SCOREBOARD_RGBA
    if Image is None or not os.path.isdir(DGR_RES_DIR):
        return

    loaded_cards = 0
    for c_info in CARDS.values():
        key = c_info["asset"]
        p = _find_asset_path(key)
        if not p:
            continue
        try:
            with Image.open(p) as im:
                rgb = im.convert("RGB").resize((CARD_W, CARD_H), _RESAMPLE)
                _CARD_IMG_CACHE[key] = rgb
                _CARD_DIM_CACHE[key] = (
                    ImageEnhance.Brightness(rgb).enhance(0.50) if ImageEnhance else rgb
                )
                loaded_cards += 1
        except Exception as exc:
            LOGGER.warning(f"[DrunkenRem] Không nạp được thẻ {key}: {exc}")

    sb_path = _find_asset_path("scoreboard")
    if sb_path:
        try:
            with Image.open(sb_path) as im:
                rgba = im.convert("RGBA")
                target_w = int(SCENE_W * 0.19)
                target_h = int(rgba.height * (target_w / max(1, rgba.width)))
                rgba = rgba.resize((target_w, target_h), _RESAMPLE)
                _SCOREBOARD_RGBA = _remove_outer_white_bg(rgba)
        except Exception as exc:
            LOGGER.warning(f"[DrunkenRem] Không nạp được scoreboard: {exc}")

    if loaded_cards or _SCOREBOARD_RGBA:
        LOGGER.info(
            f"[DrunkenRem] Đã nạp {loaded_cards} thẻ bài & scoreboard={'OK' if _SCOREBOARD_RGBA else 'NONE'} từ {DGR_RES_DIR}"
        )


_load_dgr_assets()


def _get_scene_base_image(scene_key: str) -> Optional["Image.Image"]:
    if Image is None:
        return None
    if scene_key in _SCENE_IMG_CACHE:
        return _SCENE_IMG_CACHE[scene_key]
    p = _find_asset_path(scene_key)
    if not p:
        return None
    try:
        with Image.open(p) as im:
            rgb = im.convert("RGB").resize((SCENE_W, SCENE_H), _RESAMPLE)
            if len(_SCENE_IMG_CACHE) < 20:
                _SCENE_IMG_CACHE[scene_key] = rgb
            return rgb
    except Exception as exc:
        LOGGER.warning(f"[DrunkenRem] Không nạp được cảnh {scene_key}: {exc}")
        return None


def _draw_centered_text(draw, cx: int, cy: int, text: str, font, fill=(255, 255, 255, 255)):
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = int(cx - tw / 2 - bbox[0])
    y = int(cy - th / 2 - bbox[1])
    draw.text((x + 1, y + 1), text, font=font, fill=(0, 0, 0, 210))
    draw.text((x, y), text, font=font, fill=fill)


def _render_scene_with_scoreboard(
    scene_key: str,
    bot_score: int,
    bot_max: int,
    player_score: int,
    player_max: int,
) -> Optional[BytesIO]:
    """Ghép khung scoreboard.JPG vào góc giữa-phải ảnh cảnh và vẽ 4 chỉ số say."""
    base = _get_scene_base_image(scene_key)
    if base is None:
        return None

    canvas = base.convert("RGBA")
    if _SCOREBOARD_RGBA is not None and scene_key in SCOREBOARD_SCENES:
        sb = _SCOREBOARD_RGBA.copy()
        sw, sh = sb.size
        draw = ImageDraw.Draw(sb)

        # Tọa độ 2 cột (REM bên trái, YOU bên phải) khớp ảnh khung scoreboard
        left_cx = int(sw * 0.32)
        right_cx = int(sw * 0.68)
        top_cy = int(sh * 0.50)     # Bên trên vạch kẻ: độ say hiện tại
        bot_cy = int(sh * 0.74)     # Bên dưới vạch kẻ: độ say tối đa

        def _pick_font(val_str: str, is_top: bool):
            base_sz = int(sh * (0.165 if is_top else 0.135))
            if len(val_str) >= 3:
                base_sz = int(base_sz * 0.78)
            return _load_font(max(12, base_sz))

        bs_str, bm_str = str(bot_score), str(bot_max)
        ps_str, pm_str = str(player_score), str(player_max)

        bot_col = (255, 110, 140, 255) if bot_score >= int(bot_max * 0.75) else (255, 255, 255, 255)
        pl_col = (255, 110, 140, 255) if player_score >= int(player_max * 0.75) else (255, 255, 255, 255)

        _draw_centered_text(draw, left_cx, top_cy, bs_str, _pick_font(bs_str, True), fill=bot_col)
        _draw_centered_text(draw, left_cx, bot_cy, bm_str, _pick_font(bm_str, False), fill=(225, 215, 230, 255))
        _draw_centered_text(draw, right_cx, top_cy, ps_str, _pick_font(ps_str, True), fill=pl_col)
        _draw_centered_text(draw, right_cx, bot_cy, pm_str, _pick_font(pm_str, False), fill=(225, 215, 230, 255))

        pos_x = int(SCENE_W * 0.69)
        pos_y = int(SCENE_H * 0.24)
        canvas.alpha_composite(sb, (pos_x, pos_y))

    buf = BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=84, optimize=True)
    buf.name = f"{scene_key}.JPG"
    buf.seek(0)
    return buf


def _render_hand_image(hand: List[str], usable_flags: List[bool]) -> Optional[BytesIO]:
    """Ghép tối đa 5 lá bài trên tay thành 1 ảnh JPG gọn nhẹ (lá dùng được nhô lên sáng rõ)."""
    if Image is None or not _CARD_IMG_CACHE:
        return None

    if not hand:
        bg = Image.new("RGB", (520, 160), (20, 14, 28))
        draw = ImageDraw.Draw(bg)
        _draw_centered_text(draw, 260, 80, "CHƯA CÓ THẺ BÀI TRÊN TAY", _load_font(22), fill=(210, 180, 220, 255))
        buf = BytesIO()
        bg.save(buf, format="JPEG", quality=80, optimize=True)
        buf.name = "hand_empty.JPG"
        buf.seek(0)
        return buf

    pad_x, pad_y, lift_y, gap = 22, 20, 18, 12
    n = len(hand)
    canvas_w = max(360, pad_x * 2 + n * CARD_W + max(0, n - 1) * gap)
    canvas_h = pad_y * 2 + lift_y + CARD_H
    bg = Image.new("RGB", (canvas_w, canvas_h), (20, 14, 28))

    row_w = n * CARD_W + max(0, n - 1) * gap
    start_x = (canvas_w - row_w) // 2
    base_y = pad_y + lift_y

    for idx, (ckey, usable) in enumerate(zip(hand, usable_flags)):
        asset = CARDS[ckey]["asset"]
        im = _CARD_IMG_CACHE.get(asset) if usable else (_CARD_DIM_CACHE.get(asset) or _CARD_IMG_CACHE.get(asset))
        if im is None:
            continue
        x = start_x + idx * (CARD_W + gap)
        y = base_y - (lift_y if usable else 0)
        bg.paste(im, (x, y))

    buf = BytesIO()
    bg.save(buf, format="JPEG", quality=82, optimize=True)
    buf.name = "dgr_hand.JPG"
    buf.seek(0)
    return buf


# ==============================================================================
# TRẠNG THÁI VÁN ĐẤU & ENGINE GAME
# ==============================================================================
class Glass:
    __slots__ = ("drink_key", "mult", "broken", "revealed")

    def __init__(self, drink_key: str):
        self.drink_key = drink_key
        self.mult = 1.0
        self.broken = False
        self.revealed = False


class DrunkenRemGame:
    def __init__(self, user_id: int, user_name: str, diff_key: str):
        cfg = DIFFICULTIES[diff_key]
        self.user_id = user_id
        self.user_name = user_name
        self.diff_key = diff_key
        self.scale: float = cfg["scale"]

        self.bot_max_base: int = random.randint(*cfg["bot_range"])
        self.player_max_base: int = random.randint(*cfg["player_range"])
        self.bot_score: int = 0
        self.player_score: int = 0
        self.coins: int = cfg["start_coins"]
        self.turn: int = 1

        self.phase: str = "SERVE"  # RULE_SELECT, SERVE, SHUFFLE_PLAY, PICK_CARD_GLASS, PICK_DOUBLEFIST, ENDED
        self.glasses: List[Glass] = []
        self.rerolls_used: int = 0

        self.player_hand: List[str] = []
        self.bot_hand: List[str] = []
        self.pukey_kiss_used: bool = False
        self.doping_lv3_shield: int = 0
        self.pending_card_idx: Optional[int] = None
        self.doublefist_first_glass: Optional[int] = None

        self.active_rules: List[str] = []
        self.proposed_rules: List[str] = []
        self.bot_preselected_glass: Optional[int] = None

        self.scene_msg_id: Optional[int] = None
        self.hand_msg_id: Optional[int] = None
        self.last_hand_sig: Optional[tuple] = None
        self.last_log: str = "Bàn rượu đã sẵn sàng! Chốt bàn hoặc đổi bàn mới."
        self.turn_token: int = 1
        self.skip_cutscene: bool = False

    @property
    def cfg(self) -> dict:
        return DIFFICULTIES[self.diff_key]

    @property
    def bot_max(self) -> int:
        penalty = 8 if "lightweight" in self.active_rules else 0
        return max(10, self.bot_max_base - penalty)

    @property
    def player_max(self) -> int:
        penalty = 8 if "lightweight" in self.active_rules else 0
        return max(10, self.player_max_base - penalty)

    @property
    def is_bot_drunk(self) -> bool:
        return self.bot_score >= int(self.bot_max * 0.65)

    def scale_val(self, base_val: int) -> int:
        return round(base_val * self.scale)

    def get_card_level(self) -> int:
        if self.player_score >= self.cfg["card_lv3"]:
            return 3
        if self.player_score >= self.cfg["card_lv2"]:
            return 2
        return 1

    def get_card_req(self, card_key: str) -> int:
        base_req = CARDS[card_key]["req"]
        if "brain_fog" in self.active_rules:
            base_req += 10
        return self.scale_val(base_req)

    def can_use_card(self, card_key: str) -> Tuple[bool, str]:
        if self.phase != "SHUFFLE_PLAY":
            return False, "Chỉ dùng thẻ sau khi đã Chốt bàn & Tráo ly!"
        if "silence" in self.active_rules:
            return False, "Luật Silence đang cấm dùng toàn bộ thẻ bài!"
        info = CARDS[card_key]
        if info["passive"]:
            return False, "Thẻ bị động / thẻ rác không thể kích hoạt thủ công."
        if card_key == "pukeykiss" and self.pukey_kiss_used:
            return False, "Pukey Kiss chỉ được dùng tối đa 1 lần mỗi ván!"
        req = self.get_card_req(card_key)
        if self.player_score < req:
            return False, f"Cần tối thiểu {req} điểm say để kích hoạt thẻ này!"
        return True, ""

    def drink_points(self, glass: Glass) -> int:
        d_key = glass.drink_key
        base = DRINKS[d_key]["base"]
        if d_key == "water":
            if "sudden_death" in self.active_rules:
                pts = 0
            elif "hydration" in self.active_rules:
                pts = self.scale_val(-20)
            else:
                pts = self.scale_val(base)
        else:
            pts = self.scale_val(base)
            if "sudden_death" in self.active_rules:
                pts += 10
        if "double" in self.active_rules:
            pts *= 2
        pts = round(pts * glass.mult)
        return pts

    def roll_3_glasses(self):
        if "russian_roulette" in self.active_rules:
            keys = ["water", "water", "hellspirytus"]
            random.shuffle(keys)
            self.glasses = [Glass(k) for k in keys]
            return

        heavy_only = "heavy_pour" in self.active_rules
        glasses: List[Glass] = []
        for _ in range(3):
            r = random.random()
            if r < 0.45:
                pool = [k for k in LIGHT_DRINKS if not (heavy_only and k in ("water", "beer"))]
                if not pool:
                    pool = MID_DRINKS
            elif r < 0.80:
                pool = MID_DRINKS
            else:
                pool = HEAVY_DRINKS
            glasses.append(Glass(random.choice(pool)))
        self.glasses = glasses

    def roll_rules(self):
        count = 2 if self.turn >= DOUBLE_RULE_TURN else 1
        self.proposed_rules = random.sample(list(RULES.keys()), count)

    def add_card_to_hand(self, hand: List[str], card_key: Optional[str]):
        if not card_key:
            return
        if len(hand) < MAX_HAND_SIZE:
            hand.append(card_key)


DGR_LOCK = threading.RLock()
ACTIVE_DGR_GAMES: Dict[int, DrunkenRemGame] = {}


# ==============================================================================
# QUẢN LÝ JOB CHỐNG AFK (45 GIÂY / LƯỢT)
# ==============================================================================
def _cancel_dgr_jobs(user_id: int):
    jq = updater.job_queue if updater else None
    if not jq:
        return
    prefix = f"dgr_{user_id}_"
    for job in jq.jobs():
        if job.name and job.name.startswith(prefix):
            job.schedule_removal()


def _schedule_dgr_timeout(game: DrunkenRemGame):
    _cancel_dgr_jobs(game.user_id)
    if game.phase == "ENDED":
        return
    jq = updater.job_queue if updater else None
    if not jq:
        return
    jq.run_once(
        _dgr_turn_timeout_job,
        when=TURN_TIMEOUT_SEC,
        context={"user_id": game.user_id, "turn_token": game.turn_token},
        name=f"dgr_{game.user_id}_timeout",
    )


def _dgr_turn_timeout_job(context: CallbackContext):
    ctx = context.job.context or {}
    uid = ctx.get("user_id")
    token = ctx.get("turn_token")
    if not uid:
        return
    with DGR_LOCK:
        game = ACTIVE_DGR_GAMES.get(uid)
        if not game or game.phase == "ENDED" or game.turn_token != token:
            return
        if game.phase == "RULE_SELECT":
            _accept_rules_internal(context.bot, game, auto_note="⏰ Hết 45s — tự động chấp nhận luật!")
            return
        if game.phase == "SERVE":
            _lock_in_and_shuffle_internal(context.bot, game, auto_note="⏰ Hết 45s — tự động chốt bàn & tráo ly!")
            return
        if game.phase in ("SHUFFLE_PLAY", "PICK_CARD_GLASS", "PICK_DOUBLEFIST"):
            avail = [i for i, g in enumerate(game.glasses) if not g.broken and i != game.bot_preselected_glass]
            if avail:
                chosen = random.choice(avail)
                _resolve_drink_turn(
                    context.bot,
                    game,
                    player_glasses=[chosen],
                    extra_note="⏰ Hết 45s — tự động uống ngẫu nhiên 1 ly!",
                )


# ==============================================================================
# HIỂN THỊ 2 TIN NHẮN ẢNH CỐ ĐỊNH (ẢNH 1: BÀN CHƠI • ẢNH 2: TAY BÀI)
# ==============================================================================
def _send_or_edit_photo(
    bot,
    chat_id: int,
    msg_id: Optional[int],
    photo_source,
    caption: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    cache_key: Optional[str] = None,
) -> Optional[int]:
    if cache_key and cache_key in _STATIC_FILE_ID_CACHE:
        media_input = _STATIC_FILE_ID_CACHE[cache_key]
    else:
        media_input = photo_source

    if msg_id:
        try:
            edited = bot.edit_message_media(
                chat_id=chat_id,
                message_id=msg_id,
                media=InputMediaPhoto(media=media_input, caption=caption[:1020], parse_mode=ParseMode.HTML),
                reply_markup=reply_markup,
            )
            if cache_key and edited and getattr(edited, "photo", None):
                _STATIC_FILE_ID_CACHE[cache_key] = edited.photo[-1].file_id
            return msg_id
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return msg_id

    if isinstance(media_input, BytesIO):
        media_input.seek(0)
    sent = bot.send_photo(
        chat_id=chat_id,
        photo=media_input,
        caption=caption[:1020],
        parse_mode=ParseMode.HTML,
        reply_markup=reply_markup,
    )
    if cache_key and sent and getattr(sent, "photo", None):
        _STATIC_FILE_ID_CACHE[cache_key] = sent.photo[-1].file_id
    return sent.message_id


def _rules_banner(rule_keys: List[str]) -> str:
    if not rule_keys:
        return "Không có"
    return " + ".join(f"<b>{RULES[r]['name']}</b>" for r in rule_keys)


def _build_scene_caption_and_kb(game: DrunkenRemGame) -> Tuple[str, str, InlineKeyboardMarkup]:
    uid = game.user_id
    rules_txt = _rules_banner(game.active_rules)
    status_header = (
        f"🍷 <b>{GAME_TITLE}</b> • {game.cfg['name']}\n"
        f"• <b>Lượt {game.turn}</b> | 💰 <b>{game.coins} Xu</b> | 🃏 Thẻ cấp: <b>Lv.{game.get_card_level()}</b>\n"
        f"• 😈 <b>Rem:</b> <code>{game.bot_score}/{game.bot_max}</code> | 🧑 <b>Bạn:</b> <code>{game.player_score}/{game.player_max}</code>\n"
        f"• 📜 <b>Luật hiện tại:</b> {rules_txt}\n\n"
    )

    if game.phase == "RULE_SELECT":
        scene_key = "menu_rule_drunk" if game.is_bot_drunk else "menu_rule"
        prop_lines = "\n".join(
            f"  ⚠️ <b>{RULES[r]['name']}:</b> {RULES[r]['desc']}" for r in game.proposed_rules
        )
        cap = (
            status_header
            + f"📜 <b>ĐẾN CHU KỲ BẺ LUẬT (3 LƯỢT TIẾP THEO):</b>\n{prop_lines}\n\n"
            + f"📝 <i>{game.last_log}</i>"
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"🎲 Đổi luật ({RULE_REROLL_COST} Xu)", callback_data=f"dgr_rroll({uid})"
                    ),
                    InlineKeyboardButton("✅ Chấp nhận", callback_data=f"dgr_racc({uid})"),
                ]
            ]
        )
        return scene_key, cap, kb

    if game.phase == "SERVE":
        scene_key = "bot_drunk_idle" if game.is_bot_drunk else "bot_wait_3cups"
        if "blindfold" in game.active_rules:
            drinks_txt = "  🙈 <i>Luật Blindfold đang bật — 3 ly rượu bị che kín!</i>"
        else:
            drinks_txt = "\n".join(
                f"  • Ly {i + 1}: <b>{DRINKS[g.drink_key]['name']}</b> (<code>{game.drink_points(g):+d}</code>)"
                for i, g in enumerate(game.glasses)
            )
        reroll_cost_lbl = "Miễn phí" if game.rerolls_used < FREE_REROLLS_PER_TURN else f"{REROLL_COST} Xu"
        cap = (
            status_header
            + f"🥃 <b>3 LY RƯỢU LƯỢT NÀY:</b>\n{drinks_txt}\n\n"
            + f"📝 <i>{game.last_log}</i>"
        )
        row = [InlineKeyboardButton("🔒 Chốt & Tráo ly", callback_data=f"dgr_lock({uid})")]
        if "no_reroll" not in game.active_rules:
            row.append(InlineKeyboardButton(f"🔄 Đổi bàn ({reroll_cost_lbl})", callback_data=f"dgr_change({uid})"))
        return scene_key, cap, InlineKeyboardMarkup([row])

    scene_key = "bot_drunk_idle" if game.is_bot_drunk else "bot_wait_3cups"
    if game.phase == "PICK_CARD_GLASS" and game.pending_card_idx is not None:
        ckey = game.player_hand[game.pending_card_idx]
        cap = (
            status_header
            + f"🎯 <b>CHỌN LY ĐỂ KÍCH HOẠT THẺ: {CARDS[ckey]['name']}</b>\n"
            + f"📝 <i>{game.last_log}</i>"
        )
        btns = [
            InlineKeyboardButton(f"🥃 Ly {i + 1}", callback_data=f"dgr_cg({uid},{i})")
            for i, g in enumerate(game.glasses)
            if not g.broken
        ]
        kb = InlineKeyboardMarkup([btns, [InlineKeyboardButton("↩️ Hủy chọn thẻ", callback_data=f"dgr_cg_cancel({uid})")]])
        return scene_key, cap, kb

    if game.phase == "PICK_DOUBLEFIST":
        cap = (
            status_header
            + f"🍻 <b>DOUBLE-FIST:</b> Chọn ly thứ {'nhất' if game.doublefist_first_glass is None else 'hai'} bạn muốn uống!\n"
            + f"📝 <i>{game.last_log}</i>"
        )
        btns = [
            InlineKeyboardButton(f"🥃 Ly {i + 1}", callback_data=f"dgr_df({uid},{i})")
            for i, g in enumerate(game.glasses)
            if not g.broken and i != game.doublefist_first_glass
        ]
        return scene_key, cap, InlineKeyboardMarkup([btns])

    # SHUFFLE_PLAY
    rev_lines = []
    for i, g in enumerate(game.glasses):
        if g.broken:
            rev_lines.append(f"  • Ly {i + 1}: 💥 <i>Đã đập vỡ</i>")
        elif g.revealed:
            rev_lines.append(
                f"  • Ly {i + 1}: <b>{DRINKS[g.drink_key]['name']}</b> (<code>{game.drink_points(g):+d}</code>)"
            )
        else:
            mult_tag = f" [x{g.mult:g}]" if g.mult > 1.0 else ""
            rev_lines.append(f"  • Ly {i + 1}: ❓ Bí ẩn{mult_tag}")

    bot_pick_note = (
        f"\n🔄 <i>Luật Reverse Turn: Rem đã chọn trước <b>Ly {game.bot_preselected_glass + 1}</b>!</i>"
        if game.bot_preselected_glass is not None
        else ""
    )
    cap = (
        status_header
        + "🥃 <b>3 LY ĐÃ ĐƯỢC TRÁO — HÃY DÙNG THẺ (ẢNH DƯỚI) HOẶC CHỌN LY:</b>\n"
        + "\n".join(rev_lines)
        + bot_pick_note
        + f"\n\n📝 <i>{game.last_log}</i>"
    )
    glass_btns = [
        InlineKeyboardButton(f"🥃 Chọn Ly {i + 1}", callback_data=f"dgr_pick({uid},{i})")
        for i, g in enumerate(game.glasses)
        if not g.broken and i != game.bot_preselected_glass
    ]
    return scene_key, cap, InlineKeyboardMarkup([glass_btns])


def _refresh_scene_message(bot, game: DrunkenRemGame, override_scene: Optional[str] = None, override_cap: Optional[str] = None, override_kb: Optional[InlineKeyboardMarkup] = None):
    scene_key, cap, kb = _build_scene_caption_and_kb(game)
    if override_scene:
        scene_key = override_scene
    if override_cap is not None:
        cap = override_cap
    if override_kb is not None:
        kb = override_kb

    if scene_key in SCOREBOARD_SCENES and Image is not None:
        buf = _render_scene_with_scoreboard(
            scene_key, game.bot_score, game.bot_max, game.player_score, game.player_max
        )
        if buf is not None:
            try:
                game.scene_msg_id = _send_or_edit_photo(
                    bot, game.user_id, game.scene_msg_id, buf, cap, reply_markup=kb
                )
            finally:
                buf.close()
            return

    p = _find_asset_path(scene_key)
    if p:
        if scene_key in _STATIC_FILE_ID_CACHE:
            game.scene_msg_id = _send_or_edit_photo(
                bot, game.user_id, game.scene_msg_id, None, cap, reply_markup=kb, cache_key=scene_key
            )
        else:
            with open(p, "rb") as f:
                game.scene_msg_id = _send_or_edit_photo(
                    bot, game.user_id, game.scene_msg_id, f, cap, reply_markup=kb, cache_key=scene_key
                )
        return

    # Fallback văn bản nếu chưa upload ảnh
    if game.scene_msg_id:
        try:
            bot.edit_message_text(
                chat_id=game.user_id,
                message_id=game.scene_msg_id,
                text=cap,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            return
        except Exception:
            pass
    sent = bot.send_message(
        chat_id=game.user_id, text=cap, parse_mode=ParseMode.HTML, reply_markup=kb
    )
    game.scene_msg_id = sent.message_id


def _refresh_hand_message(bot, game: DrunkenRemGame, force: bool = False):
    uid = game.user_id
    usable_flags = [game.can_use_card(c)[0] for c in game.player_hand]
    sig = (tuple(game.player_hand), tuple(usable_flags), game.phase, game.get_card_level())

    if game.player_hand:
        lines = []
        for idx, (ck, ok) in enumerate(zip(game.player_hand, usable_flags), start=1):
            req = game.get_card_req(ck)
            mark = "✅" if ok else "🔒"
            lines.append(f"{idx}. {mark} <b>{CARDS[ck]['name']}</b> (Req: {req})")
        hand_cap = (
            f"🃏 <b>TAY BÀI CỦA BẠN ({len(game.player_hand)}/{MAX_HAND_SIZE}) — Cấp thẻ Lv.{game.get_card_level()}</b>\n"
            + "\n".join(lines)
        )
    else:
        hand_cap = f"🃏 <b>TAY BÀI CỦA BẠN (0/{MAX_HAND_SIZE})</b>\n<i>Uống rượu (trừ Water) để nhận thêm thẻ bài chiến thuật!</i>"

    btns = [
        InlineKeyboardButton(
            text=f"{'✅ ' if ok else ''}{CARDS[ck]['short']}",
            callback_data=f"dgr_card({uid},{idx})",
        )
        for idx, (ck, ok) in enumerate(zip(game.player_hand, usable_flags))
    ]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    rows.append([InlineKeyboardButton("📖 Xem chi tiết thẻ", callback_data=f"dgr_cinfo({uid})")])
    kb = InlineKeyboardMarkup(rows)

    if not force and game.hand_msg_id and game.last_hand_sig == sig:
        try:
            bot.edit_message_caption(
                chat_id=uid,
                message_id=game.hand_msg_id,
                caption=hand_cap[:1020],
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            return
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return

    buf = _render_hand_image(game.player_hand, usable_flags)
    if buf is not None:
        try:
            game.hand_msg_id = _send_or_edit_photo(
                bot, uid, game.hand_msg_id, buf, hand_cap, reply_markup=kb
            )
            game.last_hand_sig = sig
        finally:
            buf.close()
        return

    if game.hand_msg_id:
        try:
            bot.edit_message_text(
                chat_id=uid,
                message_id=game.hand_msg_id,
                text=hand_cap,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            game.last_hand_sig = sig
            return
        except Exception:
            pass
    sent = bot.send_message(chat_id=uid, text=hand_cap, parse_mode=ParseMode.HTML, reply_markup=kb)
    game.hand_msg_id = sent.message_id
    game.last_hand_sig = sig


# ==============================================================================
# XỬ LÝ CÁC PHA: CHỌN LUẬT -> CHỐT BÀN -> UỐNG & KẾT THÚC
# ==============================================================================
def _accept_rules_internal(bot, game: DrunkenRemGame, auto_note: str = ""):
    game.active_rules = list(game.proposed_rules)
    game.proposed_rules = []

    if "hangover" in game.active_rules:
        non_junk_p = [i for i, c in enumerate(game.player_hand) if c != "badbuzz"]
        if non_junk_p:
            game.player_hand[random.choice(non_junk_p)] = "badbuzz"
        non_junk_b = [i for i, c in enumerate(game.bot_hand) if c != "badbuzz"]
        if non_junk_b:
            game.bot_hand[random.choice(non_junk_b)] = "badbuzz"

    accept_scene = "bot_drunk_accept_rule" if game.is_bot_drunk else "bot_accept_rule"
    _refresh_scene_message(
        bot,
        game,
        override_scene=accept_scene,
        override_cap=f"📜 <b>ĐÃ CHỐT LUẬT MỚI:</b> {_rules_banner(game.active_rules)}\n<i>Rem mỉm cười đồng ý...</i>",
        override_kb=InlineKeyboardMarkup([]),
    )
    time.sleep(1.1)

    game.phase = "SERVE"
    game.rerolls_used = 0
    game.roll_3_glasses()
    game.last_log = auto_note or f"Đã áp dụng luật: {', '.join(RULES[r]['name'] for r in game.active_rules)}."
    game.turn_token += 1
    _schedule_dgr_timeout(game)
    _refresh_scene_message(bot, game)
    _refresh_hand_message(bot, game)


def _lock_in_and_shuffle_internal(bot, game: DrunkenRemGame, auto_note: str = ""):
    random.shuffle(game.glasses)
    game.phase = "SHUFFLE_PLAY"
    game.bot_preselected_glass = None
    if "reverse_turn" in game.active_rules:
        avail = [i for i, g in enumerate(game.glasses) if not g.broken]
        if avail:
            game.bot_preselected_glass = random.choice(avail)
    game.last_log = auto_note or "3 ly đã được tráo ngẫu nhiên! Dùng thẻ bài hoặc chọn ly để uống."
    game.turn_token += 1
    _schedule_dgr_timeout(game)
    _refresh_scene_message(bot, game)
    _refresh_hand_message(bot, game)


def _apply_drink_to_actor(
    game: DrunkenRemGame,
    is_player: bool,
    glass: Glass,
    flat_reduce: int = 0,
    ignore_defense: bool = False,
) -> Tuple[int, str]:
    pts = game.drink_points(glass)
    notes: List[str] = []

    if pts > 0 and not ("sudden_death" in game.active_rules):
        hand = game.player_hand if is_player else game.bot_hand
        if not ignore_defense and "liver" in hand:
            hand.remove("liver")
            pts = round(pts * 0.5)
            notes.append("🛡 Gan Quỷ -50%")
        if is_player and game.doping_lv3_shield > 0:
            pts = max(0, pts - game.doping_lv3_shield)
            notes.append(f"💊 Doping -{game.doping_lv3_shield}")
            game.doping_lv3_shield = 0
        if flat_reduce > 0:
            pts = max(0, pts - flat_reduce)

    if is_player:
        game.player_score = max(0, game.player_score + pts)
        if "card_theft" in game.active_rules and DRINKS[glass.drink_key]["card"] and game.bot_hand:
            stolen = game.bot_hand.pop(random.randrange(len(game.bot_hand)))
            game.add_card_to_hand(game.player_hand, stolen)
            notes.append(f"🤏 Trộm {CARDS[stolen]['short']}")
        else:
            game.add_card_to_hand(game.player_hand, DRINKS[glass.drink_key]["card"])
    else:
        game.bot_score = max(0, game.bot_score + pts)
        game.add_card_to_hand(game.bot_hand, DRINKS[glass.drink_key]["card"])

    note_str = f" ({', '.join(notes)})" if notes else ""
    return pts, note_str


def _play_end_cutscene(bot, game: DrunkenRemGame, player_won: bool, summary_html: str):
    with DGR_LOCK:
        game.phase = "ENDED"
        ACTIVE_DGR_GAMES.pop(game.user_id, None)
    _cancel_dgr_jobs(game.user_id)

    replay_kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("🔁 Chơi ván mới (/drunken)", callback_data=f"dgr_new({game.user_id})")]]
    )

    if player_won:
        _refresh_scene_message(
            bot, game, override_scene="bot_puke_1",
            override_cap="🤢 <b>Rem bắt đầu choáng váng, chống tay xuống bàn...</b>",
            override_kb=InlineKeyboardMarkup([]),
        )
        time.sleep(1.2)
        _refresh_scene_message(
            bot, game, override_scene="bot_puke_2",
            override_cap=summary_html,
            override_kb=replay_kb,
        )
    else:
        skip_kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("⏭ Bỏ qua", callback_data=f"dgr_skip({game.user_id})")]]
        )
        frames = [
            ("bot_win_1", "😈 <b>Rem mỉm cười đắc thắng...</b>"),
            ("bot_win_2", "🌀 <b>Tầm nhìn của bạn bắt đầu méo mó...</b>"),
            ("bot_win_3", "🔥 <b>Linh hồn bạn bị rút ra khỏi cơ thể...</b>"),
        ]
        for f_scene, f_txt in frames:
            if game.skip_cutscene:
                break
            _refresh_scene_message(
                bot, game, override_scene=f_scene, override_cap=f_txt, override_kb=skip_kb
            )
            time.sleep(1.3)
        _refresh_scene_message(
            bot, game, override_scene="bot_win_4",
            override_cap=summary_html,
            override_kb=replay_kb,
        )


def _resolve_drink_turn(
    bot,
    game: DrunkenRemGame,
    player_glasses: List[int],
    bot_glasses: Optional[List[int]] = None,
    player_flat_reduce: int = 0,
    bot_bonus_pts: int = 0,
    ignore_bot_defense: bool = False,
    extra_note: str = "",
):
    prev_p_score, prev_b_score = game.player_score, game.bot_score

    if bot_glasses is None:
        if game.bot_preselected_glass is not None and game.bot_preselected_glass not in player_glasses:
            bot_glasses = [game.bot_preselected_glass]
        else:
            avail = [i for i, g in enumerate(game.glasses) if not g.broken and i not in player_glasses]
            bot_glasses = [random.choice(avail)] if avail else []

    swap_note = ""
    if "glass_swap" in game.active_rules and len(player_glasses) == 1 and len(bot_glasses) == 1:
        player_glasses, bot_glasses = bot_glasses, player_glasses
        swap_note = "🔀 <b>Luật Glass Swap:</b> Hai ly đã bất ngờ bị tráo đổi trước khi uống!\n"

    # Cảnh 1: Cả hai cầm ly -> Cảnh 2: Cả hai uống
    _refresh_scene_message(
        bot, game, override_scene="both_hold",
        override_cap=f"🥂 <b>Cụng ly nào!</b>\n{swap_note}<i>Cả hai cùng nâng ly...</i>",
        override_kb=InlineKeyboardMarkup([]),
    )
    time.sleep(1.0)
    _refresh_scene_message(
        bot, game, override_scene="both_drink",
        override_cap=f"🍻 <b>Cạn ly!</b>",
        override_kb=InlineKeyboardMarkup([]),
    )
    time.sleep(1.0)

    log_parts: List[str] = []
    if extra_note:
        log_parts.append(extra_note)
    if swap_note:
        log_parts.append(swap_note.strip())

    p_total_delta = 0
    for idx in player_glasses:
        g = game.glasses[idx]
        delta, note = _apply_drink_to_actor(game, True, g, flat_reduce=player_flat_reduce)
        p_total_delta += delta
        log_parts.append(f"🧑 Bạn uống Ly {idx + 1} ({DRINKS[g.drink_key]['name']}): <b>{delta:+d}</b>{note}")

    b_total_delta = 0
    for idx in bot_glasses:
        g = game.glasses[idx]
        delta, note = _apply_drink_to_actor(game, False, g, ignore_defense=ignore_bot_defense)
        b_total_delta += delta
        log_parts.append(f"😈 Rem uống Ly {idx + 1} ({DRINKS[g.drink_key]['name']}): <b>{delta:+d}</b>{note}")

    if bot_bonus_pts > 0:
        game.bot_score += bot_bonus_pts
        b_total_delta += bot_bonus_pts
        log_parts.append(f"⚡ Hiệu ứng thẻ cộng thêm <b>+{bot_bonus_pts}</b> điểm say cho Rem!")

    bot_puked = game.bot_score >= game.bot_max
    player_puked = game.player_score >= game.player_max

    # Kiểm tra Hòa / Thắng / Thua
    if bot_puked and player_puked:
        game.player_score, game.bot_score = prev_p_score, prev_b_score
        game.last_log = "⚖️ <b>HÒA LƯỢT!</b> Cả hai cùng chạm ngưỡng say — hoàn nguyên điểm và đấu lại lượt này!"
        game.phase = "SERVE"
        game.rerolls_used = 0
        game.roll_3_glasses()
        game.turn_token += 1
        _schedule_dgr_timeout(game)
        _refresh_scene_message(bot, game)
        _refresh_hand_message(bot, game)
        return

    if bot_puked:
        is_overkill = game.bot_score >= (game.bot_max + OVERKILL_THRESHOLD)
        ok_badge = "\n💥 <b>DANH HIỆU: OVERKILL!</b> (+50% thưởng)" if is_overkill else ""
        dbl_mult = 2.0 if "double" in game.active_rules else 1.0
        reward_xp = int(150 * game.cfg["reward_mult"] * dbl_mult * (1.5 if is_overkill else 1.0))
        summary = (
            f"🏆 <b>CHIẾN THẮNG! REM ĐÃ GỤC NGÃ!</b>{ok_badge}\n\n"
            f"• Độ khó: {game.cfg['name']} (Lượt {game.turn})\n"
            f"• Điểm cuối: Rem <code>{game.bot_score}/{game.bot_max}</code> | Bạn <code>{game.player_score}/{game.player_max}</code>\n"
            f"• Điểm thưởng: <b>+{reward_xp} Điểm</b>\n\n"
            + "\n".join(log_parts)
        )
        _play_end_cutscene(bot, game, player_won=True, summary_html=summary)
        return

    if player_puked:
        summary = (
            f"💀 <b>THẤT BẠI! BẠN ĐÃ GỤC NGÃ TRƯỚC REM!</b>\n\n"
            f"• Độ khó: {game.cfg['name']} (Lượt {game.turn})\n"
            f"• Điểm cuối: Rem <code>{game.bot_score}/{game.bot_max}</code> | Bạn <code>{game.player_score}/{game.player_max}</code>\n\n"
            + "\n".join(log_parts)
        )
        _play_end_cutscene(bot, game, player_won=False, summary_html=summary)
        return

    # Phản ứng của Rem sau khi uống
    if b_total_delta >= game.scale_val(30):
        react_scene = "bot_drunk_drink_strong" if game.is_bot_drunk else "bot_drink_strong"
    else:
        react_scene = "bot_drink_light"
    _refresh_scene_message(
        bot, game, override_scene=react_scene,
        override_cap="\n".join(log_parts),
        override_kb=InlineKeyboardMarkup([]),
    )
    time.sleep(1.3)

    # Sang lượt tiếp theo + cấp Xu mỗi lượt
    game.turn += 1
    game.coins += game.cfg["turn_coins"]
    game.rerolls_used = 0
    game.bot_preselected_glass = None
    game.pending_card_idx = None
    game.doublefist_first_glass = None
    game.last_log = f"Sang lượt {game.turn} (+{game.cfg['turn_coins']} Xu). " + (log_parts[-1] if log_parts else "")

    if game.turn >= 4 and (game.turn - 1) % RULE_CHANGE_INTERVAL == 0:
        game.phase = "RULE_SELECT"
        game.roll_rules()
    else:
        game.phase = "SERVE"
        game.roll_3_glasses()

    game.turn_token += 1
    _schedule_dgr_timeout(game)
    _refresh_scene_message(bot, game)
    _refresh_hand_message(bot, game)


# ==============================================================================
# CÁC LỆNH: /drunken, /huydrunken, /luatdrunken
# ==============================================================================
def _send_difficulty_menu(bot, user_id: int):
    cap = (
        f"🍷 <b>{GAME_TITLE}</b>\n\n"
        f"Đấu rượu sinh tồn 1v1 với <b>Rem</b>! Hãy chọn mức độ khó bên dưới:\n"
        f"• 🟢 <b>Dễ:</b> Rem 40–60 | Bạn 28–36 | 100 Xu (+25/lượt)\n"
        f"• 🟡 <b>Trung bình:</b> Rem 90–140 | Bạn 36–44 | 120 Xu (+30/lượt)\n"
        f"• 🟠 <b>Khó:</b> Rem 200–320 | Bạn 44–52 | 150 Xu (+35/lượt)\n"
        f"• 🔴 <b>Địa ngục:</b> Rem 450–700 | Bạn 52–60 | 180 Xu (+40/lượt)\n"
        f"• ⚪ <b>Thiên đàng:</b> Rem 999 | Bạn 64 | 200 Xu (+50/lượt)"
    )
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🟢 Dễ", callback_data=f"dgr_diff({user_id},de)"),
                InlineKeyboardButton("🟡 Trung bình", callback_data=f"dgr_diff({user_id},trung_binh)"),
            ],
            [
                InlineKeyboardButton("🟠 Khó", callback_data=f"dgr_diff({user_id},kho)"),
                InlineKeyboardButton("🔴 Địa ngục", callback_data=f"dgr_diff({user_id},dia_nguc)"),
            ],
            [
                InlineKeyboardButton("⚪ Thiên đàng (999)", callback_data=f"dgr_diff({user_id},thien_dang)"),
            ],
        ]
    )
    p = _find_asset_path("menu_lobby")
    if p:
        if "menu_lobby" in _STATIC_FILE_ID_CACHE:
            _send_or_edit_photo(bot, user_id, None, None, cap, reply_markup=kb, cache_key="menu_lobby")
        else:
            with open(p, "rb") as f:
                _send_or_edit_photo(bot, user_id, None, f, cap, reply_markup=kb, cache_key="menu_lobby")
    else:
        bot.send_message(chat_id=user_id, text=cap, parse_mode=ParseMode.HTML, reply_markup=kb)


def drunken_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message or user.is_bot:
        return
    if chat.type != "private":
        message.reply_text(
            f"{GAME_PREFIX} Trò chơi <b>{GAME_TITLE}</b> chỉ chơi trong <b>tin nhắn riêng (PM)</b> với bot!",
            parse_mode=ParseMode.HTML,
        )
        return
    with DGR_LOCK:
        if user.id in ACTIVE_DGR_GAMES:
            message.reply_text(
                f"{GAME_PREFIX} Bạn đang có một ván đang diễn ra! Dùng <code>/huydrunken</code> nếu muốn hủy ván cũ.",
                parse_mode=ParseMode.HTML,
            )
            return
    _send_difficulty_menu(context.bot, user.id)


def huydrunken_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message:
        return
    if chat.type != "private":
        message.reply_text(f"{GAME_PREFIX} Lệnh /huydrunken chỉ dùng trong PM với bot!")
        return
    with DGR_LOCK:
        game = ACTIVE_DGR_GAMES.pop(user.id, None)
    _cancel_dgr_jobs(user.id)
    if not game:
        message.reply_text(f"{GAME_PREFIX} Bạn hiện không có ván nào đang chạy.")
        return
    message.reply_text(f"{GAME_PREFIX} 🛑 Đã hủy ván <b>{GAME_TITLE}</b> hiện tại.", parse_mode=ParseMode.HTML)


def luatdrunken_command(update: Update, context: CallbackContext):
    message = update.effective_message
    if not message:
        return
    text = (
        f"🍷 <b>LUẬT CHƠI — {GAME_TITLE}</b>\n\n"
        f"• <b>Mục tiêu:</b> Chuốc cho <b>Rem</b> đạt hoặc vượt ngưỡng điểm say tối đa trước khi bạn gục ngã.\n"
        f"• <b>Vòng lặp mỗi lượt:</b> Lên 3 ly (Chốt / Đổi bàn) ➔ Tráo ly ➔ Dùng thẻ bài ➔ Chọn ly ➔ Cụng ly.\n"
        f"• <b>11 Đồ uống:</b> Từ Water (-5) đến Hellspirytus (+96), co giãn theo độ khó. Uống rượu (trừ Water) nhận 1 thẻ bài (tối đa 5 lá).\n"
        f"• <b>Thẻ bài tự nâng cấp:</b> Càng say, thẻ càng mạnh (Lv.1 ➔ Lv.2 ➔ Lv.3). Thẻ tag <code>[END]</code> kết thúc pha dùng thẻ ngay.\n"
        f"• <b>15 Luật Bẻ Luật:</b> Kích hoạt mỗi 3 lượt (lượt 4, 7, 10...); từ lượt 10 áp dụng <b>2 luật cùng lúc</b>.\n"
        f"• <b>Xu:</b> Cấp sẵn đầu ván theo độ khó + cộng thêm mỗi lượt (Đổi bàn lần 2: 50 Xu • Đổi luật: 100 Xu).\n"
        f"• <b>Overkill:</b> Đẩy Rem vượt ngưỡng tối đa <b>+10 điểm</b> trở lên nhận thêm thưởng.\n\n"
        f"📌 <b>Lệnh (chơi trong PM):</b> <code>/drunken</code> • <code>/huydrunken</code> • <code>/luatdrunken</code>"
    )
    message.reply_text(text, parse_mode=ParseMode.HTML)


# ==============================================================================
# XỬ LÝ CALLBACK BUTTONS
# ==============================================================================
def dgr_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    user = update.effective_user
    data = query.data or ""
    bot = context.bot

    # 1. Chọn độ khó để bắt đầu ván mới
    m_diff = re.match(r"^dgr_diff\((\d+),([a-z_]+)\)$", data)
    if m_diff:
        uid, diff_key = int(m_diff.group(1)), m_diff.group(2)
        if user.id != uid or diff_key not in DIFFICULTIES:
            query.answer("Thao tác không hợp lệ!", show_alert=True)
            return
        with DGR_LOCK:
            if uid in ACTIVE_DGR_GAMES:
                query.answer("Bạn đang có ván đang chạy!", show_alert=True)
                return
            game = DrunkenRemGame(uid, user.full_name or user.first_name or "Player", diff_key)
            game.roll_3_glasses()
            ACTIVE_DGR_GAMES[uid] = game
        query.answer(f"Bắt đầu mức {DIFFICULTIES[diff_key]['name']}!")
        try:
            query.message.delete()
        except Exception:
            pass
        _schedule_dgr_timeout(game)
        _refresh_scene_message(bot, game)
        _refresh_hand_message(bot, game, force=True)
        return

    # 2. Chơi ván mới từ màn hình kết thúc
    m_new = re.match(r"^dgr_new\((\d+)\)$", data)
    if m_new:
        uid = int(m_new.group(1))
        if user.id != uid:
            return
        query.answer("Mở menu chọn độ khó!")
        _send_difficulty_menu(bot, uid)
        return

    # 3. Bỏ qua cutscene 4 ảnh Rem thắng
    m_skip = re.match(r"^dgr_skip\((\d+)\)$", data)
    if m_skip:
        uid = int(m_skip.group(1))
        if user.id != uid:
            return
        with DGR_LOCK:
            game = ACTIVE_DGR_GAMES.get(uid)
            if game:
                game.skip_cutscene = True
        query.answer("Đã bỏ qua hoạt ảnh!")
        return

    with DGR_LOCK:
        game = ACTIVE_DGR_GAMES.get(user.id)
        if not game or game.phase == "ENDED":
            query.answer("Ván đấu đã kết thúc! Gõ /drunken để chơi ván mới.", show_alert=True)
            return

    # 4. Đổi luật / Chấp nhận luật
    if re.match(r"^dgr_rroll\(\d+\)$", data):
        with DGR_LOCK:
            if game.phase != "RULE_SELECT":
                query.answer("Không phải pha chọn luật!", show_alert=True)
                return
            if game.coins < RULE_REROLL_COST:
                query.answer(f"Không đủ {RULE_REROLL_COST} Xu để đổi luật!", show_alert=True)
                return
            game.coins -= RULE_REROLL_COST
            game.roll_rules()
            game.last_log = f"🎲 Đã chi {RULE_REROLL_COST} Xu đổi sang bộ luật mới!"
        query.answer("Đã đổi luật!")
        _refresh_scene_message(bot, game)
        return

    if re.match(r"^dgr_racc\(\d+\)$", data):
        with DGR_LOCK:
            if game.phase != "RULE_SELECT":
                query.answer("Không phải pha chọn luật!", show_alert=True)
                return
        query.answer("Đã chấp nhận luật!")
        _accept_rules_internal(bot, game)
        return

    # 5. Đổi bàn / Chốt bàn
    if re.match(r"^dgr_change\(\d+\)$", data):
        with DGR_LOCK:
            if game.phase != "SERVE":
                query.answer("Không thể đổi bàn lúc này!", show_alert=True)
                return
            if "no_reroll" in game.active_rules:
                query.answer("Luật No Reroll đang khóa nút Đổi bàn!", show_alert=True)
                return
            if game.rerolls_used >= FREE_REROLLS_PER_TURN:
                if game.coins < REROLL_COST:
                    query.answer(f"Không đủ {REROLL_COST} Xu để đổi bàn!", show_alert=True)
                    return
                game.coins -= REROLL_COST
                cost_msg = f"(-{REROLL_COST} Xu)"
            else:
                cost_msg = "(Miễn phí)"
            game.rerolls_used += 1
            game.roll_3_glasses()
            game.last_log = f"🔄 Đã đổi bàn 3 ly mới {cost_msg}!"
        query.answer("Đã đổi bàn!")
        _refresh_scene_message(bot, game)
        return

    if re.match(r"^dgr_lock\(\d+\)$", data):
        with DGR_LOCK:
            if game.phase != "SERVE":
                query.answer("Bàn đã được chốt!", show_alert=True)
                return
        query.answer("Đã chốt & tráo 3 ly!")
        _lock_in_and_shuffle_internal(bot, game)
        return

    # 6. Xem chi tiết thẻ bằng popup show_alert
    if re.match(r"^dgr_cinfo\(\d+\)$", data):
        if not game.player_hand:
            query.answer("Bạn chưa có thẻ bài nào trên tay.", show_alert=True)
            return
        popup = "\n".join(f"• {CARDS[c]['name']}: {CARDS[c]['desc']}" for c in game.player_hand)
        query.answer(popup[:195], show_alert=True)
        return

    # 7. Kích hoạt thẻ bài trên tay
    m_card = re.match(r"^dgr_card\((\d+),(\d+)\)$", data)
    if m_card:
        c_idx = int(m_card.group(2))
        with DGR_LOCK:
            if c_idx < 0 or c_idx >= len(game.player_hand):
                query.answer("Thẻ không tồn tại!", show_alert=True)
                return
            ckey = game.player_hand[c_idx]
            ok, reason = game.can_use_card(ckey)
            if not ok:
                query.answer(reason, show_alert=True)
                return

            lv = game.get_card_level()
            if CARDS[ckey]["needs_glass"]:
                game.phase = "PICK_CARD_GLASS"
                game.pending_card_idx = c_idx
                game.last_log = f"Chọn 1 ly trên bàn để kích hoạt {CARDS[ckey]['name']} (Lv.{lv})."
                query.answer("Hãy chọn ly ở ảnh phía trên!")
                _refresh_scene_message(bot, game)
                return

            # Xử lý thẻ không cần chọn ly
            game.player_hand.pop(c_idx)
            if "taxation" in game.active_rules:
                game.player_score += 3

            if ckey == "check":
                avail = [i for i, g in enumerate(game.glasses) if not g.broken]
                n_peek = min(len(avail), lv)
                picked = random.sample(avail, n_peek)
                peek_lines = []
                for gi in picked:
                    game.glasses[gi].revealed = True
                    g = game.glasses[gi]
                    peek_lines.append(f"Ly {gi + 1}: {DRINKS[g.drink_key]['name']} ({game.drink_points(g):+d})")
                game.last_log = f"👁 Đã dùng Check Lv.{lv} soi {n_peek} ly!"
                query.answer("👁 KẾT QUẢ SOI LY:\n" + "\n".join(peek_lines), show_alert=True)
            elif ckey == "reset":
                n_swap = len(game.player_hand) if lv == 3 else min(len(game.player_hand), lv)
                for si in random.sample(range(len(game.player_hand)), n_swap):
                    game.player_hand[si] = random.choice(MAIN_CARD_KEYS)
                game.last_log = f"🔄 Resetting Shot Lv.{lv}: Đã đổi {n_swap} lá bài mới!"
                query.answer("Đã đổi bài!")
            elif ckey == "cooloff":
                if "sudden_death" in game.active_rules:
                    game.last_log = "❄️ Cool Off bị vô hiệu hóa do luật Sudden Death!"
                else:
                    dec = {1: 10, 2: 18, 3: 25}[lv]
                    game.player_score = max(0, game.player_score - dec)
                    game.player_max_base = max(12, game.player_max_base - 5)
                    game.last_log = f"❄️ Cool Off Lv.{lv}: Giảm -{dec} điểm say (giới hạn tối đa -5)!"
                query.answer("Đã dùng Cool Off!")
            elif ckey == "doping":
                if lv == 3:
                    game.doping_lv3_shield = 15
                    game.last_log = "💊 Doping Lv.3: Tự giảm -15 điểm say cho ly sắp uống lượt này!"
                else:
                    for _ in range(lv):
                        game.add_card_to_hand(game.player_hand, "liver")
                    game.last_log = f"💊 Doping Lv.{lv}: Đã tạo {lv} lá Demon's Liver vào tay!"
                query.answer("Đã dùng Doping!")
            elif ckey == "doublefist":
                game.phase = "PICK_DOUBLEFIST"
                game.doublefist_first_glass = None
                game.last_log = f"🍻 Double-Fist Lv.{lv}: Hãy chọn lần lượt 2 ly để uống!"
                query.answer("Chọn 2 ly trên bàn!")
                _refresh_scene_message(bot, game)
                _refresh_hand_message(bot, game)
                return
            elif ckey == "pukeykiss":
                game.pukey_kiss_used = True
                transfer = game.player_score if lv == 3 else min(game.player_score, 15 if lv == 1 else 30)
                game.player_score -= transfer
                game.bot_score += transfer
                game.last_log = f"💋 Pukey Kiss Lv.{lv}: Đã chuyển {transfer} điểm say sang cho Rem!"
                query.answer(f"Đã chuyển {transfer} điểm say sang Rem!")
                if game.bot_score >= game.bot_max:
                    _resolve_drink_turn(bot, game, player_glasses=[], bot_glasses=[], extra_note=game.last_log)
                    return

        _refresh_scene_message(bot, game)
        _refresh_hand_message(bot, game)
        return

    # 8. Hủy chọn ly cho thẻ
    if re.match(r"^dgr_cg_cancel\(\d+\)$", data):
        with DGR_LOCK:
            game.phase = "SHUFFLE_PLAY"
            game.pending_card_idx = None
            game.last_log = "Đã hủy chọn thẻ."
        query.answer("Đã hủy!")
        _refresh_scene_message(bot, game)
        return

    # 9. Chọn ly mục tiêu cho thẻ (Breakthrough, Blessing, Bell, Heaven or Hell)
    m_cg = re.match(r"^dgr_cg\((\d+),(\d+)\)$", data)
    if m_cg:
        gi = int(m_cg.group(2))
        with DGR_LOCK:
            if game.phase != "PICK_CARD_GLASS" or game.pending_card_idx is None:
                query.answer("Không có thẻ đang chờ!", show_alert=True)
                return
            c_idx = game.pending_card_idx
            ckey = game.player_hand.pop(c_idx)
            game.pending_card_idx = None
            game.phase = "SHUFFLE_PLAY"
            lv = game.get_card_level()
            if "taxation" in game.active_rules:
                game.player_score += 3

            if ckey == "blessing":
                mult = {1: 1.5, 2: 2.0, 3: 3.0}[lv]
                game.glasses[gi].mult *= mult
                game.last_log = f"😈 Demon's Blessing Lv.{lv}: Nhân điểm Ly {gi + 1} lên x{mult:g}!"
                query.answer(f"Ly {gi + 1} đã được nhân x{mult:g}!")
                _refresh_scene_message(bot, game)
                _refresh_hand_message(bot, game)
                return

            if ckey == "heavenhell":
                prob_hell = 0.65 if lv >= 2 else 0.50
                is_hell = random.random() < prob_hell
                game.glasses[gi].drink_key = "hellspirytus" if is_hell else "water"
                if lv == 3:
                    game.glasses[gi].revealed = True
                    res_txt = "🔥 Hellspirytus" if is_hell else "💧 Water"
                    query.answer(f"🪙 Kết quả Ly {gi + 1}: {res_txt}!", show_alert=True)
                else:
                    query.answer("🪙 Đã tung xu biến đổi ly!")
                game.last_log = f"🪙 Heaven or Hell Lv.{lv} đã biến đổi Ly {gi + 1}!"
                _refresh_scene_message(bot, game)
                _refresh_hand_message(bot, game)
                return

            if ckey == "breakthrough":
                game.glasses[gi].broken = True
                bonus_bot = 5 if lv >= 2 else 0
                if lv == 3:
                    others = [i for i, g in enumerate(game.glasses) if not g.broken]
                    if len(others) >= 2:
                        game.glasses[others[0]].broken = True
                rem_glasses = [i for i, g in enumerate(game.glasses) if not g.broken]
                bot_pick = [rem_glasses[0]] if rem_glasses else []
                query.answer("👊 Đã đập vỡ ly!")
                _resolve_drink_turn(
                    bot, game,
                    player_glasses=[],
                    bot_glasses=bot_pick,
                    bot_bonus_pts=bonus_bot,
                    extra_note=f"👊 Breakthrough Lv.{lv}: Bạn đập vỡ Ly {gi + 1} và không phải uống!",
                )
                return

            if ckey == "bell":
                bot_pick = [i for i, g in enumerate(game.glasses) if not g.broken and i != gi]
                bonus_bot = 15 if lv >= 2 else 0
                query.answer("🔔 Đã ép Rem uống 2 ly còn lại!")
                _resolve_drink_turn(
                    bot, game,
                    player_glasses=[gi],
                    bot_glasses=bot_pick,
                    bot_bonus_pts=bonus_bot,
                    ignore_bot_defense=(lv == 3),
                    extra_note=f"🔔 Bell of Confusion Lv.{lv}: Ép Rem uống cả 2 ly còn lại!",
                )
                return

    # 10. Chọn 2 ly cho Double-Fist
    m_df = re.match(r"^dgr_df\((\d+),(\d+)\)$", data)
    if m_df:
        gi = int(m_df.group(2))
        with DGR_LOCK:
            if game.phase != "PICK_DOUBLEFIST":
                return
            if game.doublefist_first_glass is None:
                game.doublefist_first_glass = gi
                query.answer(f"Đã chọn Ly {gi + 1}, chọn tiếp ly thứ 2!")
                _refresh_scene_message(bot, game)
                return
            g1 = game.doublefist_first_glass
            game.doublefist_first_glass = None
            lv = game.get_card_level()
            flat_red = {1: 0, 2: 10, 3: 20}[lv]
        query.answer("🍻 Chơi lớn uống 2 ly!")
        _resolve_drink_turn(
            bot, game,
            player_glasses=[g1, gi],
            player_flat_reduce=flat_red,
            extra_note=f"🍻 Double-Fist Lv.{lv}: Bạn tự uống 2 ly (giảm -{flat_red} tổng điểm)!",
        )
        return

    # 11. Chọn ly uống bình thường
    m_pick = re.match(r"^dgr_pick\((\d+),(\d+)\)$", data)
    if m_pick:
        gi = int(m_pick.group(2))
        with DGR_LOCK:
            if game.phase != "SHUFFLE_PLAY":
                query.answer("Chưa tới pha chọn ly!", show_alert=True)
                return
            if gi < 0 or gi >= len(game.glasses) or game.glasses[gi].broken or gi == game.bot_preselected_glass:
                query.answer("Ly này không thể chọn!", show_alert=True)
                return
        query.answer(f"Bạn đã chọn Ly {gi + 1}!")
        _resolve_drink_turn(bot, game, player_glasses=[gi])
        return


# ==============================================================================
# KHAI BÁO MODULE & HANDLERS
# ==============================================================================
__is_game__ = True
__mod_name__ = "Drunken Rem"

__help__ = f"""
*Trò chơi đấu rượu sinh tồn PvE — {GAME_TITLE} (Chơi trong PM với bot):*

 ❍ /drunken*:* Mở menu chọn 5 mức độ khó và bắt đầu đấu rượu với Rem.
 ❍ /huydrunken*:* Hủy ván đấu hiện tại trong PM.
 ❍ /luatdrunken*:* Xem tóm tắt luật chơi, thẻ bài và 15 luật bẻ luật.
"""

DRUNKEN_HANDLER = CommandHandler("drunken", drunken_command, run_async=True)
HUYDRUNKEN_HANDLER = CommandHandler("huydrunken", huydrunken_command, run_async=True)
LUATDRUNKEN_HANDLER = CommandHandler("luatdrunken", luatdrunken_command, run_async=True)
DGR_CALLBACK_HANDLER = CallbackQueryHandler(dgr_callback, pattern=r"^dgr_", run_async=True)

dispatcher.add_handler(DRUNKEN_HANDLER)
dispatcher.add_handler(HUYDRUNKEN_HANDLER)
dispatcher.add_handler(LUATDRUNKEN_HANDLER)
dispatcher.add_handler(DGR_CALLBACK_HANDLER)

__handlers__ = [
    DRUNKEN_HANDLER,
    HUYDRUNKEN_HANDLER,
    LUATDRUNKEN_HANDLER,
    DGR_CALLBACK_HANDLER,
]
