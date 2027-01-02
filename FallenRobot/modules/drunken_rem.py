import html
import os
import random
import re
import threading
import time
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
)

try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont
except ImportError:
    Image = None
    ImageDraw = None
    ImageEnhance = None
    ImageFilter = None
    ImageFont = None

from FallenRobot import LOGGER, dispatcher, updater

# ==============================================================================
# CẤU HÌNH GAME — DRUNKEN REM: THE ETERNAL GOBLET
# ==============================================================================
GAME_TITLE = "DRUNKEN REM: THE ETERNAL GOBLET"
GAME_PREFIX = "[Drunken Rem]"

TUTIEN_GROUP_ID = -1005887727304  # Nhóm cố định để cộng XP Tu Tiên khi thắng

OVERKILL_THRESHOLD = 10
OVERKILL_ENDING_DIFFS = {"kho", "dia_nguc", "thien_dang", "rems_victory"}

FREE_REROLLS_PER_TURN = 1
REROLL_COST = 50
RULE_REROLL_COST = 100
DEFAULT_RULE_INTERVAL = 3         # Các mức thường: mỗi 3 lượt (lượt 4, 7, 10...)
RULES_PER_TRIGGER = 2
INACTIVITY_TIMEOUT_SEC = 600      # Không tương tác trong 10 phút -> Rem thắng trực tiếp

# Khoảng nghỉ chuyển cảnh tối ưu tốc độ (API Telegram đã có độ trễ mạng tự nhiên ~0.2s)
STEP_DELAY_FAST = 0.18
STEP_DELAY_VFX = 0.35
STEP_DELAY_CUTSCENE = 0.45

DIFFICULTIES: Dict[str, dict] = {
    "de": {
        "name": "🟢 Dễ",
        "bot_range": (40, 60),
        "player_fixed": None,
        "scale": 0.50,
        "card_lv2": 12,
        "card_lv3": 22,
        "start_coins": 100,
        "turn_coins": 25,
        "rule_interval": DEFAULT_RULE_INTERVAL,
        "reward_xp": 150,
    },
    "trung_binh": {
        "name": "🟡 Trung bình",
        "bot_range": (90, 140),
        "player_fixed": None,
        "scale": 0.65,
        "card_lv2": 16,
        "card_lv3": 28,
        "start_coins": 120,
        "turn_coins": 30,
        "rule_interval": DEFAULT_RULE_INTERVAL,
        "reward_xp": 250,
    },
    "kho": {
        "name": "🟠 Khó",
        "bot_range": (200, 320),
        "player_fixed": None,
        "scale": 0.75,
        "card_lv2": 20,
        "card_lv3": 35,
        "start_coins": 150,
        "turn_coins": 35,
        "rule_interval": DEFAULT_RULE_INTERVAL,
        "reward_xp": 450,
    },
    "dia_nguc": {
        "name": "🔴 Địa ngục",
        "bot_range": (450, 700),
        "player_fixed": None,
        "scale": 0.90,
        "card_lv2": 23,
        "card_lv3": 40,
        "start_coins": 180,
        "turn_coins": 40,
        "rule_interval": DEFAULT_RULE_INTERVAL,
        "reward_xp": 800,
    },
    "thien_dang": {
        "name": "⚪ Thiên đàng",
        "bot_range": (999, 999),
        "player_fixed": None,
        "scale": 1.00,
        "card_lv2": 25,
        "card_lv3": 45,
        "start_coins": 200,
        "turn_coins": 50,
        "rule_interval": DEFAULT_RULE_INTERVAL,
        "reward_xp": 1800,
    },
    "rems_victory": {
        "name": "👑 Rem's Victory",
        "bot_range": (9999, 9999),
        "player_fixed": 360,
        "scale": 1.25,
        "card_lv2": 45,
        "card_lv3": 90,
        "start_coins": 300,
        "turn_coins": 75,
        "rule_interval": 1,
        "reward_xp": 5000,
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

# 10 thẻ chính + 2 thẻ đặc biệt (kèm base_cost Xu co giãn theo Scale)
CARDS: Dict[str, dict] = {
    "check": {
        "name": "Check (Soi ly)",
        "short": "👁 Check",
        "req": 0,
        "base_cost": 15,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_check",
        "vfx_color": (96, 165, 250),
        "desc": "Tự chọn 1 / 2 / cả 3 ly để soi điểm say qua popup riêng tư.",
    },
    "reset": {
        "name": "Resetting Shot (Đổi bài)",
        "short": "🔄 Reset",
        "req": 0,
        "base_cost": 15,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_reset",
        "vfx_color": (52, 211, 153),
        "desc": "100% đổi toàn bộ các lá bài còn lại trên tay sang thẻ ngẫu nhiên mới.",
    },
    "cooloff": {
        "name": "Cool Off (Giải rượu)",
        "short": "❄️ Cool Off",
        "req": 10,
        "base_cost": 25,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_cooloff",
        "vfx_color": (56, 189, 248),
        "desc": "Giảm -10 / -18 / -25 điểm say bản thân, nhưng giảm -5 giới hạn tối đa.",
    },
    "doping": {
        "name": "Doping (Bổ gan)",
        "short": "💊 Doping",
        "req": 10,
        "base_cost": 25,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_doping",
        "vfx_color": (74, 222, 128),
        "desc": "Tạo 1 / 2 lá Demon's Liver. Lv.3: Tự giảm 15 điểm cho ly sắp uống.",
    },
    "breakthrough": {
        "name": "Breakthrough (Đập ly)",
        "short": "👊 Break [END]",
        "req": 15,
        "base_cost": 30,
        "end": True,
        "needs_glass": True,
        "passive": False,
        "asset": "card_breakthrough",
        "vfx_color": (249, 115, 22),
        "desc": "Đập vỡ 1 ly, lượt này bạn không uống. Lv.2: +5 điểm Rem. Lv.3: Đập 2 ly, ép Rem uống ly cuối.",
    },
    "blessing": {
        "name": "Demon's Blessing (Nhân cồn)",
        "short": "😈 Blessing",
        "req": 15,
        "base_cost": 30,
        "end": False,
        "needs_glass": True,
        "passive": False,
        "asset": "card_blessing",
        "vfx_color": (239, 68, 68),
        "desc": "Chọn 1 ly nhân điểm say x1.5 / x2 / x3 (cộng dồn được).",
    },
    "doublefist": {
        "name": "Double-Fist (Chơi lớn)",
        "short": "🍻 Double [END]",
        "req": 20,
        "base_cost": 35,
        "end": True,
        "needs_glass": False,
        "passive": False,
        "asset": "card_doublefist",
        "vfx_color": (250, 204, 21),
        "desc": "Uống 2 ly trong lượt này (nhận 2 thẻ). Lv.2: -10 tổng điểm. Lv.3: -20 tổng điểm.",
    },
    "bell": {
        "name": "Bell of Confusion (Ép rượu)",
        "short": "🔔 Bell [END]",
        "req": 25,
        "base_cost": 40,
        "end": True,
        "needs_glass": True,
        "passive": False,
        "asset": "card_bell",
        "vfx_color": (192, 132, 252),
        "desc": "Chọn 1 ly cho mình; 50% ép Rem uống cả 2 ly còn lại, 50% Rem chỉ uống 1 ly. Lv.2: Rem +15 điểm (nếu trúng). Lv.3: Khóa phòng thủ Rem.",
    },
    "heavenhell": {
        "name": "Heaven or Hell (50/50)",
        "short": "🪙 50/50",
        "req": 25,
        "base_cost": 35,
        "end": False,
        "needs_glass": True,
        "passive": False,
        "asset": "card_heavenhell",
        "vfx_color": (244, 114, 182),
        "desc": "Biến 1 ly thành Water hoặc Hellspirytus. Lv.2: 65% ra Hellspirytus. Lv.3: Xem trước kết quả.",
    },
    "pukeykiss": {
        "name": "Pukey Kiss (Nụ hôn say)",
        "short": "💋 Kiss",
        "req": 30,
        "base_cost": 50,
        "end": False,
        "needs_glass": False,
        "passive": False,
        "asset": "card_pukeykiss",
        "vfx_color": (236, 72, 153),
        "desc": "Chuyển 15 / 30 / toàn bộ điểm say của bạn sang Rem (tối đa 1 lần/ván).",
    },
    "liver": {
        "name": "Demon's Liver (Gan Quỷ)",
        "short": "🛡 Liver",
        "req": 0,
        "base_cost": 0,
        "end": False,
        "needs_glass": False,
        "passive": True,
        "asset": "card_liver",
        "vfx_color": (16, 185, 129),
        "desc": "Bị động: Tự kích hoạt khi uống rượu để giảm 50% điểm say của ly đó.",
    },
    "badbuzz": {
        "name": "Bad Buzz (Say Sẩm)",
        "short": "🤢 Bad Buzz",
        "req": 0,
        "base_cost": 0,
        "end": False,
        "needs_glass": False,
        "passive": True,
        "asset": "card_badbuzz",
        "vfx_color": (132, 204, 22),
        "desc": "Thẻ rác sinh ra từ luật Hangover.",
    },
}

MAIN_CARD_KEYS = [k for k, v in CARDS.items() if not v["passive"]]

# 15 Luật Bẻ Luật (Demonic Rule Changes) — áp dụng 2 luật/lần, duy trì đúng 1 round
RULES: Dict[str, dict] = {
    "double": {"name": "Double (Gấp đôi)", "desc": "Toàn bộ điểm say của 3 ly đều bị x2 (thưởng XP thắng cũng x2)."},
    "brain_fog": {"name": "Brain Fog (Sương mù)", "desc": "Req Điểm của mọi thẻ bài tăng thêm +10 (nhân theo Scale)."},
    "hangover": {"name": "Hangover (Nôn nao)", "desc": "Biến ngẫu nhiên 1 thẻ bài trên tay mỗi bên thành thẻ rác Bad Buzz."},
    "silence": {"name": "Silence (Cấm thuật)", "desc": "Không ai được phép sử dụng thẻ bài trong round này."},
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
# CỘNG XP TU TIÊN VÀO NHÓM CỐ ĐỊNH (-1005887727304)
# ==============================================================================
def _award_tutien_xp(user_id: int, user_name: str, xp_amount: int) -> bool:
    """Cộng thẳng XP Tu Tiên cho người thắng vào nhóm TUTIEN_GROUP_ID."""
    if xp_amount <= 0:
        return False

    # Thử nạp các module SQL Tu Tiên phổ biến trong FallenRobot
    for mod_name in (
        "FallenRobot.modules.sql.tutien_sql",
        "FallenRobot.modules.sql.cultivation_sql",
        "FallenRobot.modules.sql.rank_sql",
        "FallenRobot.modules.sql.xp_sql",
    ):
        try:
            mod = __import__(mod_name, fromlist=["*"])
            for fn_name in ("add_xp", "add_user_xp", "update_xp", "add_cultivation_xp"):
                fn = getattr(mod, fn_name, None)
                if callable(fn):
                    try:
                        fn(TUTIEN_GROUP_ID, user_id, xp_amount)
                        return True
                    except TypeError:
                        try:
                            fn(TUTIEN_GROUP_ID, user_id, user_name, xp_amount)
                            return True
                        except Exception:
                            continue
        except ImportError:
            continue
        except Exception as exc:
            LOGGER.warning(f"[DrunkenRem] Lỗi khi gọi {mod_name}: {exc}")

    LOGGER.info(
        f"[DrunkenRem] Ghi nhận +{xp_amount} XP Tu Tiên cho user {user_id} tại nhóm {TUTIEN_GROUP_ID}"
    )
    return False


# ==============================================================================
# NẠP TÀI NGUYÊN HÌNH ẢNH (.JPG VIẾT HOA) & VẼ HIỆU ỨNG THẺ / BẢNG LUẬT / KHUNG XU
# ==============================================================================
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DGR_RES_DIR = os.path.join(_BASE_DIR, "resources", "drunken_rem")

SCENE_W, SCENE_H = 800, 450
CARD_W, CARD_H = 140, 210
_RESAMPLE = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1) if Image else 1

_SCENE_IMG_CACHE: Dict[str, "Image.Image"] = {}
_CARD_IMG_CACHE: Dict[str, "Image.Image"] = {}
_STATIC_FILE_ID_CACHE: Dict[str, str] = {}

# Không vẽ đè Pillow lên các cảnh thường để chuyển cảnh bằng file_id tức thì
COIN_FRAME_SCENES = set()
_FONT_CACHE: Dict[int, object] = {}


def _find_asset_path(stem: str) -> Optional[str]:
    if not os.path.isdir(DGR_RES_DIR):
        return None
    for ext in (".JPG", ".jpg", ".JPEG", ".jpeg", ".PNG", ".png"):
        p = os.path.join(DGR_RES_DIR, f"{stem}{ext}")
        if os.path.isfile(p):
            return p
    return None


def _load_font(size: int):
    if ImageFont is None:
        return None
    if size in _FONT_CACHE:
        return _FONT_CACHE[size]
    font_candidates = [
        os.path.join(_BASE_DIR, "resources", "fonts", "NotoSans-Bold.ttf"),
        os.path.join(_BASE_DIR, "resources", "fonts", "NotoSerif-BoldItalic.ttf"),
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for fp in font_candidates:
        if os.path.isfile(fp):
            try:
                font_obj = ImageFont.truetype(fp, size)
                _FONT_CACHE[size] = font_obj
                return font_obj
            except Exception:
                continue
    font_obj = ImageFont.load_default()
    _FONT_CACHE[size] = font_obj
    return font_obj


def _load_dgr_assets():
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
                _CARD_IMG_CACHE[key] = im.convert("RGB").resize((CARD_W, CARD_H), _RESAMPLE)
                loaded_cards += 1
        except Exception as exc:
            LOGGER.warning(f"[DrunkenRem] Không nạp được thẻ {key}: {exc}")

    if loaded_cards:
        LOGGER.info(f"[DrunkenRem] Đã nạp {loaded_cards} thẻ bài từ {DGR_RES_DIR}")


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
            if len(_SCENE_IMG_CACHE) < 28:
                _SCENE_IMG_CACHE[scene_key] = rgb
            return rgb
    except Exception as exc:
        LOGGER.warning(f"[DrunkenRem] Không nạp được cảnh {scene_key}: {exc}")
        return None


def _draw_centered_text(draw, cx: int, cy: int, text: str, font, fill=(255, 255, 255, 255), shadow=True):
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = int(cx - tw / 2 - bbox[0])
    y = int(cy - th / 2 - bbox[1])
    if shadow:
        draw.text((x + 1, y + 1), text, font=font, fill=(0, 0, 0, 220))
    draw.text((x, y), text, font=font, fill=fill)


def _wrap_text(draw, text: str, font, max_w: int, max_lines: int = 2) -> List[str]:
    words = text.split()
    lines: List[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip() if cur else w
        bbox = draw.textbbox((0, 0), cand, font=font)
        if (bbox[2] - bbox[0]) <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
                if len(lines) >= max_lines:
                    lines[-1] = lines[-1].rstrip(".,;:") + "…"
                    return lines
            cur = w
    if cur:
        lines.append(cur)
    return lines[:max_lines]


def _draw_left_coin_value(draw, coins: int):
    """Vẽ số Xu hiện có của người chơi vào khung giữa bên trái (cạnh icon đầu quỷ)."""
    _draw_centered_text(
        draw,
        int(SCENE_W * 0.078),
        int(SCENE_H * 0.415),
        str(coins),
        _load_font(22),
        fill=(255, 240, 245, 255),
    )


def _render_scene_with_coins(scene_key: str, coins: int) -> Optional[BytesIO]:
    base = _get_scene_base_image(scene_key)
    if base is None:
        return None
    canvas = base.convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    _draw_left_coin_value(draw, coins)
    buf = BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=80)
    buf.name = f"{scene_key}_coins.JPG"
    buf.seek(0)
    return buf


def _render_rule_menu_image(
    scene_key: str,
    proposed_rules: List[str],
    coins: int,
    reroll_cost: int,
) -> Optional[BytesIO]:
    base = _get_scene_base_image(scene_key)
    if base is None:
        return None

    canvas = base.convert("RGBA")
    draw = ImageDraw.Draw(canvas)

    _draw_left_coin_value(draw, coins)
    _draw_centered_text(
        draw, int(SCENE_W * 0.115), int(SCENE_H * 0.785), f"{reroll_cost} Xu", _load_font(19), fill=(255, 255, 255, 255)
    )

    box_centers_y = [
        (int(SCENE_H * 0.488), int(SCENE_H * 0.545)),
        (int(SCENE_H * 0.708), int(SCENE_H * 0.768)),
    ]
    title_font = _load_font(16)
    desc_font = _load_font(13)
    box_cx = int(SCENE_W * 0.50)
    max_desc_w = int(SCENE_W * 0.44)

    for idx, r_key in enumerate(proposed_rules[:2]):
        r_info = RULES[r_key]
        ty, dy = box_centers_y[idx]
        _draw_centered_text(draw, box_cx, ty, r_info["name"], title_font, fill=(25, 10, 20, 255), shadow=False)
        lines = _wrap_text(draw, r_info["desc"], desc_font, max_desc_w, max_lines=2)
        for li, line in enumerate(lines):
            _draw_centered_text(draw, box_cx, dy + li * 17, line, desc_font, fill=(255, 170, 195, 255))

    buf = BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=80)
    buf.name = f"{scene_key}_filled.JPG"
    buf.seek(0)
    return buf


def _render_card_vfx_image(
    scene_key: str,
    card_key: str,
    card_lv: int,
    banner_text: str,
) -> Optional[BytesIO]:
    base = _get_scene_base_image(scene_key)
    if base is None:
        return None

    c_info = CARDS[card_key]
    rgb_col = c_info.get("vfx_color", (244, 114, 182))

    bg = ImageEnhance.Brightness(base).enhance(0.55).convert("RGBA")

    glow = Image.new("RGBA", (SCENE_W, SCENE_H), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow)
    cx, cy = SCENE_W // 2, int(SCENE_H * 0.45)
    g_draw.ellipse([cx - 170, cy - 170, cx + 170, cy + 170], fill=(rgb_col[0], rgb_col[1], rgb_col[2], 145))
    if ImageFilter is not None:
        glow = glow.filter(ImageFilter.GaussianBlur(radius=36))
    bg.alpha_composite(glow)

    card_im = _CARD_IMG_CACHE.get(c_info["asset"])
    if card_im is not None:
        cw, ch = 176, 264
        card_big = card_im.resize((cw, ch), _RESAMPLE).convert("RGBA")
        border = Image.new("RGBA", (cw + 10, ch + 10), (rgb_col[0], rgb_col[1], rgb_col[2], 255))
        border.paste(card_big, (5, 5))
        bg.alpha_composite(border, (cx - (cw + 10) // 2, cy - (ch + 10) // 2))

    overlay = Image.new("RGBA", (SCENE_W, SCENE_H), (0, 0, 0, 0))
    o_draw = ImageDraw.Draw(overlay)
    o_draw.rectangle([0, SCENE_H - 96, SCENE_W, SCENE_H], fill=(12, 8, 20, 215))
    o_draw.line([(0, SCENE_H - 96), (SCENE_W, SCENE_H - 96)], fill=(rgb_col[0], rgb_col[1], rgb_col[2], 255), width=3)
    _draw_centered_text(
        o_draw, cx, SCENE_H - 66, f"✨ {c_info['name'].upper()} (LV.{card_lv}) ✨", _load_font(22), fill=(255, 255, 255, 255)
    )
    _draw_centered_text(
        o_draw, cx, SCENE_H - 30, banner_text[:72], _load_font(16), fill=(255, 220, 235, 255)
    )
    bg.alpha_composite(overlay)

    buf = BytesIO()
    bg.convert("RGB").save(buf, format="JPEG", quality=80)
    buf.name = f"vfx_{card_key}.JPG"
    buf.seek(0)
    return buf


def _render_hand_image(hand: List[str]) -> Optional[BytesIO]:
    if Image is None or not _CARD_IMG_CACHE:
        return None

    if not hand:
        bg = Image.new("RGB", (520, 150), (20, 14, 28))
        draw = ImageDraw.Draw(bg)
        _draw_centered_text(draw, 260, 75, "CHƯA CÓ THẺ BÀI TRÊN TAY", _load_font(22), fill=(210, 180, 220, 255))
        buf = BytesIO()
        bg.save(buf, format="JPEG", quality=78)
        buf.name = "hand_empty.JPG"
        buf.seek(0)
        return buf

    per_row = 5
    rows_cards = [hand[i : i + per_row] for i in range(0, len(hand), per_row)]

    pad_x, pad_y, gap_x, gap_y = 20, 18, 12, 16
    max_cols = max(len(r) for r in rows_cards)
    canvas_w = max(360, pad_x * 2 + max_cols * CARD_W + max(0, max_cols - 1) * gap_x)
    canvas_h = pad_y * 2 + len(rows_cards) * CARD_H + (len(rows_cards) - 1) * gap_y
    bg = Image.new("RGB", (canvas_w, canvas_h), (20, 14, 28))

    for r_idx, r_cards in enumerate(rows_cards):
        row_w = len(r_cards) * CARD_W + max(0, len(r_cards) - 1) * gap_x
        start_x = (canvas_w - row_w) // 2
        base_y = pad_y + r_idx * (CARD_H + gap_y)
        for c_idx, ckey in enumerate(r_cards):
            im = _CARD_IMG_CACHE.get(CARDS[ckey]["asset"])
            if im is None:
                continue
            bg.paste(im, (start_x + c_idx * (CARD_W + gap_x), base_y))

    buf = BytesIO()
    bg.save(buf, format="JPEG", quality=78)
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
        if cfg.get("player_fixed") is not None:
            self.player_max_base: int = int(cfg["player_fixed"])
        else:
            # Giới hạn độ say của người chơi = 36% của Rem
            self.player_max_base: int = max(10, round(self.bot_max_base * 0.36))

        self.bot_score: int = 0
        self.player_score: int = 0
        self.coins: int = cfg["start_coins"]
        self.turn: int = 1

        # Phases: RULE_SELECT, SERVE, REM_INVITE_2CUPS, SHUFFLE_PLAY,
        #         PICK_CARD_GLASS, PICK_CHECK_GLASS, PICK_DOUBLEFIST, ENDED
        self.phase: str = "SERVE"
        self.glasses: List[Glass] = []
        self.rerolls_used: int = 0

        self.player_hand: List[str] = []
        self.bot_hand: List[str] = []
        self.pukey_kiss_used: bool = False
        self.doping_lv3_shield: int = 0
        self.pending_card_idx: Optional[int] = None
        self.doublefist_first_glass: Optional[int] = None
        self.doublefist_from_invite: bool = False
        self.check_picks_left: int = 0
        self.cards_disabled_this_round: bool = False

        self.active_rules: List[str] = []
        self.proposed_rules: List[str] = []
        self.bot_preselected_glass: Optional[int] = None

        self.scene_msg_id: Optional[int] = None
        self.scene_is_photo: bool = False
        self.last_scene_media_sig: Optional[tuple] = None

        self.hand_msg_id: Optional[int] = None
        self.hand_is_photo: bool = False
        self.last_hand_cards_sig: Optional[tuple] = None
        self.last_hand_ui_sig: Optional[tuple] = None

        self.last_log: str = "Bàn rượu đã sẵn sàng! Chốt bàn hoặc đổi bàn mới."
        self.activity_token: int = 1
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

    def get_card_cost(self, card_key: str) -> int:
        base_cost = CARDS[card_key]["base_cost"]
        if base_cost <= 0:
            return 0
        return max(5, round(base_cost * self.scale))

    def can_use_card(self, card_key: str) -> Tuple[bool, str]:
        if self.phase != "SHUFFLE_PLAY":
            return False, "Chỉ dùng thẻ sau khi đã Chốt bàn & Tráo ly!"
        if self.cards_disabled_this_round:
            return False, "Rem đã vô hiệu hóa toàn bộ thẻ bài của bạn trong round này!"
        if "silence" in self.active_rules:
            return False, "Luật Silence đang cấm dùng toàn bộ thẻ bài trong round này!"
        info = CARDS[card_key]
        if info["passive"]:
            return False, "Thẻ bị động / thẻ rác không thể kích hoạt thủ công."
        if card_key == "pukeykiss" and self.pukey_kiss_used and self.diff_key != "rems_victory":
            return False, "Pukey Kiss chỉ được dùng tối đa 1 lần mỗi ván!"
        req = self.get_card_req(card_key)
        if self.player_score < req:
            return False, f"Cần tối thiểu {req} điểm say để kích hoạt thẻ này!"
        cost = self.get_card_cost(card_key)
        if self.coins < cost:
            return False, f"Cần {cost} Xu để dùng thẻ này (bạn đang có {self.coins} Xu)!"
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
        self.proposed_rules = random.sample(list(RULES.keys()), RULES_PER_TRIGGER)

    def add_card_to_hand(self, hand: List[str], card_key: Optional[str]):
        if card_key:
            hand.append(card_key)


DGR_LOCK = threading.RLock()
ACTIVE_DGR_GAMES: Dict[int, DrunkenRemGame] = {}


# ==============================================================================
# QUẢN LÝ JOB CHỐNG AFK (KHÔNG TƯƠNG TÁC TRONG 10 PHÚT -> REM THẮNG TRỰC TIẾP)
# ==============================================================================
def _cancel_dgr_jobs(user_id: int):
    jq = updater.job_queue if updater else None
    if not jq:
        return
    prefix = f"dgr_{user_id}_"
    for job in jq.jobs():
        if job.name and job.name.startswith(prefix):
            job.schedule_removal()


def _touch_inactivity_timer(game: DrunkenRemGame):
    game.activity_token += 1
    _cancel_dgr_jobs(game.user_id)
    if game.phase == "ENDED":
        return
    jq = updater.job_queue if updater else None
    if not jq:
        return
    jq.run_once(
        _dgr_inactivity_timeout_job,
        when=INACTIVITY_TIMEOUT_SEC,
        context={"user_id": game.user_id, "activity_token": game.activity_token},
        name=f"dgr_{game.user_id}_inactivity",
    )


def _dgr_inactivity_timeout_job(context: CallbackContext):
    ctx = context.job.context or {}
    uid = ctx.get("user_id")
    expected_token = ctx.get("activity_token")
    if not uid:
        return
    with DGR_LOCK:
        game = ACTIVE_DGR_GAMES.get(uid)
        if not game or game.phase == "ENDED" or game.activity_token != expected_token:
            return
        summary = (
            f"💀 <b>THẤT BẠI! REM CHIẾN THẮNG DO HẾT THỜI GIAN!</b>\n\n"
            f"⏰ Bạn đã không tương tác trong vòng <b>10 phút</b> nên hệ thống xử <b>Rem thắng trực tiếp</b>.\n"
            f"• Độ khó: {game.cfg['name']} (Lượt {game.turn})\n"
            f"• Điểm cuối: Rem <code>{game.bot_score}/{game.bot_max}</code> | Bạn <code>{game.player_score}/{game.player_max}</code>"
        )
    _play_end_cutscene(context.bot, game, player_won=False, summary_html=summary, is_overkill=False)


# ==============================================================================
# HIỂN THỊ 2 TIN NHẮN ẢNH CỐ ĐỊNH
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
    return " + ".join(f"<b>{RULES[r]['name']}</b>" for r in rule_keys) + " <i>(1 round)</i>"


def _build_scene_caption_and_kb(game: DrunkenRemGame) -> Tuple[str, str, InlineKeyboardMarkup]:
    uid = game.user_id
    rules_txt = _rules_banner(game.active_rules)
    status_header = (
        f"🍷 <b>{GAME_TITLE}</b> • {game.cfg['name']}\n"
        f"• <b>Lượt {game.turn}</b> | 💰 <b>{game.coins} Xu</b> | 🃏 Thẻ cấp: <b>Lv.{game.get_card_level()}</b>\n"
        f"• 😈 <b>Rem:</b> <code>{game.bot_score}/{game.bot_max}</code> | 🧑 <b>Bạn:</b> <code>{game.player_score}/{game.player_max}</code>\n"
        f"• 📜 <b>Luật round này:</b> {rules_txt}\n\n"
    )

    if game.phase == "RULE_SELECT":
        scene_key = "menu_rule_drunk" if game.is_bot_drunk else "menu_rule"
        prop_lines = "\n".join(
            f"  ⚠️ <b>{RULES[r]['name']}:</b> {RULES[r]['desc']}" for r in game.proposed_rules
        )
        cap = (
            status_header
            + f"📜 <b>2 LUẬT BẺ LUẬT (CHỈ DUY TRÌ 1 ROUND NÀY):</b>\n{prop_lines}\n\n"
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

    if game.phase == "REM_INVITE_2CUPS":
        cap = (
            status_header
            + "👑 <b>SỰ KIỆN BẤT ĐỊNH — LỜI MỜI CỦA REM!</b>\n"
            + "😈 <i>Rem mỉm cười mời bạn uống <b>2 ly</b> trong lượt này!</i>\n"
            + "• <b>Đồng ý:</b> Bạn phải chọn uống 2 ly trên bàn.\n"
            + "• <b>Từ chối:</b> Rem sẽ <b>vô hiệu hóa toàn bộ thẻ bài</b> của bạn trong round này!\n\n"
            + f"📝 <i>{game.last_log}</i>"
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🍻 Đồng ý uống 2 ly", callback_data=f"dgr_inv_yes({uid})"),
                    InlineKeyboardButton("🚫 Từ chối (Khóa bài)", callback_data=f"dgr_inv_no({uid})"),
                ]
            ]
        )
        return scene_key, cap, kb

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

    if game.phase == "PICK_CHECK_GLASS":
        cap = (
            status_header
            + f"👁 <b>CHECK (SOI LY):</b> Chọn ly bạn muốn soi (còn <b>{game.check_picks_left}</b> lượt chọn)!\n"
            + f"📝 <i>{game.last_log}</i>"
        )
        btns = [
            InlineKeyboardButton(f"🔍 Soi Ly {i + 1}", callback_data=f"dgr_chk({uid},{i})")
            for i, g in enumerate(game.glasses)
            if not g.broken and not g.revealed
        ]
        return scene_key, cap, InlineKeyboardMarkup([btns])

    if game.phase == "PICK_DOUBLEFIST":
        title_lbl = "🍻 LỜI MỜI CỦA REM (2 LY)" if game.doublefist_from_invite else "🍻 DOUBLE-FIST"
        cap = (
            status_header
            + f"<b>{title_lbl}:</b> Chọn ly thứ {'nhất' if game.doublefist_first_glass is None else 'hai'} bạn muốn uống!\n"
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

    extra_notes = []
    if game.bot_preselected_glass is not None:
        extra_notes.append(f"🔄 <i>Luật Reverse Turn: Rem đã chọn trước <b>Ly {game.bot_preselected_glass + 1}</b>!</i>")
    if game.cards_disabled_this_round:
        extra_notes.append("🚫 <i>Thẻ bài của bạn đã bị Rem vô hiệu hóa trong round này!</i>")
    notes_block = ("\n" + "\n".join(extra_notes)) if extra_notes else ""

    cap = (
        status_header
        + "🥃 <b>3 LY ĐÃ TRÁO — DÙNG THẺ (ẢNH DƯỚI) HOẶC CHỌN LY:</b>\n"
        + "\n".join(rev_lines)
        + notes_block
        + f"\n\n📝 <i>{game.last_log}</i>"
    )
    glass_btns = [
        InlineKeyboardButton(f"🥃 Chọn Ly {i + 1}", callback_data=f"dgr_pick({uid},{i})")
        for i, g in enumerate(game.glasses)
        if not g.broken and i != game.bot_preselected_glass
    ]
    return scene_key, cap, InlineKeyboardMarkup([glass_btns])


def _refresh_scene_message(
    bot,
    game: DrunkenRemGame,
    override_scene: Optional[str] = None,
    override_cap: Optional[str] = None,
    override_kb: Optional[InlineKeyboardMarkup] = None,
    custom_buf: Optional[BytesIO] = None,
):
    scene_key, cap, kb = _build_scene_caption_and_kb(game)
    if override_scene:
        scene_key = override_scene
    if override_cap is not None:
        cap = override_cap
    if override_kb is not None:
        kb = override_kb

    if custom_buf is not None:
        try:
            game.scene_msg_id = _send_or_edit_photo(
                bot, game.user_id, game.scene_msg_id, custom_buf, cap, reply_markup=kb
            )
            game.scene_is_photo = True
            game.last_scene_media_sig = ("vfx", time.time())
        finally:
            custom_buf.close()
        return

    is_rule_menu = (game.phase == "RULE_SELECT" and override_scene is None)
    if is_rule_menu:
        media_sig = ("rule", scene_key, tuple(game.proposed_rules), game.coins)
    elif scene_key in COIN_FRAME_SCENES:
        media_sig = ("coins", scene_key, game.coins)
    else:
        media_sig = ("static", scene_key)

    if game.scene_msg_id and game.scene_is_photo and game.last_scene_media_sig == media_sig:
        try:
            bot.edit_message_caption(
                chat_id=game.user_id,
                message_id=game.scene_msg_id,
                caption=cap[:1020],
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            return
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return

    if is_rule_menu and Image is not None:
        rule_buf = _render_rule_menu_image(scene_key, game.proposed_rules, game.coins, RULE_REROLL_COST)
        if rule_buf is not None:
            try:
                game.scene_msg_id = _send_or_edit_photo(
                    bot, game.user_id, game.scene_msg_id, rule_buf, cap, reply_markup=kb
                )
                game.scene_is_photo = True
                game.last_scene_media_sig = media_sig
            finally:
                rule_buf.close()
            return

    if scene_key in COIN_FRAME_SCENES and Image is not None:
        coin_buf = _render_scene_with_coins(scene_key, game.coins)
        if coin_buf is not None:
            try:
                game.scene_msg_id = _send_or_edit_photo(
                    bot, game.user_id, game.scene_msg_id, coin_buf, cap, reply_markup=kb
                )
                game.scene_is_photo = True
                game.last_scene_media_sig = media_sig
            finally:
                coin_buf.close()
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
        game.scene_is_photo = True
        game.last_scene_media_sig = media_sig
        return

    if game.scene_msg_id and not game.scene_is_photo:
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
    game.scene_is_photo = False


def _play_card_vfx(bot, game: DrunkenRemGame, card_key: str, card_lv: int, banner_text: str):
    """Nếu là Pukey Kiss thì chạy chuỗi ảnh pukey_kiss_1..3.JPG; thẻ khác chạy VFX Pillow."""
    if card_key == "pukeykiss":
        kiss_frames = [
            ("pukey_kiss_1", "💋 <b>Bạn tiến lại gần Rem...</b>"),
            ("pukey_kiss_2", "😳 <b>Rem giật mình đỏ bừng mặt!</b>"),
            ("pukey_kiss_3", f"💋 <b>PUKEY KISS (Lv.{card_lv})!</b>\n<i>{html.escape(banner_text)}</i>"),
        ]
        played_any = False
        for k_scene, k_txt in kiss_frames:
            if _find_asset_path(k_scene):
                _refresh_scene_message(
                    bot, game, override_scene=k_scene, override_cap=k_txt, override_kb=InlineKeyboardMarkup([])
                )
                time.sleep(STEP_DELAY_VFX)
                played_any = True
        if played_any:
            return

    scene_key = "bot_drunk_idle" if game.is_bot_drunk else "bot_wait_3cups"
    vfx_buf = _render_card_vfx_image(scene_key, card_key, card_lv, banner_text)
    if vfx_buf is not None:
        _refresh_scene_message(
            bot,
            game,
            override_cap=f"✨ <b>KÍCH HOẠT THẺ: {CARDS[card_key]['name']} (Lv.{card_lv})</b>\n<i>{html.escape(banner_text)}</i>",
            override_kb=InlineKeyboardMarkup([]),
            custom_buf=vfx_buf,
        )
        time.sleep(STEP_DELAY_VFX)


def _refresh_hand_message(bot, game: DrunkenRemGame, force_photo: bool = False):
    uid = game.user_id
    usable_flags = [game.can_use_card(c)[0] for c in game.player_hand]
    cards_sig = tuple(game.player_hand)

    if game.player_hand:
        lines = []
        for idx, (ck, ok) in enumerate(zip(game.player_hand, usable_flags), start=1):
            req = game.get_card_req(ck)
            cost = game.get_card_cost(ck)
            mark = "✅" if ok else "🔒"
            cost_str = f" • {cost} Xu" if cost > 0 else ""
            lines.append(f"{idx}. {mark} <b>{CARDS[ck]['name']}</b> (Req: {req}{cost_str})")
        hand_cap = (
            f"🃏 <b>TAY BÀI CỦA BẠN ({len(game.player_hand)} lá) — Cấp thẻ Lv.{game.get_card_level()} • 💰 {game.coins} Xu</b>\n"
            + "\n".join(lines)
        )
    else:
        hand_cap = f"🃏 <b>TAY BÀI CỦA BẠN (0 lá) • 💰 {game.coins} Xu</b>\n<i>Uống rượu (trừ Water) để nhận thêm thẻ bài chiến thuật!</i>"

    btns = []
    for idx, (ck, ok) in enumerate(zip(game.player_hand, usable_flags)):
        cost = game.get_card_cost(ck)
        cost_tag = f" ({cost}Xu)" if cost > 0 else ""
        btns.append(
            InlineKeyboardButton(
                text=f"{'✅ ' if ok else ''}{CARDS[ck]['short']}{cost_tag}",
                callback_data=f"dgr_card({uid},{idx})",
            )
        )
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    rows.append([InlineKeyboardButton("📖 Xem chi tiết thẻ", callback_data=f"dgr_cinfo({uid})")])
    kb = InlineKeyboardMarkup(rows)

    ui_sig = (cards_sig, tuple(usable_flags), game.coins, game.get_card_level())
    if not force_photo and game.hand_msg_id and game.hand_is_photo and game.last_hand_cards_sig == cards_sig:
        if game.last_hand_ui_sig == ui_sig:
            return
        try:
            bot.edit_message_caption(
                chat_id=uid,
                message_id=game.hand_msg_id,
                caption=hand_cap[:1020],
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            game.last_hand_ui_sig = ui_sig
            return
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                game.last_hand_ui_sig = ui_sig
                return

    buf = _render_hand_image(game.player_hand)
    if buf is not None:
        try:
            game.hand_msg_id = _send_or_edit_photo(
                bot, uid, game.hand_msg_id, buf, hand_cap, reply_markup=kb
            )
            game.hand_is_photo = True
            game.last_hand_cards_sig = cards_sig
            game.last_hand_ui_sig = ui_sig
        finally:
            buf.close()
        return

    if game.hand_msg_id and not game.hand_is_photo:
        try:
            bot.edit_message_text(
                chat_id=uid,
                message_id=game.hand_msg_id,
                text=hand_cap,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            game.last_hand_cards_sig = cards_sig
            return
        except Exception:
            pass
    sent = bot.send_message(chat_id=uid, text=hand_cap, parse_mode=ParseMode.HTML, reply_markup=kb)
    game.hand_msg_id = sent.message_id
    game.hand_is_photo = False
    game.last_hand_cards_sig = cards_sig


# ==============================================================================
# XỬ LÝ CÁC PHA: CHỌN LUẬT -> CHỐT BÀN (SỰ KIỆN REM'S VICTORY) -> UỐNG & KẾT THÚC
# ==============================================================================
def _accept_rules_internal(bot, game: DrunkenRemGame):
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
        override_cap=f"📜 <b>ĐÃ CHỐT 2 LUẬT (DUY TRÌ 1 ROUND):</b> {_rules_banner(game.active_rules)}\n<i>Rem mỉm cười đồng ý...</i>",
        override_kb=InlineKeyboardMarkup([]),
    )
    time.sleep(STEP_DELAY_FAST)

    game.phase = "SERVE"
    game.rerolls_used = 0
    game.roll_3_glasses()
    game.last_log = f"Đã áp dụng 2 luật cho round này: {', '.join(RULES[r]['name'] for r in game.active_rules)}."
    _touch_inactivity_timer(game)
    _refresh_scene_message(bot, game)
    _refresh_hand_message(bot, game)


def _lock_in_and_shuffle_internal(bot, game: DrunkenRemGame):
    random.shuffle(game.glasses)
    game.bot_preselected_glass = None
    if "reverse_turn" in game.active_rules:
        avail = [i for i, g in enumerate(game.glasses) if not g.broken]
        if avail:
            game.bot_preselected_glass = random.choice(avail)

    # Sự kiện bất định riêng của chế độ Rem's Victory
    if game.diff_key == "rems_victory":
        ev_roll = random.random()
        if ev_roll < 0.15 and game.player_hand:
            stolen_idx = random.randrange(len(game.player_hand))
            stolen_key = game.player_hand.pop(stolen_idx)
            game.bot_hand.append(stolen_key)
            game.phase = "SHUFFLE_PLAY"
            game.last_log = (
                f"👑 <b>SỰ KIỆN REM'S VICTORY:</b> Rem vừa bất ngờ lấy mất lá "
                f"<b>{CARDS[stolen_key]['name']}</b> trên tay bạn!"
            )
            _touch_inactivity_timer(game)
            _refresh_scene_message(bot, game)
            _refresh_hand_message(bot, game)
            return
        elif ev_roll < 0.30:
            game.phase = "REM_INVITE_2CUPS"
            game.last_log = "👑 Rem vừa đưa ra lời mời bất ngờ trước khi bạn chọn ly!"
            _touch_inactivity_timer(game)
            _refresh_scene_message(bot, game)
            _refresh_hand_message(bot, game)
            return

    game.phase = "SHUFFLE_PLAY"
    game.last_log = "3 ly đã được tráo! Dùng thẻ bài (tốn Xu) hoặc chọn ly để uống."
    _touch_inactivity_timer(game)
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


def _play_end_cutscene(bot, game: DrunkenRemGame, player_won: bool, summary_html: str, is_overkill: bool = False):
    with DGR_LOCK:
        game.phase = "ENDED"
        ACTIVE_DGR_GAMES.pop(game.user_id, None)
    _cancel_dgr_jobs(game.user_id)

    replay_kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("🔁 Chơi ván mới (/drunken)", callback_data=f"dgr_new({game.user_id})")]]
    )
    skip_kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("⏭ Bỏ qua", callback_data=f"dgr_skip({game.user_id})")]]
    )

    if player_won:
        _refresh_scene_message(
            bot, game, override_scene="bot_puke_1",
            override_cap="🤢 <b>Rem bắt đầu choáng váng, chống tay xuống bàn...</b>",
            override_kb=InlineKeyboardMarkup([]),
        )
        time.sleep(STEP_DELAY_CUTSCENE)

        # Ending đặc biệt khi Overkill Rem từ mức Khó trở lên
        if is_overkill and game.diff_key in OVERKILL_ENDING_DIFFS and _find_asset_path("bot_overkill_1"):
            _refresh_scene_message(
                bot, game, override_scene="bot_puke_2",
                override_cap="💥 <b>OVERKILL! Rem hoàn toàn gục ngã...</b>",
                override_kb=skip_kb,
            )
            time.sleep(STEP_DELAY_CUTSCENE)
            ok_frames = [
                ("bot_overkill_1", "🛋 <b>Rem gục hẳn trên ghế sofa...</b>"),
                ("bot_overkill_2", "🌙 <b>Trong cơn say, Rem khẽ giơ tay lên...</b>"),
                ("bot_overkill_3", "💞 <b>Rem vươn tay kéo bạn lại gần...</b>"),
            ]
            for f_scene, f_txt in ok_frames:
                if game.skip_cutscene:
                    break
                if _find_asset_path(f_scene):
                    _refresh_scene_message(
                        bot, game, override_scene=f_scene, override_cap=f_txt, override_kb=skip_kb
                    )
                    time.sleep(STEP_DELAY_CUTSCENE)
            final_scene = "bot_overkill_4" if _find_asset_path("bot_overkill_4") else "bot_puke_2"
            _refresh_scene_message(
                bot, game, override_scene=final_scene,
                override_cap=summary_html,
                override_kb=replay_kb,
            )
            return

        _refresh_scene_message(
            bot, game, override_scene="bot_puke_2",
            override_cap=summary_html,
            override_kb=replay_kb,
        )
    else:
        # Random 50/50 giữa nhánh thắng gốc và nhánh thắng thứ 2 (dùng chung bot_win_1)
        use_alt = _find_asset_path("bot_win_alt_2") is not None and random.random() < 0.50
        if use_alt:
            frames = [
                ("bot_win_1", "😈 <b>Rem mỉm cười đắc thắng...</b>"),
                ("bot_win_alt_2", "👁 <b>Rem đứng dậy, cúi nhìn bạn từ trên cao...</b>"),
                ("bot_win_alt_3", "😏 <b>Rem áp sát gương mặt với nụ cười lạnh...</b>"),
                ("bot_win_alt_4", "🌀 <b>Ánh mắt xoáy sâu cuốn lấy tâm trí bạn...</b>"),
            ]
            final_scene = "bot_win_alt_5" if _find_asset_path("bot_win_alt_5") else "bot_win_alt_4"
        else:
            frames = [
                ("bot_win_1", "😈 <b>Rem mỉm cười đắc thắng...</b>"),
                ("bot_win_2", "🌀 <b>Tầm nhìn của bạn bắt đầu méo mó...</b>"),
                ("bot_win_3", "🔥 <b>Linh hồn bạn bị rút ra khỏi cơ thể...</b>"),
            ]
            final_scene = "bot_win_4"

        for f_scene, f_txt in frames:
            if game.skip_cutscene:
                break
            _refresh_scene_message(
                bot, game, override_scene=f_scene, override_cap=f_txt, override_kb=skip_kb
            )
            time.sleep(STEP_DELAY_CUTSCENE)
        _refresh_scene_message(
            bot, game, override_scene=final_scene,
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

    _refresh_scene_message(
        bot, game, override_scene="both_hold",
        override_cap=f"🥂 <b>Cụng ly nào!</b>\n{swap_note}<i>Cả hai cùng nâng ly...</i>",
        override_kb=InlineKeyboardMarkup([]),
    )
    time.sleep(STEP_DELAY_FAST)
    _refresh_scene_message(
        bot, game, override_scene="both_drink",
        override_cap="🍻 <b>Cạn ly!</b>",
        override_kb=InlineKeyboardMarkup([]),
    )
    time.sleep(STEP_DELAY_FAST)

    log_parts: List[str] = []
    if extra_note:
        log_parts.append(extra_note)
    if swap_note:
        log_parts.append(swap_note.strip())

    for idx in player_glasses:
        g = game.glasses[idx]
        delta, note = _apply_drink_to_actor(game, True, g, flat_reduce=player_flat_reduce)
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

    if bot_puked and player_puked:
        game.player_score, game.bot_score = prev_p_score, prev_b_score
        game.last_log = "⚖️ <b>HÒA LƯỢT!</b> Cả hai cùng chạm ngưỡng say — hoàn nguyên điểm và đấu lại lượt này!"
        game.phase = "SERVE"
        game.rerolls_used = 0
        game.roll_3_glasses()
        _touch_inactivity_timer(game)
        _refresh_scene_message(bot, game)
        _refresh_hand_message(bot, game)
        return

    if bot_puked:
        is_overkill = game.bot_score >= (game.bot_max + OVERKILL_THRESHOLD)
        ok_badge = "\n💥 <b>DANH HIỆU: OVERKILL!</b> (+50% XP Tu Tiên)" if is_overkill else ""
        dbl_mult = 2.0 if "double" in game.active_rules else 1.0
        reward_xp = int(game.cfg["reward_xp"] * dbl_mult * (1.5 if is_overkill else 1.0))
        _award_tutien_xp(game.user_id, game.user_name, reward_xp)
        summary = (
            f"🏆 <b>CHIẾN THẮNG! REM ĐÃ GỤC NGÃ!</b>{ok_badge}\n\n"
            f"• Độ khó: {game.cfg['name']} (Lượt {game.turn})\n"
            f"• Điểm cuối: Rem <code>{game.bot_score}/{game.bot_max}</code> | Bạn <code>{game.player_score}/{game.player_max}</code>\n"
            f"• Thưởng Tu Tiên: <b>+{reward_xp} XP</b> (nhóm <code>{TUTIEN_GROUP_ID}</code>)\n\n"
            + "\n".join(log_parts)
        )
        _play_end_cutscene(bot, game, player_won=True, summary_html=summary, is_overkill=is_overkill)
        return

    if player_puked:
        summary = (
            f"💀 <b>THẤT BẠI! BẠN ĐÃ GỤC NGÃ TRƯỚC REM!</b>\n\n"
            f"• Độ khó: {game.cfg['name']} (Lượt {game.turn})\n"
            f"• Điểm cuối: Rem <code>{game.bot_score}/{game.bot_max}</code> | Bạn <code>{game.player_score}/{game.player_max}</code>\n\n"
            + "\n".join(log_parts)
        )
        _play_end_cutscene(bot, game, player_won=False, summary_html=summary, is_overkill=False)
        return

    if b_total_delta >= game.scale_val(30):
        react_scene = "bot_drunk_drink_strong" if game.is_bot_drunk else "bot_drink_strong"
    else:
        react_scene = "bot_drink_light"
    _refresh_scene_message(
        bot, game, override_scene=react_scene,
        override_cap="\n".join(log_parts),
        override_kb=InlineKeyboardMarkup([]),
    )
    time.sleep(STEP_DELAY_FAST)

    # Sang lượt tiếp theo: xóa luật cũ (duy trì 1 round) + mở lại bài + cấp Xu
    game.turn += 1
    game.coins += game.cfg["turn_coins"]
    game.active_rules = []
    game.cards_disabled_this_round = False
    game.rerolls_used = 0
    game.bot_preselected_glass = None
    game.pending_card_idx = None
    game.doublefist_first_glass = None
    game.doublefist_from_invite = False
    game.check_picks_left = 0
    game.last_log = f"Sang lượt {game.turn} (+{game.cfg['turn_coins']} Xu). " + (log_parts[-1] if log_parts else "")

    interval = game.cfg["rule_interval"]
    if interval == 1 or (game.turn >= 4 and (game.turn - 1) % interval == 0):
        game.phase = "RULE_SELECT"
        game.roll_rules()
    else:
        game.phase = "SERVE"
        game.roll_3_glasses()

    _touch_inactivity_timer(game)
    _refresh_scene_message(bot, game)
    _refresh_hand_message(bot, game)


# ==============================================================================
# CÁC LỆNH: /drunken, /huydrunken, /luatdrunken
# ==============================================================================
def _send_difficulty_menu(bot, user_id: int):
    cap = (
        f"🍷 <b>{GAME_TITLE}</b>\n\n"
        f"Đấu rượu sinh tồn 1v1 với <b>Rem</b> (Thắng cộng <b>XP Tu Tiên</b>):\n"
        f"• 🟢 <b>Dễ:</b> Rem 40–60 | Bạn 36% Rem | +150 XP\n"
        f"• 🟡 <b>Trung bình:</b> Rem 90–140 | Bạn 36% Rem | +250 XP\n"
        f"• 🟠 <b>Khó:</b> Rem 200–320 | Bạn 36% Rem | +450 XP\n"
        f"• 🔴 <b>Địa ngục:</b> Rem 450–700 | Bạn 36% Rem | +800 XP\n"
        f"• ⚪ <b>Thiên đàng:</b> Rem 999 | Bạn 36% Rem (360) | +1800 XP\n"
        f"• 👑 <b>Rem's Victory:</b> Rem 9999 | Bạn 360 | Luật mỗi lượt & Sự kiện bất định | +5000 XP"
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
                InlineKeyboardButton("👑 Rem's Victory", callback_data=f"dgr_diff({user_id},rems_victory)"),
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
        f"• <b>Mục tiêu:</b> Chuốc cho <b>Rem</b> đạt hoặc vượt ngưỡng say tối đa trước bạn (giới hạn của bạn = <b>36%</b> của Rem).\n"
        f"• <b>Chế độ Rem's Victory:</b> Rem <code>9999</code> | Bạn <code>360</code> | Bẻ luật mỗi lượt | Có sự kiện bất định (Rem cướp bài hoặc mời uống 2 ly).\n"
        f"• <b>Thẻ bài & Xu:</b> Không giới hạn tay bài và số lá dùng/lượt, nhưng <b>dùng bài tốn Xu</b> (co giãn theo độ khó).\n"
        f"• <b>15 Luật Bẻ Luật:</b> Áp dụng <b>2 luật cùng lúc</b> và mỗi luật chỉ duy trì <b>1 round</b>.\n"
        f"• <b>Thưởng & Overkill:</b> Thắng cộng thẳng <b>XP Tu Tiên</b> vào nhóm chính; Overkill (+10) từ mức <b>Khó</b> trở lên mở khóa Ending đặc biệt +50% XP.\n"
        f"• <b>AFK:</b> Không tương tác trong <b>10 phút</b> sẽ xử <b>Rem thắng trực tiếp</b>.\n\n"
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
            if game.cfg["rule_interval"] == 1:
                game.phase = "RULE_SELECT"
                game.roll_rules()
                game.last_log = "👑 Chế độ Rem's Victory: Mỗi lượt đều kích hoạt 2 luật bẻ luật!"
            else:
                game.roll_3_glasses()
            ACTIVE_DGR_GAMES[uid] = game
        query.answer(f"Bắt đầu mức {DIFFICULTIES[diff_key]['name']}!")
        try:
            query.message.delete()
        except Exception:
            pass
        _touch_inactivity_timer(game)
        _refresh_scene_message(bot, game)
        _refresh_hand_message(bot, game, force_photo=True)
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

    # 3. Bỏ qua cutscene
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
        _touch_inactivity_timer(game)

    # 3.5. Xử lý sự kiện Rem mời uống 2 ly (Rem's Victory)
    if re.match(r"^dgr_inv_yes\(\d+\)$", data):
        with DGR_LOCK:
            if game.phase != "REM_INVITE_2CUPS":
                return
            game.phase = "PICK_DOUBLEFIST"
            game.doublefist_first_glass = None
            game.doublefist_from_invite = True
            game.last_log = "🍻 Bạn đã nhận lời mời của Rem! Hãy chọn lần lượt 2 ly để uống."
        query.answer("Bạn đã nhận lời mời uống 2 ly!")
        _refresh_scene_message(bot, game)
        return

    if re.match(r"^dgr_inv_no\(\d+\)$", data):
        with DGR_LOCK:
            if game.phase != "REM_INVITE_2CUPS":
                return
            game.phase = "SHUFFLE_PLAY"
            game.cards_disabled_this_round = True
            game.last_log = "🚫 Bạn từ chối lời mời — Rem đã vô hiệu hóa toàn bộ thẻ bài của bạn trong round này!"
        query.answer("Đã từ chối — toàn bộ thẻ bài bị khóa round này!")
        _refresh_scene_message(bot, game)
        _refresh_hand_message(bot, game)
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
            game.last_log = f"🎲 Đã chi {RULE_REROLL_COST} Xu đổi sang 2 luật mới!"
        query.answer("Đã đổi luật!")
        _refresh_scene_message(bot, game)
        return

    if re.match(r"^dgr_racc\(\d+\)$", data):
        with DGR_LOCK:
            if game.phase != "RULE_SELECT":
                query.answer("Không phải pha chọn luật!", show_alert=True)
                return
        query.answer("Đã chấp nhận 2 luật!")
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
        popup = "\n".join(
            f"• {CARDS[c]['name']} ({game.get_card_cost(c)}Xu): {CARDS[c]['desc']}"
            for c in game.player_hand[:5]
        )
        query.answer(popup[:195], show_alert=True)
        return

    # 7. Kích hoạt thẻ bài trên tay (tốn Xu)
    m_card = re.match(r"^dgr_card\((\d+),(\d+)\)$", data)
    if m_card:
        c_idx = int(m_card.group(2))
        vfx_args = None
        end_pukey_kill = False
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
            cost = game.get_card_cost(ckey)
            if CARDS[ckey]["needs_glass"]:
                game.phase = "PICK_CARD_GLASS"
                game.pending_card_idx = c_idx
                game.last_log = f"Chọn 1 ly trên bàn để kích hoạt {CARDS[ckey]['name']} (Lv.{lv} • {cost} Xu)."
                query.answer("Hãy chọn ly ở ảnh phía trên!")
                _refresh_scene_message(bot, game)
                return

            game.coins -= cost
            game.player_hand.pop(c_idx)
            if "taxation" in game.active_rules:
                game.player_score += 3

            if ckey == "check":
                unrevealed = [i for i, g in enumerate(game.glasses) if not g.broken and not g.revealed]
                if not unrevealed:
                    game.last_log = "👁 Tất cả các ly trên bàn đều đã được soi trước đó!"
                    query.answer("Tất cả các ly đều đã được soi rồi!", show_alert=True)
                elif lv >= len(unrevealed):
                    peek_lines = []
                    for gi in unrevealed:
                        game.glasses[gi].revealed = True
                        g = game.glasses[gi]
                        peek_lines.append(f"Ly {gi + 1}: {DRINKS[g.drink_key]['name']} ({game.drink_points(g):+d})")
                    game.last_log = f"👁 Check Lv.{lv} (-{cost} Xu): Đã soi toàn bộ {len(unrevealed)} ly còn lại!"
                    vfx_args = (ckey, lv, f"Soi toàn bộ {len(unrevealed)} ly trên bàn!")
                    query.answer("👁 KẾT QUẢ SOI LY:\n" + "\n".join(peek_lines), show_alert=True)
                else:
                    game.phase = "PICK_CHECK_GLASS"
                    game.check_picks_left = lv
                    game.last_log = f"👁 Check Lv.{lv} (-{cost} Xu): Hãy tự chọn {lv} ly trên bàn để soi!"
                    query.answer(f"Hãy chọn {lv} ly ở ảnh phía trên để soi!")
                    _play_card_vfx(bot, game, ckey, lv, f"Chọn {lv} ly bất kỳ trên bàn để soi!")
                    _refresh_scene_message(bot, game)
                    _refresh_hand_message(bot, game)
                    return
            elif ckey == "reset":
                n_swap = len(game.player_hand)
                for si in range(n_swap):
                    game.player_hand[si] = random.choice(MAIN_CARD_KEYS)
                game.last_log = f"🔄 Resetting Shot (-{cost} Xu): Đã đổi 100% toàn bộ {n_swap} lá bài trên tay!"
                vfx_args = (ckey, lv, f"Đổi toàn bộ {n_swap} lá bài trên tay!")
                query.answer(f"Đã đổi toàn bộ {n_swap} lá bài!")
            elif ckey == "cooloff":
                if "sudden_death" in game.active_rules:
                    game.last_log = f"❄️ Cool Off (-{cost} Xu) bị vô hiệu hóa do luật Sudden Death!"
                    vfx_args = (ckey, lv, "Bị vô hiệu hóa bởi Sudden Death!")
                else:
                    dec = {1: 10, 2: 18, 3: 25}[lv]
                    game.player_score = max(0, game.player_score - dec)
                    game.player_max_base = max(12, game.player_max_base - 5)
                    game.last_log = f"❄️ Cool Off Lv.{lv} (-{cost} Xu): Giảm -{dec} điểm say (Max -5)!"
                    vfx_args = (ckey, lv, f"Giảm -{dec} điểm say bản thân (Max -5)!")
                query.answer("Đã dùng Cool Off!")
            elif ckey == "doping":
                if lv == 3:
                    game.doping_lv3_shield = 15
                    game.last_log = f"💊 Doping Lv.3 (-{cost} Xu): Tự giảm -15 điểm say cho ly sắp uống!"
                    vfx_args = (ckey, lv, "Khiên Bổ Gan: Giảm -15 điểm cho ly sắp uống!")
                else:
                    for _ in range(lv):
                        game.add_card_to_hand(game.player_hand, "liver")
                    game.last_log = f"💊 Doping Lv.{lv} (-{cost} Xu): Đã tạo {lv} lá Demon's Liver vào tay!"
                    vfx_args = (ckey, lv, f"Tạo {lv} lá Demon's Liver vào tay bài!")
                query.answer("Đã dùng Doping!")
            elif ckey == "doublefist":
                game.phase = "PICK_DOUBLEFIST"
                game.doublefist_first_glass = None
                game.doublefist_from_invite = False
                game.last_log = f"🍻 Double-Fist Lv.{lv} (-{cost} Xu): Hãy chọn lần lượt 2 ly để uống!"
                query.answer("Chọn 2 ly trên bàn!")
                _play_card_vfx(bot, game, ckey, lv, "Chơi lớn — chuẩn bị uống 2 ly!")
                _refresh_scene_message(bot, game)
                _refresh_hand_message(bot, game)
                return
            elif ckey == "pukeykiss":
                if game.diff_key != "rems_victory":
                    game.pukey_kiss_used = True
                transfer = game.player_score if lv == 3 else min(game.player_score, 15 if lv == 1 else 30)
                game.player_score -= transfer
                game.bot_score += transfer
                game.last_log = f"💋 Pukey Kiss Lv.{lv} (-{cost} Xu): Đã chuyển {transfer} điểm say sang cho Rem!"
                vfx_args = (ckey, lv, f"Chuyển thẳng {transfer} điểm say sang cho Rem!")
                query.answer(f"Đã chuyển {transfer} điểm say sang Rem!")
                if game.bot_score >= game.bot_max:
                    end_pukey_kill = True

        if vfx_args:
            _play_card_vfx(bot, game, *vfx_args)
        if end_pukey_kill:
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
            ckey = game.player_hand[c_idx]
            cost = game.get_card_cost(ckey)
            if game.coins < cost:
                game.phase = "SHUFFLE_PLAY"
                game.pending_card_idx = None
                query.answer(f"Không đủ {cost} Xu để dùng thẻ!", show_alert=True)
                _refresh_scene_message(bot, game)
                return

            game.coins -= cost
            game.player_hand.pop(c_idx)
            game.pending_card_idx = None
            game.phase = "SHUFFLE_PLAY"
            lv = game.get_card_level()
            if "taxation" in game.active_rules:
                game.player_score += 3

            if ckey == "blessing":
                mult = {1: 1.5, 2: 2.0, 3: 3.0}[lv]
                game.glasses[gi].mult *= mult
                game.last_log = f"😈 Demon's Blessing Lv.{lv} (-{cost} Xu): Nhân điểm Ly {gi + 1} lên x{mult:g}!"
                query.answer(f"Ly {gi + 1} đã được nhân x{mult:g}!")
                _play_card_vfx(bot, game, ckey, lv, f"Nhân điểm say Ly {gi + 1} lên x{mult:g}!")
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
                game.last_log = f"🪙 Heaven or Hell Lv.{lv} (-{cost} Xu) đã biến đổi Ly {gi + 1}!"
                _play_card_vfx(bot, game, ckey, lv, f"Tung xu biến đổi Ly {gi + 1}!")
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
                _play_card_vfx(bot, game, ckey, lv, f"Đập vỡ Ly {gi + 1} — bạn không phải uống!")
                _resolve_drink_turn(
                    bot, game,
                    player_glasses=[],
                    bot_glasses=bot_pick,
                    bot_bonus_pts=bonus_bot,
                    extra_note=f"👊 Breakthrough Lv.{lv} (-{cost} Xu): Đập vỡ Ly {gi + 1} và bạn không phải uống!",
                )
                return

            if ckey == "bell":
                others = [i for i, g in enumerate(game.glasses) if not g.broken and i != gi]
                if random.random() < 0.50:
                    bot_pick = others
                    bonus_bot = 15 if lv >= 2 else 0
                    query.answer("🔔 Thành công (50%)! Ép Rem uống cả 2 ly còn lại!")
                    _play_card_vfx(bot, game, ckey, lv, "THÀNH CÔNG! Ép Rem uống cả 2 ly còn lại!")
                    _resolve_drink_turn(
                        bot, game,
                        player_glasses=[gi],
                        bot_glasses=bot_pick,
                        bot_bonus_pts=bonus_bot,
                        ignore_bot_defense=(lv == 3),
                        extra_note=f"🔔 Bell of Confusion Lv.{lv} (-{cost} Xu • 50% TRÚNG): Ép Rem uống cả 2 ly còn lại!",
                    )
                else:
                    bot_pick = [random.choice(others)] if others else []
                    query.answer("🔔 Trượt (50%)! Rem né được và chỉ uống 1 ly!")
                    _play_card_vfx(bot, game, ckey, lv, "TRƯỢT! Rem không bị ép và chỉ uống 1 ly!")
                    _resolve_drink_turn(
                        bot, game,
                        player_glasses=[gi],
                        bot_glasses=bot_pick,
                        bot_bonus_pts=0,
                        ignore_bot_defense=False,
                        extra_note=f"🔔 Bell of Confusion Lv.{lv} (-{cost} Xu • 50% TRƯỢT): Rem không bị ép, chỉ uống 1 ly!",
                    )
                return

    # 9.5. Tự chọn ly để soi cho thẻ Check
    m_chk = re.match(r"^dgr_chk\((\d+),(\d+)\)$", data)
    if m_chk:
        gi = int(m_chk.group(2))
        with DGR_LOCK:
            if game.phase != "PICK_CHECK_GLASS":
                return
            if gi < 0 or gi >= len(game.glasses) or game.glasses[gi].broken or game.glasses[gi].revealed:
                query.answer("Ly này không hợp lệ hoặc đã được soi!", show_alert=True)
                return
            g = game.glasses[gi]
            g.revealed = True
            game.check_picks_left = max(0, game.check_picks_left - 1)
            unrevealed_left = [i for i, gl in enumerate(game.glasses) if not gl.broken and not gl.revealed]
            res_msg = f"👁 Ly {gi + 1}: {DRINKS[g.drink_key]['name']} ({game.drink_points(g):+d})"
            if game.check_picks_left <= 0 or not unrevealed_left:
                game.phase = "SHUFFLE_PLAY"
                game.check_picks_left = 0
                game.last_log = f"👁 Đã soi xong! {res_msg}"
            else:
                game.last_log = f"{res_msg} — Còn {game.check_picks_left} lượt chọn ly để soi."
        query.answer(res_msg, show_alert=True)
        _refresh_scene_message(bot, game)
        return

    # 10. Chọn 2 ly cho Double-Fist / Lời mời của Rem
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
            from_invite = game.doublefist_from_invite
            game.doublefist_first_glass = None
            game.doublefist_from_invite = False
            lv = game.get_card_level()
            flat_red = 0 if from_invite else {1: 0, 2: 10, 3: 20}[lv]
        query.answer("🍻 Uống 2 ly!")
        note_txt = (
            "👑 Lời mời của Rem: Bạn uống 2 ly theo yêu cầu!"
            if from_invite
            else f"🍻 Double-Fist Lv.{lv}: Bạn tự uống 2 ly (giảm -{flat_red} tổng điểm)!"
        )
        _resolve_drink_turn(
            bot, game,
            player_glasses=[g1, gi],
            player_flat_reduce=flat_red,
            extra_note=note_txt,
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

 ❍ /drunken*:* Mở menu chọn 6 mức độ khó (gồm Rem's Victory) và bắt đầu đấu rượu với Rem.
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
