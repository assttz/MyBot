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
from telegram.error import BadRequest, Unauthorized
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    Filters,
)
from telegram.utils.helpers import mention_html

try:
    from PIL import Image, ImageDraw, ImageEnhance
except ImportError:
    Image = None
    ImageDraw = None
    ImageEnhance = None

from FallenRobot import (
    BOT_USERNAME,
    LOGGER,
    dispatcher,
    updater,
)

# ==============================================================================
# CẤU HÌNH TRÒ CHƠI UNO & ĐƯỜNG DẪN ẢNH BÀI
# ==============================================================================
GAME_PREFIX = "[UNO]"
MIN_PLAYERS = 2
MAX_PLAYERS = 10
INITIAL_HAND_SIZE = 7
LOBBY_TIMEOUT_SECONDS = 600       # 10 phút chờ mở phòng
PAUSE_TIMEOUT_SECONDS = 1800      # 30 phút tạm dừng tối đa
TURN_TIMEOUT_SECONDS = 45         # 45 giây mỗi lượt
MAX_AFK_STRIKES = 3               # AFK 3 lượt liên tiếp -> kick khỏi ván
WIN_BONUS_XP = 200                # XP thưởng người thắng
PARTICIPATE_XP = 60               # XP thưởng người tham gia

COLORS = ("R", "Y", "G", "B")
COLOR_EMOJI = {
    "R": "🟥",
    "Y": "🟨",
    "G": "🟩",
    "B": "🟦",
    "W": "⬛",
}
COLOR_NAME = {
    "R": "Đỏ",
    "Y": "Vàng",
    "G": "Xanh lá",
    "B": "Xanh dương",
}
VALUE_LABEL = {
    "skip": "🚫 Cấm lượt",
    "reverse": "🔄 Đảo chiều",
    "draw2": "+2",
    "wild": "🌈 Đổi màu",
    "wild4": "💥 +4",
}
VALUE_SHORT = {
    "skip": "🚫",
    "reverse": "🔄",
    "draw2": "+2",
    "wild": "🌈",
    "wild4": "💥+4",
}

# Thư mục chứa 54 ảnh lá bài (.jpg): FallenRobot/resources/uno_cards/
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNO_CARDS_DIR = os.path.join(_BASE_DIR, "resources", "uno_cards")

CARD_W, CARD_H = 120, 180
_CARD_IMG_CACHE: Dict[str, "Image.Image"] = {}
_CARD_DIM_CACHE: Dict[str, "Image.Image"] = {}
_CARD_FILE_ID_CACHE: Dict[str, str] = {}
_RESAMPLE = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1) if Image else 1


def _load_uno_card_assets():
    """Nạp sẵn 54 ảnh lá bài (.jpg) vào RAM khi khởi động để ghép ảnh cực nhanh (~3-5MB RAM)."""
    if Image is None or not os.path.isdir(UNO_CARDS_DIR):
        return
    loaded = 0
    for fname in os.listdir(UNO_CARDS_DIR):
        low = fname.lower()
        if not low.endswith((".jpg", ".jpeg", ".png")):
            continue
        key = os.path.splitext(fname)[0]  # vd: R_6, R_draw2, W_wild4
        fpath = os.path.join(UNO_CARDS_DIR, fname)
        try:
            with Image.open(fpath) as im:
                rgb = im.convert("RGB").resize((CARD_W, CARD_H), _RESAMPLE)
                _CARD_IMG_CACHE[key] = rgb
                if ImageEnhance is not None:
                    _CARD_DIM_CACHE[key] = ImageEnhance.Brightness(rgb).enhance(0.55)
                else:
                    _CARD_DIM_CACHE[key] = rgb
                loaded += 1
        except Exception as exc:
            LOGGER.warning(f"[UNO] Không nạp được ảnh lá bài {fname}: {exc}")
    if loaded:
        LOGGER.info(f"[UNO] Đã nạp sẵn {loaded} ảnh lá bài từ {UNO_CARDS_DIR}")


_load_uno_card_assets()


def _get_card_image_path(card_key: str) -> Optional[str]:
    for ext in (".jpg", ".JPG", ".jpeg", ".png"):
        p = os.path.join(UNO_CARDS_DIR, f"{card_key}{ext}")
        if os.path.isfile(p):
            return p
    return None


def _render_hand_image(
    hand: List["Card"],
    playable_flags: Optional[List[bool]] = None,
    is_my_turn: bool = False,
) -> Optional[BytesIO]:
    """
    Ghép toàn bộ lá bài trên tay thành 1 tấm ảnh JPG gọn nhẹ (tối đa 2 hàng nếu > 10 lá).
    Nếu đang tới lượt: lá đánh được sẽ nhô cao & sáng rõ, lá không đánh được sẽ làm tối nhẹ.
    """
    if Image is None or not _CARD_IMG_CACHE or not hand:
        return None

    per_row = 10
    rows_cards = [hand[i : i + per_row] for i in range(0, len(hand), per_row)]
    rows_flags = (
        [playable_flags[i : i + per_row] for i in range(0, len(playable_flags), per_row)]
        if playable_flags
        else [[True] * len(r) for r in rows_cards]
    )

    pad_x = 24
    pad_y = 22
    lift_y = 18
    row_gap = 16

    max_cols = max(len(r) for r in rows_cards)
    if max_cols <= 5:
        step_x = CARD_W + 10
    elif max_cols <= 7:
        step_x = int(CARD_W * 0.78)
    else:
        step_x = int(CARD_W * 0.62)

    canvas_w = max(360, pad_x * 2 + CARD_W + max(0, max_cols - 1) * step_x)
    canvas_h = pad_y * 2 + lift_y + len(rows_cards) * CARD_H + (len(rows_cards) - 1) * (row_gap + lift_y)

    bg = Image.new("RGB", (canvas_w, canvas_h), (24, 30, 42))

    for r_idx, (r_cards, r_flags) in enumerate(zip(rows_cards, rows_flags)):
        row_w = CARD_W + max(0, len(r_cards) - 1) * step_x
        start_x = (canvas_w - row_w) // 2
        base_y = pad_y + lift_y + r_idx * (CARD_H + row_gap + lift_y)

        for c_idx, (card, is_playable) in enumerate(zip(r_cards, r_flags)):
            key = card.asset_key()
            if is_my_turn and not is_playable:
                card_im = _CARD_DIM_CACHE.get(key) or _CARD_IMG_CACHE.get(key)
            else:
                card_im = _CARD_IMG_CACHE.get(key)

            if card_im is None:
                continue

            x = start_x + c_idx * step_x
            y = base_y - (lift_y if (is_my_turn and is_playable) else 0)
            bg.paste(card_im, (x, y))

    buf = BytesIO()
    bg.save(buf, format="JPEG", quality=82, optimize=True)
    buf.name = "uno_hand.jpg"
    buf.seek(0)
    return buf


# ==============================================================================
# BỘ BÀI 108 LÁ CHUẨN & TIỆN ÍCH HIỂN THỊ LÁ BÀI
# ==============================================================================
class Card:
    __slots__ = ("color", "value")

    def __init__(self, color: str, value: str):
        self.color = color  # 'R', 'Y', 'G', 'B', 'W'
        self.value = value  # '0'-'9', 'skip', 'reverse', 'draw2', 'wild', 'wild4'

    def asset_key(self) -> str:
        return f"{self.color}_{self.value}"

    def label(self) -> str:
        if self.color == "W":
            return VALUE_LABEL[self.value]
        val_txt = VALUE_LABEL.get(self.value, self.value)
        return f"{COLOR_EMOJI[self.color]} {val_txt}"

    def btn_label(self) -> str:
        if self.color == "W":
            return VALUE_SHORT[self.value]
        val_txt = VALUE_SHORT.get(self.value, self.value)
        return f"{COLOR_EMOJI[self.color]}{val_txt}"

    def sort_key(self) -> Tuple[int, str]:
        order = {"R": 0, "Y": 1, "G": 2, "B": 3, "W": 4}
        return (order.get(self.color, 5), self.value)


def create_standard_deck() -> List[Card]:
    """Tạo bộ bài UNO chuẩn 108 lá và xào ngẫu nhiên."""
    deck: List[Card] = []
    for c in COLORS:
        deck.append(Card(c, "0"))
        for num in range(1, 10):
            deck.append(Card(c, str(num)))
            deck.append(Card(c, str(num)))
        for act in ("skip", "reverse", "draw2"):
            deck.append(Card(c, act))
            deck.append(Card(c, act))
    for _ in range(4):
        deck.append(Card("W", "wild"))
        deck.append(Card("W", "wild4"))
    random.shuffle(deck)
    return deck


# ==============================================================================
# TRẠNG THÁI NGƯỜI CHƠI & VÁN CHƠI UNO
# ==============================================================================
class UnoPlayer:
    def __init__(self, user_id: int, name: str):
        self.user_id = user_id
        self.name = name
        self.hand: List[Card] = []
        self.pm_msg_id: Optional[int] = None
        self.pm_is_photo: bool = False
        self.last_hand_sig: Optional[tuple] = None
        self.afk_strikes: int = 0
        self.said_uno: bool = False
        self.uno_vulnerable: bool = False  # Còn 1 lá nhưng chưa hô UNO!


class UnoGame:
    def __init__(self, chat_id: int, chat_title: str, creator_id: int, creator_name: str):
        self.chat_id = chat_id
        self.chat_title = chat_title
        self.creator_id = creator_id
        self.creator_name = creator_name

        self.phase: str = "LOBBY"  # LOBBY, PLAYING, PAUSED, ENDED
        self.lobby_msg_id: Optional[int] = None
        self.board_msg_id: Optional[int] = None
        self.board_is_photo: bool = False
        self.last_board_card_key: str = ""

        self.players: Dict[int, UnoPlayer] = {}
        self.player_order: List[int] = []

        # Luật mở rộng (House Rules)
        self.rule_stacking: bool = True
        self.rule_auto_draw: bool = False
        self.rule_uno_call: bool = True

        # Trạng thái bàn chơi
        self.deck: List[Card] = []
        self.discard_pile: List[Card] = []
        self.active_color: str = "R"
        self.direction: int = 1  # 1: thuận chiều, -1: ngược chiều
        self.current_idx: int = 0

        # Trạng thái đặc biệt trong lượt
        self.pending_draw: int = 0            # Số lá cộng dồn (+2 / +4)
        self.pending_draw_type: str = ""      # 'draw2' hoặc 'wild4'
        self.awaiting_color_uid: Optional[int] = None
        self.awaiting_color_card: Optional[Card] = None
        self.drawn_this_turn_uid: Optional[int] = None

        # Trạng thái Khiếu nại Wild +4
        self.challenge_active: bool = False
        self.challenge_offender_uid: Optional[int] = None
        self.challenge_was_bluff: bool = False

        self.last_action_text: str = "Ván đấu vừa bắt đầu!"
        self.turn_token: int = 0

    @property
    def top_card(self) -> Card:
        return self.discard_pile[-1]

    @property
    def current_uid(self) -> int:
        return self.player_order[self.current_idx % len(self.player_order)]

    @property
    def current_player(self) -> UnoPlayer:
        return self.players[self.current_uid]

    def draw_one(self) -> Optional[Card]:
        """Rút 1 lá; tự động xào lại discard_pile nếu deck rỗng."""
        if not self.deck:
            if len(self.discard_pile) <= 1:
                return None
            top = self.discard_pile.pop()
            self.deck = self.discard_pile
            self.discard_pile = [top]
            random.shuffle(self.deck)
        return self.deck.pop() if self.deck else None

    def draw_cards(self, player: UnoPlayer, count: int) -> List[Card]:
        drawn: List[Card] = []
        for _ in range(count):
            c = self.draw_one()
            if not c:
                break
            player.hand.append(c)
            drawn.append(c)
        if len(player.hand) > 1:
            player.said_uno = False
            player.uno_vulnerable = False
        player.hand.sort(key=lambda x: x.sort_key())
        return drawn

    def can_play_card(self, card: Card) -> bool:
        """Kiểm tra lá bài có hợp lệ để đánh ở trạng thái hiện tại không."""
        if self.pending_draw > 0:
            if not self.rule_stacking:
                return False
            if self.pending_draw_type == "draw2":
                return card.value in ("draw2", "wild4")
            if self.pending_draw_type == "wild4":
                return card.value == "wild4"
            return False

        if card.color == "W":
            return True
        if card.color == self.active_color:
            return True
        if card.value == self.top_card.value:
            return True
        return False

    def advance_turn(self, steps: int = 1):
        n = len(self.player_order)
        if n > 0:
            self.current_idx = (self.current_idx + self.direction * steps) % n
        self.drawn_this_turn_uid = None
        self.turn_token += 1


UNO_LOCK = threading.RLock()
ACTIVE_UNO_GAMES: Dict[int, UnoGame] = {}


# ==============================================================================
# TIỆN ÍCH JOBQUEUE, PM & XP
# ==============================================================================
def _cancel_uno_jobs(chat_id: int):
    jq = updater.job_queue if updater else None
    if not jq:
        return
    prefix = f"uno_{chat_id}_"
    for job in jq.jobs():
        if job.name and job.name.startswith(prefix):
            job.schedule_removal()


def _schedule_uno_job(chat_id: int, suffix: str, delay: float, callback, extra_ctx: Optional[dict] = None):
    jq = updater.job_queue if updater else None
    if not jq:
        return
    ctx = {"chat_id": chat_id}
    if extra_ctx:
        ctx.update(extra_ctx)
    jq.run_once(
        callback,
        when=max(1.0, delay),
        context=ctx,
        name=f"uno_{chat_id}_{suffix}",
    )


def _send_pm_safe(bot, user_id: int, text: str, reply_markup=None) -> Optional[int]:
    try:
        sent = bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
        )
        return sent.message_id
    except (Unauthorized, BadRequest):
        return None
    except Exception:
        return None


def _award_xp_to_ranking(chat_id: int, xp_map: Dict[int, int]):
    try:
        from FallenRobot.modules.ranking import BUFFER_LOCK, XP_WRITE_BUFFER

        cid_str = str(chat_id)
        with BUFFER_LOCK:
            for uid, xp_amount in xp_map.items():
                key = (cid_str, uid)
                if key in XP_WRITE_BUFFER:
                    XP_WRITE_BUFFER[key][0] += xp_amount
                else:
                    XP_WRITE_BUFFER[key] = [xp_amount, 0]
    except Exception:
        pass


# ==============================================================================
# HIỂN THỊ PHÒNG CHỜ (LOBBY), BÀN CHƠI (GROUP) & BÀI TRÊN TAY (PM CÓ ẢNH)
# ==============================================================================
def _rules_summary_line(game: UnoGame) -> str:
    s_stk = "✅" if game.rule_stacking else "❌"
    s_auto = "✅" if game.rule_auto_draw else "❌"
    s_uno = "✅" if game.rule_uno_call else "❌"
    return f"Cộng dồn (+2/+4): {s_stk} • Tự rút: {s_auto} • Hô UNO!: {s_uno}"


def _build_lobby_text(game: UnoGame) -> str:
    players_lines = []
    for idx, uid in enumerate(game.player_order, start=1):
        p = game.players[uid]
        players_lines.append(f"  {idx}. {mention_html(p.user_id, html.escape(p.name))}")
    players_str = "\n".join(players_lines) if players_lines else "  <i>Chưa có ai tham gia...</i>"

    return (
        f"{GAME_PREFIX} 🃏 <b>PHÒNG CHỜ UNO</b>\n"
        f"• Số người chơi: <b>{len(game.player_order)}/{MAX_PLAYERS}</b> (Tối thiểu {MIN_PLAYERS})\n"
        f"• Luật đang bật: {_rules_summary_line(game)}\n"
        f"• Danh sách tham gia:\n{players_str}\n\n"
        f"💡 <i>Bấm nút bên dưới hoặc gõ <code>/thamgiauno</code> / <code>/roiuno</code> / <code>/startuno</code>.</i>\n"
        f"⚠️ <i>Người chơi cần bấm /start với @{BOT_USERNAME} ở chat riêng để bot gửi bài.</i>"
    )


def _build_lobby_keyboard(game: UnoGame) -> InlineKeyboardMarkup:
    cid = game.chat_id
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Tham gia", callback_data=f"uno_join({cid})"),
                InlineKeyboardButton("🚪 Rời phòng", callback_data=f"uno_leave({cid})"),
            ],
            [
                InlineKeyboardButton("▶️ Bắt đầu ngay (/startuno)", callback_data=f"uno_start({cid})"),
            ],
            [
                InlineKeyboardButton(
                    f"Cộng dồn: {'BẬT' if game.rule_stacking else 'TẮT'}",
                    callback_data=f"uno_rule({cid},stack)",
                ),
                InlineKeyboardButton(
                    f"Tự rút: {'BẬT' if game.rule_auto_draw else 'TẮT'}",
                    callback_data=f"uno_rule({cid},auto)",
                ),
                InlineKeyboardButton(
                    f"Hô UNO: {'BẬT' if game.rule_uno_call else 'TẮT'}",
                    callback_data=f"uno_rule({cid},uno)",
                ),
            ],
        ]
    )


def _update_lobby_message(bot, game: UnoGame):
    if not game.lobby_msg_id:
        return
    try:
        bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.lobby_msg_id,
            text=_build_lobby_text(game),
            parse_mode=ParseMode.HTML,
            reply_markup=_build_lobby_keyboard(game),
        )
    except BadRequest:
        pass


def _build_group_board_text(game: UnoGame) -> str:
    top_str = game.top_card.label()
    color_str = f"{COLOR_EMOJI[game.active_color]} {COLOR_NAME[game.active_color]}"
    dir_str = "⬇️ Thuận chiều" if game.direction == 1 else "⬆️ Ngược chiều"
    cur_p = game.current_player

    player_lines = []
    for uid in game.player_order:
        p = game.players[uid]
        marker = "👉 " if uid == cur_p.user_id else "   "
        uno_tag = " 🔔<b>UNO!</b>" if len(p.hand) == 1 and p.said_uno else (" ⚠️<i>(Chưa hô UNO!)</i>" if p.uno_vulnerable else "")
        player_lines.append(
            f"{marker}<b>{html.escape(p.name)}</b>: {len(p.hand)} lá{uno_tag}"
        )

    stack_line = (
        f"\n🔥 <b>Đang cộng dồn phạt:</b> +{game.pending_draw} lá!"
        if game.pending_draw > 0
        else ""
    )
    pause_line = "\n⏸ <b>VÁN ĐANG TẠM DỪNG</b> (Có thể thêm người bằng /thamgiauno • /tieptucuno để chơi tiếp)" if game.phase == "PAUSED" else ""

    return (
        f"{GAME_PREFIX} 🃏 <b>BÀN CHƠI UNO</b>{pause_line}\n\n"
        f"• <b>Lá bài hiện tại:</b> {top_str}\n"
        f"• <b>Màu đang đánh:</b> {color_str} | {dir_str}{stack_line}\n"
        f"• <b>Lượt hiện tại:</b> {mention_html(cur_p.user_id, html.escape(cur_p.name))} ({TURN_TIMEOUT_SECONDS}s)\n"
        f"• <b>Bộ bài rút còn:</b> {len(game.deck)} lá\n\n"
        f"👥 <b>Danh sách người chơi ({len(game.player_order)}/{MAX_PLAYERS}):</b>\n" + "\n".join(player_lines) + "\n\n"
        f"📝 <i>{game.last_action_text}</i>"
    )[:1020]


def _build_group_board_keyboard(game: UnoGame) -> InlineKeyboardMarkup:
    cid = game.chat_id
    rows = []

    if game.phase == "PAUSED":
        pause_row = []
        if len(game.player_order) < MAX_PLAYERS:
            pause_row.append(InlineKeyboardButton("➕ Tham gia ván đang tạm dừng", callback_data=f"uno_join({cid})"))
        pause_row.append(InlineKeyboardButton("▶️ Tiếp tục (/tieptucuno)", callback_data=f"uno_resume({cid})"))
        rows.append(pause_row)

    vulnerable = [p for p in game.players.values() if p.uno_vulnerable]
    if game.phase == "PLAYING" and game.rule_uno_call and vulnerable:
        for vp in vulnerable:
            rows.append(
                [
                    InlineKeyboardButton(
                        f"🚨 Bắt lỗi {vp.name[:16]} chưa hô UNO! (+2)",
                        callback_data=f"uno_catch({cid},{vp.user_id})",
                    )
                ]
            )

    bot_link = f"https://t.me/{BOT_USERNAME}" if BOT_USERNAME else None
    action_row = []
    if bot_link:
        action_row.append(InlineKeyboardButton("🃏 Mở bài trên tay (PM)", url=bot_link))
    action_row.append(InlineKeyboardButton("🔄 Đẩy bàn xuống dưới", callback_data=f"uno_repost({cid})"))
    rows.append(action_row)
    return InlineKeyboardMarkup(rows)


def _refresh_group_board(bot, game: UnoGame, force_new: bool = False):
    text = _build_group_board_text(game)
    kb = _build_group_board_keyboard(game)
    card_key = game.top_card.asset_key()
    cached_fid = _CARD_FILE_ID_CACHE.get(card_key)
    card_path = None if cached_fid else _get_card_image_path(card_key)
    has_photo_asset = bool(cached_fid or card_path)

    if not force_new and game.board_msg_id:
        if game.board_is_photo and has_photo_asset:
            if game.last_board_card_key == card_key:
                try:
                    bot.edit_message_caption(
                        chat_id=game.chat_id,
                        message_id=game.board_msg_id,
                        caption=text,
                        parse_mode=ParseMode.HTML,
                        reply_markup=kb,
                    )
                    return
                except BadRequest as exc:
                    if "message is not modified" in str(exc).lower():
                        return
            else:
                try:
                    if cached_fid:
                        edited = bot.edit_message_media(
                            chat_id=game.chat_id,
                            message_id=game.board_msg_id,
                            media=InputMediaPhoto(media=cached_fid, caption=text, parse_mode=ParseMode.HTML),
                            reply_markup=kb,
                        )
                    else:
                        with open(card_path, "rb") as f:
                            edited = bot.edit_message_media(
                                chat_id=game.chat_id,
                                message_id=game.board_msg_id,
                                media=InputMediaPhoto(media=f, caption=text, parse_mode=ParseMode.HTML),
                                reply_markup=kb,
                            )
                        if edited and getattr(edited, "photo", None):
                            _CARD_FILE_ID_CACHE[card_key] = edited.photo[-1].file_id
                    game.last_board_card_key = card_key
                    return
                except BadRequest as exc:
                    if "message is not modified" in str(exc).lower():
                        return
        elif not game.board_is_photo and not has_photo_asset:
            try:
                bot.edit_message_text(
                    chat_id=game.chat_id,
                    message_id=game.board_msg_id,
                    text=text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
                return
            except BadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return

    if game.board_msg_id:
        try:
            bot.delete_message(chat_id=game.chat_id, message_id=game.board_msg_id)
        except Exception:
            pass

    if has_photo_asset:
        try:
            if cached_fid:
                sent = bot.send_photo(
                    chat_id=game.chat_id,
                    photo=cached_fid,
                    caption=text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                    skip_cleanup=True,
                )
            else:
                with open(card_path, "rb") as f:
                    sent = bot.send_photo(
                        chat_id=game.chat_id,
                        photo=f,
                        caption=text,
                        parse_mode=ParseMode.HTML,
                        reply_markup=kb,
                        skip_cleanup=True,
                    )
                if sent and getattr(sent, "photo", None):
                    _CARD_FILE_ID_CACHE[card_key] = sent.photo[-1].file_id
            game.board_msg_id = sent.message_id
            game.board_is_photo = True
            game.last_board_card_key = card_key
            return
        except Exception as exc:
            LOGGER.warning(f"[UNO] Gửi ảnh bàn chơi thất bại, chuyển sang văn bản: {exc}")

    try:
        sent = bot.send_message(
            chat_id=game.chat_id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=kb,
            skip_cleanup=True,
        )
        game.board_msg_id = sent.message_id
        game.board_is_photo = False
        game.last_board_card_key = card_key
    except Exception as exc:
        LOGGER.warning(f"[UNO] Không gửi được bàn chơi tại {game.chat_id}: {exc}")


def _build_player_pm_text_and_kb(game: UnoGame, player: UnoPlayer) -> Tuple[str, InlineKeyboardMarkup, List[bool], bool]:
    cid = game.chat_id
    cur_p = game.current_player
    is_my_turn = (cur_p.user_id == player.user_id) and (game.phase == "PLAYING")
    top_str = game.top_card.label()
    color_str = f"{COLOR_EMOJI[game.active_color]} {COLOR_NAME[game.active_color]}"

    pause_badge = "\n⏸ <b>VÁN ĐANG TẠM DỪNG</b>" if game.phase == "PAUSED" else ""
    header = (
        f"{GAME_PREFIX} 🃏 <b>BÀI CỦA BẠN — {html.escape(game.chat_title)}</b>{pause_badge}\n\n"
        f"• <b>Lá bài hiện tại:</b> {top_str}\n"
        f"• <b>Màu đang đánh:</b> {color_str}\n"
        f"• <b>Lượt hiện tại:</b> {'🔥 <b>LƯỢT CỦA BẠN!</b>' if is_my_turn else html.escape(cur_p.name)}\n"
        f"• <b>Bài trên tay ({len(player.hand)} lá):</b>\n"
    )
    if game.pending_draw > 0:
        header += f"🔥 <b>Đang bị cộng dồn:</b> +{game.pending_draw} lá\n"
    header += f"📝 <i>{game.last_action_text}</i>"

    playable_flags = [is_my_turn and game.can_play_card(c) for c in player.hand]
    rows: List[List[InlineKeyboardButton]] = []

    if is_my_turn and game.awaiting_color_uid == player.user_id:
        header += "\n\n🌈 <b>Hãy chọn màu cho lượt tiếp theo:</b>"
        rows.append(
            [
                InlineKeyboardButton("🟥 Đỏ", callback_data=f"uno_col({cid},R)"),
                InlineKeyboardButton("🟨 Vàng", callback_data=f"uno_col({cid},Y)"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton("🟩 Xanh lá", callback_data=f"uno_col({cid},G)"),
                InlineKeyboardButton("🟦 Xanh dương", callback_data=f"uno_col({cid},B)"),
            ]
        )
        return header[:1020], InlineKeyboardMarkup(rows), playable_flags, is_my_turn

    if game.phase == "PLAYING" and game.rule_uno_call and (player.uno_vulnerable or (is_my_turn and len(player.hand) == 2 and not player.said_uno)):
        rows.append([InlineKeyboardButton("📣 HÔ UNO!", callback_data=f"uno_say({cid})")])

    if is_my_turn and game.challenge_active and game.pending_draw == 4:
        rows.append(
            [
                InlineKeyboardButton("⚖️ Khiếu nại Wild +4", callback_data=f"uno_chal({cid},yes)"),
                InlineKeyboardButton("✋ Chấp nhận rút 4", callback_data=f"uno_chal({cid},no)"),
            ]
        )

    card_btns: List[InlineKeyboardButton] = []
    for idx, (c, playable) in enumerate(zip(player.hand, playable_flags)):
        prefix = "✅" if playable else ""
        card_btns.append(
            InlineKeyboardButton(
                text=f"{prefix}{c.btn_label()}",
                callback_data=f"uno_play({cid},{idx})",
            )
        )
    for i in range(0, len(card_btns), 3):
        rows.append(card_btns[i : i + 3])

    if is_my_turn:
        if game.pending_draw > 0 and not game.challenge_active:
            rows.append(
                [
                    InlineKeyboardButton(
                        f"📥 Nhận rút +{game.pending_draw} lá",
                        callback_data=f"uno_draw({cid})",
                    )
                ]
            )
        elif game.pending_draw == 0:
            if game.drawn_this_turn_uid == player.user_id:
                rows.append([InlineKeyboardButton("⏭ Bỏ lượt (Pass)", callback_data=f"uno_pass({cid})")])
            else:
                draw_lbl = "📥 Rút đến khi đánh được" if game.rule_auto_draw else "📥 Rút 1 lá"
                rows.append([InlineKeyboardButton(draw_lbl, callback_data=f"uno_draw({cid})")])

    return header[:1020], InlineKeyboardMarkup(rows), playable_flags, is_my_turn


def _refresh_player_pm(bot, game: UnoGame, player: UnoPlayer, force_new: bool = False):
    text, kb, playable_flags, is_my_turn = _build_player_pm_text_and_kb(game, player)
    has_assets = bool(_CARD_IMG_CACHE)
    hand_sig = (
        tuple(c.asset_key() for c in player.hand),
        tuple(playable_flags),
        is_my_turn,
    )

    if has_assets:
        if not force_new and player.pm_msg_id and player.pm_is_photo and player.last_hand_sig == hand_sig:
            try:
                bot.edit_message_caption(
                    chat_id=player.user_id,
                    message_id=player.pm_msg_id,
                    caption=text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
                return
            except BadRequest as exc:
                if "message is not modified" in str(exc).lower():
                    return

        hand_buf = _render_hand_image(player.hand, playable_flags, is_my_turn)
        if hand_buf is not None:
            try:
                if not force_new and player.pm_msg_id and player.pm_is_photo:
                    try:
                        bot.edit_message_media(
                            chat_id=player.user_id,
                            message_id=player.pm_msg_id,
                            media=InputMediaPhoto(media=hand_buf, caption=text, parse_mode=ParseMode.HTML),
                            reply_markup=kb,
                        )
                        player.last_hand_sig = hand_sig
                        return
                    except BadRequest as exc:
                        if "message is not modified" in str(exc).lower():
                            return
                        hand_buf.seek(0)

                sent = bot.send_photo(
                    chat_id=player.user_id,
                    photo=hand_buf,
                    caption=text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
                player.pm_msg_id = sent.message_id
                player.pm_is_photo = True
                player.last_hand_sig = hand_sig
                return
            except (Unauthorized, BadRequest):
                return
            except Exception as exc:
                LOGGER.warning(f"[UNO] Lỗi gửi ảnh bài PM cho {player.user_id}: {exc}")
            finally:
                hand_buf.close()

    if not force_new and player.pm_msg_id and not player.pm_is_photo:
        try:
            bot.edit_message_text(
                chat_id=player.user_id,
                message_id=player.pm_msg_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )
            return
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return

    msg_id = _send_pm_safe(bot, player.user_id, text, reply_markup=kb)
    if msg_id:
        player.pm_msg_id = msg_id
        player.pm_is_photo = False


def _refresh_all_views(bot, game: UnoGame, force_new_board: bool = False):
    _refresh_group_board(bot, game, force_new=force_new_board)
    for uid in game.player_order:
        _refresh_player_pm(bot, game, game.players[uid])


# ==============================================================================
# VÒNG LẶP LƯỢT CHƠI, AFK TIMEOUT, TẠM DỪNG & TIẾP TỤC
# ==============================================================================
def _schedule_turn_timer(game: UnoGame):
    _cancel_uno_jobs(game.chat_id)
    if game.phase != "PLAYING":
        return
    _schedule_uno_job(
        game.chat_id,
        "turn_timeout",
        TURN_TIMEOUT_SECONDS,
        _turn_timeout_job,
        extra_ctx={"turn_token": game.turn_token},
    )


def _resume_uno_game(bot, game: UnoGame, actor_name: str):
    game.phase = "PLAYING"
    game.last_action_text = f"▶️ Ván UNO đã được tiếp tục bởi {html.escape(actor_name)}."
    _schedule_turn_timer(game)
    _refresh_all_views(bot, game)

    cur_p = game.current_player
    try:
        bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"{GAME_PREFIX} ▶️ <b>Ván UNO đã tiếp tục!</b>\n"
                f"• Lượt hiện tại: {mention_html(cur_p.user_id, html.escape(cur_p.name))} ({TURN_TIMEOUT_SECONDS}s)"
            ),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception:
        pass

    _send_pm_safe(
        bot,
        cur_p.user_id,
        f"{GAME_PREFIX} ▶️ Ván UNO tại nhóm <b>{html.escape(game.chat_title)}</b> đã được tiếp tục! Hiện đang là <b>lượt của bạn</b> ({TURN_TIMEOUT_SECONDS}s).",
    )


def _join_paused_game(bot, game: UnoGame, user) -> Tuple[bool, str]:
    """Cho phép người mới tham gia vào ván UNO đang tạm dừng (chia 7 lá & gửi thông báo)."""
    if user.id in game.players:
        return False, "Bạn đã có mặt trong ván UNO này rồi!"
    if len(game.player_order) >= MAX_PLAYERS:
        return False, f"Ván UNO đã đủ tối đa {MAX_PLAYERS} người chơi!"

    can_pm = _send_pm_safe(
        bot,
        user.id,
        f"{GAME_PREFIX} ✅ Bạn vừa tham gia vào ván UNO đang tạm dừng tại nhóm <b>{html.escape(game.chat_title)}</b>! Bot đang chia {INITIAL_HAND_SIZE} lá bài cho bạn...",
    )
    if not can_pm:
        return False, f"Vui lòng mở chat riêng với @{BOT_USERNAME} và bấm /start trước khi tham gia!"

    name = user.full_name or user.first_name or str(user.id)
    new_player = UnoPlayer(user.id, name)
    game.players[user.id] = new_player
    game.player_order.append(user.id)
    game.draw_cards(new_player, INITIAL_HAND_SIZE)
    game.last_action_text = f"➕ {html.escape(name)} vừa tham gia vào ván UNO đang tạm dừng (+{len(new_player.hand)} lá)!"

    _refresh_player_pm(bot, game, new_player, force_new=True)
    _refresh_group_board(bot, game)

    try:
        bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"{GAME_PREFIX} ➕ {mention_html(user.id, html.escape(name))} đã tham gia vào ván UNO đang tạm dừng "
                f"(<b>{len(game.player_order)}/{MAX_PLAYERS}</b> người chơi)!\n"
                f"<i>Dùng <code>/tieptucuno</code> khi sẵn sàng tiếp tục ván.</i>"
            ),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception:
        pass
    return True, "Tham gia ván đang tạm dừng thành công!"


def _finish_uno_game(bot, game: UnoGame, winner: Optional[UnoPlayer], reason: str = ""):
    with UNO_LOCK:
        game.phase = "ENDED"
        ACTIVE_UNO_GAMES.pop(game.chat_id, None)
    _cancel_uno_jobs(game.chat_id)

    xp_map: Dict[int, int] = {}
    for uid in game.player_order:
        xp_map[uid] = PARTICIPATE_XP + (WIN_BONUS_XP if (winner and uid == winner.user_id) else 0)
    if xp_map:
        _award_xp_to_ranking(game.chat_id, xp_map)

    if winner:
        win_line = f"🏆 <b>CHIẾN THẮNG:</b> {mention_html(winner.user_id, html.escape(winner.name))}!"
    else:
        win_line = "🏁 <b>Ván UNO đã kết thúc.</b>"

    reason_line = f"\n📌 <i>{reason}</i>" if reason else ""
    standings = "\n".join(
        f"  • {html.escape(game.players[uid].name)}: còn <b>{len(game.players[uid].hand)}</b> lá"
        for uid in game.player_order
    )

    try:
        bot.send_message(
            chat_id=game.chat_id,
            text=(
                f"{GAME_PREFIX} 🎉 <b>VÁN UNO KẾT THÚC!</b>\n\n"
                f"{win_line}{reason_line}\n\n"
                f"📊 <b>Tổng kết bài còn lại:</b>\n{standings}\n\n"
                f"✨ <i>Thưởng XP Tu Tiên: Thắng +{WIN_BONUS_XP} XP • Tham gia +{PARTICIPATE_XP} XP</i>"
            ),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception:
        pass


def _turn_timeout_job(context: CallbackContext):
    ctx = context.job.context or {}
    chat_id = ctx.get("chat_id")
    expected_token = ctx.get("turn_token")
    if not chat_id:
        return

    bot = context.bot
    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat_id)
        if not game or game.phase != "PLAYING" or game.turn_token != expected_token:
            return

        cur_p = game.current_player
        cur_p.afk_strikes += 1

        if game.awaiting_color_uid == cur_p.user_id:
            chosen = random.choice(COLORS)
            game.active_color = chosen
            game.awaiting_color_uid = None
            game.awaiting_color_card = None
            game.last_action_text = (
                f"⏰ {html.escape(cur_p.name)} hết giờ chọn màu — tự động chọn {COLOR_EMOJI[chosen]} {COLOR_NAME[chosen]}."
            )
            game.advance_turn(1)
        else:
            draw_n = game.pending_draw if game.pending_draw > 0 else 1
            game.draw_cards(cur_p, draw_n)
            game.pending_draw = 0
            game.pending_draw_type = ""
            game.challenge_active = False
            game.challenge_offender_uid = None
            game.last_action_text = (
                f"⏰ {html.escape(cur_p.name)} hết giờ ({cur_p.afk_strikes}/{MAX_AFK_STRIKES} AFK) — tự rút {draw_n} lá và mất lượt."
            )

            if cur_p.afk_strikes >= MAX_AFK_STRIKES:
                kicked_name = cur_p.name
                kicked_uid = cur_p.user_id
                idx = game.player_order.index(kicked_uid)
                game.player_order.pop(idx)
                game.players.pop(kicked_uid, None)
                game.last_action_text = f"🚫 {html.escape(kicked_name)} bị kick khỏi ván do AFK {MAX_AFK_STRIKES} lượt liên tiếp!"

                if len(game.player_order) < MIN_PLAYERS:
                    sole_winner = game.players[game.player_order[0]] if game.player_order else None
                    _finish_uno_game(bot, game, sole_winner, "Đối thủ bị kick do AFK quá 3 lượt.")
                    return

                if game.direction == 1:
                    game.current_idx = idx % len(game.player_order)
                else:
                    game.current_idx = (idx - 1) % len(game.player_order)
                game.drawn_this_turn_uid = None
                game.turn_token += 1
            else:
                game.advance_turn(1)

        _schedule_turn_timer(game)

    _refresh_all_views(bot, game)


def _lobby_timeout_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return
    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat_id)
        if not game or game.phase != "LOBBY":
            return
        if len(game.player_order) < MIN_PLAYERS:
            ACTIVE_UNO_GAMES.pop(chat_id, None)
            if game.lobby_msg_id:
                try:
                    context.bot.edit_message_reply_markup(
                        chat_id=chat_id, message_id=game.lobby_msg_id, reply_markup=None
                    )
                except Exception:
                    pass
            context.bot.send_message(
                chat_id=chat_id,
                text=f"{GAME_PREFIX} ⏰ Đã quá 10 phút nhưng chưa đủ tối thiểu {MIN_PLAYERS} người chơi. Phòng UNO đã tự động hủy.",
                skip_cleanup=True,
            )
            return

    _start_uno_game(context.bot, chat_id)


def _pause_timeout_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return
    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat_id)
        if not game or game.phase != "PAUSED":
            return
        ACTIVE_UNO_GAMES.pop(chat_id, None)
    _cancel_uno_jobs(chat_id)
    try:
        context.bot.send_message(
            chat_id=chat_id,
            text=f"{GAME_PREFIX} ⏰ Ván UNO đã tạm dừng quá 30 phút nên tự động hủy.",
            skip_cleanup=True,
        )
    except Exception:
        pass


def _start_uno_game(bot, chat_id: int):
    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat_id)
        if not game or game.phase != "LOBBY":
            return
        if len(game.player_order) < MIN_PLAYERS:
            return

        _cancel_uno_jobs(chat_id)
        game.phase = "PLAYING"
        game.deck = create_standard_deck()
        random.shuffle(game.player_order)

        for uid in game.player_order:
            game.draw_cards(game.players[uid], INITIAL_HAND_SIZE)

        first_card = game.draw_one()
        while first_card and first_card.value == "wild4":
            game.deck.insert(0, first_card)
            random.shuffle(game.deck)
            first_card = game.draw_one()

        game.discard_pile.append(first_card)
        game.active_color = first_card.color if first_card.color in COLORS else random.choice(COLORS)
        game.current_idx = 0
        game.turn_token = 1
        game.last_action_text = f"Lá mở đầu là {first_card.label()} — Lượt của {html.escape(game.current_player.name)}!"

        if game.lobby_msg_id:
            try:
                bot.edit_message_reply_markup(
                    chat_id=chat_id, message_id=game.lobby_msg_id, reply_markup=None
                )
            except Exception:
                pass

        _schedule_turn_timer(game)

    _refresh_all_views(bot, game, force_new_board=True)


# ==============================================================================
# CÁC LỆNH TRONG NHÓM
# (/uno, /thamgiauno, /startuno, /roiuno, /tamdunguno, /tieptucuno, /huyuno, /unorules, /luatuno)
# ==============================================================================
def uno_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message or user.is_bot:
        return
    if chat.type not in ("group", "supergroup"):
        message.reply_text(f"{GAME_PREFIX} Lệnh /uno chỉ sử dụng được trong nhóm chat!", skip_cleanup=True)
        return

    with UNO_LOCK:
        if chat.id in ACTIVE_UNO_GAMES:
            message.reply_text(
                f"{GAME_PREFIX} ⚠️ Nhóm đang có một ván UNO hoặc phòng chờ đang mở! Dùng /thamgiauno để vào, /tamdunguno để tạm dừng hoặc /huyuno để hủy.",
                skip_cleanup=True,
            )
            return

        game = UnoGame(
            chat_id=chat.id,
            chat_title=chat.title or str(chat.id),
            creator_id=user.id,
            creator_name=user.full_name or user.first_name or str(user.id),
        )
        ACTIVE_UNO_GAMES[chat.id] = game

    sent = context.bot.send_message(
        chat_id=chat.id,
        text=_build_lobby_text(game),
        parse_mode=ParseMode.HTML,
        reply_markup=_build_lobby_keyboard(game),
        skip_cleanup=True,
    )
    game.lobby_msg_id = sent.message_id
    _schedule_uno_job(chat.id, "lobby_timeout", LOBBY_TIMEOUT_SECONDS, _lobby_timeout_job)


def thamgiauno_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message or user.is_bot:
        return
    if chat.type not in ("group", "supergroup"):
        return

    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat.id)
        if not game or game.phase not in ("LOBBY", "PAUSED"):
            message.reply_text(
                f"{GAME_PREFIX} Hiện không có phòng chờ hoặc ván UNO đang tạm dừng nào để tham gia! Gõ /uno để tạo phòng mới.",
                skip_cleanup=True,
            )
            return

        if game.phase == "PAUSED":
            ok, msg_txt = _join_paused_game(context.bot, game, user)
            if not ok:
                message.reply_text(f"{GAME_PREFIX} {msg_txt}", skip_cleanup=True)
            return

        if user.id in game.players:
            message.reply_text(f"{GAME_PREFIX} Bạn đã ở trong phòng chờ UNO rồi!", skip_cleanup=True)
            return
        if len(game.player_order) >= MAX_PLAYERS:
            message.reply_text(f"{GAME_PREFIX} Phòng đã đủ tối đa {MAX_PLAYERS} người chơi!", skip_cleanup=True)
            return

        can_pm = _send_pm_safe(
            context.bot,
            user.id,
            f"{GAME_PREFIX} ✅ Bạn đã tham gia phòng UNO tại nhóm <b>{html.escape(game.chat_title)}</b>! Khi ván bắt đầu, bài sẽ được gửi tại đây.",
        )
        if not can_pm:
            message.reply_text(
                f"{GAME_PREFIX} {mention_html(user.id, html.escape(user.first_name or str(user.id)))}, vui lòng mở chat riêng với @{BOT_USERNAME} và bấm <code>/start</code> trước khi tham gia!",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            return

        name = user.full_name or user.first_name or str(user.id)
        game.players[user.id] = UnoPlayer(user.id, name)
        game.player_order.append(user.id)
        _update_lobby_message(context.bot, game)

    message.reply_text(
        f"{GAME_PREFIX} ✅ {mention_html(user.id, html.escape(name))} đã tham gia phòng UNO!",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def startuno_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message or user.is_bot:
        return
    if chat.type not in ("group", "supergroup"):
        return

    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat.id)
        if not game or game.phase != "LOBBY":
            message.reply_text(f"{GAME_PREFIX} Không có phòng chờ UNO nào để bắt đầu.", skip_cleanup=True)
            return
        if len(game.player_order) < MIN_PLAYERS:
            message.reply_text(f"{GAME_PREFIX} Cần tối thiểu <b>{MIN_PLAYERS}</b> người chơi để bắt đầu ván UNO!", parse_mode=ParseMode.HTML, skip_cleanup=True)
            return

    _start_uno_game(context.bot, chat.id)


def roiuno_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message or user.is_bot:
        return
    if chat.type not in ("group", "supergroup"):
        return

    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat.id)
        if not game or user.id not in game.players:
            message.reply_text(f"{GAME_PREFIX} Bạn không có mặt trong ván UNO hiện tại.", skip_cleanup=True)
            return

        name = game.players[user.id].name
        if game.phase == "LOBBY":
            game.players.pop(user.id, None)
            game.player_order.remove(user.id)
            _update_lobby_message(context.bot, game)
            message.reply_text(
                f"{GAME_PREFIX} 🚪 {mention_html(user.id, html.escape(name))} đã rời khỏi phòng chờ UNO.",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            return

        idx = game.player_order.index(user.id)
        was_current = (game.current_uid == user.id)
        game.player_order.pop(idx)
        game.players.pop(user.id, None)
        game.last_action_text = f"🚪 {html.escape(name)} đã rời khỏi ván UNO."

        if len(game.player_order) < MIN_PLAYERS:
            sole_winner = game.players[game.player_order[0]] if game.player_order else None
            _finish_uno_game(context.bot, game, sole_winner, f"{name} đã rời khỏi ván.")
            return

        if was_current:
            game.awaiting_color_uid = None
            game.awaiting_color_card = None
            game.pending_draw = 0
            game.challenge_active = False
            game.current_idx = idx % len(game.player_order) if game.direction == 1 else (idx - 1) % len(game.player_order)
            game.turn_token += 1
            if game.phase == "PLAYING":
                _schedule_turn_timer(game)
        elif idx < game.current_idx:
            game.current_idx -= 1

    _refresh_all_views(context.bot, game)


def tamdunguno_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message or user.is_bot:
        return
    if chat.type not in ("group", "supergroup"):
        return

    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat.id)
        if not game or game.phase == "LOBBY":
            message.reply_text(f"{GAME_PREFIX} Hiện không có ván UNO nào đang diễn ra để tạm dừng.", skip_cleanup=True)
            return

        if game.phase == "PAUSED":
            message.reply_text(
                f"{GAME_PREFIX} ⏸ Ván UNO hiện đang tạm dừng rồi. Dùng <code>/tieptucuno</code> để tiếp tục hoặc <code>/thamgiauno</code> để thêm người chơi!",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            return

        actor_name = user.full_name or user.first_name or "Người chơi"
        game.phase = "PAUSED"
        _cancel_uno_jobs(chat.id)
        _schedule_uno_job(chat.id, "pause_timeout", PAUSE_TIMEOUT_SECONDS, _pause_timeout_job)
        game.last_action_text = f"⏸ Ván UNO đã tạm dừng bởi {html.escape(actor_name)}."
        cur_p = game.current_player

        _refresh_all_views(context.bot, game)

    # Thông báo vào chat group
    context.bot.send_message(
        chat_id=chat.id,
        text=(
            f"{GAME_PREFIX} ⏸ <b>VÁN UNO ĐÃ TẠM DỪNG</b> bởi {mention_html(user.id, html.escape(actor_name))}.\n\n"
            f"• ➕ Trong lúc tạm dừng, người khác có thể gõ <code>/thamgiauno</code> (hoặc bấm nút trên bàn chơi) để tham gia vào ván này.\n"
            f"• ▶️ Dùng <code>/tieptucuno</code> để tiếp tục ván đấu.\n"
            f"• ⏳ <i>Ván sẽ tự động hủy sau 30 phút nếu không tiếp tục.</i>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    # Thông báo vào PM của người chơi hiện tại
    _send_pm_safe(
        context.bot,
        cur_p.user_id,
        f"{GAME_PREFIX} ⏸ <b>Ván UNO tại nhóm {html.escape(game.chat_title)} đã tạm dừng</b> bởi <b>{html.escape(actor_name)}</b>.\n"
        f"Đồng hồ lượt của bạn đã tạm ngưng — hãy chờ nhóm dùng <code>/tieptucuno</code> để chơi tiếp nhé!",
    )


def tieptucuno_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message or user.is_bot:
        return
    if chat.type not in ("group", "supergroup"):
        return

    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat.id)
        if not game or game.phase == "LOBBY":
            message.reply_text(f"{GAME_PREFIX} Hiện không có ván UNO nào trong nhóm.", skip_cleanup=True)
            return

        if game.phase != "PAUSED":
            message.reply_text(f"{GAME_PREFIX} Ván UNO hiện vẫn đang diễn ra bình thường!", skip_cleanup=True)
            return

        actor_name = user.full_name or user.first_name or "Người chơi"
        _resume_uno_game(context.bot, game, actor_name)


def huyuno_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if not chat or not user or not message or user.is_bot:
        return
    if chat.type not in ("group", "supergroup"):
        return

    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.pop(chat.id, None)

    if not game:
        message.reply_text(f"{GAME_PREFIX} Hiện không có phòng chờ hoặc ván UNO nào đang chạy trong nhóm.", skip_cleanup=True)
        return

    _cancel_uno_jobs(chat.id)

    if game.lobby_msg_id:
        try:
            context.bot.edit_message_reply_markup(
                chat_id=chat.id, message_id=game.lobby_msg_id, reply_markup=None
            )
        except Exception:
            pass
    if game.board_msg_id:
        try:
            context.bot.edit_message_reply_markup(
                chat_id=chat.id, message_id=game.board_msg_id, reply_markup=None
            )
        except Exception:
            pass

    actor_name = user.full_name or user.first_name or "Người chơi"
    context.bot.send_message(
        chat_id=chat.id,
        text=f"{GAME_PREFIX} 🛑 Ván UNO hiện tại đã được hủy bởi {mention_html(user.id, html.escape(actor_name))}.",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def unorules_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    message = update.effective_message
    if not chat or not message or chat.type not in ("group", "supergroup"):
        return

    with UNO_LOCK:
        game = ACTIVE_UNO_GAMES.get(chat.id)
        if not game:
            message.reply_text(f"{GAME_PREFIX} Chưa có phòng UNO nào. Hãy gõ /uno để tạo phòng và bật/tắt luật.", skip_cleanup=True)
            return
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        f"Cộng dồn (+2/+4): {'BẬT ✅' if game.rule_stacking else 'TẮT ❌'}",
                        callback_data=f"uno_rule({chat.id},stack)",
                    )
                ],
                [
                    InlineKeyboardButton(
                        f"Tự rút đến khi đánh được: {'BẬT ✅' if game.rule_auto_draw else 'TẮT ❌'}",
                        callback_data=f"uno_rule({chat.id},auto)",
                    )
                ],
                [
                    InlineKeyboardButton(
                        f"Hô UNO! & Bắt lỗi: {'BẬT ✅' if game.rule_uno_call else 'TẮT ❌'}",
                        callback_data=f"uno_rule({chat.id},uno)",
                    )
                ],
            ]
        )
    message.reply_text(
        f"{GAME_PREFIX} ⚙️ <b>CÀI ĐẶT LUẬT MỞ RỘNG (HOUSE RULES):</b>\nBấm vào từng nút bên dưới để bật/tắt:",
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
        skip_cleanup=True,
    )


def luatuno_command(update: Update, context: CallbackContext):
    message = update.effective_message
    if not message:
        return

    text = (
        f"{GAME_PREFIX} 🃏 <b>LUẬT CHƠI UNO (108 LÁ CHUẨN)</b>\n\n"
        f"• <b>Số người chơi:</b> 2 – 10 người. Mỗi người nhận 7 lá bài kèm hình ảnh qua <b>chat riêng (PM)</b> với bot.\n"
        f"• <b>Cách đánh:</b> Đánh lá bài cùng màu, cùng số/biểu tượng với lá trên bàn, hoặc lá Đổi màu (🌈 / 💥+4). Ai hết bài trước sẽ thắng.\n"
        f"• <b>Lá chức năng:</b>\n"
        f"  – 🚫 <b>Cấm lượt (Skip):</b> Người kế tiếp mất lượt.\n"
        f"  – 🔄 <b>Đảo chiều (Reverse):</b> Đổi chiều đánh (nếu chỉ có 2 người thì hoạt động như Skip).\n"
        f"  – <b>+2:</b> Người kế tiếp rút 2 lá và mất lượt (hoặc chồng bài nếu bật Stacking).\n"
        f"  – 🌈 <b>Đổi màu (Wild):</b> Chọn 1 trong 4 màu.\n"
        f"  – 💥 <b>Wild +4:</b> Chọn màu + người kế tiếp rút 4 lá. Người bị đánh có thể bấm <b>Khiếu nại</b> (nếu đối thủ đánh gian khi vẫn còn lá cùng màu thì đối thủ rút 4; nếu kiện sai thì người kiện rút 6).\n\n"
        f"⚙️ <b>Luật mở rộng (/unorules):</b>\n"
        f"  – <b>Cộng dồn (Stacking):</b> Đè +2 lên +2 (hoặc +4), đè +4 lên +4.\n"
        f"  – <b>Tự rút (Auto-Draw):</b> Rút liên tục cho đến khi gặp lá đánh được.\n"
        f"  – <b>Hô UNO!:</b> Khi còn 1 lá phải bấm nút <b>HÔ UNO!</b>, nếu người khác bấm <b>Bắt lỗi</b> trước sẽ bị phạt rút 2 lá.\n"
        f"  – <b>Chống AFK:</b> Mỗi lượt có {TURN_TIMEOUT_SECONDS}s; hết giờ tự rút 1 lá và chuyển lượt. AFK {MAX_AFK_STRIKES} lượt liên tiếp bị kick.\n"
        f"  – <b>Thêm người khi tạm dừng:</b> Khi ván đang tạm dừng (<code>/tamdunguno</code>), người mới có thể gõ <code>/thamgiauno</code> để vào chơi tiếp cùng nhóm.\n\n"
        f"📌 <b>Lệnh nhanh:</b> <code>/uno</code> • <code>/thamgiauno</code> • <code>/startuno</code> • <code>/roiuno</code> • <code>/tamdunguno</code> • <code>/tieptucuno</code> • <code>/huyuno</code> • <code>/unorules</code> • <code>/luatuno</code>"
    )
    message.reply_text(text, parse_mode=ParseMode.HTML, skip_cleanup=True)


# ==============================================================================
# XỬ LÝ CALLBACK BUTTONS (LOBBY, TẠM DỪNG, ĐÁNH BÀI, RÚT BÀI, CHỌN MÀU, HÔ UNO)
# ==============================================================================
def uno_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    user = update.effective_user
    data = query.data or ""
    bot = context.bot

    # 1. Nút phòng chờ & tham gia khi đang tạm dừng: join / leave / start / resume
    m_lobby = re.match(r"^uno_(join|leave|start|resume)\((-?\d+)\)$", data)
    if m_lobby:
        act, cid = m_lobby.group(1), int(m_lobby.group(2))
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game:
                query.answer("Phòng UNO không còn tồn tại!", show_alert=True)
                return

            if act == "resume":
                if game.phase != "PAUSED":
                    query.answer("Ván UNO hiện không ở trạng thái tạm dừng!", show_alert=True)
                    return
                actor_name = user.full_name or user.first_name or "Người chơi"
                query.answer("Đang tiếp tục ván UNO!")
                _resume_uno_game(bot, game, actor_name)
                return

            if act == "join" and game.phase == "PAUSED":
                ok, msg_txt = _join_paused_game(bot, game, user)
                query.answer(msg_txt, show_alert=not ok)
                return

            if game.phase != "LOBBY":
                query.answer("Phòng chờ đã đóng hoặc ván đã bắt đầu!", show_alert=True)
                return

            if act == "join":
                if user.id in game.players:
                    query.answer("Bạn đã có mặt trong phòng rồi!")
                    return
                if len(game.player_order) >= MAX_PLAYERS:
                    query.answer(f"Phòng đã đủ tối đa {MAX_PLAYERS} người chơi!", show_alert=True)
                    return
                can_pm = _send_pm_safe(
                    bot,
                    user.id,
                    f"{GAME_PREFIX} ✅ Bạn đã tham gia phòng UNO tại nhóm <b>{html.escape(game.chat_title)}</b>! Bài sẽ được gửi tại đây khi bắt đầu.",
                )
                if not can_pm:
                    query.answer(f"Vui lòng mở chat riêng với @{BOT_USERNAME} và bấm /start trước!", show_alert=True)
                    return
                game.players[user.id] = UnoPlayer(user.id, user.full_name or user.first_name or str(user.id))
                game.player_order.append(user.id)
                query.answer("Tham gia thành công!")
                _update_lobby_message(bot, game)
                return

            elif act == "leave":
                if user.id not in game.players:
                    query.answer("Bạn chưa tham gia phòng này!")
                    return
                game.players.pop(user.id, None)
                game.player_order.remove(user.id)
                query.answer("Đã rời khỏi phòng chờ.")
                _update_lobby_message(bot, game)
                return

            elif act == "start":
                if len(game.player_order) < MIN_PLAYERS:
                    query.answer(f"Cần tối thiểu {MIN_PLAYERS} người chơi để bắt đầu!", show_alert=True)
                    return
                query.answer("Đang chia bài và bắt đầu ván UNO!")

        _start_uno_game(bot, cid)
        return

    # 2. Bật/tắt House Rules
    m_rule = re.match(r"^uno_rule\((-?\d+),(stack|auto|uno)\)$", data)
    if m_rule:
        cid, rtype = int(m_rule.group(1)), m_rule.group(2)
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game:
                query.answer("Phòng UNO không còn tồn tại!", show_alert=True)
                return
            if rtype == "stack":
                game.rule_stacking = not game.rule_stacking
            elif rtype == "auto":
                game.rule_auto_draw = not game.rule_auto_draw
            elif rtype == "uno":
                game.rule_uno_call = not game.rule_uno_call
            query.answer("Đã cập nhật luật chơi!")
            if game.phase == "LOBBY":
                _update_lobby_message(bot, game)
            else:
                _refresh_group_board(bot, game)
        return

    # 3. Đẩy bàn chơi xuống dưới trong nhóm
    m_repost = re.match(r"^uno_repost\((-?\d+)\)$", data)
    if m_repost:
        cid = int(m_repost.group(1))
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game or game.phase not in ("PLAYING", "PAUSED"):
                query.answer("Ván đấu đã kết thúc!", show_alert=True)
                return
        query.answer("Đang đẩy bàn chơi xuống dưới...")
        _refresh_group_board(bot, game, force_new=True)
        return

    # 4. Hô UNO!
    m_say = re.match(r"^uno_say\((-?\d+)\)$", data)
    if m_say:
        cid = int(m_say.group(1))
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game or game.phase != "PLAYING" or user.id not in game.players:
                query.answer("Ván đấu không hoạt động!", show_alert=True)
                return
            p = game.players[user.id]
            if len(p.hand) <= 2:
                p.said_uno = True
                p.uno_vulnerable = False
                game.last_action_text = f"📣 <b>{html.escape(p.name)}</b> đã hô <b>UNO!</b>"
                query.answer("📣 UNO!")
                _refresh_all_views(bot, game)
            else:
                query.answer("Chỉ hô UNO khi còn 1–2 lá bài!", show_alert=True)
        return

    # 5. Bắt lỗi chưa hô UNO! (Catch!)
    m_catch = re.match(r"^uno_catch\((-?\d+),(\d+)\)$", data)
    if m_catch:
        cid, target_uid = int(m_catch.group(1)), int(m_catch.group(2))
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game or game.phase != "PLAYING":
                query.answer("Ván đấu đã kết thúc!", show_alert=True)
                return
            if user.id == target_uid:
                query.answer("Không thể tự bắt lỗi chính mình!", show_alert=True)
                return
            target_p = game.players.get(target_uid)
            if not target_p or not target_p.uno_vulnerable:
                query.answer("Đã quá muộn hoặc người này đã hô UNO rồi!", show_alert=True)
                return
            target_p.uno_vulnerable = False
            target_p.said_uno = False
            game.draw_cards(target_p, 2)
            catcher_name = user.first_name or "Ai đó"
            game.last_action_text = (
                f"🚨 <b>{html.escape(catcher_name)}</b> đã bắt lỗi <b>{html.escape(target_p.name)}</b> quên hô UNO! (Phạt +2 lá)"
            )
            query.answer("Bắt lỗi thành công! Đối thủ bị phạt +2 lá.")
        _refresh_all_views(bot, game)
        return

    # 6. Khiếu nại Wild +4
    m_chal = re.match(r"^uno_chal\((-?\d+),(yes|no)\)$", data)
    if m_chal:
        cid, choice = int(m_chal.group(1)), m_chal.group(2)
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game or game.phase != "PLAYING" or game.current_uid != user.id or not game.challenge_active:
                query.answer("Không thể khiếu nại lúc này!", show_alert=True)
                return

            cur_p = game.current_player
            cur_p.afk_strikes = 0
            offender = game.players.get(game.challenge_offender_uid)
            was_bluff = game.challenge_was_bluff

            game.challenge_active = False
            game.challenge_offender_uid = None
            game.pending_draw = 0
            game.pending_draw_type = ""

            if choice == "no":
                game.draw_cards(cur_p, 4)
                game.last_action_text = f"✋ <b>{html.escape(cur_p.name)}</b> chấp nhận rút 4 lá và mất lượt."
                game.advance_turn(1)
            else:
                if was_bluff and offender:
                    game.draw_cards(offender, 4)
                    game.last_action_text = (
                        f"⚖️ <b>{html.escape(cur_p.name)}</b> khiếu nại THÀNH CÔNG! "
                        f"<b>{html.escape(offender.name)}</b> đánh gian Wild +4 nên bị phạt rút 4 lá. Tới lượt {html.escape(cur_p.name)}!"
                    )
                    game.turn_token += 1
                else:
                    game.draw_cards(cur_p, 6)
                    game.last_action_text = (
                        f"⚖️ <b>{html.escape(cur_p.name)}</b> khiếu nại THẤT BẠI! "
                        f"Wild +4 hợp lệ — {html.escape(cur_p.name)} bị phạt rút 6 lá và mất lượt."
                    )
                    game.advance_turn(1)

            _schedule_turn_timer(game)
            query.answer("Đã xử lý!")
        _refresh_all_views(bot, game)
        return

    # 7. Chọn màu cho Wild / Wild +4
    m_col = re.match(r"^uno_col\((-?\d+),([RYGB])\)$", data)
    if m_col:
        cid, chosen_color = int(m_col.group(1)), m_col.group(2)
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game or game.phase != "PLAYING" or game.awaiting_color_uid != user.id:
                query.answer("Không phải lúc chọn màu!", show_alert=True)
                return

            cur_p = game.current_player
            cur_p.afk_strikes = 0
            played_card = game.awaiting_color_card
            game.active_color = chosen_color
            game.awaiting_color_uid = None
            game.awaiting_color_card = None

            if len(cur_p.hand) == 0:
                _finish_uno_game(bot, game, cur_p, "Đã đánh hết toàn bộ bài trên tay!")
                query.answer("Chúc mừng bạn đã thắng!")
                return

            if played_card and played_card.value == "wild4":
                game.pending_draw += 4
                game.pending_draw_type = "wild4"
                game.challenge_active = (game.pending_draw == 4)
                game.last_action_text = (
                    f"💥 <b>{html.escape(cur_p.name)}</b> đánh <b>Wild +4</b> và đổi sang màu {COLOR_EMOJI[chosen_color]} {COLOR_NAME[chosen_color]}!"
                )
            else:
                game.last_action_text = (
                    f"🌈 <b>{html.escape(cur_p.name)}</b> đổi sang màu {COLOR_EMOJI[chosen_color]} {COLOR_NAME[chosen_color]}!"
                )

            game.advance_turn(1)
            _schedule_turn_timer(game)
            query.answer(f"Đã chọn màu {COLOR_NAME[chosen_color]}!")
        _refresh_all_views(bot, game)
        return

    # 8. Đánh bài
    m_play = re.match(r"^uno_play\((-?\d+),(\d+)\)$", data)
    if m_play:
        cid, card_idx = int(m_play.group(1)), int(m_play.group(2))
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game or game.phase != "PLAYING" or game.current_uid != user.id:
                query.answer("Chưa đến lượt của bạn hoặc ván đang tạm dừng!", show_alert=True)
                return
            if game.awaiting_color_uid == user.id:
                query.answer("Hãy chọn màu trước!", show_alert=True)
                return

            cur_p = game.current_player
            if card_idx < 0 or card_idx >= len(cur_p.hand):
                query.answer("Lá bài không hợp lệ!", show_alert=True)
                return

            card = cur_p.hand[card_idx]
            if not game.can_play_card(card):
                query.answer("Lá bài này không khớp màu hoặc số/chức năng!", show_alert=True)
                return

            for p_other in game.players.values():
                if p_other.user_id != cur_p.user_id:
                    p_other.uno_vulnerable = False

            cur_p.afk_strikes = 0
            had_matching_color = any(
                c.color == game.active_color for i, c in enumerate(cur_p.hand) if i != card_idx
            )

            cur_p.hand.pop(card_idx)
            game.discard_pile.append(card)
            game.challenge_active = False

            if len(cur_p.hand) == 1 and game.rule_uno_call:
                if not cur_p.said_uno:
                    cur_p.uno_vulnerable = True
            else:
                cur_p.said_uno = False
                cur_p.uno_vulnerable = False

            if card.color == "W":
                if len(cur_p.hand) == 0:
                    _finish_uno_game(bot, game, cur_p, "Đã đánh hết toàn bộ bài trên tay!")
                    query.answer("Chúc mừng bạn đã thắng!")
                    return
                game.awaiting_color_uid = cur_p.user_id
                game.awaiting_color_card = card
                if card.value == "wild4":
                    game.challenge_offender_uid = cur_p.user_id
                    game.challenge_was_bluff = had_matching_color
                game.last_action_text = f"🃏 <b>{html.escape(cur_p.name)}</b> vừa đánh {card.label()}, đang chọn màu..."
                query.answer("Hãy chọn màu!")
                _refresh_all_views(bot, game)
                return

            game.active_color = card.color

            if len(cur_p.hand) == 0:
                _finish_uno_game(bot, game, cur_p, "Đã đánh hết toàn bộ bài trên tay!")
                query.answer("Chúc mừng bạn đã thắng!")
                return

            step = 1
            if card.value == "skip":
                step = 2
                skipped_uid = game.player_order[(game.current_idx + game.direction) % len(game.player_order)]
                game.last_action_text = (
                    f"🚫 <b>{html.escape(cur_p.name)}</b> đánh {card.label()} — {html.escape(game.players[skipped_uid].name)} bị mất lượt!"
                )
            elif card.value == "reverse":
                if len(game.player_order) == 2:
                    step = 2
                    game.last_action_text = f"🔄 <b>{html.escape(cur_p.name)}</b> đánh {card.label()} (2 người = Cấm lượt)!"
                else:
                    game.direction *= -1
                    game.last_action_text = f"🔄 <b>{html.escape(cur_p.name)}</b> đánh {card.label()} — Đảo chiều bàn chơi!"
            elif card.value == "draw2":
                if game.rule_stacking:
                    game.pending_draw += 2
                    game.pending_draw_type = "draw2"
                    game.last_action_text = (
                        f"🔥 <b>{html.escape(cur_p.name)}</b> đánh {card.label()} (Cộng dồn +{game.pending_draw} lá)!"
                    )
                else:
                    next_uid = game.player_order[(game.current_idx + game.direction) % len(game.player_order)]
                    next_p = game.players[next_uid]
                    game.draw_cards(next_p, 2)
                    step = 2
                    game.last_action_text = (
                        f"💥 <b>{html.escape(cur_p.name)}</b> đánh {card.label()} — {html.escape(next_p.name)} rút 2 lá và mất lượt!"
                    )
            else:
                game.last_action_text = f"🃏 <b>{html.escape(cur_p.name)}</b> đã đánh {card.label()}."

            game.advance_turn(step)
            _schedule_turn_timer(game)
            query.answer("Đã đánh bài!")
        _refresh_all_views(bot, game)
        return

    # 9. Rút bài (Draw / Nhận phạt cộng dồn / Auto-Draw)
    m_draw = re.match(r"^uno_draw\((-?\d+)\)$", data)
    if m_draw:
        cid = int(m_draw.group(1))
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game or game.phase != "PLAYING" or game.current_uid != user.id:
                query.answer("Chưa đến lượt của bạn hoặc ván đang tạm dừng!", show_alert=True)
                return

            cur_p = game.current_player
            cur_p.afk_strikes = 0

            if game.pending_draw > 0:
                n_draw = game.pending_draw
                game.draw_cards(cur_p, n_draw)
                game.pending_draw = 0
                game.pending_draw_type = ""
                game.challenge_active = False
                game.last_action_text = f"📥 <b>{html.escape(cur_p.name)}</b> đã ôm +{n_draw} lá phạt và mất lượt."
                game.advance_turn(1)
                _schedule_turn_timer(game)
                query.answer(f"Đã rút {n_draw} lá!")
                _refresh_all_views(bot, game)
                return

            if game.rule_auto_draw:
                drawn_count = 0
                found_playable = False
                for _ in range(12):
                    c = game.draw_one()
                    if not c:
                        break
                    cur_p.hand.append(c)
                    drawn_count += 1
                    if game.can_play_card(c):
                        found_playable = True
                        break
                cur_p.hand.sort(key=lambda x: x.sort_key())
                if len(cur_p.hand) > 1:
                    cur_p.said_uno = False
                    cur_p.uno_vulnerable = False

                if found_playable:
                    game.drawn_this_turn_uid = cur_p.user_id
                    game.last_action_text = f"📥 <b>{html.escape(cur_p.name)}</b> đã tự rút {drawn_count} lá và tìm thấy bài hợp lệ!"
                    query.answer(f"Đã rút {drawn_count} lá — hãy đánh bài hoặc Bỏ lượt!")
                else:
                    game.last_action_text = f"📥 <b>{html.escape(cur_p.name)}</b> đã rút {drawn_count} lá nhưng không có bài đánh."
                    game.advance_turn(1)
                    _schedule_turn_timer(game)
                    query.answer(f"Đã rút {drawn_count} lá và chuyển lượt!")
                _refresh_all_views(bot, game)
                return

            drawn = game.draw_cards(cur_p, 1)
            if not drawn:
                game.last_action_text = f"📥 Bộ bài đã hết, <b>{html.escape(cur_p.name)}</b> chuyển lượt."
                game.advance_turn(1)
                _schedule_turn_timer(game)
                query.answer("Hết bài rút, chuyển lượt!")
            elif game.can_play_card(drawn[0]):
                game.drawn_this_turn_uid = cur_p.user_id
                game.last_action_text = f"📥 <b>{html.escape(cur_p.name)}</b> đã rút 1 lá..."
                query.answer(f"Rút được {drawn[0].label()} — có thể đánh ngay hoặc bấm Bỏ lượt!")
            else:
                game.last_action_text = f"📥 <b>{html.escape(cur_p.name)}</b> đã rút 1 lá và chuyển lượt."
                game.advance_turn(1)
                _schedule_turn_timer(game)
                query.answer(f"Rút được {drawn[0].label()} (không đánh được) — chuyển lượt!")

        _refresh_all_views(bot, game)
        return

    # 10. Bỏ lượt sau khi rút 1 lá đánh được
    m_pass = re.match(r"^uno_pass\((-?\d+)\)$", data)
    if m_pass:
        cid = int(m_pass.group(1))
        with UNO_LOCK:
            game = ACTIVE_UNO_GAMES.get(cid)
            if not game or game.phase != "PLAYING" or game.current_uid != user.id:
                query.answer("Chưa đến lượt của bạn hoặc ván đang tạm dừng!", show_alert=True)
                return
            cur_p = game.current_player
            cur_p.afk_strikes = 0
            game.last_action_text = f"⏭ <b>{html.escape(cur_p.name)}</b> đã bỏ lượt."
            game.advance_turn(1)
            _schedule_turn_timer(game)
            query.answer("Đã bỏ lượt!")
        _refresh_all_views(bot, game)
        return


# ==============================================================================
# KHAI BÁO MODULE & HANDLERS
# ==============================================================================
__is_game__ = True
__mod_name__ = "UNO"

__help__ = """
*Trò chơi bài UNO (2 – 10 người chơi, 108 lá chuẩn, gửi ảnh bài qua chat riêng):*

 ❍ /uno*:* Tạo phòng chờ ván UNO mới trong nhóm.
 ❍ /thamgiauno*:* Tham gia phòng chờ UNO (hoặc tham gia thêm vào ván đang tạm dừng).
 ❍ /startuno*:* Bắt đầu ván UNO ngay khi đủ tối thiểu 2 người chơi.
 ❍ /roiuno*:* Rời khỏi phòng chờ hoặc thoát giữa ván UNO.
 ❍ /tamdunguno*:* Tạm dừng ván UNO đang diễn ra (báo nhóm & PM người chơi hiện tại).
 ❍ /tieptucuno*:* Tiếp tục ván UNO đang tạm dừng.
 ❍ /huyuno*:* Hủy ván UNO hoặc phòng chờ hiện tại.
 ❍ /unorules*:* Bật/tắt các luật mở rộng (Cộng dồn +2/+4, Tự rút, Hô UNO!).
 ❍ /luatuno*:* Xem luật chơi UNO chi tiết.
"""

UNO_CMD_HANDLER = CommandHandler("uno", uno_command, filters=Filters.chat_type.groups, run_async=True)
THAMGIAUNO_HANDLER = CommandHandler("thamgiauno", thamgiauno_command, filters=Filters.chat_type.groups, run_async=True)
STARTUNO_HANDLER = CommandHandler("startuno", startuno_command, filters=Filters.chat_type.groups, run_async=True)
ROIUNO_HANDLER = CommandHandler("roiuno", roiuno_command, filters=Filters.chat_type.groups, run_async=True)
TAMDUNGUNO_HANDLER = CommandHandler("tamdunguno", tamdunguno_command, filters=Filters.chat_type.groups, run_async=True)
TIEPTUCUNO_HANDLER = CommandHandler("tieptucuno", tieptucuno_command, filters=Filters.chat_type.groups, run_async=True)
HUYUNO_HANDLER = CommandHandler("huyuno", huyuno_command, filters=Filters.chat_type.groups, run_async=True)
UNORULES_HANDLER = CommandHandler("unorules", unorules_command, filters=Filters.chat_type.groups, run_async=True)
LUATUNO_HANDLER = CommandHandler("luatuno", luatuno_command, run_async=True)
UNO_CALLBACK_HANDLER = CallbackQueryHandler(uno_callback, pattern=r"^uno_", run_async=True)

dispatcher.add_handler(UNO_CMD_HANDLER)
dispatcher.add_handler(THAMGIAUNO_HANDLER)
dispatcher.add_handler(STARTUNO_HANDLER)
dispatcher.add_handler(ROIUNO_HANDLER)
dispatcher.add_handler(TAMDUNGUNO_HANDLER)
dispatcher.add_handler(TIEPTUCUNO_HANDLER)
dispatcher.add_handler(HUYUNO_HANDLER)
dispatcher.add_handler(UNORULES_HANDLER)
dispatcher.add_handler(LUATUNO_HANDLER)
dispatcher.add_handler(UNO_CALLBACK_HANDLER)

__handlers__ = [
    UNO_CMD_HANDLER,
    THAMGIAUNO_HANDLER,
    STARTUNO_HANDLER,
    ROIUNO_HANDLER,
    TAMDUNGUNO_HANDLER,
    TIEPTUCUNO_HANDLER,
    HUYUNO_HANDLER,
    UNORULES_HANDLER,
    LUATUNO_HANDLER,
    UNO_CALLBACK_HANDLER,
]
