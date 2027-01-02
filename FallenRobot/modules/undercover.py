import html
import random
import re
import threading
import time
import unicodedata
from typing import Dict, List, Optional, Set, Tuple

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ParseMode,
    Update,
)
from telegram.error import BadRequest, Unauthorized
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    Filters,
    MessageHandler,
)
from telegram.utils.helpers import mention_html

from FallenRobot import (
    BOT_USERNAME,
    LOGGER,
    dispatcher,
    is_bot_owner,
    updater,
)
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin

# ==============================================================================
# CẤU HÌNH GAME — AI LÀ GIÁN ĐIỆP (UNDERCOVER)
# ==============================================================================
GAME_PREFIX = "[Gián Điệp]"
MIN_PLAYERS = 4
MAX_PLAYERS = 18
FACELESS_MIN_PLAYERS = 6         # Từ 6 người chơi trở lên mới bật được Kẻ Vô Diện
LOBBY_TIMEOUT_SECONDS = 600      # 10 phút chờ mở phòng
PAUSE_TIMEOUT_SECONDS = 1800     # 30 phút tạm dừng tối đa trước khi tự hủy
DESCRIBE_DURATION_SECONDS = 60   # 1 phút mỗi lượt mô tả
DISCUSS_DURATION_SECONDS = 90    # 1 phút 30 giây thảo luận tự do
VOTE_DURATION_SECONDS = 60       # 1 phút bỏ phiếu qua PM
MR_WHITE_GUESS_SECONDS = 30      # 30 giây để Từ Trắng đoán từ khóa
WIN_BONUS_XP = 200
PARTICIPATE_XP = 80

# Kho cặp từ khóa tiếng Việt (Dân thường, Gián điệp)
WORD_PAIRS: List[Tuple[str, str]] = [
    ("Cà phê", "Trà sữa"),
    ("Phở", "Bún bò"),
    ("Bánh mì", "Xôi"),
    ("Chó", "Mèo"),
    ("Bóng đá", "Bóng rổ"),
    ("Biển", "Hồ bơi"),
    ("Mùa hè", "Mùa đông"),
    ("Mặt trời", "Mặt trăng"),
    ("Xe máy", "Xe đạp"),
    ("Ô tô", "Xe buýt"),
    ("Máy bay", "Tàu hỏa"),
    ("Điện thoại", "Máy tính bảng"),
    ("Laptop", "Máy tính bàn"),
    ("Facebook", "Instagram"),
    ("TikTok", "YouTube"),
    ("Zalo", "Telegram"),
    ("Kem", "Sữa chua"),
    ("Táo", "Lê"),
    ("Cam", "Quýt"),
    ("Dưa hấu", "Dưa lưới"),
    ("Chuối", "Xoài"),
    ("Cơm tấm", "Cơm chiên"),
    ("Lẩu", "Nướng"),
    ("Gà rán", "Pizza"),
    ("Hủ tiếu", "Mì gói"),
    ("Bún chả", "Bún đậu"),
    ("Trà chanh", "Nước mía"),
    ("Bia", "Rượu"),
    ("Sữa tươi", "Sữa đậu nành"),
    ("Áo thun", "Áo sơ mi"),
    ("Quần jean", "Quần tây"),
    ("Giày thể thao", "Dép"),
    ("Kính cận", "Kính râm"),
    ("Đồng hồ", "Vòng tay"),
    ("Bút bi", "Bút chì"),
    ("Sách giáo khoa", "Truyện tranh"),
    ("Rạp chiếu phim", "Quán karaoke"),
    ("Bệnh viện", "Phòng khám"),
    ("Trường học", "Thư viện"),
    ("Siêu thị", "Chợ"),
    ("Khách sạn", "Homestay"),
    ("Bác sĩ", "Y tá"),
    ("Giáo viên", "Gia sư"),
    ("Công an", "Bảo vệ"),
    ("Đầu bếp", "Phục vụ"),
    ("Ca sĩ", "Diễn viên"),
    ("Đàn guitar", "Đàn piano"),
    ("Cầu lông", "Quần vợt"),
    ("Bơi lội", "Chạy bộ"),
    ("Cờ vua", "Cờ tướng"),
    ("Ma Sói", "UNO"),
    ("Liên Quân", "Liên Minh"),
    ("Tết Nguyên Đán", "Trung Thu"),
    ("Noel", "Halloween"),
    ("Hà Nội", "Sài Gòn"),
    ("Đà Lạt", "Sa Pa"),
    ("Đà Nẵng", "Nha Trang"),
    ("Mưa", "Bão"),
    ("Núi", "Rừng"),
    ("Sông", "Suối"),
    ("Bàn chải", "Kem đánh răng"),
    ("Gối", "Chăn"),
    ("Quạt máy", "Máy lạnh"),
    ("Tủ lạnh", "Lò vi sóng"),
    ("Bếp ga", "Bếp từ"),
]


# ==============================================================================
# TIỆN ÍCH CHUẨN HÓA TIẾNG VIỆT (ANTI-CHEAT & SO KHỚP TỪ KHÓA)
# ==============================================================================
def _normalize_vi(text: str) -> str:
    s = unicodedata.normalize("NFD", text.lower().strip())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("đ", "d")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _contains_forbidden_word(desc: str, forbidden_words: List[str]) -> bool:
    norm_desc = f" {_normalize_vi(desc)} "
    raw_desc = desc.lower()
    for w in forbidden_words:
        if not w:
            continue
        if w.lower() in raw_desc:
            return True
        norm_w = _normalize_vi(w)
        if norm_w and f" {norm_w} " in norm_desc:
            return True
    return False


def _is_admin_safe(chat, user_id: int) -> bool:
    if is_bot_owner(user_id) or user_id == 1087968824:
        return True
    try:
        member = chat.get_member(user_id)
        if member and member.status in ("administrator", "creator"):
            return True
    except Exception:
        pass
    return is_user_admin(chat, user_id)


def _send_pm_safe(bot, user_id: int, text: str, reply_markup=None) -> bool:
    try:
        bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
        )
        return True
    except (Unauthorized, BadRequest):
        return False
    except Exception:
        return False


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
    except Exception as exc:
        LOGGER.warning(f"[Gián Điệp] Không thể cộng XP vào ranking: {exc}")


def _cancel_game_jobs(chat_id: int):
    jq = updater.job_queue if updater else None
    if not jq:
        return
    prefix = f"uc_{chat_id}_"
    for job in jq.jobs():
        if job.name and job.name.startswith(prefix):
            job.schedule_removal()


def _schedule_job(chat_id: int, name_suffix: str, delay: float, callback, extra_ctx: Optional[dict] = None):
    jq = updater.job_queue if updater else None
    if jq:
        ctx = {"chat_id": chat_id}
        if extra_ctx:
            ctx.update(extra_ctx)
        jq.run_once(
            callback,
            when=max(1.0, delay),
            context=ctx,
            name=f"uc_{chat_id}_{name_suffix}",
        )


# ==============================================================================
# CẤU TRÚC DỮ LIỆU VÁN CHƠI
# ==============================================================================
class UCPlayer:
    def __init__(self, user_id: int, name: str, number: int):
        self.user_id = user_id
        self.name = name
        self.number = number
        self.role: str = "civilian"   # civilian, spy, mr_white, faceless
        self.word: Optional[str] = None
        self.faceless_team: Optional[str] = None  # phe sau khi Kẻ Vô Diện sao chép (civilian / spy / mr_white)
        self.copied_target_uid: Optional[int] = None
        self.alive: bool = True
        self.afk_streak: int = 0
        self.described_this_round: bool = False
        self.voted_this_round: bool = False


class UndercoverGame:
    def __init__(self, chat_id: int, chat_title: str, host_id: int, host_name: str):
        self.chat_id = chat_id
        self.chat_title = chat_title
        self.host_id = host_id
        self.host_name = host_name

        # Settings
        self.enable_mr_white: bool = True
        self.enable_faceless: bool = False   # Bật được khi có từ 6 người chơi trở lên
        self.hide_role_on_elim: bool = True  # Mặc định chế độ khó (ẩn vai trò)
        self.describe_sec: int = DESCRIBE_DURATION_SECONDS

        # State: WAITING, DESCRIBING, DISCUSSING, VOTING, MR_WHITE_GUESS, PAUSED, ENDED
        self.phase: str = "WAITING"
        self.paused_from_phase: Optional[str] = None
        self.round_num: int = 0
        self.status_msg_id: Optional[int] = None

        self.players: Dict[int, UCPlayer] = {}
        self.player_order: List[int] = []

        self.civilian_word: str = ""
        self.spy_word: str = ""

        # Describing state
        self.speaking_order: List[int] = []
        self.current_speaker_idx: int = 0
        self.round_descriptions: List[Tuple[int, str]] = []
        self.turn_token: int = 0

        # Voting state
        self.votes: Dict[int, int] = {}           # voter_uid -> target_uid
        self.vote_pm_msgs: Dict[int, int] = {}    # voter_uid -> pm_msg_id

        # Mr. White guess state
        self.guessing_white_uid: Optional[int] = None

    def alive_players(self) -> List[UCPlayer]:
        return [self.players[uid] for uid in self.player_order if self.players[uid].alive]

    def current_speaker(self) -> Optional[UCPlayer]:
        if 0 <= self.current_speaker_idx < len(self.speaking_order):
            uid = self.speaking_order[self.current_speaker_idx]
            return self.players.get(uid)
        return None


UC_LOCK = threading.RLock()
ACTIVE_UC_GAMES: Dict[int, UndercoverGame] = {}
WHITE_GUESS_PM_MAP: Dict[int, int] = {}  # user_id -> chat_id


# ==============================================================================
# CẬP NHẬT 1 TIN NHẮN TRẠNG THÁI CHÍNH (CHỐNG SPAM NHÓM)
# ==============================================================================
def _edit_or_send_status(bot, game: UndercoverGame, text: str, reply_markup=None):
    if game.status_msg_id:
        try:
            bot.edit_message_text(
                chat_id=game.chat_id,
                message_id=game.status_msg_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=reply_markup,
            )
            return
        except BadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return
    sent = bot.send_message(
        chat_id=game.chat_id,
        text=text,
        parse_mode=ParseMode.HTML,
        reply_markup=reply_markup,
        skip_cleanup=True,
    )
    game.status_msg_id = sent.message_id


def _build_lobby_text(game: UndercoverGame) -> str:
    players_lines = [
        f"  {idx}. {mention_html(game.players[uid].user_id, html.escape(game.players[uid].name))}"
        for idx, uid in enumerate(game.player_order, start=1)
    ]
    p_str = "\n".join(players_lines) if players_lines else "  <i>Chưa có ai tham gia...</i>"
    mw_lbl = "BẬT" if game.enable_mr_white else "TẮT"
    fl_lbl = "BẬT" if game.enable_faceless else "TẮT"
    hard_lbl = "BẬT (Chế độ khó)" if game.hide_role_on_elim else "TẮT"

    return (
        f"{GAME_PREFIX} 🕵️ <b>PHÒNG CHỜ — AI LÀ GIÁN ĐIỆP</b>\n\n"
        f"• Chủ phòng: {mention_html(game.host_id, html.escape(game.host_name))}\n"
        f"• Người chơi: <b>{len(game.player_order)}/{MAX_PLAYERS}</b> (Tối thiểu {MIN_PLAYERS})\n"
        f"• Cài đặt: Từ Trắng <b>[{mw_lbl}]</b> | Kẻ Vô Diện (≥6) <b>[{fl_lbl}]</b> | Ẩn vai <b>[{hard_lbl}]</b>\n"
        f"• Danh sách:\n{p_str}\n\n"
        f"⚠️ <i>Người chơi bắt buộc bấm <code>/start</code> với @{BOT_USERNAME} ở chat riêng trước khi tham gia để nhận từ khóa & bỏ phiếu kín qua PM!</i>\n"
        f"💡 <i>Dùng nút bên dưới hoặc gõ <code>/thamgiagiandiep</code> / <code>/roigiandiep</code>.</i>"
    )


def _build_lobby_kb(game: UndercoverGame) -> InlineKeyboardMarkup:
    cid = game.chat_id
    mw_txt = "🤍 Từ Trắng: BẬT" if game.enable_mr_white else "🤍 Từ Trắng: TẮT"
    fl_txt = "👤 Kẻ Vô Diện: BẬT" if game.enable_faceless else "👤 Kẻ Vô Diện: TẮT"
    hr_txt = "🎭 Ẩn vai: BẬT" if game.hide_role_on_elim else "🎭 Ẩn vai: TẮT"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Tham gia", callback_data=f"uc_join({cid})"),
                InlineKeyboardButton("🚪 Rời phòng", callback_data=f"uc_leave({cid})"),
            ],
            [
                InlineKeyboardButton(mw_txt, callback_data=f"uc_tog_mw({cid})"),
                InlineKeyboardButton(fl_txt, callback_data=f"uc_tog_fl({cid})"),
            ],
            [
                InlineKeyboardButton(hr_txt, callback_data=f"uc_tog_hr({cid})"),
            ],
            [
                InlineKeyboardButton("▶️ Bắt đầu (Chủ phòng / Admin)", callback_data=f"uc_start({cid})"),
            ],
        ]
    )


# ==============================================================================
# PHÂN BỔ VAI TRÒ & KHỞI CHẠY VÁN ĐẤU (DEALING)
# ==============================================================================
def _assign_roles(game: UndercoverGame):
    n = len(game.player_order)
    if n <= 6:
        spy_count = 1
    elif n <= 9:
        spy_count = 2
    else:
        spy_count = 3

    white_count = 1 if (game.enable_mr_white and n >= 4) else 0
    faceless_count = 1 if (game.enable_faceless and n >= FACELESS_MIN_PLAYERS) else 0
    civ_count = n - spy_count - white_count - faceless_count

    roles = (
        ["civilian"] * civ_count
        + ["spy"] * spy_count
        + ["mr_white"] * white_count
        + ["faceless"] * faceless_count
    )
    random.shuffle(roles)

    w_civ, w_spy = random.choice(WORD_PAIRS)
    if random.random() < 0.5:
        w_civ, w_spy = w_spy, w_civ
    game.civilian_word = w_civ
    game.spy_word = w_spy

    for uid, role in zip(game.player_order, roles):
        p = game.players[uid]
        p.role = role
        if role == "civilian":
            p.word = w_civ
        elif role == "spy":
            p.word = w_spy
        else:
            p.word = None


def _start_game_flow(bot, chat_id: int):
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "WAITING" or len(game.player_order) < MIN_PLAYERS:
            return
        _cancel_game_jobs(chat_id)
        _assign_roles(game)
        game.round_num = 1

    # Gửi từ khóa qua PM cho từng người
    for uid in game.player_order:
        p = game.players[uid]
        if p.role == "mr_white":
            pm_txt = (
                f"{GAME_PREFIX} 🤍 <b>VAI TRÒ CỦA BẠN ({html.escape(game.chat_title)})</b>\n\n"
                f"• Bạn là <b>TỪ TRẮNG (Mr. White)</b> — bạn <b>không có từ khóa</b>!\n"
                f"• Hãy lắng nghe mô tả của mọi người để hòa nhập. Nếu bị loại, bạn có <b>30 giây</b> đoán từ khóa của Dân thường để lật kèo thắng ngay!"
            )
            _send_pm_safe(bot, uid, pm_txt)
        elif p.role == "faceless":
            others = [game.players[x] for x in game.player_order if x != uid]
            btns = [
                InlineKeyboardButton(
                    text=f"#{o.number} {o.name[:18]}",
                    callback_data=f"uc_copy({chat_id},{o.user_id})",
                )
                for o in others
            ]
            kb_copy = InlineKeyboardMarkup([btns[i : i + 2] for i in range(0, len(btns), 2)])
            pm_txt = (
                f"{GAME_PREFIX} 👤 <b>VAI TRÒ CỦA BẠN: KẺ VÔ DIỆN ({html.escape(game.chat_title)})</b>\n\n"
                f"📖 <b>Hướng dẫn kỹ năng Kẻ Vô Diện:</b>\n"
                f"• Ban đầu bạn <b>chưa có từ khóa và chưa thuộc phe nào</b>.\n"
                f"• Hãy bấm chọn <b>1 người chơi</b> bên dưới để <b>sao chép toàn bộ từ khóa và gia nhập phe</b> của người đó (Dân thường, Gián điệp hoặc Từ Trắng)!\n"
                f"• Sau khi sao chép thành công, bạn sẽ chơi và tính điều kiện thắng theo đúng phe vừa sao chép."
            )
            _send_pm_safe(bot, uid, pm_txt, reply_markup=kb_copy)
        else:
            pm_txt = (
                f"{GAME_PREFIX} 🔑 <b>TỪ KHÓA CỦA BẠN ({html.escape(game.chat_title)})</b>\n\n"
                f"• Từ khóa bí mật: <b>{html.escape(p.word)}</b>\n"
                f"• <i>Không được nhắc trực tiếp từ khóa (kể cả viết không dấu) khi mô tả trong nhóm!</i>"
            )
            _send_pm_safe(bot, uid, pm_txt)

    _begin_describing_round(bot, chat_id)


# ==============================================================================
# VÒNG MÔ TẢ (DESCRIBING)
# ==============================================================================
def _begin_describing_round(bot, chat_id: int):
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase == "ENDED":
            return

        game.phase = "DESCRIBING"
        game.round_descriptions.clear()
        alive_uids = [p.user_id for p in game.alive_players()]
        for uid in alive_uids:
            game.players[uid].described_this_round = False
            game.players[uid].voted_this_round = False

        random.shuffle(alive_uids)
        # Vòng 1 luôn đẩy Từ Trắng xuống sau vị trí số 1
        if game.round_num == 1 and len(alive_uids) > 1:
            if game.players[alive_uids[0]].role in ("mr_white", "faceless"):
                valid_swaps = [
                    i for i in range(1, len(alive_uids))
                    if game.players[alive_uids[i]].role not in ("mr_white", "faceless")
                ]
                swap_idx = random.choice(valid_swaps) if valid_swaps else random.randint(1, len(alive_uids) - 1)
                alive_uids[0], alive_uids[swap_idx] = alive_uids[swap_idx], alive_uids[0]

        game.speaking_order = alive_uids
        game.current_speaker_idx = 0

    _prompt_current_speaker(bot, chat_id)


def _prompt_current_speaker(bot, chat_id: int):
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "DESCRIBING":
            return

        if game.current_speaker_idx >= len(game.speaking_order):
            _finish_describing_round(bot, chat_id)
            return

        speaker = game.current_speaker()
        if not speaker or not speaker.alive:
            game.current_speaker_idx += 1
            _prompt_current_speaker(bot, chat_id)
            return

        game.turn_token += 1
        token = game.turn_token

        order_lines = []
        for idx, uid in enumerate(game.speaking_order, start=1):
            p = game.players[uid]
            if idx - 1 < game.current_speaker_idx:
                icon = "✅"
            elif idx - 1 == game.current_speaker_idx:
                icon = "🎙"
            else:
                icon = "⏳"
            order_lines.append(f"  {icon} {idx}. {html.escape(p.name)}")

        text = (
            f"{GAME_PREFIX} 🎙 <b>VÒNG {game.round_num} — LƯỢT MÔ TẢ</b>\n\n"
            f"👉 Đến lượt: {mention_html(speaker.user_id, html.escape(speaker.name))} "
            f"(<b>{game.describe_sec} giây</b>)\n"
            f"• Nhắn <b>1 tin nhắn văn bản</b> để mô tả từ khóa của bạn.\n"
            f"• <i>Cấm nhắc trực tiếp từ khóa (kể cả không dấu).</i>\n\n"
            f"📋 <b>Thứ tự vòng này:</b>\n" + "\n".join(order_lines)
        )

    _cancel_game_jobs(chat_id)
    _edit_or_send_status(bot, game, text)
    _schedule_job(
        chat_id,
        "desc_timeout",
        game.describe_sec,
        _describe_timeout_job,
        extra_ctx={"token": token},
    )


def _describe_timeout_job(context: CallbackContext):
    ctx = context.job.context or {}
    chat_id = ctx.get("chat_id")
    token = ctx.get("token")
    if not chat_id:
        return

    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "DESCRIBING" or game.turn_token != token:
            return
        speaker = game.current_speaker()
        if speaker:
            game.round_descriptions.append((speaker.user_id, "[Bỏ qua lượt]"))
        game.current_speaker_idx += 1

    _prompt_current_speaker(context.bot, chat_id)


def _finish_describing_round(bot, chat_id: int):
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "DESCRIBING":
            return
        _cancel_game_jobs(chat_id)
        game.phase = "DISCUSSING"

        summary_lines = []
        for idx, (uid, desc) in enumerate(game.round_descriptions, start=1):
            p = game.players.get(uid)
            pname = html.escape(p.name) if p else str(uid)
            summary_lines.append(f"  <b>{idx}. {pname}:</b> {html.escape(desc)}")

        summary_text = (
            f"{GAME_PREFIX} 📝 <b>TỔNG HỢP MÔ TẢ — VÒNG {game.round_num}</b>\n\n"
            + "\n".join(summary_lines)
            + f"\n\n💬 <b>THẢO LUẬN TỰ DO ({DISCUSS_DURATION_SECONDS} giây):</b> "
            f"Mọi người hãy đối chiếu các mô tả trên và tìm ra Gián điệp trước khi mở bỏ phiếu!"
        )

    # Gửi 1 tin nhắn tổng hợp cố định để chống sửa/xóa tin cũ
    bot.send_message(
        chat_id=chat_id,
        text=summary_text,
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )
    _schedule_job(chat_id, "start_vote", DISCUSS_DURATION_SECONDS, _start_voting_job)


# ==============================================================================
# THẢO LUẬN & BỎ PHIẾU ẨN DANH QUA PM (VOTING)
# ==============================================================================
def _build_pm_vote_kb(chat_id: int, candidates: List[UCPlayer], selected_uid: Optional[int] = None) -> InlineKeyboardMarkup:
    btns = []
    for p in candidates:
        prefix = "✅ " if selected_uid == p.user_id else ""
        btns.append(
            InlineKeyboardButton(
                text=f"{prefix}#{p.number} {p.name[:18]}",
                callback_data=f"uc_vote({chat_id},{p.user_id})",
            )
        )
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    return InlineKeyboardMarkup(rows)


def _start_voting_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return
    bot = context.bot

    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "DISCUSSING":
            return

        game.phase = "VOTING"
        game.votes.clear()
        game.vote_pm_msgs.clear()
        alive = game.alive_players()
        round_num = game.round_num
        chat_title = game.chat_title

    _edit_or_send_status(
        bot,
        game,
        f"{GAME_PREFIX} 🗳 <b>BỎ PHIẾU ẨN DANH — VÒNG {round_num} ({VOTE_DURATION_SECONDS} giây)</b>\n\n"
        f"📩 Bot đã gửi bảng bỏ phiếu vào <b>tin nhắn riêng (PM)</b> của từng người còn sống.\n"
        f"• Phiếu bầu được <b>ẩn danh</b>, cho phép <b>đổi phiếu</b> trước khi hết giờ.\n"
        f"• Đã bỏ phiếu: <b>0/{len(alive)}</b> (tự chốt ngay khi đủ 100%).",
    )

    for voter in alive:
        candidates = [x for x in alive if x.user_id != voter.user_id]
        kb = _build_pm_vote_kb(chat_id, candidates)
        _send_pm_safe(
            bot,
            voter.user_id,
            f"{GAME_PREFIX} 🗳 <b>BỎ PHIẾU LOẠI NGƯỜI — VÒNG {round_num} ({html.escape(chat_title)})</b>\n"
            f"⏳ Thời gian: <b>{VOTE_DURATION_SECONDS} giây</b>\n"
            f"• Bấm tên người bạn nghi là Gián điệp (có thể bấm lại để đổi phiếu trước khi hết giờ):",
            reply_markup=kb,
        )

    _schedule_job(chat_id, "resolve_vote", VOTE_DURATION_SECONDS, _resolve_voting_job)


def _resolve_voting_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if chat_id:
        _finalize_voting(context.bot, chat_id)


def _finalize_voting(bot, chat_id: int):
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "VOTING":
            return
        _cancel_game_jobs(chat_id)

        # Kiểm tra AFK 2 vòng liên tiếp
        afk_kicked_names: List[str] = []
        for p in list(game.alive_players()):
            if not p.described_this_round and not p.voted_this_round:
                p.afk_streak += 1
                if p.afk_streak >= 2:
                    p.alive = False
                    afk_kicked_names.append(p.name)
            else:
                p.afk_streak = 0

        # Kiểm phiếu ẩn danh (chỉ công bố tổng số phiếu)
        tally: Dict[int, int] = {}
        for _, target_uid in game.votes.items():
            if game.players.get(target_uid) and game.players[target_uid].alive:
                tally[target_uid] = tally.get(target_uid, 0) + 1

        tally_lines = [
            f"  • {html.escape(game.players[uid].name)}: <b>{cnt} phiếu</b>"
            for uid, cnt in sorted(tally.items(), key=lambda kv: -kv[1])
        ]
        tally_block = "\n".join(tally_lines) if tally_lines else "  <i>Không có phiếu nào được ghi nhận.</i>"
        afk_block = (
            "\n⚠️ <b>Tự động loại do AFK 2 vòng liên tiếp:</b> " + ", ".join(html.escape(n) for n in afk_kicked_names)
            if afk_kicked_names
            else ""
        )

        eliminated: Optional[UCPlayer] = None
        is_tie = False
        if tally:
            sorted_t = sorted(tally.items(), key=lambda kv: -kv[1])
            top_votes = sorted_t[0][1]
            tied = [uid for uid, cnt in sorted_t if cnt == top_votes]
            if len(tied) > 1:
                is_tie = True
            else:
                eliminated = game.players[tied[0]]
                eliminated.alive = False

    if is_tie or not eliminated:
        msg = (
            f"{GAME_PREFIX} ⚖️ <b>KẾT QUẢ BỎ PHIẾU — VÒNG {game.round_num}</b>\n\n"
            f"📊 <b>Tổng số phiếu:</b>\n{tally_block}{afk_block}\n\n"
            f"🔄 <b>Hòa phiếu / Không có người bị loại!</b> Chuyển thẳng sang vòng mô tả tiếp theo."
        )
        bot.send_message(chat_id=chat_id, text=msg, parse_mode=ParseMode.HTML, skip_cleanup=True)
        winner = _check_winner(game)
        if winner:
            _finish_game(bot, game, winner)
            return
        with UC_LOCK:
            game.round_num += 1
        _begin_describing_round(bot, chat_id)
        return

    # Có người bị loại
    if _effective_role(eliminated) == "mr_white":
        with UC_LOCK:
            game.phase = "MR_WHITE_GUESS"
            game.guessing_white_uid = eliminated.user_id
            WHITE_GUESS_PM_MAP[eliminated.user_id] = chat_id

        bot.send_message(
            chat_id=chat_id,
            text=(
                f"{GAME_PREFIX} 🤍 <b>KẾT QUẢ BỎ PHIẾU — VÒNG {game.round_num}</b>\n\n"
                f"📊 <b>Tổng số phiếu:</b>\n{tally_block}{afk_block}\n\n"
                f"🚨 {mention_html(eliminated.user_id, html.escape(eliminated.name))} bị loại và là <b>TỪ TRẮNG (Mr. White)</b>!\n"
                f"⏳ Game tạm dừng <b>{MR_WHITE_GUESS_SECONDS} giây</b> để Từ Trắng gõ <code>/doan &lt;từ khóa&gt;</code> (trong nhóm hoặc PM) đoán từ khóa của Dân thường!"
            ),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
        _send_pm_safe(
            bot,
            eliminated.user_id,
            f"{GAME_PREFIX} 🤍 Bạn vừa bị loại! Bạn có <b>{MR_WHITE_GUESS_SECONDS} giây</b> để đoán từ khóa của Dân thường bằng lệnh <code>/doan &lt;từ khóa&gt;</code>!",
        )
        _schedule_job(chat_id, "white_timeout", MR_WHITE_GUESS_SECONDS, _mr_white_timeout_job)
        return

    role_line = (
        "🎭 <i>Trò chơi vẫn tiếp tục... (Vai trò được giữ bí mật ở chế độ khó)</i>"
        if game.hide_role_on_elim
        else f"🎭 Vai trò của người bị loại: <b>{'🕵️ Gián điệp' if eliminated.role == 'spy' else '🏡 Dân thường'}</b>"
    )
    bot.send_message(
        chat_id=chat_id,
        text=(
            f"{GAME_PREFIX} 🗳 <b>KẾT QUẢ BỎ PHIẾU — VÒNG {game.round_num}</b>\n\n"
            f"📊 <b>Tổng số phiếu:</b>\n{tally_block}{afk_block}\n\n"
            f"💀 {mention_html(eliminated.user_id, html.escape(eliminated.name))} đã bị loại khỏi cuộc chơi!\n"
            f"{role_line}"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    winner = _check_winner(game)
    if winner:
        _finish_game(bot, game, winner)
        return

    with UC_LOCK:
        game.round_num += 1
    _begin_describing_round(bot, chat_id)


# ==============================================================================
# LẬT KÈO TỪ TRẮNG (MR_WHITE_GUESS) & ĐIỀU KIỆN THẮNG
# ==============================================================================
def _mr_white_timeout_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "MR_WHITE_GUESS":
            return
        if game.guessing_white_uid:
            WHITE_GUESS_PM_MAP.pop(game.guessing_white_uid, None)
        game.guessing_white_uid = None

    context.bot.send_message(
        chat_id=chat_id,
        text=f"{GAME_PREFIX} ⏰ Từ Trắng đã hết <b>{MR_WHITE_GUESS_SECONDS} giây</b> mà không đoán được từ khóa!",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )
    winner = _check_winner(game)
    if winner:
        _finish_game(context.bot, game, winner)
        return
    with UC_LOCK:
        game.round_num += 1
    _begin_describing_round(context.bot, chat_id)


def _effective_role(p: UCPlayer) -> str:
    if p.role == "faceless":
        return p.faceless_team or "civilian"
    return p.role


def _check_winner(game: UndercoverGame) -> Optional[str]:
    alive = game.alive_players()
    civs = [p for p in alive if _effective_role(p) == "civilian"]
    spies = [p for p in alive if _effective_role(p) == "spy"]
    whites = [p for p in alive if _effective_role(p) == "mr_white"]

    if not spies and not whites:
        return "civilian"
    if len(civs) <= 1 and (spies or whites):
        return "spy"
    return None


def _finish_game(bot, game: UndercoverGame, winner: str, white_winner_uid: Optional[int] = None):
    with UC_LOCK:
        game.phase = "ENDED"
        ACTIVE_UC_GAMES.pop(game.chat_id, None)
        if game.guessing_white_uid:
            WHITE_GUESS_PM_MAP.pop(game.guessing_white_uid, None)
    _cancel_game_jobs(game.chat_id)

    titles = {
        "civilian": "🏡 <b>PHE DÂN THƯỜNG CHIẾN THẮNG!</b>",
        "spy": "🕵️ <b>PHE GIÁN ĐIỆP CHIẾN THẮNG!</b>",
        "mr_white": "🤍 <b>TỪ TRẮNG LẬT KÈO CHIẾN THẮNG!</b>",
    }

    xp_map: Dict[int, int] = {}
    role_labels = {
        "civilian": "🏡 Dân thường",
        "spy": "🕵️ Gián điệp",
        "mr_white": "🤍 Từ Trắng",
        "faceless": "👤 Kẻ Vô Diện",
    }
    reveal_lines = []
    for uid in game.player_order:
        p = game.players[uid]
        eff_r = _effective_role(p)
        won = (
            (winner == "civilian" and eff_r == "civilian")
            or (winner == "spy" and eff_r in ("spy", "mr_white"))
            or (winner == "mr_white" and uid == white_winner_uid)
        )
        xp_map[uid] = PARTICIPATE_XP + (WIN_BONUS_XP if won else 0)
        fl_note = f" ➔ {role_labels[p.faceless_team]}" if p.role == "faceless" and p.faceless_team else ""
        reveal_lines.append(
            f"  {'🟢' if p.alive else '💀'} #{p.number} {html.escape(p.name)} — <b>{role_labels[p.role]}{fl_note}</b>"
        )

    _award_xp_to_ranking(game.chat_id, xp_map)

    bot.send_message(
        chat_id=game.chat_id,
        text=(
            f"{GAME_PREFIX} 🏁 <b>TRÒ CHƠI KẾT THÚC!</b>\n\n"
            f"{titles.get(winner, '🏁 KẾT THÚC')}\n"
            f"• Từ khóa Dân thường: <b>{html.escape(game.civilian_word)}</b>\n"
            f"• Từ khóa Gián điệp: <b>{html.escape(game.spy_word)}</b>\n\n"
            f"🎭 <b>Tiết lộ vai trò:</b>\n" + "\n".join(reveal_lines) + "\n\n"
            f"✨ <b>Thưởng XP Tu Tiên:</b> Phe thắng <b>+{WIN_BONUS_XP} XP</b> • Tham gia <b>+{PARTICIPATE_XP} XP</b>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


# ==============================================================================
# CÁC LỆNH & HANDLERS
# ==============================================================================
def giandiep_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg or chat.type not in ("group", "supergroup"):
        return

    with UC_LOCK:
        if chat.id in ACTIVE_UC_GAMES:
            msg.reply_text(
                f"{GAME_PREFIX} ⚠️ Nhóm đang có ván Ai Là Gián Điệp diễn ra! Dùng /huygiandiep để hủy.",
                skip_cleanup=True,
            )
            return
        game = UndercoverGame(
            chat_id=chat.id,
            chat_title=chat.title or str(chat.id),
            host_id=user.id,
            host_name=user.full_name or user.first_name or str(user.id),
        )
        ACTIVE_UC_GAMES[chat.id] = game

    _edit_or_send_status(context.bot, game, _build_lobby_text(game), reply_markup=_build_lobby_kb(game))
    _schedule_job(chat.id, "lobby_timeout", LOBBY_TIMEOUT_SECONDS, _lobby_timeout_job)


def _lobby_timeout_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "WAITING":
            return
        if len(game.player_order) < MIN_PLAYERS:
            ACTIVE_UC_GAMES.pop(chat_id, None)
            _edit_or_send_status(
                context.bot,
                game,
                f"{GAME_PREFIX} ⏰ Quá 10 phút nhưng chưa đủ {MIN_PLAYERS} người chơi. Phòng chờ đã tự động hủy.",
                reply_markup=None,
            )
            return
    _start_game_flow(context.bot, chat_id)


def thamgiagiandiep_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg or user.is_bot or chat.type not in ("group", "supergroup"):
        return
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat.id)
        if not game or game.phase != "WAITING":
            msg.reply_text(f"{GAME_PREFIX} Hiện không có phòng chờ Ai Là Gián Điệp nào đang mở!", skip_cleanup=True)
            return
        if user.id in game.players:
            msg.reply_text(f"{GAME_PREFIX} Bạn đã ở trong phòng chờ rồi!", skip_cleanup=True)
            return
        if len(game.player_order) >= MAX_PLAYERS:
            msg.reply_text(f"{GAME_PREFIX} Phòng chờ đã đầy ({MAX_PLAYERS} người)!", skip_cleanup=True)
            return
        can_pm = _send_pm_safe(
            context.bot,
            user.id,
            f"{GAME_PREFIX} ✅ Bạn đã tham gia phòng <b>Ai Là Gián Điệp</b> tại nhóm <b>{html.escape(game.chat_title)}</b>!",
        )
        if not can_pm:
            msg.reply_text(
                f"{GAME_PREFIX} {mention_html(user.id, html.escape(user.first_name or str(user.id)))}, vui lòng mở PM với @{BOT_USERNAME} và bấm /start trước!",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            return
        num = len(game.player_order) + 1
        game.players[user.id] = UCPlayer(user.id, user.full_name or user.first_name or str(user.id), num)
        game.player_order.append(user.id)
        _edit_or_send_status(context.bot, game, _build_lobby_text(game), reply_markup=_build_lobby_kb(game))


def roigiandiep_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg or chat.type not in ("group", "supergroup"):
        return
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat.id)
        if not game or game.phase != "WAITING" or user.id not in game.players:
            return
        game.players.pop(user.id, None)
        game.player_order.remove(user.id)
        for idx, uid in enumerate(game.player_order, start=1):
            game.players[uid].number = idx
        _edit_or_send_status(context.bot, game, _build_lobby_text(game), reply_markup=_build_lobby_kb(game))


def huygiandiep_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg or chat.type not in ("group", "supergroup"):
        return
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat.id)
        if not game:
            msg.reply_text(f"{GAME_PREFIX} Hiện không có ván Ai Là Gián Điệp nào trong nhóm.", skip_cleanup=True)
            return
        if user.id != game.host_id and not _is_admin_safe(chat, user.id):
            msg.reply_text(f"{GAME_PREFIX} Chỉ Chủ phòng hoặc Quản trị viên mới có thể hủy ván!", skip_cleanup=True)
            return
        ACTIVE_UC_GAMES.pop(chat.id, None)
        if game.guessing_white_uid:
            WHITE_GUESS_PM_MAP.pop(game.guessing_white_uid, None)
    _cancel_game_jobs(chat.id)
    context.bot.send_message(
        chat_id=chat.id,
        text=f"{GAME_PREFIX} 🛑 Ván <b>Ai Là Gián Điệp</b> đã được hủy.",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def _pause_timeout_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat_id)
        if not game or game.phase != "PAUSED":
            return
        ACTIVE_UC_GAMES.pop(chat_id, None)
        if game.guessing_white_uid:
            WHITE_GUESS_PM_MAP.pop(game.guessing_white_uid, None)
    _cancel_game_jobs(chat_id)
    try:
        context.bot.send_message(
            chat_id=chat_id,
            text=f"{GAME_PREFIX} ⏰ Ván <b>Ai Là Gián Điệp</b> đã tạm dừng quá 30 phút nên hệ thống tự động hủy.",
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception:
        pass


def _resume_paused_game(bot, game: UndercoverGame):
    chat_id = game.chat_id
    prev = game.paused_from_phase or "DESCRIBING"
    game.phase = prev
    game.paused_from_phase = None
    _cancel_game_jobs(chat_id)

    bot.send_message(
        chat_id=chat_id,
        text=f"{GAME_PREFIX} ▶️ <b>Ván Ai Là Gián Điệp đã được tiếp tục!</b>",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )
    if prev == "DESCRIBING":
        _prompt_current_speaker(bot, chat_id)
    elif prev == "DISCUSSING":
        _schedule_job(chat_id, "start_vote", DISCUSS_DURATION_SECONDS, _start_voting_job)
    elif prev == "VOTING":
        _schedule_job(chat_id, "resolve_vote", VOTE_DURATION_SECONDS, _resolve_voting_job)
    elif prev == "MR_WHITE_GUESS":
        _schedule_job(chat_id, "white_timeout", MR_WHITE_GUESS_SECONDS, _mr_white_timeout_job)


def tamdunggiandiep_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg or chat.type not in ("group", "supergroup"):
        return
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat.id)
        if not game or game.phase in ("WAITING", "ENDED"):
            msg.reply_text(f"{GAME_PREFIX} Hiện không có ván Ai Là Gián Điệp nào đang diễn ra để tạm dừng.", skip_cleanup=True)
            return
        if user.id != game.host_id and not _is_admin_safe(chat, user.id):
            msg.reply_text(f"{GAME_PREFIX} Chỉ Chủ phòng hoặc Quản trị viên mới có thể tạm dừng ván!", skip_cleanup=True)
            return
        if game.phase == "PAUSED":
            _resume_paused_game(context.bot, game)
            return
        game.paused_from_phase = game.phase
        game.phase = "PAUSED"
        _cancel_game_jobs(chat.id)
        _schedule_job(chat.id, "pause_timeout", PAUSE_TIMEOUT_SECONDS, _pause_timeout_job)

    context.bot.send_message(
        chat_id=chat.id,
        text=(
            f"{GAME_PREFIX} ⏸ <b>Ván Ai Là Gián Điệp đã được tạm dừng!</b>\n"
            f"⏳ <i>Dùng <code>/tieptucgiandiep</code> để tiếp tục (tự hủy sau 30 phút nếu không tiếp tục).</i>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def tieptucgiandiep_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg or chat.type not in ("group", "supergroup"):
        return
    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat.id)
        if not game or game.phase != "PAUSED":
            msg.reply_text(f"{GAME_PREFIX} Hiện không có ván Ai Là Gián Điệp nào đang tạm dừng.", skip_cleanup=True)
            return
        if user.id != game.host_id and not _is_admin_safe(chat, user.id):
            msg.reply_text(f"{GAME_PREFIX} Chỉ Chủ phòng hoặc Quản trị viên mới có thể tiếp tục ván!", skip_cleanup=True)
            return
        _resume_paused_game(context.bot, game)


def doan_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg:
        return

    guess_raw = " ".join(context.args).strip() if context.args else ""
    if not guess_raw:
        msg.reply_text(f"{GAME_PREFIX} Vui lòng nhập từ khóa đoán! Ví dụ: <code>/doan Cà phê</code>", parse_mode=ParseMode.HTML)
        return

    target_cid = chat.id if chat.type in ("group", "supergroup") else WHITE_GUESS_PM_MAP.get(user.id)
    if not target_cid:
        return

    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(target_cid)
        if not game or game.phase != "MR_WHITE_GUESS" or game.guessing_white_uid != user.id:
            return
        _cancel_game_jobs(target_cid)
        WHITE_GUESS_PM_MAP.pop(user.id, None)
        game.guessing_white_uid = None
        is_correct = _normalize_vi(guess_raw) == _normalize_vi(game.civilian_word)

    if is_correct:
        context.bot.send_message(
            chat_id=target_cid,
            text=(
                f"{GAME_PREFIX} 🎯 <b>CHÍNH XÁC!</b> Từ Trắng "
                f"{mention_html(user.id, html.escape(user.first_name or str(user.id)))} "
                f"đã đoán đúng từ khóa <b>{html.escape(game.civilian_word)}</b> và lật kèo chiến thắng!"
            ),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
        _finish_game(context.bot, game, "mr_white", white_winner_uid=user.id)
        return

    context.bot.send_message(
        chat_id=target_cid,
        text=(
            f"{GAME_PREFIX} ❌ Từ Trắng đoán <b>“{html.escape(guess_raw)}”</b> — <b>KHÔNG CHÍNH XÁC!</b>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )
    winner = _check_winner(game)
    if winner:
        _finish_game(context.bot, game, winner)
        return
    with UC_LOCK:
        game.round_num += 1
    _begin_describing_round(context.bot, target_cid)


def luatgiandiep_command(update: Update, context: CallbackContext):
    msg = update.effective_message
    if not msg:
        return
    msg.reply_text(
        f"{GAME_PREFIX} 🕵️ <b>LUẬT CHƠI — AI LÀ GIÁN ĐIỆP (UNDERCOVER)</b>\n\n"
        f"• <b>Phát từ khóa (PM):</b> Dân thường nhận cùng 1 từ khóa; Gián điệp nhận 1 từ gần giống; Từ Trắng không có từ khóa.\n"
        f"• <b>Vòng mô tả ({DESCRIBE_DURATION_SECONDS}s/người):</b> Bot gọi tên theo thứ tự (Từ Trắng không bao giờ nói đầu ở vòng 1). Chỉ ghi nhận <b>1 tin nhắn đầu tiên</b> và cấm nhắc từ khóa (kể cả không dấu).\n"
        f"• <b>Thảo luận & Bỏ phiếu ({DISCUSS_DURATION_SECONDS}s + {VOTE_DURATION_SECONDS}s):</b> Bot tổng hợp toàn bộ mô tả của vòng, sau đó mở phiếu ẩn danh qua <b>PM</b> (được phép đổi phiếu, tự chốt khi đủ 100%).\n"
        f"• <b>Lật kèo Từ Trắng:</b> Nếu Từ Trắng bị loại sẽ có <b>{MR_WHITE_GUESS_SECONDS}s</b> dùng <code>/doan &lt;từ khóa&gt;</code> để thắng ngược.\n"
        f"• <b>Chế độ khó & AFK:</b> Mặc định ẩn vai trò người bị loại; AFK 2 vòng liên tiếp bị loại tự động.\n\n"
        f"📌 <b>Lệnh:</b> <code>/giandiep</code> • <code>/thamgiagiandiep</code> • <code>/roigiandiep</code> • <code>/huygiandiep</code> • <code>/doan</code> • <code>/luatgiandiep</code>",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def undercover_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    user = update.effective_user
    data = query.data or ""

    m_lobby = re.match(r"^uc_(join|leave|tog_mw|tog_fl|tog_hr|start)\((-?\d+)\)$", data)
    if m_lobby:
        act, cid = m_lobby.group(1), int(m_lobby.group(2))
        with UC_LOCK:
            game = ACTIVE_UC_GAMES.get(cid)
            if not game or game.phase != "WAITING":
                query.answer("Phòng chờ đã đóng hoặc ván đã bắt đầu!", show_alert=True)
                return

            if act == "join":
                if user.id in game.players:
                    query.answer("Bạn đã có mặt trong phòng rồi!")
                    return
                if len(game.player_order) >= MAX_PLAYERS:
                    query.answer(f"Phòng đã đầy ({MAX_PLAYERS} người)!", show_alert=True)
                    return
                can_pm = _send_pm_safe(
                    context.bot,
                    user.id,
                    f"{GAME_PREFIX} ✅ Bạn đã tham gia phòng <b>Ai Là Gián Điệp</b> tại nhóm <b>{html.escape(game.chat_title)}</b>!",
                )
                if not can_pm:
                    query.answer(
                        f"Vui lòng mở chat riêng với @{BOT_USERNAME} và bấm /start trước khi tham gia!",
                        show_alert=True,
                    )
                    return
                num = len(game.player_order) + 1
                game.players[user.id] = UCPlayer(user.id, user.full_name or user.first_name or str(user.id), num)
                game.player_order.append(user.id)
                query.answer("Tham gia thành công!")
                _edit_or_send_status(context.bot, game, _build_lobby_text(game), reply_markup=_build_lobby_kb(game))
                return

            if act == "leave":
                if user.id not in game.players:
                    query.answer("Bạn chưa tham gia phòng này!")
                    return
                game.players.pop(user.id, None)
                game.player_order.remove(user.id)
                for idx, uid in enumerate(game.player_order, start=1):
                    game.players[uid].number = idx
                query.answer("Đã rời khỏi phòng chờ.")
                _edit_or_send_status(context.bot, game, _build_lobby_text(game), reply_markup=_build_lobby_kb(game))
                return

            chat_obj = context.bot.get_chat(cid)
            if user.id != game.host_id and not _is_admin_safe(chat_obj, user.id):
                query.answer("Chỉ Chủ phòng hoặc Quản trị viên mới được chỉnh cài đặt / bắt đầu!", show_alert=True)
                return

            if act == "tog_mw":
                game.enable_mr_white = not game.enable_mr_white
                query.answer(f"Từ Trắng: {'BẬT' if game.enable_mr_white else 'TẮT'}")
                _edit_or_send_status(context.bot, game, _build_lobby_text(game), reply_markup=_build_lobby_kb(game))
                return

            if act == "tog_fl":
                if not game.enable_faceless and len(game.player_order) < FACELESS_MIN_PLAYERS:
                    query.answer(
                        f"Cần tối thiểu {FACELESS_MIN_PLAYERS} người chơi trong phòng mới có thể bật Kẻ Vô Diện!",
                        show_alert=True,
                    )
                    return
                game.enable_faceless = not game.enable_faceless
                query.answer(f"Kẻ Vô Diện: {'BẬT' if game.enable_faceless else 'TẮT'}")
                _edit_or_send_status(context.bot, game, _build_lobby_text(game), reply_markup=_build_lobby_kb(game))
                return

            if act == "tog_hr":
                game.hide_role_on_elim = not game.hide_role_on_elim
                query.answer(f"Ẩn vai trò khi bị loại: {'BẬT' if game.hide_role_on_elim else 'TẮT'}")
                _edit_or_send_status(context.bot, game, _build_lobby_text(game), reply_markup=_build_lobby_kb(game))
                return

            if act == "start":
                if len(game.player_order) < MIN_PLAYERS:
                    query.answer(f"Cần tối thiểu {MIN_PLAYERS} người chơi để bắt đầu!", show_alert=True)
                    return
                query.answer("Đang phát từ khóa và bắt đầu ván!")

        _start_game_flow(context.bot, cid)
        return

    m_copy = re.match(r"^uc_copy\((-?\d+),(\d+)\)$", data)
    if m_copy:
        cid, target_uid = int(m_copy.group(1)), int(m_copy.group(2))
        with UC_LOCK:
            game = ACTIVE_UC_GAMES.get(cid)
            if not game or game.phase in ("WAITING", "ENDED"):
                query.answer("Ván đấu đã kết thúc!", show_alert=True)
                return
            me = game.players.get(user.id)
            target = game.players.get(target_uid)
            if not me or me.role != "faceless" or not target or target_uid == user.id:
                query.answer("Thao tác không hợp lệ!", show_alert=True)
                return
            if me.copied_target_uid is not None:
                query.answer("Bạn đã sao chép danh tính rồi!", show_alert=True)
                return
            me.copied_target_uid = target_uid
            me.faceless_team = target.role if target.role != "faceless" else "civilian"
            me.word = target.word

        query.answer("Đã sao chép danh tính thành công!")
        if me.faceless_team == "mr_white":
            copy_txt = (
                f"{GAME_PREFIX} 👤 <b>SAO CHÉP THÀNH CÔNG!</b>\n"
                f"• Bạn đã sao chép <b>#{target.number} {html.escape(target.name)}</b>.\n"
                f"• Người này là <b>TỪ TRẮNG</b> (không có từ khóa) — từ giờ bạn cũng thuộc vai <b>Từ Trắng</b>!"
            )
        else:
            copy_txt = (
                f"{GAME_PREFIX} 👤 <b>SAO CHÉP THÀNH CÔNG!</b>\n"
                f"• Bạn đã sao chép <b>#{target.number} {html.escape(target.name)}</b>.\n"
                f"• Từ khóa bí mật của bạn bây giờ là: <b>{html.escape(me.word or '')}</b>\n"
                f"• Bạn sẽ cùng phe với người này cho đến hết ván!"
            )
        try:
            query.message.edit_text(copy_txt, parse_mode=ParseMode.HTML)
        except BadRequest:
            pass
        return

    m_vote = re.match(r"^uc_vote\((-?\d+),(\d+)\)$", data)
    if m_vote:
        cid, target_uid = int(m_vote.group(1)), int(m_vote.group(2))
        should_finalize = False
        with UC_LOCK:
            game = ACTIVE_UC_GAMES.get(cid)
            if not game or game.phase != "VOTING":
                query.answer("Đã hết thời gian bỏ phiếu!", show_alert=True)
                return
            voter = game.players.get(user.id)
            target = game.players.get(target_uid)
            if not voter or not voter.alive:
                query.answer("Chỉ người còn sống mới được bỏ phiếu!", show_alert=True)
                return
            if not target or not target.alive or target_uid == user.id:
                query.answer("Không thể tự vote cho mình hoặc người đã bị loại!", show_alert=True)
                return

            game.votes[user.id] = target_uid
            voter.voted_this_round = True
            alive = game.alive_players()
            voted_cnt = len(game.votes)
            total_alive = len(alive)
            should_finalize = voted_cnt >= total_alive
            candidates = [x for x in alive if x.user_id != user.id]

        query.answer(f"Đã bỏ phiếu cho {target.name} (có thể bấm lại để đổi)!")
        try:
            query.message.edit_text(
                f"{GAME_PREFIX} 🗳 Bạn đang chọn loại <b>#{target.number} {html.escape(target.name)}</b>.\n"
                f"<i>Bạn vẫn có thể bấm nút bên dưới để đổi phiếu trước khi hết giờ:</i>",
                parse_mode=ParseMode.HTML,
                reply_markup=_build_pm_vote_kb(cid, candidates, selected_uid=target_uid),
            )
        except BadRequest:
            pass

        _edit_or_send_status(
            context.bot,
            game,
            f"{GAME_PREFIX} 🗳 <b>BỎ PHIẾU ẨN DANH — VÒNG {game.round_num}</b>\n\n"
            f"📩 Đã bỏ phiếu: <b>{voted_cnt}/{total_alive}</b> (phiếu ẩn danh, tự chốt khi đủ 100%).",
        )
        if should_finalize:
            _finalize_voting(context.bot, cid)


def handle_group_description(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message
    if not chat or not user or not msg or not msg.text or user.is_bot or chat.type not in ("group", "supergroup"):
        return

    with UC_LOCK:
        game = ACTIVE_UC_GAMES.get(chat.id)
        if not game or game.phase != "DESCRIBING":
            return
        speaker = game.current_speaker()
        if not speaker or speaker.user_id != user.id:
            return

        # Anti-cheat: kiểm tra từ khóa gốc & không dấu
        forbidden = [w for w in (speaker.word, game.civilian_word, game.spy_word) if w]
        if _contains_forbidden_word(msg.text, forbidden):
            try:
                msg.delete()
            except Exception:
                pass
            context.bot.send_message(
                chat_id=chat.id,
                text=(
                    f"{GAME_PREFIX} 🚫 {mention_html(user.id, html.escape(speaker.name))}, "
                    f"câu mô tả của bạn chứa <b>từ khóa cấm</b>! Vui lòng mô tả lại bằng cách khác."
                ),
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            return

        speaker.described_this_round = True
        game.round_descriptions.append((speaker.user_id, msg.text.strip()[:200]))
        game.current_speaker_idx += 1

    _prompt_current_speaker(context.bot, chat.id)


# ==============================================================================
# KHAI BÁO MODULE & HANDLERS
# ==============================================================================
__is_game__ = True
__mod_name__ = "Ai Là Gián Điệp"

__help__ = """
*Trò chơi Ai Là Gián Điệp (Undercover — 4 đến 18 người chơi):*

 ❍ /giandiep*:* Mở phòng chờ mới trong nhóm (tùy chỉnh Từ Trắng, Kẻ Vô Diện ≥6 người & Ẩn vai trò).
 ❍ /thamgiagiandiep*:* Tham gia phòng chờ hiện tại.
 ❍ /roigiandiep*:* Rời phòng chờ hiện tại.
 ❍ /huygiandiep*:* Hủy ván đấu hiện tại (Chủ phòng / Quản trị viên).
 ❍ /tamdunggiandiep*:* Tạm dừng ván đấu đang diễn ra (tự hủy sau 30 phút nếu không tiếp tục).
 ❍ /tieptucgiandiep*:* Tiếp tục ván đấu đang tạm dừng.
 ❍ /doan <từ khóa>*:* Lệnh đoán từ khóa dành cho Từ Trắng khi bị loại.
 ❍ /luatgiandiep*:* Xem tóm tắt luật chơi.
"""

GIANDIEP_HANDLER = CommandHandler("giandiep", giandiep_command, filters=Filters.chat_type.groups, run_async=True)
THAMGIA_UC_HANDLER = CommandHandler("thamgiagiandiep", thamgiagiandiep_command, filters=Filters.chat_type.groups, run_async=True)
ROI_UC_HANDLER = CommandHandler("roigiandiep", roigiandiep_command, filters=Filters.chat_type.groups, run_async=True)
HUY_UC_HANDLER = CommandHandler("huygiandiep", huygiandiep_command, filters=Filters.chat_type.groups, run_async=True)
TAMDUNG_UC_HANDLER = CommandHandler("tamdunggiandiep", tamdunggiandiep_command, filters=Filters.chat_type.groups, run_async=True)
TIEPTUC_UC_HANDLER = CommandHandler("tieptucgiandiep", tieptucgiandiep_command, filters=Filters.chat_type.groups, run_async=True)
DOAN_UC_HANDLER = CommandHandler("doan", doan_command, run_async=True)
LUAT_UC_HANDLER = CommandHandler("luatgiandiep", luatgiandiep_command, run_async=True)
UC_CALLBACK_HANDLER = CallbackQueryHandler(undercover_callback, pattern=r"^uc_", run_async=True)
UC_DESC_HANDLER = MessageHandler(
    Filters.text & ~Filters.command & Filters.chat_type.groups, handle_group_description, run_async=True
)

dispatcher.add_handler(GIANDIEP_HANDLER)
dispatcher.add_handler(THAMGIA_UC_HANDLER)
dispatcher.add_handler(ROI_UC_HANDLER)
dispatcher.add_handler(HUY_UC_HANDLER)
dispatcher.add_handler(TAMDUNG_UC_HANDLER)
dispatcher.add_handler(TIEPTUC_UC_HANDLER)
dispatcher.add_handler(DOAN_UC_HANDLER)
dispatcher.add_handler(LUAT_UC_HANDLER)
dispatcher.add_handler(UC_CALLBACK_HANDLER)
dispatcher.add_handler(UC_DESC_HANDLER, group=2)

__handlers__ = [
    GIANDIEP_HANDLER,
    THAMGIA_UC_HANDLER,
    ROI_UC_HANDLER,
    HUY_UC_HANDLER,
    TAMDUNG_UC_HANDLER,
    TIEPTUC_UC_HANDLER,
    DOAN_UC_HANDLER,
    LUAT_UC_HANDLER,
    UC_CALLBACK_HANDLER,
    UC_DESC_HANDLER,
]
