import atexit
import base64
import html
import math
import os
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from decimal import Decimal
from io import BytesIO
from typing import Dict, List, Optional, Tuple

import requests
from cachetools import TTLCache
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from requests.adapters import HTTPAdapter
from sqlalchemy import BigInteger, Column, Integer, Numeric, String, text
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import ParseMode, Update
from telegram.error import BadRequest, Unauthorized
from telegram.ext import CallbackContext, CommandHandler, Filters, MessageHandler
from telegram.utils.helpers import mention_html

from FallenRobot import LOGGER, PRIMARY_OWNER_ID, dispatcher, is_bot_owner, updater
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin
from FallenRobot.modules.helper_funcs.extraction import extract_user_and_text
from FallenRobot.modules.sql import BASE, SESSION
from FallenRobot.modules.sql.approve_sql import is_approved

# ==============================================================================
# CÔNG TẮC BẬT / TẮT THẺ ẢNH CẤP ĐỘ (ĐANG KHÓA - ĐỔI THÀNH True ĐỂ MỞ LẠI SAU)
# ==============================================================================
ENABLE_RANK_CARD_IMAGE = False

# ==============================================================================
# CẤU HÌNH API KEYS RENDER / CHỈNH SỬA ẢNH & XOAY VÒNG 10 NODE CLOUDFLARE PROXY
# ==============================================================================
def _parse_csv_env(*env_names: str) -> List[str]:
    items: List[str] = []
    for name in env_names:
        raw = os.environ.get(name, "").strip()
        if raw:
            for part in raw.split(","):
                cleaned = part.strip()
                if cleaned and cleaned not in items:
                    items.append(cleaned)
    return items


POLLINATIONS_API_KEYS = _parse_csv_env("POLLINATIONS_API_KEYS", "POLLINATIONS_API_KEY")
CLOUDFLARE_API_KEYS = _parse_csv_env("CLOUDFLARE_API_KEYS", "CLOUDFLARE_API_KEY")
CLOUDFLARE_ACCOUNT_IDS = _parse_csv_env("CLOUDFLARE_ACCOUNT_IDS", "CLOUDFLARE_ACCOUNT_ID")
HUGGINGFACE_API_KEYS = _parse_csv_env(
    "HUGGINGFACE_API_KEYS", "HUGGINGFACE_API_KEY", "HF_TOKEN"
)

AI_PROXY_URLS = [u.rstrip("/") for u in _parse_csv_env("AI_PROXY_URLS", "AI_PROXY_URL")]
AI_PROXY_SECRET = os.environ.get("AI_PROXY_SECRET", "").strip()

# Giữ nguyên biến tương thích ngược cho các module khác import trực tiếp
POLLINATIONS_API_KEY = POLLINATIONS_API_KEYS[0] if POLLINATIONS_API_KEYS else ""
CLOUDFLARE_API_KEY = CLOUDFLARE_API_KEYS[0] if CLOUDFLARE_API_KEYS else ""
CLOUDFLARE_ACCOUNT_ID = CLOUDFLARE_ACCOUNT_IDS[0] if CLOUDFLARE_ACCOUNT_IDS else ""
HUGGINGFACE_API_KEY = HUGGINGFACE_API_KEYS[0] if HUGGINGFACE_API_KEYS else ""

_IMG_API_LOCK = threading.Lock()
_IMG_API_INDEX = 0
_CF_NODE_INDEX = 0
_POLLINATIONS_KEY_INDEX = 0
_HF_KEY_INDEX = 0
_IMG_ERR_REPORT_TS: Dict[str, float] = {}
_IMG_ERR_COOLDOWN = 900.0

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=12, pool_maxsize=24, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)


def _get_rotated_cf_nodes() -> List[Tuple[int, str, str, str]]:
    """
    Trả về danh sách các node Cloudflare đã xoay vòng theo Round-Robin:
    Mỗi phần tử gồm: (node_index, proxy_url, account_id, cf_api_key).
    Đảm bảo proxy_url[i] luôn khớp đúng account_id[i] và cf_api_key[i].
    """
    global _CF_NODE_INDEX
    n_proxies = len(AI_PROXY_URLS)
    n_accs = len(CLOUDFLARE_ACCOUNT_IDS)
    total = max(n_proxies, n_accs)
    if total == 0:
        return []

    nodes: List[Tuple[int, str, str, str]] = []
    for i in range(total):
        p_url = AI_PROXY_URLS[i % n_proxies] if n_proxies > 0 else ""
        acc_id = (
            CLOUDFLARE_ACCOUNT_IDS[i]
            if i < n_accs
            else (CLOUDFLARE_ACCOUNT_IDS[i % n_accs] if n_accs > 0 else "")
        )
        cf_key = (
            CLOUDFLARE_API_KEYS[i]
            if i < len(CLOUDFLARE_API_KEYS)
            else (CLOUDFLARE_API_KEYS[i % len(CLOUDFLARE_API_KEYS)] if CLOUDFLARE_API_KEYS else "")
        )
        nodes.append((i + 1, p_url, acc_id, cf_key))

    with _IMG_API_LOCK:
        start_idx = _CF_NODE_INDEX % len(nodes)
        _CF_NODE_INDEX += 1

    return nodes[start_idx:] + nodes[:start_idx]


def call_cloudflare_image_rotated(
    prompt_desc: str,
    http_session: Optional[requests.Session] = None,
    timeout: int = 16,
    max_nodes_try: int = 3,
    raw_jpg_bytes: Optional[bytes] = None,
) -> Tuple[Optional[bytes], Optional[str]]:
    """
    Hàm dùng chung cho cả ranking.py và notes.py (/qnote):
    Gọi Cloudflare Workers AI xoay vòng qua tối đa `max_nodes_try` node trong 10 Proxy Workers.
    - Nếu truyền `raw_jpg_bytes`: gọi img2img (`@cf/runwayml/stable-diffusion-v1-5-img2img`).
    - Nếu không truyền `raw_jpg_bytes`: gọi text2img (`@cf/black-forest-labs/flux-1-schnell` / SDXL-Lightning).
    """
    nodes = _get_rotated_cf_nodes()
    if not nodes:
        return None, "Thiếu CLOUDFLARE_ACCOUNT_IDS hoặc AI_PROXY_URLS"

    sess = http_session or _HTTP_SESSION
    last_err = ""

    for node_idx, p_url, acc_id, cf_key in nodes[:max_nodes_try]:
        if not acc_id:
            continue
        auth_token = cf_key or ("proxy_managed" if p_url else "")
        if not auth_token:
            continue

        base_url = f"{p_url}/cloudflare" if p_url else "https://api.cloudflare.com/client/v4"
        headers = {
            "Authorization": f"Bearer {auth_token}",
            "Content-Type": "application/json",
        }
        if p_url and AI_PROXY_SECRET:
            headers["x-proxy-secret"] = AI_PROXY_SECRET

        if raw_jpg_bytes is not None:
            b64_img = base64.b64encode(raw_jpg_bytes).decode("ascii")
            model_attempts = [
                (
                    "@cf/runwayml/stable-diffusion-v1-5-img2img",
                    {
                        "prompt": prompt_desc,
                        "image_b64": b64_img,
                        "strength": 0.15,
                        "num_steps": 12,
                    },
                )
            ]
        else:
            model_attempts = [
                ("@cf/black-forest-labs/flux-1-schnell", {"prompt": prompt_desc}),
                ("@cf/bytedance/stable-diffusion-xl-lightning", {"prompt": prompt_desc}),
            ]

        for model_id, payload in model_attempts:
            try:
                url = f"{base_url}/accounts/{acc_id}/ai/run/{model_id}"
                resp = sess.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=timeout,
                )
                if resp.status_code != 200 or not resp.content:
                    last_err = (
                        f"Node #{node_idx} ({model_id}) -> HTTP {resp.status_code}: {resp.text[:140]}"
                    )
                    continue

                if "image" not in resp.headers.get("Content-Type", ""):
                    try:
                        b64_res = (resp.json().get("result") or {}).get("image")
                        if b64_res:
                            return base64.b64decode(b64_res), None
                    except Exception:
                        pass
                    last_err = (
                        f"Node #{node_idx} ({model_id}) -> Phản hồi không chứa dữ liệu ảnh"
                    )
                    continue

                return resp.content, None
            except Exception as exc:
                last_err = f"Node #{node_idx} ({model_id}) -> {exc}"

    return None, last_err


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL CHO HỆ THỐNG TU TIÊN (THẾ GIỚI HOÀN MỸ)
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
BASE_XP_PER_MSG = 15
MAX_XP_PER_MSG = 500

# ==============================================================================
# BỘ ĐỆM TỐI ƯU HÓA DATABASE (BATCHING TRÊN RAM - GHI DB MỖI 30 GIÂY)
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


# ==============================================================================
# HỆ THỐNG CẢNH GIỚI THẾ GIỚI HOÀN MỸ (LV.1 -> LV.999 TIÊN ĐẾ)
# ==============================================================================
# Mỗi phần tử: (min_lv, max_lv, major_stage, realm_name, sub_stages_list, energy_unit)
REALM_PROGRESSION = [
    # --- 1. PHÀM CẢNH (Lv.1 - 399) -> Đơn vị: Linh Khí ---
    (
        1, 69, "Phàm Cảnh", "Bàn Huyết Cảnh",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Viên mãn"],
        "Linh Khí",
    ),
    (
        70, 149, "Phàm Cảnh", "Động Thiên Cảnh",
        [
            "1 Động Thiên", "2 Động Thiên", "3 Động Thiên",
            "4 Động Thiên", "5 Động Thiên", "6 Động Thiên",
            "7 Động Thiên", "8 Động Thiên", "9 Động Thiên",
        ],
        "Linh Khí",
    ),
    (
        150, 219, "Phàm Cảnh", "Hóa Linh Cảnh",
        ["Nhục Thân Thành Linh", "Tái Tạo Chân Ngã", "Động Thiên Dưỡng Linh"],
        "Linh Khí",
    ),
    (
        220, 279, "Phàm Cảnh", "Minh Văn Cảnh",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Đỉnh phong"],
        "Linh Khí",
    ),
    (
        280, 339, "Phàm Cảnh", "Liệt Trận Cảnh",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Đỉnh phong"],
        "Linh Khí",
    ),
    (
        340, 399, "Phàm Cảnh", "Tôn Giả Cảnh",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Viên mãn"],
        "Linh Khí",
    ),

    # --- 2. THẦN CẢNH (Lv.400 - 799) -> Đơn vị: Thần Tinh ---
    (
        400, 449, "Thần Cảnh", "Thần Hỏa Cảnh (Ngụy Thần)",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Đỉnh phong"],
        "Thần Tinh",
    ),
    (
        450, 499, "Thần Cảnh", "Chân Nhất Cảnh (Chân Thần)",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Viên mãn"],
        "Thần Tinh",
    ),
    (
        500, 539, "Thần Cảnh", "Thánh Tế Cảnh",
        [],
        "Thần Tinh",
    ),
    (
        540, 599, "Thần Cảnh", "Thiên Thần Cảnh",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Đỉnh phong"],
        "Thần Tinh",
    ),
    (
        600, 659, "Thần Cảnh", "Hư Đạo Cảnh",
        ["1 đạo Tiên Khí", "2 đạo Tiên Khí", "3 đạo Tiên Khí"],
        "Thần Tinh",
    ),
    (
        660, 709, "Thần Cảnh", "Trảm Ngã Cảnh",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Viên mãn"],
        "Thần Tinh",
    ),
    (
        710, 759, "Thần Cảnh", "Độn Nhất Cảnh",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Đỉnh phong"],
        "Thần Tinh",
    ),
    (
        760, 799, "Thần Cảnh", "Chí Tôn Cảnh",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Đỉnh phong"],
        "Thần Tinh",
    ),

    # --- 3. TIÊN ĐẠO (Lv.800 - 999+) -> Đơn vị: Tiên Khí / Hỗn Độn Khí ---
    (
        800, 879, "Tiên Đạo", "Chân Tiên",
        ["Sơ kỳ", "Trung kỳ", "Hậu kỳ", "Đỉnh phong"],
        "Tiên Khí",
    ),
    (
        880, 949, "Tiên Đạo", "Tiên Vương (Bất Hủ Chi Vương)",
        ["Tiên Vương", "Tiên Vương Tuyệt Đỉnh", "Tiên Vương Cự Đầu"],
        "Tiên Khí",
    ),
    (
        950, 998, "Tiên Đạo", "Chuẩn Tiên Đế",
        [],
        "Tiên Khí",
    ),
    (
        999, 10**9, "Tiên Đạo", "Tiên Đế",
        [],
        "Hỗn Độn Khí",
    ),
]


def _strip_accents_lower(text: str) -> str:
    if not text:
        return ""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    ascii_str = "".join(c for c in nfkd if not unicodedata.combining(c))
    return " ".join(ascii_str.lower().split())


def resolve_realm_by_query(query: str) -> Optional[Tuple[int, str, str]]:
    """
    Tìm cảnh giới theo tên nhập vào (hỗ trợ cả có dấu, không dấu, tên tắt).
    Trả về (min_level, full_display_title, energy_unit) hoặc None.
    """
    norm_q = _strip_accents_lower(query)
    if not norm_q:
        return None

    # Ưu tiên khớp chính xác tên cảnh giới hoặc tiểu cảnh giới trước
    candidates: List[Tuple[int, str, str, str]] = []
    for min_lv, max_lv, major, realm_name, subs, unit in REALM_PROGRESSION:
        base_clean = _strip_accents_lower(realm_name.split("(")[0].strip())
        full_clean = _strip_accents_lower(realm_name)
        candidates.append((min_lv, f"{major} • {realm_name}", unit, base_clean))
        if full_clean != base_clean:
            candidates.append((min_lv, f"{major} • {realm_name}", unit, full_clean))

        if subs:
            span = max_lv - min_lv + 1
            for idx, sub in enumerate(subs):
                sub_start = min_lv + (idx * span) // len(subs)
                sub_title = f"{major} • {realm_name} ({sub})"
                candidates.append((sub_start, sub_title, unit, _strip_accents_lower(sub)))
                candidates.append(
                    (sub_start, sub_title, unit, _strip_accents_lower(f"{base_clean} {sub}"))
                )

    # Sắp xếp từ khóa dài trước để tránh "tiên đế" khớp nhầm vào "chuẩn tiên đế"
    for min_lv, title, unit, key in candidates:
        if norm_q == key:
            return min_lv, title, unit

    # Khớp theo tiền tố / cụm từ
    for min_lv, title, unit, key in sorted(candidates, key=lambda x: len(x[3]), reverse=True):
        if norm_q in key or key in norm_q:
            return min_lv, title, unit

    return None


def get_cultivation_details(level: int) -> Tuple[str, str, str]:
    """
    Trả về (dai_canh_gioi, ten_canh_gioi_day_du, don_vi_nang_luong) theo cấp độ hiện tại.
    """
    lvl = max(1, int(level))
    for min_lv, max_lv, major, realm_name, subs, unit in REALM_PROGRESSION:
        if min_lv <= lvl <= max_lv:
            if not subs:
                return major, f"{major} • {realm_name}", unit
            span = max_lv - min_lv + 1
            sub_idx = min(len(subs) - 1, ((lvl - min_lv) * len(subs)) // span)
            sub_name = subs[sub_idx]
            return major, f"{major} • {realm_name} — <i>{sub_name}</i>", unit

    return "Tiên Đạo", "Tiên Đạo • Tiên Đế", "Hỗn Độn Khí"


def get_energy_gain_per_msg(level: int) -> int:
    """
    Tăng lượng Linh Khí / Thần Tinh / Tiên Khí / Hỗn Độn Khí nhận được mỗi tin nhắn
    dựa trên cấp độ hiện tại của tu sĩ: 15 + (level // 10) * 5 (tối đa 500/tin).
    """
    lvl = max(1, int(level))
    return min(MAX_XP_PER_MSG, BASE_XP_PER_MSG + (lvl // 10) * 5)


def _report_ranking_api_error_to_owner(bot, provider_name: str, detail: str):
    """Gửi thông báo lỗi API key render ảnh về chat riêng với Owner."""
    if not PRIMARY_OWNER_ID or not bot:
        return

    now = time.time()
    err_key = f"ranking:{provider_name}"
    with _IMG_API_LOCK:
        last_ts = _IMG_ERR_REPORT_TS.get(err_key, 0.0)
        if (now - last_ts) < _IMG_ERR_COOLDOWN:
            return
        if len(_IMG_ERR_REPORT_TS) > 50:
            _IMG_ERR_REPORT_TS.clear()
        _IMG_ERR_REPORT_TS[err_key] = now

    safe_detail = html.escape((detail or "Không có phản hồi / Timeout")[:280])
    msg_text = (
        f"⚠️ <b>CẢNH BÁO LỖI API KEY — MODULE ĐẠI ĐẠO (TU TIÊN)</b>\n\n"
        f"• <b>Nhà cung cấp:</b> {html.escape(provider_name)}\n"
        f"• <b>Chi tiết lỗi:</b> <code>{safe_detail}</code>\n"
        f"• <b>Xử lý:</b> Bot đã tự động xoay vòng sang node/API render ảnh khác hoặc dùng bộ vẽ dự phòng."
    )
    try:
        bot.send_message(
            chat_id=int(PRIMARY_OWNER_ID),
            text=msg_text,
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        LOGGER.warning(f"Không thể gửi báo lỗi API Ranking về Owner: {exc}")


def _get_cached_user_avatar(bot, user_id: int) -> Optional[bytes]:
    with _AVATAR_CACHE_LOCK:
        if user_id in _AVATAR_CACHE:
            return _AVATAR_CACHE[user_id]

    resized_bytes: Optional[bytes] = None
    try:
        photos = bot.get_user_profile_photos(user_id, limit=1)
        if photos.total_count > 0:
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
    expired_keys = [
        k for k, ts in RANK_USER_COOLDOWN.items() if (now - ts) >= RANK_COOLDOWN_SECONDS
    ]
    for k in expired_keys:
        RANK_USER_COOLDOWN.pop(k, None)

    if len(RANK_USER_COOLDOWN) >= MAX_RANK_COOLDOWN_ENTRIES:
        drop_count = max(1, len(RANK_USER_COOLDOWN) // 5)
        for k in list(RANK_USER_COOLDOWN.keys())[:drop_count]:
            RANK_USER_COOLDOWN.pop(k, None)


def flush_xp_buffer_to_db():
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
                            GroupUserRank.chat_id == str(chat_id_str),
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
                LOGGER.warning(f"Lỗi khi đồng bộ batch tu vi xuống DB: {e}")
                SESSION.rollback()
                break
            finally:
                SESSION.remove()


def _xp_flush_job(context: CallbackContext):
    flush_xp_buffer_to_db()


atexit.register(flush_xp_buffer_to_db)


def xp_required_for_level(n: int) -> int:
    """Công thức tích lũy cần để đột phá cấp n: E(n) = 100 + 20*(n - 1) + 5*(n - 1)^2"""
    n = max(1, int(n))
    return 100 + 20 * (n - 1) + 5 * ((n - 1) ** 2)


def total_xp_to_reach_level(target_level: int) -> int:
    """Tổng lượng khí/tinh tối thiểu cần tích lũy để đạt tới đầu cấp độ target_level (Lv.1 = 0)."""
    lvl = max(1, int(target_level))
    if lvl <= 1:
        return 0
    m = lvl - 1
    return 100 * m + 10 * m * (m - 1) + (5 * (m - 1) * m * (2 * m - 1)) // 6


def get_level_info(total_xp: int):
    total_xp = max(0, int(total_xp))

    if total_xp > 10000:
        est = max(1, int((total_xp * 3 / 5) ** (1 / 3)) - 3)
        cum = total_xp_to_reach_level(est)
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
            gain_per_msg = get_energy_gain_per_msg(level)
            remaining_msgs = (remaining_xp + gain_per_msg - 1) // gain_per_msg
            return level, rem, req, remaining_msgs
        rem -= req
        level += 1


def format_big_number(val: int) -> str:
    val = int(val)
    if val < 10**15:
        return f"{val:,}"
    s = str(val)
    return f"{s[0]}.{s[1:4]}e+{len(s) - 1}"


def _is_supreme_cultivator(chat, user_id: int) -> bool:
    """Kiểm tra người dùng có phải Creator của nhóm hoặc OWNER_ID của bot không."""
    if is_bot_owner(user_id):
        return True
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
    return int(PRIMARY_OWNER_ID) if PRIMARY_OWNER_ID else None


def _delete_msg_job(context: CallbackContext):
    chat_id, msg_id = context.job.context
    try:
        context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
    except BadRequest:
        pass


# ==============================================================================
# CỘNG NĂNG LƯỢNG TU LUYỆN QUA BỘ ĐỆM RAM (TĂNG THEO CẤP ĐỘ HIỆN TẠI)
# ==============================================================================
def _get_current_user_total_xp(chat_id_str: str, user_id: int) -> int:
    key = (chat_id_str, user_id)
    with BUFFER_LOCK:
        pending_xp = XP_WRITE_BUFFER.get(key, [0, 0])[0]

    db_xp = 0
    with RANK_DB_LOCK:
        try:
            row = (
                SESSION.query(GroupUserRank.xp)
                .filter(
                    GroupUserRank.chat_id == chat_id_str,
                    GroupUserRank.user_id == user_id,
                )
                .first()
            )
            if row and row[0] is not None:
                db_xp = int(row[0])
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()

    return db_xp + pending_xp


def count_xp_activity(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user

    if not chat or not user or user.is_bot or user.id == 777000:
        return

    if chat.type in ("group", "supergroup"):
        chat_id_str = str(chat.id)
        key = (chat_id_str, user.id)

        # Tính tốc độ hấp thụ năng lượng dựa trên cấp độ hiện tại của tu sĩ
        cur_total_xp = _get_current_user_total_xp(chat_id_str, user.id)
        cur_lvl, _, _, _ = get_level_info(cur_total_xp)
        gain = get_energy_gain_per_msg(cur_lvl)

        with BUFFER_LOCK:
            if key in XP_WRITE_BUFFER:
                XP_WRITE_BUFFER[key][0] += gain
                XP_WRITE_BUFFER[key][1] += 1
            else:
                XP_WRITE_BUFFER[key] = [gain, 1]


# ==============================================================================
# LỆNH ẨN /buffxp, /bufflv, /buffcanhgioi (CHỈ CREATOR / OWNER SỬ DỤNG)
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
        LOGGER.warning(f"Không thể gửi thông báo qua PM cho {user_id}: {exc}")
        return False


def _resolve_creator_buff_args(
    update: Update,
    context: CallbackContext,
    cmd_name: str,
    private_usage_html: str,
    group_usage_html: str,
) -> Optional[Tuple[object, int, int, int, str]]:
    """
    Trả về (target_chat, target_chat_id, notify_user_id, target_user_id, raw_value_str)
    nếu người gọi là Creator/Owner hợp lệ; ngược lại tự báo lỗi và trả về None.
    """
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args or []

    if not chat or not user or not message:
        return None

    if chat.type == "private":
        if len(args) < 3:
            message.reply_text(private_usage_html, parse_mode=ParseMode.HTML)
            return None

        try:
            target_chat_id = int(args[0])
            target_id = int(args[1])
            value_str = " ".join(args[2:]).strip()
        except ValueError:
            message.reply_text(
                "❌ <code>id_chat</code> và <code>id_tele</code> phải là số nguyên.",
                parse_mode=ParseMode.HTML,
            )
            return None

        try:
            target_chat = context.bot.get_chat(target_chat_id)
        except Exception:
            message.reply_text("❌ Không tìm thấy đạo tràng (nhóm) này hoặc bot chưa có mặt trong nhóm.")
            return None

        if target_chat.type not in ("group", "supergroup") or not _is_supreme_cultivator(
            target_chat, user.id
        ):
            message.reply_text("⛔ Lệnh này chỉ dành cho Thượng Thương Chi Thượng (Creator/Owner) của nhóm đó.")
            return None

        return target_chat, target_chat_id, user.id, target_id, value_str

    if chat.type in ("group", "supergroup"):
        if user.id == 1087968824:
            creator_id = _get_chat_creator_id(chat)
            if not creator_id:
                return None
            notify_user_id = creator_id
        else:
            if not _is_supreme_cultivator(chat, user.id):
                return None
            notify_user_id = user.id

        target_id, value_str = extract_user_and_text(message, args)

        try:
            message.delete()
        except Exception:
            pass

        if not target_id or not value_str or not value_str.strip():
            _send_pm_notice(context, notify_user_id, group_usage_html)
            return None

        return chat, chat.id, notify_user_id, target_id, value_str.strip()

    return None


def buffxp_command(update: Update, context: CallbackContext):
    resolved = _resolve_creator_buff_args(
        update=update,
        context=context,
        cmd_name="buffxp",
        private_usage_html=(
            "Cú pháp trong chat riêng:\n"
            "<code>/buffxp &lt;id_chat&gt; &lt;id_tele&gt; &lt;x&gt;</code>\n"
            "Hoặc dùng trực tiếp trong nhóm của bạn: <code>/buffxp @username/id x</code> (hoặc reply tin nhắn).\n"
            "<i>(Lượng năng lượng ban tặng = x × 100)</i>"
        ),
        group_usage_html=(
            "⚠️ Sai cú pháp <code>/buffxp</code>!\n"
            "• Trong nhóm: <code>/buffxp @username_hoặc_id x</code> (hoặc reply tin nhắn + <code>/buffxp x</code>)\n"
            "• Lượng năng lượng ban tặng = <code>x × 100</code>."
        ),
    )
    if not resolved:
        return

    chat = update.effective_chat
    target_chat, target_chat_id, notify_user_id, target_id, power_str = resolved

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
                        "❌ Lỗi kết nối database khi truyền công lực, vui lòng thử lại!",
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
                    "❌ Không thể ghi tu vi vào database (giá trị vượt giới hạn lưu trữ).",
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
    _, full_realm, energy_unit = get_cultivation_details(new_level)
    target_mention = mention_html(target_id, html.escape(target_name))
    chat_title = html.escape(target_chat.title or str(target_chat_id))

    report_text = (
        f"⚡ <b>BAN THƯỞNG {energy_unit.upper()} THÀNH CÔNG</b>\n"
        f"• Đạo tràng: <b>{chat_title}</b> (<code>{target_chat_id}</code>)\n"
        f"• Tu sĩ: {target_mention} (<code>{target_id}</code>)\n"
        f"• Đã truyền: <b>{x_val:,} × 100</b> = <code>{format_big_number(added_xp)}</code> {energy_unit}\n"
        f"• Tổng tích lũy: <code>{format_big_number(new_total_xp)}</code> {energy_unit}\n"
        f"• Cảnh giới hiện tại: <b>Cấp {new_level} — {full_realm}</b>"
    )

    sent_pm = _send_pm_notice(context, notify_user_id, report_text)
    if not sent_pm and chat.type in ("group", "supergroup"):
        warn = context.bot.send_message(
            chat_id=chat.id,
            text="⚠️ Đã truyền công lực xong nhưng chưa thể gửi mật thư cho bạn. Hãy mở chat riêng với bot và bấm /start!",
            skip_cleanup=True,
        )
        if warn and context.job_queue:
            context.job_queue.run_once(
                _delete_msg_job,
                when=10,
                context=(chat.id, warn.message_id),
            )


def _apply_target_level_to_user(
    update: Update,
    context: CallbackContext,
    target_chat,
    target_chat_id: int,
    notify_user_id: int,
    target_id: int,
    target_lv: int,
    header_title: str,
):
    """Hàm dùng chung để đẩy tu sĩ lên mốc cấp độ target_lv."""
    chat = update.effective_chat
    required_total_xp = total_xp_to_reach_level(target_lv)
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
                old_xp = (int(rank_row.xp or 0) if rank_row else 0) + pending[0]
                old_lv, _, _, _ = get_level_info(old_xp)
                _, _, energy_unit = get_cultivation_details(target_lv)

                if old_xp >= required_total_xp:
                    if rank_row:
                        rank_row.xp = Decimal(old_xp)
                        rank_row.messages = int(rank_row.messages or 0) + pending[1]
                    SESSION.commit()
                    _send_pm_notice(
                        context,
                        notify_user_id,
                        f"ℹ️ Tu sĩ <code>{target_id}</code> hiện đã đạt <b>Cấp {old_lv}</b> "
                        f"(<code>{format_big_number(old_xp)} {energy_unit}</code>), cao hơn hoặc bằng mốc <b>Cấp {target_lv}</b>.",
                    )
                    return

                added_xp = required_total_xp - old_xp
                if not rank_row:
                    rank_row = GroupUserRank(
                        str(target_chat_id),
                        target_id,
                        xp=Decimal(required_total_xp),
                        messages=pending[1],
                    )
                    SESSION.add(rank_row)
                else:
                    rank_row.xp = Decimal(required_total_xp)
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
                        "❌ Lỗi kết nối database khi đột phá cảnh giới, vui lòng thử lại!",
                    )
                    return
            except Exception as exc:
                LOGGER.warning(f"Lỗi khi cập nhật cấp độ/cảnh giới: {exc}")
                SESSION.rollback()
                SESSION.remove()
                with BUFFER_LOCK:
                    XP_WRITE_BUFFER[key] = pending
                _send_pm_notice(
                    context,
                    notify_user_id,
                    "❌ Không thể cập nhật tu vi vào database.",
                )
                return
            finally:
                SESSION.remove()

    try:
        target_member = target_chat.get_member(target_id)
        target_name = target_member.user.full_name or target_member.user.first_name
    except Exception:
        target_name = str(target_id)

    new_level, _, _, _ = get_level_info(required_total_xp)
    _, full_realm, energy_unit = get_cultivation_details(new_level)
    target_mention = mention_html(target_id, html.escape(target_name))
    chat_title = html.escape(target_chat.title or str(target_chat_id))

    report_text = (
        f"🚀 <b>{html.escape(header_title)}</b>\n"
        f"• Đạo tràng: <b>{chat_title}</b> (<code>{target_chat_id}</code>)\n"
        f"• Tu sĩ: {target_mention} (<code>{target_id}</code>)\n"
        f"• Cảnh giới: Cấp {old_lv} ➔ <b>Cấp {new_level} ({full_realm})</b>\n"
        f"• {energy_unit} đã bù thêm: <code>+{format_big_number(added_xp)}</code> {energy_unit}\n"
        f"• Tổng tích lũy hiện tại: <code>{format_big_number(required_total_xp)}</code> {energy_unit}"
    )

    sent_pm = _send_pm_notice(context, notify_user_id, report_text)
    if not sent_pm and chat.type in ("group", "supergroup"):
        warn = context.bot.send_message(
            chat_id=chat.id,
            text="⚠️ Đã đột phá cảnh giới xong nhưng chưa thể gửi mật thư cho bạn. Hãy mở chat riêng với bot và bấm /start!",
            skip_cleanup=True,
        )
        if warn and context.job_queue:
            context.job_queue.run_once(
                _delete_msg_job,
                when=10,
                context=(chat.id, warn.message_id),
            )


def bufflv_command(update: Update, context: CallbackContext):
    """Lệnh ẩn /bufflv: Buff thành viên lên thẳng cấp độ mong muốn."""
    resolved = _resolve_creator_buff_args(
        update=update,
        context=context,
        cmd_name="bufflv",
        private_usage_html=(
            "Cú pháp trong chat riêng:\n"
            "<code>/bufflv &lt;id_chat&gt; &lt;id_tele&gt; &lt;lv_muốn_buff_đến&gt;</code>\n"
            "Hoặc dùng trực tiếp trong nhóm của bạn: <code>/bufflv @username/id &lt;lv&gt;</code> (hoặc reply tin nhắn)."
        ),
        group_usage_html=(
            "⚠️ Sai cú pháp <code>/bufflv</code>!\n"
            "• Trong nhóm: <code>/bufflv @username_hoặc_id &lt;lv&gt;</code> (hoặc reply tin nhắn + <code>/bufflv &lt;lv&gt;</code>)."
        ),
    )
    if not resolved:
        return

    target_chat, target_chat_id, notify_user_id, target_id, lv_str = resolved

    try:
        target_lv = int(lv_str.strip().split()[0])
        if target_lv < 1 or target_lv > 100000:
            raise ValueError
    except ValueError:
        _send_pm_notice(
            context,
            notify_user_id,
            "❌ Cấp độ muốn đột phá đến phải là số nguyên từ <code>1</code> đến <code>100,000</code>.",
        )
        return

    _apply_target_level_to_user(
        update=update,
        context=context,
        target_chat=target_chat,
        target_chat_id=target_chat_id,
        notify_user_id=notify_user_id,
        target_id=target_id,
        target_lv=target_lv,
        header_title="ĐỘT PHÁ CẤP ĐỘ THÀNH CÔNG",
    )


def buffcanhgioi_command(update: Update, context: CallbackContext):
    """Lệnh ẩn /buffcanhgioi: Buff tu sĩ lên cấp độ khởi đầu của cảnh giới chỉ định."""
    resolved = _resolve_creator_buff_args(
        update=update,
        context=context,
        cmd_name="buffcanhgioi",
        private_usage_html=(
            "Cú pháp trong chat riêng:\n"
            "<code>/buffcanhgioi &lt;id_chat&gt; &lt;id_tele&gt; &lt;tên cảnh giới&gt;</code>\n"
            "Hoặc dùng trực tiếp trong nhóm: <code>/buffcanhgioi @username/id &lt;tên cảnh giới&gt;</code>\n"
            "• Ví dụ: <code>Tiên Đế</code>, <code>Chuẩn Tiên Đế</code>, <code>Tiên Vương</code>, <code>Chí Tôn</code>, <code>Hư Đạo</code>, <code>Động Thiên</code>..."
        ),
        group_usage_html=(
            "⚠️ Sai cú pháp <code>/buffcanhgioi</code>!\n"
            "• Trong nhóm: <code>/buffcanhgioi @username_hoặc_id &lt;tên cảnh giới&gt;</code> (hoặc reply tin nhắn + <code>/buffcanhgioi &lt;tên cảnh giới&gt;</code>)\n"
            "• Ví dụ: <code>/buffcanhgioi @user Tiên Đế</code> hoặc <code>/buffcanhgioi @user Chí Tôn</code>."
        ),
    )
    if not resolved:
        return

    target_chat, target_chat_id, notify_user_id, target_id, realm_query = resolved
    matched = resolve_realm_by_query(realm_query)
    if not matched:
        _send_pm_notice(
            context,
            notify_user_id,
            f"❌ Không nhận diện được cảnh giới <code>{html.escape(realm_query)}</code>.\n"
            f"• Các cảnh giới hỗ trợ: <i>Bàn Huyết, Động Thiên, Hóa Linh, Minh Văn, Liệt Trận, Tôn Giả, Thần Hỏa, Chân Nhất, Thánh Tế, Thiên Thần, Hư Đạo, Trảm Ngã, Độn Nhất, Chí Tôn, Chân Tiên, Tiên Vương, Chuẩn Tiên Đế, Tiên Đế</i>.",
        )
        return

    min_lv, matched_title, _ = matched
    _apply_target_level_to_user(
        update=update,
        context=context,
        target_chat=target_chat,
        target_chat_id=target_chat_id,
        notify_user_id=notify_user_id,
        target_id=target_id,
        target_lv=min_lv,
        header_title=f"PHI THĂNG {matched_title.upper()}",
    )


# ==============================================================================
# CƠ CHẾ RENDER & CHỈNH SỬA THẺ CẤP ĐỘ (GIỮ NGUYÊN ĐỂ MỞ KHÓA KHI CẦN)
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
    blur_radius: int = 6,
):
    text = _normalize_vn_text(text)
    glow_layer = Image.new("RGBA", base_img.size, (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow_layer)
    x, y = int(pos[0]), int(pos[1])
    for dx, dy in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
        g_draw.text((x + dx, y + dy), text, font=font, fill=(15, 23, 52, 185))
    g_draw.text((x, y), text, font=font, fill=glow_color)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    base_img.alpha_composite(glow_layer)

    draw = ImageDraw.Draw(base_img)
    draw.text((x, y), text, font=font, fill=fill_color)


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


def _try_api_refine_rank_card(
    bot, raw_jpg_bytes: bytes, prompt_desc: str
) -> Optional[bytes]:
    global _IMG_API_INDEX, _POLLINATIONS_KEY_INDEX, _HF_KEY_INDEX

    def _call_pollinations() -> Tuple[Optional[bytes], Optional[str]]:
        global _POLLINATIONS_KEY_INDEX
        if not POLLINATIONS_API_KEYS:
            return None, "Thiếu POLLINATIONS_API_KEY"
        with _IMG_API_LOCK:
            k_idx = _POLLINATIONS_KEY_INDEX % len(POLLINATIONS_API_KEYS)
            _POLLINATIONS_KEY_INDEX += 1
        p_key = POLLINATIONS_API_KEYS[k_idx]
        try:
            encoded_prompt = urllib.parse.quote(prompt_desc)
            url = (
                f"https://gen.pollinations.ai/image/{encoded_prompt}"
                f"?model=flux&width=1200&height=410&nologo=true"
            )
            resp = _HTTP_SESSION.get(
                url,
                headers={"Authorization": f"Bearer {p_key}"},
                timeout=15,
            )
            if resp.status_code != 200 or not resp.content:
                return None, f"HTTP {resp.status_code}: {resp.text[:140]}"
            if "image" not in resp.headers.get("Content-Type", ""):
                return None, f"Phản hồi không phải ảnh: {resp.text[:140]}"
            return resp.content, None
        except Exception as exc:
            return None, str(exc)

    def _call_cloudflare_img() -> Tuple[Optional[bytes], Optional[str]]:
        return call_cloudflare_image_rotated(
            prompt_desc=prompt_desc,
            http_session=_HTTP_SESSION,
            timeout=18,
            max_nodes_try=3,
            raw_jpg_bytes=raw_jpg_bytes,
        )

    def _call_huggingface_img() -> Tuple[Optional[bytes], Optional[str]]:
        global _HF_KEY_INDEX
        if not HUGGINGFACE_API_KEYS:
            return None, "Thiếu HUGGINGFACE_API_KEY"
        with _IMG_API_LOCK:
            k_idx = _HF_KEY_INDEX % len(HUGGINGFACE_API_KEYS)
            _HF_KEY_INDEX += 1
        hf_key = HUGGINGFACE_API_KEYS[k_idx]
        try:
            url = "https://router.huggingface.co/hf-inference/models/stabilityai/stable-diffusion-xl-refiner-1.0"
            resp = _HTTP_SESSION.post(
                url,
                headers={
                    "Authorization": f"Bearer {hf_key}",
                    "Content-Type": "image/jpeg",
                },
                data=raw_jpg_bytes,
                timeout=18,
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
        ("Cloudflare Image AI (10-Node Proxy)", _call_cloudflare_img),
        ("HuggingFace Image API", _call_huggingface_img),
    ]

    with _IMG_API_LOCK:
        start_idx = _IMG_API_INDEX % len(providers)
        _IMG_API_INDEX += 1

    ordered = providers[start_idx:] + providers[:start_idx]
    for label, fn in ordered:
        img_bytes, err = fn()
        if img_bytes:
            return img_bytes
        if err and not err.startswith("Thiếu "):
            _report_ranking_api_error_to_owner(bot, label, err)

    return None


def generate_anime_rank_card(
    name: str,
    level: int,
    rank_pos: int,
    cur_xp: int,
    req_xp: int,
    avatar_bytes: Optional[bytes] = None,
    is_creator: bool = False,
    bot=None,
    use_external_api: bool = False,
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
        draw.ellipse(
            [cx - 110, cy - 110, cx + 110, cy + 110],
            outline=(240, 249, 255, 255),
            width=5,
        )

    clean_name = _normalize_vn_text(name) or "Tu Sĩ"

    avatar_img = None
    if avatar_bytes:
        try:
            with Image.open(BytesIO(avatar_bytes)) as av_raw:
                if av_raw.size != (av_size, av_size):
                    avatar_img = av_raw.convert("RGBA").resize(
                        (av_size, av_size), Image.LANCZOS
                    )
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
        av_draw.text(
            ((av_size - tw) // 2, (av_size - th) // 2 - 10),
            initial,
            fill=(255, 255, 255, 255),
            font=f_init,
        )

    mask = Image.new("L", (av_size, av_size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, av_size, av_size], fill=255)
    card.paste(avatar_img, (av_x, av_y), mask)

    dot_r = 15
    dot_cx, dot_cy = av_x + av_size - 18, av_y + av_size - 18
    draw.ellipse(
        [dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r],
        fill=(34, 197, 94, 255),
    )

    display_name = clean_name if len(clean_name) <= 18 else clean_name[:17] + "…"
    name_x = 308
    max_name_width = 330

    chosen_size = 50
    font_name = _load_font(chosen_size, bold=True, italic=True)
    while chosen_size > 28 and _measure_text_width(draw, display_name, font_name) > max_name_width:
        chosen_size -= 2
        font_name = _load_font(chosen_size, bold=True, italic=True)

    name_y = 184 + (50 - chosen_size) // 2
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
        int(name_x + name_w + 24),
        name_y + int(chosen_size * 0.54),
        20,
        (191, 219, 254, 245),
        (240, 249, 255, 255),
        (96, 165, 250, 255),
        -90,
    )

    lvl_str = str(level)
    rank_str = str(rank_pos)
    num_size = 52 if max(len(lvl_str), len(rank_str)) <= 3 else 42
    font_num = _load_font(num_size, bold=True)
    font_xp = _load_font(28, bold=True)

    if has_custom_bg:
        top_num_y = 124 + (52 - num_size) // 2
        if is_creator:
            _draw_infinity_symbol(
                card,
                cx=824,
                cy=150,
                width=50,
                height=24,
                stroke_color=(191, 219, 254, 255),
                glow_color=(59, 130, 246, 235),
                stroke_width=5,
            )
            _draw_glow_text(
                card,
                (976, top_num_y),
                "1",
                font_num,
                fill_color=(233, 213, 255, 255),
                glow_color=(168, 85, 247, 225),
            )
            _draw_infinity_symbol(
                card,
                cx=866,
                cy=222,
                width=34,
                height=16,
                stroke_color=(248, 250, 252, 255),
                glow_color=(147, 197, 253, 200),
                stroke_width=4,
            )
            _draw_glow_text(
                card,
                (894, 205),
                "/",
                font_xp,
                fill_color=(248, 250, 252, 255),
                glow_color=(147, 197, 253, 185),
            )
            _draw_infinity_symbol(
                card,
                cx=932,
                cy=222,
                width=34,
                height=16,
                stroke_color=(248, 250, 252, 255),
                glow_color=(147, 197, 253, 200),
                stroke_width=4,
            )
        else:
            w_lvl = _measure_text_width(draw, lvl_str, font_num)
            w_rnk = _measure_text_width(draw, rank_str, font_num)
            _draw_glow_text(
                card,
                (824 - w_lvl / 2, top_num_y),
                lvl_str,
                font_num,
                fill_color=(191, 219, 254, 255),
                glow_color=(59, 130, 246, 225),
            )
            _draw_glow_text(
                card,
                (995 - w_rnk / 2, top_num_y),
                rank_str,
                font_num,
                fill_color=(233, 213, 255, 255),
                glow_color=(168, 85, 247, 225),
            )

            xp_num_text = f"{format_big_number(cur_xp)} / {format_big_number(req_xp)}"
            w_xp_num = _measure_text_width(draw, xp_num_text, font_xp)
            _draw_glow_text(
                card,
                (982 - w_xp_num, 206),
                xp_num_text,
                font_xp,
                fill_color=(248, 250, 252, 255),
                glow_color=(147, 197, 253, 185),
            )
    else:
        font_lbl = _load_font(28, bold=True)
        right_align_x = 1045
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

        draw.text((cur_x, top_y + 18), lvl_lbl_str, fill=(241, 245, 249, 255), font=font_lbl)
        cur_x += w_llbl
        if is_creator:
            _draw_infinity_symbol(
                card,
                int(cur_x + 26),
                top_y + 28,
                48,
                22,
                (191, 219, 254, 255),
                (59, 130, 246, 225),
                5,
            )
        else:
            _draw_glow_text(
                card,
                (cur_x, top_y),
                lvl_val_str,
                font_num,
                (191, 219, 254, 255),
                (59, 130, 246, 225),
            )
        cur_x += w_lval
        draw.text((cur_x, top_y + 18), rank_lbl_str, fill=(241, 245, 249, 255), font=font_lbl)
        cur_x += w_rlbl
        _draw_glow_text(
            card,
            (cur_x, top_y),
            rank_val_str,
            font_num,
            (233, 213, 255, 255),
            (168, 85, 247, 225),
        )

        if is_creator:
            _draw_glow_text(
                card,
                (right_align_x - 160, 206),
                "∞ / ∞",
                font_xp,
                (248, 250, 252, 255),
                (147, 197, 253, 185),
            )
        else:
            xp_text = f"{format_big_number(cur_xp)} / {format_big_number(req_xp)}"
            w_xp = _measure_text_width(draw, xp_text, font_xp)
            _draw_glow_text(
                card,
                (right_align_x - w_xp, 206),
                xp_text,
                font_xp,
                (248, 250, 252, 255),
                (147, 197, 253, 185),
            )

    bar_x1, bar_y1 = 304, 269
    bar_x2, bar_y2 = 1090, 311

    if not has_custom_bg:
        draw.rounded_rectangle(
            [bar_x1, bar_y1, bar_x2, bar_y2],
            radius=21,
            fill=(22, 30, 66, 185),
            outline=(219, 234, 254, 250),
            width=3,
        )

    progress = 1.0 if is_creator else min(1.0, max(0.05, cur_xp / max(1, req_xp)))

    inner_x1, inner_y1 = bar_x1 + 5, bar_y1 + 5
    max_bar_right = bar_x2 - 40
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
        ImageDraw.Draw(g_mask).rounded_rectangle(
            [0, 0, grad_w, grad_h], radius=16, fill=255
        )
        card.paste(grad_img, (inner_x1, inner_y1), g_mask)

    bio = BytesIO()
    bio.name = "rank_card.jpg"
    card.convert("RGB").save(bio, format="JPEG", quality=88, optimize=True)
    raw_bytes = bio.getvalue()

    if use_external_api:
        prompt_desc = (
            f"Clean anime gaming rank banner card for {clean_name}, level {level}, "
            f"soft glowing blue and purple highlights, crisp typography, 1200x410"
        )
        refined = _try_api_refine_rank_card(bot, raw_bytes, prompt_desc)
        if refined:
            out = BytesIO(refined)
            out.name = "rank_card.jpg"
            out.seek(0)
            return out

    bio.seek(0)
    return bio


# ==============================================================================
# LỆNH /rank (ĐẠI ĐẠO TU TIÊN) & LỆNH /top (BẢNG PHONG THẦN)
# ==============================================================================
def rank_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if chat.type == "private":
        message.reply_text("Lệnh /rank chỉ có thể vận chuyển linh lực trong đạo tràng (nhóm chat)!")
        return

    target_id = user.id
    is_supreme = _is_supreme_cultivator(chat, target_id)

    if not is_supreme:
        now = time.time()
        cd_key = (chat.id, target_id)
        with _RANK_COOLDOWN_LOCK:
            last_used = RANK_USER_COOLDOWN.get(cd_key, 0.0)
            elapsed = now - last_used
            if elapsed < RANK_COOLDOWN_SECONDS:
                wait_sec = int(RANK_COOLDOWN_SECONDS - elapsed) + 1
                warn_msg = message.reply_text(
                    f"⏳ Đạo hữu hãy điều tức thêm <b>{wait_sec} giây</b> nữa mới có thể nội thị Đại Đạo!",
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

                if is_supreme:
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
                        "Thiên địa linh mạch tạm thời dao động, đạo hữu vui lòng thử lại sau vài nhịp thở!"
                    )
                    return
            finally:
                SESSION.remove()

    if is_supreme:
        level = 9999
        cur_xp = 1
        req_xp = 1
        rem_msgs = 0
        full_realm_str = "Tế Đạo Chi Thượng"
        energy_unit = "Hỗn Độn Khí"
        perm_text = "👑 Thượng Thương Chi Thượng"
    else:
        level, cur_xp, req_xp, rem_msgs = get_level_info(total_xp)
        _, full_realm_str, energy_unit = get_cultivation_details(level)

        if is_user_admin(chat, target_id):
            perm_text = "⚡ Thiên Ý"
        elif is_approved(chat.id, target_id):
            perm_text = "🔥 Nghịch Mệnh Giả"
        else:
            perm_text = "🌿 Tu Sĩ"

    display_name = user.full_name or user.first_name or str(target_id)
    user_link = mention_html(target_id, html.escape(display_name))

    if is_supreme:
        caption = (
            f"🌌 <b>ĐẠI ĐẠO</b>\n"
            f"👤 Đạo hữu: {user_link} • Hạng <b>#1</b>\n"
            f"🏔 Cảnh giới: <b>{full_realm_str}</b> 👑\n"
            f"⚜️ Cấp độ: <b>♾️</b>\n"
            f"✨ {energy_unit}: <b>♾️ / ♾️</b> ({msg_count:,} đạo âm)\n"
            f"🔮 Đạo vị: {perm_text}\n\n"
            f"⏱ <i>Đạo vận tự tiêu tán sau 15 giây.</i>"
        )
    else:
        gain_now = get_energy_gain_per_msg(level)
        caption = (
            f"🌌 <b>ĐẠI ĐẠO</b>\n"
            f"👤 Đạo hữu: {user_link} • Hạng <b>#{rank_pos}</b>\n"
            f"🏔 Cảnh giới: <b>{full_realm_str}</b>\n"
            f"⚜️ Cấp độ: <b>Cấp {level}</b>\n"
            f"✨ {energy_unit}: <b>{format_big_number(cur_xp)} / {format_big_number(req_xp)}</b> "
            f"(+{gain_now}/tin • {msg_count:,} đạo âm • cần <b>{rem_msgs:,}</b> đạo âm đột phá Cấp {level + 1})\n"
            f"🔮 Đạo vị: {perm_text}\n\n"
            f"⏱ <i>Đạo vận tự tiêu tán sau 15 giây.</i>"
        )

    if ENABLE_RANK_CARD_IMAGE:
        avatar_bytes = _get_cached_user_avatar(context.bot, target_id)
        with _RANK_RENDER_SEMAPHORE:
            card_img = generate_anime_rank_card(
                name=display_name,
                level=level,
                rank_pos=rank_pos,
                cur_xp=cur_xp,
                req_xp=req_xp,
                avatar_bytes=avatar_bytes,
                is_creator=is_supreme,
                bot=context.bot,
                use_external_api=True,
            )
        sent = context.bot.send_photo(
            chat_id=chat.id,
            photo=card_img,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_to_message_id=message.message_id,
            skip_cleanup=True,
        )
    else:
        sent = message.reply_text(
            caption,
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )

    if context.job_queue and sent:
        context.job_queue.run_once(
            _delete_msg_job,
            when=15,
            context=(chat.id, sent.message_id),
        )


def top_rank_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    message = update.effective_message

    if chat.type == "private":
        message.reply_text("Lệnh /top chỉ sử dụng được trong đạo tràng (nhóm chat)!")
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
            message.reply_text("Thiên địa linh mạch tạm gián đoạn, vui lòng thử lại sau!")
            return
        finally:
            SESSION.remove()

    if not top_rows:
        message.reply_text("Đạo tràng này hiện chưa có tu sĩ nào lưu danh!")
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = [f"🏆 <b>BẢNG XẾP HẠNG ĐẠI ĐẠO — {html.escape(chat.title or '')}</b>\n"]

    for idx, row in enumerate(top_rows, start=1):
        uid = int(row.user_id)
        xp_val = int(row.xp or 0)
        is_supreme = _is_supreme_cultivator(chat, uid)

        try:
            member = chat.get_member(uid)
            u_name = member.user.full_name or member.user.first_name or str(uid)
        except Exception:
            u_name = str(uid)

        prefix = medals[idx - 1] if idx <= 3 else f"<b>#{idx}</b>"
        user_tag = mention_html(uid, html.escape(u_name))

        if is_supreme:
            lines.append(
                f"{prefix} {user_tag} — Cấp ♾️ • <b>Tế Đạo Chi Thượng</b> 👑 (<code>♾️ Hỗn Độn Khí</code>)"
            )
        else:
            lvl, _, _, _ = get_level_info(xp_val)
            _, full_realm, energy_unit = get_cultivation_details(lvl)
            lines.append(
                f"{prefix} {user_tag} — Cấp {lvl} ({full_realm}) • <code>{format_big_number(xp_val)} {energy_unit}</code>"
            )

    lines.append("\n⏱ <i>Bảng xếp hạng tự tiêu tán sau 25 giây.</i>")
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
*Hệ thống Đại Đạo Tu Tiên (Thế Giới Hoàn Mỹ) & Bảng Xếp Hạng:*

 ❍ /rank*:* Nội thị Đại Đạo của bản thân: Cảnh giới, Cấp độ, Linh Khí/Thần Tinh/Tiên Khí/Hỗn Độn Khí và Đạo vị (tự xóa sau 15 giây).
 ❍ /top (hoặc /bxh)*:* Xem Top 10 tu sĩ có tu vi cao nhất trong đạo tràng (tự xóa sau 25 giây).

*Hệ thống Cảnh Giới (Cấp 1 ➔ Cấp 999):*
 • *Phàm Cảnh (Cấp 1–399 • Linh Khí):* Bàn Huyết ➔ Động Thiên ➔ Hóa Linh ➔ Minh Văn ➔ Liệt Trận ➔ Tôn Giả.
 • *Thần Cảnh (Cấp 400–799 • Thần Tinh):* Thần Hỏa ➔ Chân Nhất ➔ Thánh Tế ➔ Thiên Thần ➔ Hư Đạo ➔ Trảm Ngã ➔ Độn Nhất ➔ Chí Tôn.
 • *Tiên Đạo (Cấp 800–999+ • Tiên Khí / Hỗn Độn Khí):* Chân Tiên ➔ Tiên Vương ➔ Chuẩn Tiên Đế ➔ *Tiên Đế (Cấp 999)*.
 • *Tốc độ hấp thụ:* Cấp càng cao, lượng năng lượng hấp thụ mỗi tin nhắn càng lớn (`15 + (Cấp // 10) × 5`, tối đa `500/tin`).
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
BUFFLV_HANDLER = CommandHandler(
    "bufflv", bufflv_command, run_async=True
)
BUFFCANHGIOI_HANDLER = CommandHandler(
    "buffcanhgioi", buffcanhgioi_command, run_async=True
)
XP_TRACKER_HANDLER = MessageHandler(
    Filters.all & ~Filters.status_update,
    count_xp_activity,
    run_async=True,
)

dispatcher.add_handler(RANK_HANDLER)
dispatcher.add_handler(TOP_RANK_HANDLER)
dispatcher.add_handler(BUFFXP_HANDLER)
dispatcher.add_handler(BUFFLV_HANDLER)
dispatcher.add_handler(BUFFCANHGIOI_HANDLER)
dispatcher.add_handler(XP_TRACKER_HANDLER, 12)

if updater and updater.job_queue:
    updater.job_queue.run_repeating(
        _xp_flush_job,
        interval=XP_FLUSH_INTERVAL_SECONDS,
        first=XP_FLUSH_INTERVAL_SECONDS,
        name="flush_xp_buffer_job",
    )
