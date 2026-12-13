import html
import random
import re
import threading
import time
from typing import Dict, List, Optional, Set, Tuple

import psutil
from telegram import (
    ChatPermissions,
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
    DispatcherHandlerStop,
    Filters,
    MessageHandler,
)
from telegram.utils.helpers import mention_html

import FallenRobot.modules.sql.warns_sql as warns_sql
from FallenRobot import BOT_USERNAME, LOGGER, OWNER_ID, dispatcher, updater
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin

# ==============================================================================
# CẤU HÌNH THỜI GIAN, TIỀN TỐ & GIỚI HẠN HỆ THỐNG
# ==============================================================================
GAME_PREFIX = "[Ma Sói]"
MIN_PLAYERS = 5
MAX_PLAYERS = 30
LOBBY_TIMEOUT_SECONDS = 600      # 10 phút chờ mở phòng
NIGHT_DURATION_SECONDS = 55      # Thời gian hành động ban đêm (giây)
DISCUSS_DURATION_SECONDS = 45    # Thời gian thảo luận ban ngày (giây)
VOTE_DURATION_SECONDS = 45       # Thời gian bỏ phiếu treo cổ (giây)
REMINDER_BEFORE_END_SEC = 15     # Nhắc nhở khi còn 15 giây cuối
WIN_BONUS_XP = 250               # XP thưởng phe thắng
PARTICIPATE_XP = 100             # XP thưởng người tham gia
AUTO_PAUSE_RAM_MB = 430.0        # Tự tạm dừng nếu tiến trình vượt 430MB RAM

MUTE_PERMS = ChatPermissions(can_send_messages=False)
UNMUTE_FALLBACK_PERMS = ChatPermissions(
    can_send_messages=True,
    can_send_media_messages=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
)

# ==============================================================================
# BỘ BÀI 26 VAI TRÒ MA SÓI
# ==============================================================================
ROLES: Dict[str, dict] = {
    # --- PHE MA SÓI ---
    "werewolf": {
        "name": "Ma Sói Thường",
        "team": "wolf",
        "desc": "Mỗi đêm thức dậy cùng bầy, bỏ phiếu cắn chết 1 người chơi.",
    },
    "alpha_wolf": {
        "name": "Sói Trùm",
        "team": "wolf",
        "desc": "Thức dậy cùng bầy; lá phiếu của bạn có quyền quyết định cuối cùng khi bầy Sói hòa phiếu.",
    },
    "infectious_wolf": {
        "name": "Sói Nguyền",
        "team": "wolf",
        "desc": "Có 1 lần duy nhất cả ván biến nạn nhân bị Sói cắn đêm đó thành Ma Sói thay vì giết chết.",
    },
    "wolf_cub": {
        "name": "Sói Con",
        "team": "wolf",
        "desc": "Đi săn cùng bầy. Nếu bạn chết, đêm ngay sau đó bầy Sói được cắn 2 người.",
    },
    "wolf_seer": {
        "name": "Sói Pháp Sư",
        "team": "wolf",
        "desc": "Mỗi đêm soi 1 người để biết họ có phải Tiên Tri / vai chức năng hay không.",
    },
    "lycan": {
        "name": "Sói Ẩn Mình (Sói Lai)",
        "team": "wolf",
        "desc": "Thuộc phe Sói nhưng khi bị Tiên Tri soi sẽ hiện kết quả là Phe Dân.",
    },
    # --- PHE DÂN LÀNG ---
    "villager": {
        "name": "Dân Làng",
        "team": "village",
        "desc": "Không có năng lực ban đêm; dùng lập luận và lá phiếu ban ngày để tìm Sói.",
    },
    "two_sisters": {
        "name": "Hai Chị Em",
        "team": "village",
        "desc": "Đêm đầu tiên nhận diện người chị/em còn lại chắc chắn thuộc phe Dân.",
    },
    "three_brothers": {
        "name": "Ba Anh Em",
        "team": "village",
        "desc": "Đêm đầu tiên nhận diện 2 người anh/em còn lại chắc chắn thuộc phe Dân.",
    },
    "seer": {
        "name": "Tiên Tri",
        "team": "village",
        "desc": "Mỗi đêm soi 1 người để biết họ thuộc Phe Sói hay Phe Dân.",
    },
    "bodyguard": {
        "name": "Bảo Vệ",
        "team": "village",
        "desc": "Mỗi đêm bảo vệ 1 người khỏi đòn cắn của Sói (không bảo vệ cùng 1 người 2 đêm liên tiếp).",
    },
    "witch": {
        "name": "Phù Thủy",
        "team": "village",
        "desc": "Có 1 Bình Cứu (chặn đòn cắn đêm đó) và 1 Bình Độc (giết 1 người bất kỳ).",
    },
    "hunter": {
        "name": "Thợ Săn",
        "team": "village",
        "desc": "Khi chết, bạn được quyền kéo theo 1 người chơi khác chết cùng.",
    },
    "apprentice_seer": {
        "name": "Tiên Tri Tập Sự",
        "team": "village",
        "desc": "Ngủ suốt đêm cho đến khi Tiên Tri thật chết đi, bạn sẽ kế thừa năng lực soi.",
    },
    "elder": {
        "name": "Già Làng",
        "team": "village",
        "desc": "Có 2 mạng trước đòn cắn của Sói. Nếu bị Dân treo cổ hoặc Phù Thủy/Thợ Săn giết nhầm, cả phe Dân mất hết chức năng.",
    },
    "silence_mage": {
        "name": "Pháp Sư Câm",
        "team": "village",
        "desc": "Mỗi đêm khóa miệng 1 người; người đó bị cấm nhắn tin trong nhóm suốt ngày hôm sau.",
    },
    "scapegoat": {
        "name": "Kẻ Thế Mạng",
        "team": "village",
        "desc": "Nếu bỏ phiếu ban ngày hòa phiếu, bạn tự động bị treo cổ thay cho tất cả mọi người.",
    },
    "little_girl": {
        "name": "Cô Bé Ngây Thơ",
        "team": "village",
        "desc": "Mỗi đêm có thể chọn hé mắt nhìn trộm để thấy 1 Ma Sói (nhưng có 30% rủi ro bị Sói phát hiện giết chết).",
    },
    "priest": {
        "name": "Mục Sư",
        "team": "village",
        "desc": "Có 1 lần duy nhất tạt nước thánh: nếu đúng Ma Sói sẽ giết Sói ngay lập tức, nếu sai bạn sẽ chết ngược.",
    },
    "troublemaker": {
        "name": "Cậu Bé Ngổ Ngáo",
        "team": "village",
        "desc": "Có 1 lần duy nhất kích hoạt hỗn loạn vào ban ngày để làng treo cổ 2 người cao phiếu nhất.",
    },
    # --- PHE THỨ 3 / ĐỘC LẬP ---
    "cupid": {
        "name": "Thần Tình Yêu",
        "team": "village",
        "desc": "Đêm đầu tiên ghép đôi 2 người sống chết có nhau. Nếu ghép 1 Sói + 1 Dân, họ thành Phe Cặp Đôi độc lập.",
    },
    "pied_piper": {
        "name": "Kẻ Thổi Sáo",
        "team": "piper",
        "desc": "Mỗi đêm thôi miên 2 người. Thắng ngay khi toàn bộ người chơi còn sống đều bị thôi miên.",
    },
    "white_wolf": {
        "name": "Sói Trắng",
        "team": "white_wolf",
        "desc": "Đi săn cùng bầy Sói, nhưng vào đêm lẻ có thể giết thêm 1 con Sói khác. Thắng khi sống sót duy nhất.",
    },
    "tanner": {
        "name": "Kẻ Chán Đời",
        "team": "tanner",
        "desc": "Thắng ngay lập tức nếu lừa được Dân Làng treo cổ mình vào ban ngày.",
    },
    "arsonist": {
        "name": "Kẻ Phóng Hỏa",
        "team": "arsonist",
        "desc": "Mỗi đêm tẩm xăng 1 người hoặc châm lửa đốt chết toàn bộ người đã tẩm xăng. Thắng khi sống sót cuối cùng.",
    },
    "thief": {
        "name": "Kẻ Trộm",
        "team": "village",
        "desc": "Đêm đầu tiên được xem 2 lá bài dư và chọn đổi lấy 1 lá để nhập vai đó suốt ván.",
    },
}

WOLF_PACK_ROLES = {
    "werewolf",
    "alpha_wolf",
    "infectious_wolf",
    "wolf_cub",
    "wolf_seer",
    "lycan",
    "white_wolf",
}


# ==============================================================================
# THUẬT TOÁN CHIA VAI TỰ ĐỘNG TỐI ƯU THEO SỐ NGƯỜI CHƠI (5 - 30 NGƯỜI)
# ==============================================================================
def build_role_deck(num_players: int) -> Tuple[List[str], List[str]]:
    n = max(MIN_PLAYERS, min(MAX_PLAYERS, num_players))
    deck: List[str] = []

    if n <= 6:
        wolf_count = 1
    elif n <= 10:
        wolf_count = 2
    elif n <= 14:
        wolf_count = 3
    elif n <= 18:
        wolf_count = 4
    elif n <= 23:
        wolf_count = 5
    elif n <= 27:
        wolf_count = 6
    else:
        wolf_count = 7

    wolf_pool = ["alpha_wolf", "werewolf"]
    if n >= 8:
        wolf_pool.append("wolf_cub")
    if n >= 10:
        wolf_pool.append("wolf_seer")
    if n >= 12:
        wolf_pool.append("infectious_wolf")
    if n >= 14:
        wolf_pool.append("lycan")
    if n >= 16:
        wolf_pool.append("white_wolf")
    while len(wolf_pool) < wolf_count:
        wolf_pool.append("werewolf")

    deck.extend(wolf_pool[:wolf_count])

    deck.append("seer")
    deck.append("bodyguard")
    if n >= 6:
        deck.append("witch")
    if n >= 7:
        deck.append("hunter")

    third_party_candidates = []
    if n >= 8:
        third_party_candidates.append("tanner")
    if n >= 10:
        third_party_candidates.append("cupid")
    if n >= 13:
        third_party_candidates.append("pied_piper")
    if n >= 17:
        third_party_candidates.append("arsonist")
    if n >= 20:
        third_party_candidates.append("thief")

    support_candidates = [
        "elder",
        "silence_mage",
        "apprentice_seer",
        "priest",
        "troublemaker",
        "scapegoat",
        "little_girl",
    ]

    max_third = 0 if n < 8 else (1 if n < 13 else (2 if n < 18 else 3))
    random.shuffle(third_party_candidates)
    for role in third_party_candidates[:max_third]:
        if len(deck) < n:
            deck.append(role)

    if n >= 11 and len(deck) + 2 <= n - 1:
        deck.extend(["two_sisters", "two_sisters"])
    if n >= 16 and len(deck) + 3 <= n - 1:
        deck.extend(["three_brothers", "three_brothers", "three_brothers"])

    random.shuffle(support_candidates)
    for role in support_candidates:
        if len(deck) >= n - max(1, n // 5):
            break
        deck.append(role)

    while len(deck) < n:
        deck.append("villager")

    deck = deck[:n]
    random.shuffle(deck)

    extra_cards: List[str] = []
    if "thief" in deck:
        extra_pool = ["villager", "werewolf", "hunter", "bodyguard", "priest", "tanner"]
        extra_cards = random.sample(extra_pool, 2)

    return deck, extra_cards


# ==============================================================================
# CẤU TRÚC DỮ LIỆU VÁN CHƠI TRÊN RAM
# ==============================================================================
class PlayerState:
    def __init__(self, user_id: int, name: str, number: int):
        self.user_id = user_id
        self.name = name
        self.number = number
        self.role: str = "villager"
        self.alive: bool = True
        self.infected: bool = False
        self.elder_lives: int = 2
        self.doused: bool = False
        self.charmed: bool = False
        self.silenced_day: int = 0
        self.lover_id: Optional[int] = None
        self.hunter_target: Optional[int] = None
        self.actions_done: int = 0

    @property
    def is_wolf_team(self) -> bool:
        return self.infected or self.role in WOLF_PACK_ROLES


class WerewolfGame:
    def __init__(
        self,
        chat_id: int,
        chat_title: str,
        creator_id: int,
        creator_name: str,
        vip_reward: Optional[str] = None,
    ):
        self.chat_id = chat_id
        self.chat_title = chat_title
        self.creator_id = creator_id
        self.creator_name = creator_name
        self.vip_reward = vip_reward

        self.phase: str = "LOBBY"  # LOBBY, NIGHT, DAY_DISCUSS, DAY_VOTE, PAUSED, ENDED
        self.paused_from_phase: Optional[str] = None
        self.phase_end_ts: float = 0.0
        self.day_count: int = 0
        self.lobby_msg_id: Optional[int] = None
        self.vote_board_msg_id: Optional[int] = None
        self.last_vote_edit_ts: float = 0.0

        self.players: Dict[int, PlayerState] = {}
        self.player_order: List[int] = []
        self.muted_dead_users: Set[int] = set()

        # Tài nguyên dùng 1 lần / trạng thái theo ván
        self.extra_thief_cards: List[str] = []
        self.village_powers_lost: bool = False
        self.wolf_cub_rage_night: int = 0
        self.last_guard_target: Optional[int] = None
        self.witch_heal_used: bool = False
        self.witch_poison_used: bool = False
        self.infectious_used: bool = False
        self.priest_used: bool = False
        self.troublemaker_used: bool = False
        self.troublemaker_active_day: int = 0
        self.cupid_linked: bool = False
        self.lovers_independent: bool = False

        # Dữ liệu hành động của Đêm hiện tại
        self.night_pending_actors: set = set()
        self.wolf_votes: Dict[int, int] = {}
        self.wolf_infect_choice: bool = False
        self.guard_target: Optional[int] = None
        self.seer_target: Optional[int] = None
        self.wolf_seer_target: Optional[int] = None
        self.witch_heal_choice: bool = False
        self.witch_poison_target: Optional[int] = None
        self.silence_target: Optional[int] = None
        self.priest_target: Optional[int] = None
        self.white_wolf_target: Optional[int] = None
        self.piper_targets: List[int] = []
        self.arsonist_action: Optional[Tuple[str, Optional[int]]] = None
        self.little_girl_peek: bool = False
        self.cupid_picks: List[int] = []

        # Dữ liệu bỏ phiếu Ban Ngày: {voter_user_id: target_user_id}
        self.day_votes: Dict[int, int] = {}

    def alive_players(self) -> List[PlayerState]:
        return [self.players[uid] for uid in self.player_order if self.players[uid].alive]

    def get_by_number(self, num: int) -> Optional[PlayerState]:
        if 1 <= num <= len(self.player_order):
            return self.players[self.player_order[num - 1]]
        return None

    def clear_night_actions(self):
        self.night_pending_actors.clear()
        self.wolf_votes.clear()
        self.wolf_infect_choice = False
        self.guard_target = None
        self.seer_target = None
        self.wolf_seer_target = None
        self.witch_heal_choice = False
        self.witch_poison_target = None
        self.silence_target = None
        self.priest_target = None
        self.white_wolf_target = None
        self.piper_targets.clear()
        self.arsonist_action = None
        self.little_girl_peek = False
        self.cupid_picks.clear()


GAMES_LOCK = threading.RLock()
ACTIVE_GAMES: Dict[int, WerewolfGame] = {}


# ==============================================================================
# TIỆN ÍCH HỖ TRỢ (MUTE/UNMUTE NGƯỜI CHẾT, RAM CHECK, XP, TAG ẨN, BẢNG VOTE)
# ==============================================================================
def _check_ram_overload() -> Tuple[bool, float]:
    try:
        rss_mb = psutil.Process().memory_info().rss / (1024 * 1024)
        return rss_mb >= AUTO_PAUSE_RAM_MB, rss_mb
    except Exception:
        return False, 0.0


def _cancel_game_jobs(chat_id: int):
    jq = updater.job_queue if updater else None
    if not jq:
        return
    prefix = f"ww_{chat_id}_"
    for job in jq.jobs():
        if job.name and job.name.startswith(prefix):
            job.schedule_removal()


def _schedule_job(chat_id: int, name_suffix: str, delay: float, callback):
    jq = updater.job_queue if updater else None
    if jq:
        jq.run_once(
            callback,
            when=max(1.0, delay),
            context={"chat_id": chat_id},
            name=f"ww_{chat_id}_{name_suffix}",
        )


def _hidden_tags(user_ids: List[int]) -> str:
    return "".join(f'<a href="tg://user?id={uid}">\u2060</a>' for uid in user_ids)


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
        LOGGER.warning(f"Không thể cộng XP thưởng Ma Sói vào ranking: {exc}")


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


def _mute_dead_player(bot, game: WerewolfGame, player: PlayerState, dead_log: List[str]):
    """Mute người chơi đã chết đến hết ván; nếu là Admin thì nhắc nhở giữ yên lặng trên nhóm."""
    try:
        member = bot.get_chat_member(game.chat_id, player.user_id)
        if member.status in ("administrator", "creator"):
            dead_log.append(
                f"🤫 Quản trị viên {mention_html(player.user_id, html.escape(player.name))} đã chết — "
                f"hãy giữ yên lặng đến hết ván để trò chơi được vui vẻ nhé!"
            )
            return
    except Exception:
        pass

    try:
        bot.restrict_chat_member(
            chat_id=game.chat_id,
            user_id=player.user_id,
            permissions=MUTE_PERMS,
        )
        game.muted_dead_users.add(player.user_id)
    except Exception as exc:
        LOGGER.debug(f"Không thể mute người chơi chết {player.user_id} trong {game.chat_id}: {exc}")


def _unmute_all_dead_players(bot, game: WerewolfGame):
    """Mở lại quyền nhắn tin cho toàn bộ người chơi bị mute khi ván kết thúc hoặc bị hủy."""
    if not game.muted_dead_users:
        return

    restore_perms = UNMUTE_FALLBACK_PERMS
    try:
        chat_obj = bot.get_chat(game.chat_id)
        if chat_obj and chat_obj.permissions:
            restore_perms = chat_obj.permissions
    except Exception:
        pass

    for uid in list(game.muted_dead_users):
        try:
            bot.restrict_chat_member(
                chat_id=game.chat_id,
                user_id=uid,
                permissions=restore_perms,
            )
        except Exception:
            pass
    game.muted_dead_users.clear()


def _build_lobby_text(game: WerewolfGame) -> str:
    title = (
        f"{GAME_PREFIX} 🐺 <b>MA SÓI VIP</b> 👑"
        if game.vip_reward
        else f"{GAME_PREFIX} 🐺 <b>PHÒNG CHỜ MA SÓI</b>"
    )
    vip_line = (
        f"\n🎁 <b>Phần thưởng VIP (MVP phe thắng):</b> {html.escape(game.vip_reward)}"
        if game.vip_reward
        else ""
    )
    players_lines = []
    for idx, uid in enumerate(game.player_order, start=1):
        p = game.players[uid]
        players_lines.append(f"  {idx}. {mention_html(p.user_id, html.escape(p.name))}")
    players_str = "\n".join(players_lines) if players_lines else "  <i>Chưa có ai tham gia...</i>"

    return (
        f"{title}{vip_line}\n"
        f"• Số người chơi: <b>{len(game.player_order)}/{MAX_PLAYERS}</b> (Tối thiểu {MIN_PLAYERS})\n"
        f"• Danh sách tham gia:\n{players_str}\n\n"
        f"💡 <i>Bấm nút <b>Tham gia</b> bên dưới hoặc <b>Reply tin nhắn này</b> kèm lệnh <code>/thamgiamasoi</code> để vào phòng.</i>\n"
        f"⚠️ <i>Người chơi cần bấm /start với bot ở chat riêng ít nhất 1 lần trước khi tham gia.\n"
        f"Phòng tự hủy sau 10 phút nếu không đủ người.</i>"
    )


def _build_lobby_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Tham gia", callback_data=f"ww_join({chat_id})"),
                InlineKeyboardButton("🚪 Rời phòng", callback_data=f"ww_leave({chat_id})"),
            ],
            [
                InlineKeyboardButton("▶️ Bắt đầu ngay (Admin)", callback_data=f"ww_start({chat_id})"),
            ],
        ]
    )


def _update_lobby_message(bot, game: WerewolfGame):
    if not game.lobby_msg_id:
        return
    try:
        bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.lobby_msg_id,
            text=_build_lobby_text(game),
            parse_mode=ParseMode.HTML,
            reply_markup=_build_lobby_keyboard(game.chat_id),
        )
    except BadRequest:
        pass


def _build_vote_board_text(game: WerewolfGame) -> str:
    """Tạo nội dung Bảng Bỏ Phiếu cập nhật trực tiếp số vote của từng ứng viên (ẩn danh người vote)."""
    alive = game.alive_players()
    rem_sec = max(0, int(game.phase_end_ts - time.time()))

    vote_counts: Dict[int, int] = {}
    for _, target_uid in game.day_votes.items():
        vote_counts[target_uid] = vote_counts.get(target_uid, 0) + 1

    alive_lines = []
    for p in alive:
        cnt = vote_counts.get(p.user_id, 0)
        vote_badge = f" — <b>{cnt} phiếu</b>" if cnt > 0 else ""
        alive_lines.append(f"  <b>{p.number}.</b> {html.escape(p.name)}{vote_badge}")
    alive_list = "\n".join(alive_lines)

    return (
        f"{GAME_PREFIX} ⚖️ <b>GIỜ BỎ PHIẾU TREO CỔ — NGÀY {game.day_count}</b>\n"
        f"⏳ Thời gian còn lại: <b>~{rem_sec} giây</b> (Tổng {VOTE_DURATION_SECONDS}s)\n\n"
        f"📋 <b>Danh sách ứng viên & Số phiếu hiện tại:</b>\n{alive_list}\n\n"
        f"🗳 <i><b>Cách bỏ phiếu:</b> <b>Reply (trả lời) trực tiếp tin nhắn này</b> kèm số thứ tự "
        f"người bạn muốn treo cổ (ví dụ: <code>3</code>). Tin nhắn của bạn sẽ tự động xóa để ẩn phiếu. "
        f"Nếu không reply coi như bỏ phiếu trắng (skip).\n"
        f"⚠️ Người ngoài không tham gia tuyệt đối không reply số phá đám.</i>"
    )


def _refresh_vote_board(bot, game: WerewolfGame, force: bool = False):
    """Cập nhật trực tiếp tin nhắn Bảng Bỏ Phiếu trong nhóm."""
    if not game.vote_board_msg_id or game.phase != "DAY_VOTE":
        return
    now = time.time()
    if not force and (now - game.last_vote_edit_ts) < 0.5:
        return
    game.last_vote_edit_ts = now
    try:
        bot.edit_message_text(
            chat_id=game.chat_id,
            message_id=game.vote_board_msg_id,
            text=_build_vote_board_text(game),
            parse_mode=ParseMode.HTML,
        )
    except BadRequest:
        pass


# ==============================================================================
# LỆNH QUẢN TRỊ, THAM GIA & TRA CỨU LUẬT
# ==============================================================================
def thamgiamasoi_command(update: Update, context: CallbackContext):
    """Tham gia phòng chờ Ma Sói bằng cách reply tin nhắn thông báo tạo room của bot."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or not message or user.is_bot:
        return

    if chat.type not in ("group", "supergroup"):
        message.reply_text(
            f"{GAME_PREFIX} Lệnh /thamgiamasoi chỉ sử dụng được trong nhóm chat!",
            skip_cleanup=True,
        )
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat.id)
        if not game or game.phase != "LOBBY":
            message.reply_text(
                f"{GAME_PREFIX} Hiện không có phòng chờ Ma Sói nào đang mở trong nhóm!",
                skip_cleanup=True,
            )
            return

        reply_msg = message.reply_to_message
        if not reply_msg or reply_msg.message_id != game.lobby_msg_id:
            message.reply_text(
                f"{GAME_PREFIX} Vui lòng <b>Reply (trả lời) trực tiếp tin nhắn thông báo mở phòng Ma Sói</b> của bot kèm lệnh <code>/thamgiamasoi</code> để tham gia!",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            return

        if user.id in game.players:
            message.reply_text(
                f"{GAME_PREFIX} {mention_html(user.id, html.escape(user.first_name or str(user.id)))} đã có mặt trong phòng chờ rồi!",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            return

        if len(game.player_order) >= MAX_PLAYERS:
            message.reply_text(
                f"{GAME_PREFIX} Phòng chờ đã đủ tối đa {MAX_PLAYERS} người chơi!",
                skip_cleanup=True,
            )
            return

        can_pm = _send_pm_safe(
            context.bot,
            user.id,
            f"{GAME_PREFIX} ✅ Bạn đã tham gia phòng Ma Sói tại nhóm <b>{html.escape(game.chat_title)}</b>! Hãy chờ Quản trị viên bắt đầu ván.",
        )
        if not can_pm:
            message.reply_text(
                f"{GAME_PREFIX} {mention_html(user.id, html.escape(user.first_name or str(user.id)))}, vui lòng mở chat riêng với @{BOT_USERNAME} và bấm <code>/start</code> trước khi tham gia!",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            return

        num = len(game.player_order) + 1
        display_name = user.full_name or user.first_name or str(user.id)
        game.players[user.id] = PlayerState(user.id, display_name, num)
        game.player_order.append(user.id)
        _update_lobby_message(context.bot, game)

    message.reply_text(
        f"{GAME_PREFIX} ✅ {mention_html(user.id, html.escape(display_name))} đã tham gia phòng Ma Sói (<b>#{num}</b>)!",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def luatmasoi_command(update: Update, context: CallbackContext):
    """Hiển thị tóm tắt luật chơi & 26 vai trò Ma Sói."""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or not message:
        return

    rules_text = (
        f"{GAME_PREFIX} 🐺 <b>LUẬT CHƠI & BỘ BÀI 26 VAI TRÒ MA SÓI</b>\n\n"
        f"📌 <b>1. Quy tắc chung:</b>\n"
        f"• Số người chơi: <b>5 – 30 người</b> (cần nhắn <code>/start</code> với bot ở chat riêng trước khi tham gia).\n"
        f"• Cách vào phòng: Bấm nút <b>Tham gia</b> hoặc <b>Reply tin nhắn mở phòng của bot</b> kèm lệnh <code>/thamgiamasoi</code>.\n"
        f"• Ban đêm (<b>{NIGHT_DURATION_SECONDS}s</b>): Các vai chức năng thao tác qua nút bấm ở chat riêng; bầy Sói vote kín cùng nhau.\n"
        f"• Ban ngày: Thảo luận <b>{DISCUSS_DURATION_SECONDS}s</b> ➔ Bỏ phiếu treo cổ <b>{VOTE_DURATION_SECONDS}s</b> "
        f"(<b>Reply tin nhắn thông báo treo cổ của bot</b> kèm số thứ tự, tin nhắn tự xóa để ẩn vote; không reply coi như skip).\n"
        f"• Người đã chết sẽ bị ẩn vai trò và khóa chat cho đến khi ván kết thúc.\n"
        f"• Thưởng XP Tu Tiên: Phe thắng <b>+{WIN_BONUS_XP} XP</b> • Tham gia <b>+{PARTICIPATE_XP} XP</b>.\n\n"
        f"🩸 <b>2. Phe Ma Sói (6 vai trò):</b>\n"
        f"• <b>Ma Sói Thường:</b> Thức dậy cùng bầy cắn 1 người mỗi đêm.\n"
        f"• <b>Sói Trùm:</b> Quyết định mục tiêu cuối cùng khi bầy Sói hòa phiếu.\n"
        f"• <b>Sói Nguyền:</b> 1 lần/ván biến nạn nhân bị cắn đêm đó thành Ma Sói.\n"
        f"• <b>Sói Con:</b> Nếu chết, đêm sau bầy Sói được cắn <b>2 người</b>.\n"
        f"• <b>Sói Pháp Sư:</b> Soi mỗi đêm xem 1 người có phải Tiên Tri / trụ cột không.\n"
        f"• <b>Sói Ẩn Mình (Sói Lai):</b> Thuộc phe Sói nhưng Tiên Tri soi ra Phe Dân.\n\n"
        f"🏡 <b>3. Phe Dân Làng (14 vai trò):</b>\n"
        f"• <b>Dân Làng:</b> Suy luận và bỏ phiếu ban ngày.\n"
        f"• <b>Hai Chị Em / Ba Anh Em:</b> Đêm 1 biết mặt nhau chắc chắn thuộc phe Dân.\n"
        f"• <b>Tiên Tri / Tiên Tri Tập Sự:</b> Soi phe 1 người mỗi đêm (Tập Sự kế thừa khi Tiên Tri chết).\n"
        f"• <b>Bảo Vệ:</b> Chặn đòn Sói cho 1 người (không bảo vệ trùng 2 đêm liên tiếp).\n"
        f"• <b>Phù Thủy:</b> 1 Bình Cứu (cứu nạn nhân bị Sói cắn) + 1 Bình Độc (giết 1 người).\n"
        f"• <b>Thợ Săn:</b> Khi chết được kéo theo 1 người chơi khác.\n"
        f"• <b>Già Làng:</b> Có 2 mạng trước Sói; nếu bị Dân giết nhầm, cả phe Dân mất chức năng.\n"
        f"• <b>Pháp Sư Câm:</b> Khóa miệng 1 người suốt ngày hôm sau.\n"
        f"• <b>Kẻ Thế Mạng:</b> Bị treo cổ thay cả làng nếu ban ngày hòa phiếu.\n"
        f"• <b>Cô Bé Ngây Thơ:</b> Nhìn trộm thấy 1 Sói (30% rủi ro bị Sói bắt gặp giết chết).\n"
        f"• <b>Mục Sư:</b> 1 lần tạt nước thánh (trúng Sói giết Sói, sai chết ngược).\n"
        f"• <b>Cậu Bé Ngổ Ngáo:</b> 1 lần gây hỗn loạn khiến làng treo cổ 2 người cao phiếu nhất.\n\n"
        f"🎭 <b>4. Phe Thứ 3 / Độc Lập (6 vai trò):</b>\n"
        f"• <b>Thần Tình Yêu:</b> Đêm 1 ghép đôi 2 người sống chết có nhau (1 Sói + 1 Dân thành Phe Cặp Đôi).\n"
        f"• <b>Kẻ Thổi Sáo:</b> Thôi miên 2 người/đêm; thắng khi tất cả người sống đều bị thôi miên.\n"
        f"• <b>Sói Trắng:</b> Đêm lẻ giết thêm 1 Sói khác; thắng khi sống sót duy nhất.\n"
        f"• <b>Kẻ Chán Đời:</b> Thắng ngay nếu bị Dân Làng treo cổ ban ngày.\n"
        f"• <b>Kẻ Phóng Hỏa:</b> Tẩm xăng từng đêm hoặc châm lửa thiêu tất cả; thắng khi sống sót cuối cùng.\n"
        f"• <b>Kẻ Trộm:</b> Đêm 1 đổi lấy 1 trong 2 lá bài dư đặt úp."
    )

    message.reply_text(
        rules_text,
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def _create_game_lobby(
    update: Update, context: CallbackContext, vip_reward: Optional[str] = None
):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type not in ("group", "supergroup"):
        message.reply_text(
            f"{GAME_PREFIX} Lệnh này chỉ sử dụng được trong nhóm chat!",
            skip_cleanup=True,
        )
        return

    if not is_user_admin(chat, user.id):
        return

    with GAMES_LOCK:
        if chat.id in ACTIVE_GAMES:
            context.bot.send_message(
                chat_id=chat.id,
                text=f"{GAME_PREFIX} ⚠️ Hiện tại nhóm đã có một ván Ma Sói đang diễn ra hoặc đang mở phòng chờ! Dùng /huymasoi nếu muốn hủy.",
                skip_cleanup=True,
            )
            return

        game = WerewolfGame(
            chat_id=chat.id,
            chat_title=chat.title or str(chat.id),
            creator_id=user.id,
            creator_name=user.full_name or user.first_name or "Admin",
            vip_reward=vip_reward,
        )
        ACTIVE_GAMES[chat.id] = game

    sent = context.bot.send_message(
        chat_id=chat.id,
        text=_build_lobby_text(game),
        parse_mode=ParseMode.HTML,
        reply_markup=_build_lobby_keyboard(chat.id),
        skip_cleanup=True,
    )
    game.lobby_msg_id = sent.message_id
    _schedule_job(chat.id, "lobby_timeout", LOBBY_TIMEOUT_SECONDS, _lobby_timeout_job)


def masoi_command(update: Update, context: CallbackContext):
    _create_game_lobby(update, context, vip_reward=None)


def masoivip_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type not in ("group", "supergroup"):
        return
    if not is_user_admin(chat, user.id):
        return

    reward = " ".join(context.args).strip() if context.args else ""
    if not reward:
        message.reply_text(
            f"{GAME_PREFIX} Vui lòng nhập phần thưởng cho ván VIP!\nVí dụ: <code>/masoivip 50k Momo</code>",
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
        return

    _create_game_lobby(update, context, vip_reward=reward)


def huymasoi_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type not in ("group", "supergroup"):
        return
    if not is_user_admin(chat, user.id):
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.pop(chat.id, None)

    if not game:
        message.reply_text(
            f"{GAME_PREFIX} Hiện không có ván Ma Sói nào đang chạy trong nhóm.",
            skip_cleanup=True,
        )
        return

    _cancel_game_jobs(chat.id)
    _unmute_all_dead_players(context.bot, game)

    if game.phase == "LOBBY" and game.lobby_msg_id:
        try:
            context.bot.edit_message_reply_markup(
                chat_id=chat.id, message_id=game.lobby_msg_id, reply_markup=None
            )
        except Exception:
            pass

    context.bot.send_message(
        chat_id=chat.id,
        text=(
            f"{GAME_PREFIX} 🛑 Ván Ma Sói đã được hủy bởi Quản trị viên "
            f"{mention_html(user.id, html.escape(user.first_name or 'Admin'))}. "
            f"Toàn bộ người chơi đã được mở lại quyền nhắn tin."
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def tamdungvan_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type not in ("group", "supergroup"):
        return
    if not is_user_admin(chat, user.id):
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat.id)
        if not game or game.phase == "LOBBY":
            message.reply_text(
                f"{GAME_PREFIX} Hiện không có ván Ma Sói nào đang diễn ra để tạm dừng.",
                skip_cleanup=True,
            )
            return

        if game.phase == "PAUSED":
            resume_phase = game.paused_from_phase or "DAY_DISCUSS"
            game.phase = resume_phase
            game.paused_from_phase = None
            context.bot.send_message(
                chat_id=chat.id,
                text=f"{GAME_PREFIX} ▶️ <b>Ván Ma Sói đã được tiếp tục!</b>",
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
            if resume_phase == "NIGHT":
                game.phase_end_ts = time.time() + NIGHT_DURATION_SECONDS
                _schedule_job(
                    chat.id,
                    "night_remind",
                    max(5.0, NIGHT_DURATION_SECONDS - REMINDER_BEFORE_END_SEC),
                    _night_reminder_job,
                )
                _schedule_job(chat.id, "resolve_night", NIGHT_DURATION_SECONDS, _resolve_night_job)
            elif resume_phase == "DAY_DISCUSS":
                game.phase_end_ts = time.time() + DISCUSS_DURATION_SECONDS
                _schedule_job(chat.id, "start_vote", DISCUSS_DURATION_SECONDS, _start_vote_phase_job)
            elif resume_phase == "DAY_VOTE":
                game.phase_end_ts = time.time() + VOTE_DURATION_SECONDS
                _refresh_vote_board(context.bot, game, force=True)
                _schedule_job(
                    chat.id,
                    "vote_remind",
                    max(5.0, VOTE_DURATION_SECONDS - REMINDER_BEFORE_END_SEC),
                    _vote_reminder_job,
                )
                _schedule_job(chat.id, "resolve_vote", VOTE_DURATION_SECONDS, _resolve_vote_job)
            return

        game.paused_from_phase = game.phase
        game.phase = "PAUSED"
        _cancel_game_jobs(chat.id)

    context.bot.send_message(
        chat_id=chat.id,
        text=(
            f"{GAME_PREFIX} ⏸ <b>Ván Ma Sói đã được tạm dừng</b> bởi "
            f"{mention_html(user.id, html.escape(user.first_name or 'Admin'))}.\n"
            f"<i>Dùng lại lệnh /tamdungvan để tiếp tục ván đấu.</i>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    if OWNER_ID and user.id != int(OWNER_ID):
        _send_pm_safe(
            context.bot,
            int(OWNER_ID),
            f"{GAME_PREFIX} ⏸ <b>Thông báo tạm dừng Ma Sói</b>\n"
            f"• Nhóm: <b>{html.escape(game.chat_title)}</b> (<code>{chat.id}</code>)\n"
            f"• Người thực hiện: {mention_html(user.id, html.escape(user.full_name or str(user.id)))}",
        )


def _lobby_timeout_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return
    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "LOBBY":
            return
        if len(game.player_order) < MIN_PLAYERS:
            ACTIVE_GAMES.pop(chat_id, None)
            if game.lobby_msg_id:
                try:
                    context.bot.edit_message_reply_markup(
                        chat_id=chat_id, message_id=game.lobby_msg_id, reply_markup=None
                    )
                except Exception:
                    pass
            context.bot.send_message(
                chat_id=chat_id,
                text=f"{GAME_PREFIX} ⏰ Đã quá 10 phút nhưng chưa đủ số người chơi tối thiểu (5 người). Phòng Ma Sói đã tự động hủy.",
                skip_cleanup=True,
            )
            return

    _start_game_flow(context.bot, chat_id)


# ==============================================================================
# KHỞI CHẠY VÁN ĐẤU & PHÁT BÀI
# ==============================================================================
def _start_game_flow(bot, chat_id: int):
    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "LOBBY":
            return
        if len(game.player_order) < MIN_PLAYERS:
            return

        _cancel_game_jobs(chat_id)
        game.phase = "NIGHT"
        game.day_count = 1

        deck, extra_cards = build_role_deck(len(game.player_order))
        game.extra_thief_cards = extra_cards

        for uid, role_id in zip(game.player_order, deck):
            game.players[uid].role = role_id

    if game.lobby_msg_id:
        try:
            bot.edit_message_reply_markup(
                chat_id=chat_id, message_id=game.lobby_msg_id, reply_markup=None
            )
        except Exception:
            pass

    sisters = [p for p in game.players.values() if p.role == "two_sisters"]
    brothers = [p for p in game.players.values() if p.role == "three_brothers"]
    wolves = [p for p in game.players.values() if p.is_wolf_team]

    for uid in game.player_order:
        p = game.players[uid]
        r_info = ROLES[p.role]
        extra_note = ""
        if p.is_wolf_team and len(wolves) > 1:
            teammates = ", ".join(
                f"#{w.number} {html.escape(w.name)}" for w in wolves if w.user_id != uid
            )
            extra_note = f"\n🐺 <b>Đồng đội bầy Sói:</b> {teammates}"
        elif p.role == "two_sisters" and len(sisters) > 1:
            others = ", ".join(
                f"#{s.number} {html.escape(s.name)}" for s in sisters if s.user_id != uid
            )
            extra_note = f"\n👯 <b>Người chị/em của bạn:</b> {others}"
        elif p.role == "three_brothers" and len(brothers) > 1:
            others = ", ".join(
                f"#{b.number} {html.escape(b.name)}" for b in brothers if b.user_id != uid
            )
            extra_note = f"\n👬 <b>Anh em của bạn:</b> {others}"

        _send_pm_safe(
            bot,
            uid,
            f"{GAME_PREFIX} 🎭 <b>VAI TRÒ CỦA BẠN ({html.escape(game.chat_title)})</b>\n\n"
            f"• Số thứ tự: <b>#{p.number}</b>\n"
            f"• Vai trò: <b>{r_info['name']}</b>\n"
            f"• Nhiệm vụ: {r_info['desc']}{extra_note}",
        )

    player_list = "\n".join(
        f"  <b>{p.number}.</b> {html.escape(p.name)}" for p in game.alive_players()
    )
    bot.send_message(
        chat_id=chat_id,
        text=(
            f"{GAME_PREFIX} 🌙 <b>VÁN MA SÓI CHÍNH THỨC BẮT ĐẦU!</b>\n"
            f"Danh sách người chơi ({len(game.player_order)} người):\n{player_list}\n\n"
            f"📖 <i>Dùng /luatmasoi nếu cần xem nhanh luật và chức năng các vai.</i>\n"
            f"🔒 <i>Các lệnh của thành viên thường tạm khóa trong suốt ván đấu.</i>"
            f"{_hidden_tags(game.player_order)}"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    _begin_night_phase(bot, chat_id)


# ==============================================================================
# PHA BAN ĐÊM (GỬI NÚT HÀNH ĐỘNG QUA PM + NHẮC NHỞ 15 GIÂY CUỐI)
# ==============================================================================
def _build_target_keyboard(
    chat_id: int, action_tag: str, candidates: List[PlayerState], extra_btn=None
) -> InlineKeyboardMarkup:
    btns = [
        InlineKeyboardButton(
            text=f"#{p.number} {p.name[:16]}",
            callback_data=f"ww_act({chat_id},{action_tag},{p.user_id})",
        )
        for p in candidates
    ]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    if extra_btn:
        rows.append([extra_btn])
    return InlineKeyboardMarkup(rows)


def _night_reminder_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "NIGHT":
            return
        pending_ids = [
            uid
            for uid in game.night_pending_actors
            if game.players.get(uid) and game.players[uid].alive
        ]

    for uid in pending_ids:
        _send_pm_safe(
            context.bot,
            uid,
            f"{GAME_PREFIX} ⏰ <b>Nhắc nhở Đêm {game.day_count}:</b> Chỉ còn <b>{REMINDER_BEFORE_END_SEC} giây</b> cuối để thực hiện kỹ năng của bạn!",
        )


def _begin_night_phase(bot, chat_id: int):
    overloaded, rss_mb = _check_ram_overload()
    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase == "ENDED":
            return
        if overloaded:
            game.paused_from_phase = "NIGHT"
            game.phase = "PAUSED"
            _cancel_game_jobs(chat_id)
            bot.send_message(
                chat_id=chat_id,
                text=f"{GAME_PREFIX} ⚠️ Bot đang quá tải bộ nhớ tạm thời nên tự động tạm dừng ván Ma Sói để ổn định. Admin dùng /tamdungvan để tiếp tục sau ít phút.",
                skip_cleanup=True,
            )
            if OWNER_ID:
                _send_pm_safe(
                    bot,
                    int(OWNER_ID),
                    f"{GAME_PREFIX} ⚠️ Bot tự tạm dừng Ma Sói tại nhóm <code>{chat_id}</code> do RAM cao ({rss_mb:.1f} MB).",
                )
            return

        game.phase = "NIGHT"
        game.phase_end_ts = time.time() + NIGHT_DURATION_SECONDS
        game.clear_night_actions()
        alive = game.alive_players()
        day_num = game.day_count

    bot.send_message(
        chat_id=chat_id,
        text=(
            f"{GAME_PREFIX} 🌃 <b>ĐÊM THỨ {day_num} BUÔNG XUỐNG...</b>\n"
            f"Cả làng đi ngủ. Những người có chức năng hãy kiểm tra <b>tin nhắn riêng với bot</b> "
            f"và thao tác trong vòng <b>{NIGHT_DURATION_SECONDS} giây</b>!"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    seer_alive = any(p.role == "seer" and p.alive for p in alive)
    non_wolves = [p for p in alive if not p.is_wolf_team]
    wolves = [p for p in alive if p.is_wolf_team]

    for p in alive:
        has_action = False

        if p.is_wolf_team and non_wolves:
            has_action = True
            kb = _build_target_keyboard(chat_id, "wolf_bite", non_wolves)
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🐺 <b>Đêm {day_num} — Bầy Sói đi săn</b>\nChọn người bạn muốn cắn đêm nay (vote kín cùng bầy):",
                reply_markup=kb,
            )

        if p.role == "infectious_wolf" and not game.infectious_used:
            has_action = True
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🩸 Kích hoạt Nguyền đêm nay", callback_data=f"ww_act({chat_id},infect,1)")]]
            )
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🩸 <b>Kỹ năng Sói Nguyền (1 lần/ván):</b> Bấm nút dưới nếu muốn biến nạn nhân bị Sói cắn đêm nay thành Ma Sói thay vì giết.",
                reply_markup=kb,
            )

        if p.role == "wolf_seer":
            has_action = True
            others = [x for x in alive if x.user_id != p.user_id]
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🔮 <b>Đêm {day_num} — Sói Pháp Sư:</b> Chọn 1 người để kiểm tra xem có phải Tiên Tri / vai chức năng không:",
                reply_markup=_build_target_keyboard(chat_id, "wolf_seer", others),
            )

        if p.role == "white_wolf" and day_num % 2 == 1 and len(wolves) > 1:
            has_action = True
            other_wolves = [w for w in wolves if w.user_id != p.user_id]
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🤍 <b>Đêm lẻ {day_num} — Sói Trắng:</b> Chọn 1 con Sói khác để thủ tiêu (hoặc bỏ qua):",
                reply_markup=_build_target_keyboard(chat_id, "white_wolf", other_wolves),
            )

        if not game.village_powers_lost:
            if p.role == "seer" or (p.role == "apprentice_seer" and not seer_alive):
                has_action = True
                others = [x for x in alive if x.user_id != p.user_id]
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 👁 <b>Đêm {day_num} — Tiên Tri:</b> Chọn 1 người để soi phe:",
                    reply_markup=_build_target_keyboard(chat_id, "seer", others),
                )
            elif p.role == "bodyguard":
                has_action = True
                valid = [x for x in alive if x.user_id != game.last_guard_target]
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 🛡 <b>Đêm {day_num} — Bảo Vệ:</b> Chọn 1 người để bảo vệ khỏi Ma Sói đêm nay:",
                    reply_markup=_build_target_keyboard(chat_id, "guard", valid),
                )
            elif p.role == "witch":
                btns = []
                if not game.witch_heal_used:
                    btns.append([InlineKeyboardButton("🧪 Dùng Bình Cứu đêm nay", callback_data=f"ww_act({chat_id},witch_heal,1)")])
                if not game.witch_poison_used:
                    others = [x for x in alive if x.user_id != p.user_id]
                    kb_p = _build_target_keyboard(chat_id, "witch_poison", others)
                    btns.extend(kb_p.inline_keyboard)
                if btns:
                    has_action = True
                    _send_pm_safe(
                        bot,
                        p.user_id,
                        f"{GAME_PREFIX} 🧙‍♀️ <b>Đêm {day_num} — Phù Thủy:</b> Bạn có thể kích hoạt Bình Cứu (chặn đòn Sói đêm nay) hoặc chọn 1 người để dùng Bình Độc:",
                        reply_markup=InlineKeyboardMarkup(btns),
                    )
            elif p.role == "silence_mage":
                has_action = True
                others = [x for x in alive if x.user_id != p.user_id]
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 🤐 <b>Đêm {day_num} — Pháp Sư Câm:</b> Chọn 1 người để khóa miệng suốt ngày mai:",
                    reply_markup=_build_target_keyboard(chat_id, "silence", others),
                )
            elif p.role == "priest" and not game.priest_used:
                has_action = True
                others = [x for x in alive if x.user_id != p.user_id]
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} ✝️ <b>Đêm {day_num} — Mục Sư (1 lần/ván):</b> Chọn 1 người để tạt nước thánh (trúng Sói sẽ giết Sói, sai bạn sẽ chết ngược):",
                    reply_markup=_build_target_keyboard(chat_id, "priest", others),
                )
            elif p.role == "little_girl":
                has_action = True
                kb = InlineKeyboardMarkup(
                    [[InlineKeyboardButton("👀 Hé mắt nhìn trộm Sói", callback_data=f"ww_act({chat_id},peek,1)")]]
                )
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 👧 <b>Đêm {day_num} — Cô Bé Ngây Thơ:</b> Bấm nút dưới nếu muốn nhìn trộm bầy Sói (30% rủi ro bị phát hiện chết):",
                    reply_markup=kb,
                )

        if p.role == "cupid" and day_num == 1 and not game.cupid_linked:
            has_action = True
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 💘 <b>Đêm 1 — Thần Tình Yêu:</b> Chọn lần lượt <b>2 người</b> để ghép đôi sống chết có nhau:",
                reply_markup=_build_target_keyboard(chat_id, "cupid", alive),
            )
        elif p.role == "thief" and day_num == 1 and len(game.extra_thief_cards) == 2:
            has_action = True
            c1, c2 = game.extra_thief_cards
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(f"Lấy: {ROLES[c1]['name']}", callback_data=f"ww_act({chat_id},thief,0)"),
                        InlineKeyboardButton(f"Lấy: {ROLES[c2]['name']}", callback_data=f"ww_act({chat_id},thief,1)"),
                    ]
                ]
            )
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🃏 <b>Đêm 1 — Kẻ Trộm:</b> Chọn 1 trong 2 lá bài dư bên dưới để đổi vai:",
                reply_markup=kb,
            )
        elif p.role == "pied_piper":
            uncharmed = [x for x in alive if x.user_id != p.user_id and not x.charmed]
            if uncharmed:
                has_action = True
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 🪈 <b>Đêm {day_num} — Kẻ Thổi Sáo:</b> Chọn tối đa <b>2 người</b> để thôi miên:",
                    reply_markup=_build_target_keyboard(chat_id, "piper", uncharmed),
                )
        elif p.role == "arsonist":
            has_action = True
            undoused = [x for x in alive if x.user_id != p.user_id and not x.doused]
            burn_btn = InlineKeyboardButton("🔥 CHÂM LỬA ĐỐT TẤT CẢ", callback_data=f"ww_act({chat_id},arson_burn,1)")
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🔥 <b>Đêm {day_num} — Kẻ Phóng Hỏa:</b> Chọn 1 người để tẩm xăng hoặc bấm Châm Lửa đốt toàn bộ người đã tẩm xăng:",
                reply_markup=_build_target_keyboard(chat_id, "arson_douse", undoused, extra_btn=burn_btn),
            )

        if has_action:
            game.night_pending_actors.add(p.user_id)

    _schedule_job(chat_id, "night_remind", NIGHT_DURATION_SECONDS - REMINDER_BEFORE_END_SEC, _night_reminder_job)
    _schedule_job(chat_id, "resolve_night", NIGHT_DURATION_SECONDS, _resolve_night_job)


# ==============================================================================
# TỔNG KẾT BAN ĐÊM -> CHUYỂN SANG BAN NGÀY (CHỈ BÁO CHẾT, ẨN ROLE & MUTE)
# ==============================================================================
def _apply_death(game: WerewolfGame, bot, victim_id: int, cause_code: str, dead_log: List[str]):
    p = game.players.get(victim_id)
    if not p or not p.alive:
        return
    p.alive = False

    # Chỉ báo người chơi đã chết (không tiết lộ nguyên nhân hay vai trò)
    dead_log.append(f"💀 <b>#{p.number} {html.escape(p.name)}</b> — đã chết.")

    # Khóa chat người chơi chết đến hết ván (hoặc nhắc nhở nếu là Admin)
    _mute_dead_player(bot, game, p, dead_log)

    if p.role == "wolf_cub":
        game.wolf_cub_rage_night = game.day_count + 1

    if p.role == "elder" and cause_code in ("lynch", "poison", "hunter"):
        game.village_powers_lost = True
        dead_log.append("⚠️ <i>Một biến cố lớn vừa xảy ra! Toàn bộ chức năng đặc biệt của Phe Dân đã bị vô hiệu hóa!</i>")

    if p.role == "hunter" and not game.village_powers_lost:
        target_id = p.hunter_target
        if not target_id or not game.players.get(target_id) or not game.players[target_id].alive:
            others = [x.user_id for x in game.alive_players() if x.user_id != p.user_id]
            target_id = random.choice(others) if others else None
        if target_id:
            _apply_death(game, bot, target_id, "hunter", dead_log)

    if p.lover_id and game.players.get(p.lover_id) and game.players[p.lover_id].alive:
        _apply_death(game, bot, p.lover_id, "lover", dead_log)


def _resolve_night_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    bot = context.bot
    dead_log: List[str] = []

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "NIGHT":
            return

        bite_targets: List[int] = []
        if game.wolf_votes:
            tally: Dict[int, int] = {}
            alpha_choice = None
            for w_uid, t_uid in game.wolf_votes.items():
                tally[t_uid] = tally.get(t_uid, 0) + 1
                if game.players[w_uid].role == "alpha_wolf":
                    alpha_choice = t_uid

            sorted_targets = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0] != alpha_choice))
            max_bites = 2 if game.wolf_cub_rage_night == game.day_count else 1
            bite_targets = [tid for tid, _ in sorted_targets[:max_bites]]

        game.last_guard_target = game.guard_target
        for idx, tid in enumerate(bite_targets):
            victim = game.players.get(tid)
            if not victim or not victim.alive:
                continue

            if tid == game.guard_target:
                continue
            if idx == 0 and game.witch_heal_choice and not game.witch_heal_used:
                game.witch_heal_used = True
                continue
            if idx == 0 and game.wolf_infect_choice and not game.infectious_used:
                game.infectious_used = True
                victim.infected = True
                _send_pm_safe(
                    bot,
                    victim.user_id,
                    f"{GAME_PREFIX} 🩸 <b>Bạn đã bị Sói Nguyền cắn biến thành Ma Sói!</b> Từ giờ bạn thuộc Phe Ma Sói.",
                )
                continue
            if victim.role == "elder" and victim.elder_lives > 1:
                victim.elder_lives -= 1
                continue

            _apply_death(game, bot, tid, "wolf", dead_log)

        if game.witch_poison_target and not game.witch_poison_used:
            game.witch_poison_used = True
            _apply_death(game, bot, game.witch_poison_target, "poison", dead_log)

        if game.white_wolf_target:
            _apply_death(game, bot, game.white_wolf_target, "white_wolf", dead_log)

        if game.priest_target and not game.priest_used:
            game.priest_used = True
            priest_p = next((p for p in game.alive_players() if p.role == "priest"), None)
            target_p = game.players.get(game.priest_target)
            if priest_p and target_p and target_p.alive:
                if target_p.is_wolf_team:
                    _apply_death(game, bot, target_p.user_id, "priest", dead_log)
                else:
                    _apply_death(game, bot, priest_p.user_id, "priest_backfire", dead_log)

        if game.little_girl_peek:
            lg = next((p for p in game.alive_players() if p.role == "little_girl"), None)
            wolves_alive = [p for p in game.alive_players() if p.is_wolf_team]
            if lg and wolves_alive:
                if random.random() < 0.30:
                    _apply_death(game, bot, lg.user_id, "peek_caught", dead_log)
                else:
                    seen_wolf = random.choice(wolves_alive)
                    _send_pm_safe(
                        bot,
                        lg.user_id,
                        f"{GAME_PREFIX} 👀 Bạn hé mắt nhìn trộm và thoáng thấy <b>#{seen_wolf.number} {html.escape(seen_wolf.name)}</b> là Ma Sói!",
                    )

        silenced_note = ""
        if game.silence_target and game.players.get(game.silence_target) and game.players[game.silence_target].alive:
            sp = game.players[game.silence_target]
            sp.silenced_day = game.day_count
            silenced_note = f"\n🤐 <b>#{sp.number} {html.escape(sp.name)}</b> bị Pháp Sư Câm khóa miệng hôm nay!"

        for tid in game.piper_targets[:2]:
            if game.players.get(tid) and game.players[tid].alive:
                game.players[tid].charmed = True
                _send_pm_safe(
                    bot,
                    tid,
                    f"{GAME_PREFIX} 🪈 Bạn vừa nghe thấy tiếng sáo ma mị và đã bị <b>Kẻ Thổi Sáo</b> thôi miên!",
                )

        if game.arsonist_action:
            act_type, tid = game.arsonist_action
            if act_type == "douse" and tid and game.players.get(tid):
                game.players[tid].doused = True
            elif act_type == "burn":
                for p in list(game.alive_players()):
                    if p.doused:
                        _apply_death(game, bot, p.user_id, "burn", dead_log)

        winner = _check_winner(game)
        if winner:
            _finish_game(bot, game, winner, dead_log)
            return

        game.phase = "DAY_DISCUSS"
        game.phase_end_ts = time.time() + DISCUSS_DURATION_SECONDS
        alive = game.alive_players()
        alive_ids = [p.user_id for p in alive]

    night_summary = "\n".join(dead_log) if dead_log else "✨ Đêm qua là một đêm bình yên, không có ai chết!"
    alive_list = "\n".join(f"  <b>{p.number}.</b> {html.escape(p.name)}" for p in alive)

    bot.send_message(
        chat_id=chat_id,
        text=(
            f"{GAME_PREFIX} ☀️ <b>TRỜI ĐÃ SÁNG — NGÀY THỨ {game.day_count}</b>\n\n"
            f"{night_summary}{silenced_note}\n\n"
            f"📋 <b>Còn sống ({len(alive)} người):</b>\n{alive_list}\n\n"
            f"💬 Cả làng có <b>{DISCUSS_DURATION_SECONDS} giây</b> để thảo luận trước khi bỏ phiếu treo cổ!"
            f"{_hidden_tags(alive_ids)}"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    tm = next((p for p in alive if p.role == "troublemaker"), None)
    if tm and not game.troublemaker_used and not game.village_powers_lost:
        kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("😈 Kích hoạt treo cổ 2 người hôm nay", callback_data=f"ww_act({chat_id},trouble,1)")]]
        )
        _send_pm_safe(
            bot,
            tm.user_id,
            f"{GAME_PREFIX} 😈 <b>Cậu Bé Ngổ Ngáo (1 lần/ván):</b> Bấm nút dưới nếu muốn gây hỗn loạn để làng treo cổ 2 người hôm nay.",
            reply_markup=kb,
        )

    _schedule_job(chat_id, "start_vote", DISCUSS_DURATION_SECONDS, _start_vote_phase_job)


# ==============================================================================
# PHA BỎ PHIẾU BAN NGÀY (REPLY BẢNG VOTE + TỰ XÓA TIN NHẮN VOTE ĐỂ ẨN VOTE)
# ==============================================================================
def _vote_reminder_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "DAY_VOTE":
            return
        _refresh_vote_board(context.bot, game, force=True)

    context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"{GAME_PREFIX} ⏰ <b>CHỈ CÒN {REMINDER_BEFORE_END_SEC} GIÂY CUỐI BỎ PHIẾU!</b>\n"
            f"<i>Hãy Reply trực tiếp tin nhắn thông báo treo cổ phía trên kèm số thứ tự để bỏ phiếu (không reply coi như skip).</i>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def _start_vote_phase_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "DAY_DISCUSS":
            return
        game.phase = "DAY_VOTE"
        game.phase_end_ts = time.time() + VOTE_DURATION_SECONDS
        game.day_votes.clear()
        game.last_vote_edit_ts = time.time()
        board_text = _build_vote_board_text(game)

    sent_board = context.bot.send_message(
        chat_id=chat_id,
        text=board_text,
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )
    with GAMES_LOCK:
        if chat_id in ACTIVE_GAMES:
            ACTIVE_GAMES[chat_id].vote_board_msg_id = sent_board.message_id

    _schedule_job(chat_id, "vote_remind", VOTE_DURATION_SECONDS - REMINDER_BEFORE_END_SEC, _vote_reminder_job)
    _schedule_job(chat_id, "resolve_vote", VOTE_DURATION_SECONDS, _resolve_vote_job)


def _resolve_vote_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    bot = context.bot
    dead_log: List[str] = []

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "DAY_VOTE":
            return

        game.phase_end_ts = time.time()
        _refresh_vote_board(bot, game, force=True)

        tally: Dict[int, int] = {}
        for _, target_id in game.day_votes.items():
            tally[target_id] = tally.get(target_id, 0) + 1

        lynch_targets: List[int] = []
        if tally:
            sorted_votes = sorted(tally.items(), key=lambda kv: -kv[1])
            top_count = sorted_votes[0][1]
            tied = [uid for uid, cnt in sorted_votes if cnt == top_count]

            if game.troublemaker_active_day == game.day_count:
                lynch_targets = [uid for uid, _ in sorted_votes[:2]]
            elif len(tied) > 1:
                scape = next((p for p in game.alive_players() if p.role == "scapegoat"), None)
                if scape:
                    lynch_targets = [scape.user_id]
                    dead_log.append("⚖️ <i>Bỏ phiếu hòa! Kẻ Thế Mạng phải lên giàn treo cổ thay cho cả làng!</i>")
                else:
                    dead_log.append("⚖️ <i>Bỏ phiếu hòa nhau, hôm nay không ai bị treo cổ.</i>")
            else:
                lynch_targets = [tied[0]]
        else:
            dead_log.append("⚖️ <i>Không có phiếu bầu nào được gửi, hôm nay không ai bị treo cổ.</i>")

        tanner_won = False
        for tid in lynch_targets:
            victim = game.players.get(tid)
            if victim and victim.alive:
                if victim.role == "tanner":
                    tanner_won = True
                _apply_death(game, bot, tid, "lynch", dead_log)

        if tanner_won:
            _finish_game(bot, game, "tanner", dead_log)
            return

        winner = _check_winner(game)
        if winner:
            _finish_game(bot, game, winner, dead_log)
            return

        game.day_count += 1

    bot.send_message(
        chat_id=chat_id,
        text=f"{GAME_PREFIX} 🔔 <b>KẾT QUẢ BỎ PHIẾU BAN NGÀY</b>\n\n" + "\n".join(dead_log),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    _begin_night_phase(bot, chat_id)


# ==============================================================================
# KIỂM TRA ĐIỀU KIỆN THẮNG & KẾT THÚC VÁN (MỞ MUTE + TIẾT LỘ ROLE + XP)
# ==============================================================================
def _check_winner(game: WerewolfGame) -> Optional[str]:
    alive = game.alive_players()
    if not alive:
        return "draw"

    if game.lovers_independent and len(alive) == 2 and alive[0].lover_id == alive[1].user_id:
        return "lovers"

    piper = next((p for p in alive if p.role == "pied_piper"), None)
    if piper and all(p.charmed or p.user_id == piper.user_id for p in alive):
        return "piper"

    if len(alive) == 1:
        sole = alive[0]
        if sole.role == "white_wolf":
            return "white_wolf"
        if sole.role == "arsonist":
            return "arsonist"

    wolves_alive = [p for p in alive if p.is_wolf_team]
    non_wolves_alive = [p for p in alive if not p.is_wolf_team]

    dangerous_third = [p for p in alive if p.role in ("arsonist", "pied_piper")]
    if not wolves_alive and not dangerous_third:
        return "village"

    if wolves_alive and len(wolves_alive) >= len(non_wolves_alive):
        return "wolf"

    return None


def _finish_game(bot, game: WerewolfGame, winner: str, final_log: List[str]):
    with GAMES_LOCK:
        game.phase = "ENDED"
        ACTIVE_GAMES.pop(game.chat_id, None)
    _cancel_game_jobs(game.chat_id)
    _unmute_all_dead_players(bot, game)

    win_titles = {
        "village": "🏡 <b>PHE DÂN LÀNG CHIẾN THẮNG!</b>",
        "wolf": "🐺 <b>PHE MA SÓI CHIẾN THẮNG!</b>",
        "tanner": "🤡 <b>KẺ CHÁN ĐỜI CHIẾN THẮNG!</b>",
        "lovers": "💘 <b>PHE CẶP ĐÔI CHIẾN THẮNG!</b>",
        "piper": "🪈 <b>KẺ THỔI SÁO CHIẾN THẮNG!</b>",
        "white_wolf": "🤍 <b>SÓI TRẮNG CHIẾN THẮNG!</b>",
        "arsonist": "🔥 <b>KẺ PHÓNG HỎA CHIẾN THẮNG!</b>",
        "draw": "⚖️ <b>TRẬN ĐẤU HÒA!</b>",
    }

    winners_list: List[PlayerState] = []
    xp_map: Dict[int, int] = {}

    for uid in game.player_order:
        p = game.players[uid]
        won = False
        if winner == "village" and not p.is_wolf_team and ROLES[p.role]["team"] == "village":
            won = True
        elif winner == "wolf" and p.is_wolf_team and p.role != "white_wolf":
            won = True
        elif winner == "tanner" and p.role == "tanner":
            won = True
        elif winner == "lovers" and p.lover_id is not None:
            won = True
        elif winner == "piper" and p.role == "pied_piper":
            won = True
        elif winner == "white_wolf" and p.role == "white_wolf":
            won = True
        elif winner == "arsonist" and p.role == "arsonist":
            won = True

        xp_map[uid] = PARTICIPATE_XP + (WIN_BONUS_XP if won else 0)
        if won:
            winners_list.append(p)

    _award_xp_to_ranking(game.chat_id, xp_map)

    role_reveal = "\n".join(
        f"  {'🟢' if p.alive else '💀'} #{p.number} {html.escape(p.name)} — <b>{ROLES[p.role]['name']}</b>"
        f"{' (Bị nguyền)' if p.infected else ''}"
        for p in game.players.values()
    )

    vip_section = ""
    if game.vip_reward and winners_list:
        mvp = max(winners_list, key=lambda x: (x.alive, x.actions_done))
        vip_section = (
            f"\n\n👑 <b>MVP VÁN MA SÓI VIP:</b> {mention_html(mvp.user_id, html.escape(mvp.name))}\n"
            f"🎁 <b>Phần thưởng:</b> {html.escape(game.vip_reward)}\n"
            f"📩 Vui lòng liên hệ {mention_html(game.creator_id, html.escape(game.creator_name))} để nhận thưởng!"
        )

    log_block = ("\n".join(final_log) + "\n\n") if final_log else ""
    bot.send_message(
        chat_id=game.chat_id,
        text=(
            f"{GAME_PREFIX} 🏁 <b>VÁN MA SÓI KẾT THÚC!</b>\n\n"
            f"{log_block}"
            f"{win_titles.get(winner, '🏁 KẾT THÚC')}\n\n"
            f"🎭 <b>Tiết lộ vai trò:</b>\n{role_reveal}\n\n"
            f"🔊 <i>Toàn bộ người chơi đã được mở lại quyền nhắn tin.</i>\n"
            f"✨ <b>Phần thưởng XP Tu Tiên:</b> Phe thắng <b>+{WIN_BONUS_XP} XP</b> • Tham gia <b>+{PARTICIPATE_XP} XP</b>"
            f"{vip_section}"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


# ==============================================================================
# CALLBACK HANDLERS (PHÒNG CHỜ & HÀNH ĐỘNG BAN ĐÊM)
# ==============================================================================
def werewolf_callback(update: Update, context: CallbackContext):
    query = update.callback_query
    user = update.effective_user
    data = query.data or ""

    lobby_match = re.match(r"^ww_(join|leave|start)\((-?\d+)\)$", data)
    if lobby_match:
        action, cid = lobby_match.group(1), int(lobby_match.group(2))
        with GAMES_LOCK:
            game = ACTIVE_GAMES.get(cid)
            if not game or game.phase != "LOBBY":
                query.answer("Phòng chờ này đã đóng hoặc ván đã bắt đầu!", show_alert=True)
                return

            if action == "join":
                if user.id in game.players:
                    query.answer("Bạn đã có mặt trong phòng rồi!")
                    return
                if len(game.player_order) >= MAX_PLAYERS:
                    query.answer("Phòng đã đủ tối đa 30 người chơi!", show_alert=True)
                    return

                can_pm = _send_pm_safe(
                    context.bot,
                    user.id,
                    f"{GAME_PREFIX} ✅ Bạn đã tham gia phòng Ma Sói tại nhóm <b>{html.escape(game.chat_title)}</b>! Hãy chờ Quản trị viên bắt đầu ván.",
                )
                if not can_pm:
                    query.answer(
                        f"Vui lòng mở chat riêng với @{BOT_USERNAME} và bấm /start trước khi tham gia!",
                        show_alert=True,
                    )
                    return

                num = len(game.player_order) + 1
                game.players[user.id] = PlayerState(
                    user.id, user.full_name or user.first_name or str(user.id), num
                )
                game.player_order.append(user.id)
                query.answer("Tham gia thành công!")
                _update_lobby_message(context.bot, game)
                return

            elif action == "leave":
                if user.id not in game.players:
                    query.answer("Bạn chưa tham gia phòng này!")
                    return
                game.players.pop(user.id, None)
                game.player_order.remove(user.id)
                for idx, uid in enumerate(game.player_order, start=1):
                    game.players[uid].number = idx
                query.answer("Đã rời khỏi phòng chờ.")
                _update_lobby_message(context.bot, game)
                return

            elif action == "start":
                chat_obj = context.bot.get_chat(cid)
                if not is_user_admin(chat_obj, user.id):
                    query.answer("Chỉ Quản trị viên mới có thể bấm bắt đầu ván!", show_alert=True)
                    return
                if len(game.player_order) < MIN_PLAYERS:
                    query.answer(f"Cần tối thiểu {MIN_PLAYERS} người chơi để bắt đầu!", show_alert=True)
                    return
                query.answer("Đang chia bài và bắt đầu ván Ma Sói!")

        _start_game_flow(context.bot, cid)
        return

    act_match = re.match(r"^ww_act\((-?\d+),([a-z_]+),(-?\d+)\)$", data)
    if act_match:
        cid, act, val = int(act_match.group(1)), act_match.group(2), int(act_match.group(3))
        with GAMES_LOCK:
            game = ACTIVE_GAMES.get(cid)
            if not game or user.id not in game.players:
                query.answer("Ván đấu đã kết thúc!", show_alert=True)
                return

            p = game.players[user.id]
            if not p.alive:
                query.answer("Bạn đã tử vong, không thể thao tác!", show_alert=True)
                return

            if (
                act == "trouble"
                and game.phase == "DAY_DISCUSS"
                and p.role == "troublemaker"
                and not game.troublemaker_used
            ):
                game.troublemaker_used = True
                game.troublemaker_active_day = game.day_count
                p.actions_done += 1
                query.answer("Đã kích hoạt hỗn loạn!")
                query.message.edit_text(f"{GAME_PREFIX} 😈 Bạn đã kích hoạt hỗn loạn! Hôm nay làng sẽ treo cổ 2 người.")
                context.bot.send_message(
                    chat_id=cid,
                    text=f"{GAME_PREFIX} 😈 <b>Cậu Bé Ngổ Ngáo đã gây hỗn loạn!</b> Hôm nay làng sẽ treo cổ <b>2 người</b> có số phiếu cao nhất!",
                    parse_mode=ParseMode.HTML,
                    skip_cleanup=True,
                )
                return

            if game.phase != "NIGHT":
                query.answer("Đã hết thời gian hành động ban đêm!", show_alert=True)
                return

            p.actions_done += 1
            game.night_pending_actors.discard(user.id)

            if act == "wolf_bite" and p.is_wolf_team:
                game.wolf_votes[user.id] = val
                t = game.players.get(val)
                query.answer("Đã ghi nhận phiếu cắn của bạn!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🐺 Bạn đã chọn cắn <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "infect" and p.role == "infectious_wolf":
                game.wolf_infect_choice = True
                query.answer("Đã kích hoạt Sói Nguyền đêm nay!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🩸 Bạn đã chọn <b>Nguyền</b> nạn nhân bị Sói cắn đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "wolf_seer" and p.role == "wolf_seer":
                t = game.players.get(val)
                is_special = t and t.role in ("seer", "apprentice_seer", "witch", "bodyguard", "hunter")
                res = "có chức năng đặc biệt (Tiên Tri / Trụ cột)" if is_special else "không phải Tiên Tri"
                query.answer("Đã soi xong!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🔮 Kết quả soi <b>#{t.number} {html.escape(t.name)}</b>: Người này <b>{res}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "white_wolf" and p.role == "white_wolf":
                game.white_wolf_target = val
                t = game.players.get(val)
                query.answer("Đã chọn mục tiêu!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🤍 Bạn đã chọn thủ tiêu <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "seer":
                t = game.players.get(val)
                seen_as_wolf = t.is_wolf_team and t.role != "lycan"
                res = "🐺 PHE MA SÓI" if seen_as_wolf else "🏡 PHE DÂN LÀNG"
                query.answer("Đã soi xong!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 👁 Kết quả soi <b>#{t.number} {html.escape(t.name)}</b>: <b>{res}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "guard" and p.role == "bodyguard":
                game.guard_target = val
                t = game.players.get(val)
                query.answer("Đã chọn người bảo vệ!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🛡 Bạn đang bảo vệ <b>#{t.number} {html.escape(t.name)}</b> đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "witch_heal" and p.role == "witch":
                game.witch_heal_choice = True
                query.answer("Đã chuẩn bị Bình Cứu!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🧪 Bạn đã kích hoạt <b>Bình Cứu</b> cho đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "witch_poison" and p.role == "witch":
                game.witch_poison_target = val
                t = game.players.get(val)
                query.answer("Đã chọn mục tiêu Bình Độc!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ☠️ Bạn đã hạ độc <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "silence" and p.role == "silence_mage":
                game.silence_target = val
                t = game.players.get(val)
                query.answer("Đã khóa miệng!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🤐 Bạn đã khóa miệng <b>#{t.number} {html.escape(t.name)}</b> vào ngày mai.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "priest" and p.role == "priest":
                game.priest_target = val
                t = game.players.get(val)
                query.answer("Đã chọn mục tiêu tạt nước thánh!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ✝️ Bạn đã chọn tạt nước thánh lên <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "peek" and p.role == "little_girl":
                game.little_girl_peek = True
                query.answer("Bạn đang hé mắt nhìn trộm...")
                query.message.edit_text(
                    f"{GAME_PREFIX} 👀 Bạn đã chọn hé mắt nhìn trộm bầy Sói đêm nay!"
                )
            elif act == "thief" and p.role == "thief" and len(game.extra_thief_cards) == 2:
                chosen_role = game.extra_thief_cards[val]
                p.role = chosen_role
                query.answer(f"Bạn đã trở thành {ROLES[chosen_role]['name']}!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🃏 Bạn đã đổi sang vai <b>{ROLES[chosen_role]['name']}</b>: {ROLES[chosen_role]['desc']}",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "cupid" and p.role == "cupid" and not game.cupid_linked:
                if val not in game.cupid_picks:
                    game.cupid_picks.append(val)
                if len(game.cupid_picks) < 2:
                    game.night_pending_actors.add(user.id)
                    query.answer("Đã chọn người thứ 1, hãy chọn tiếp người thứ 2!")
                else:
                    u1, u2 = game.cupid_picks[0], game.cupid_picks[1]
                    p1, p2 = game.players[u1], game.players[u2]
                    p1.lover_id = u2
                    p2.lover_id = u1
                    game.cupid_linked = True
                    game.lovers_independent = p1.is_wolf_team != p2.is_wolf_team
                    _send_pm_safe(
                        context.bot,
                        u1,
                        f"{GAME_PREFIX} 💘 Bạn đã được Thần Tình Yêu ghép đôi với <b>#{p2.number} {html.escape(p2.name)}</b>! Hai bạn sống chết có nhau.",
                    )
                    _send_pm_safe(
                        context.bot,
                        u2,
                        f"{GAME_PREFIX} 💘 Bạn đã được Thần Tình Yêu ghép đôi với <b>#{p1.number} {html.escape(p1.name)}</b>! Hai bạn sống chết có nhau.",
                    )
                    query.answer("Đã ghép đôi thành công!")
                    query.message.edit_text(
                        f"{GAME_PREFIX} 💘 Đã ghép đôi <b>#{p1.number} {html.escape(p1.name)}</b> & <b>#{p2.number} {html.escape(p2.name)}</b>.",
                        parse_mode=ParseMode.HTML,
                    )
            elif act == "piper" and p.role == "pied_piper":
                if val not in game.piper_targets and len(game.piper_targets) < 2:
                    game.piper_targets.append(val)
                if len(game.piper_targets) < 2:
                    query.answer("Đã chọn người thứ 1 (có thể chọn thêm người thứ 2)!")
                else:
                    query.answer("Đã chọn đủ 2 người thôi miên!")
                    query.message.edit_text(f"{GAME_PREFIX} 🪈 Đã ghi nhận 2 mục tiêu thôi miên đêm nay.")
            elif act == "arson_douse" and p.role == "arsonist":
                game.arsonist_action = ("douse", val)
                t = game.players.get(val)
                query.answer("Đã tẩm xăng!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ⛽ Bạn đã tẩm xăng nhà <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "arson_burn" and p.role == "arsonist":
                game.arsonist_action = ("burn", None)
                query.answer("Đã kích hoạt châm lửa!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🔥 Bạn đã quyết định <b>CHÂM LỬA</b> đêm nay!",
                    parse_mode=ParseMode.HTML,
                )


# ==============================================================================
# XỬ LÝ TIN NHẮN TRONG NHÓM (KHÓA LỆNH, KHÓA MIỆNG, REPLY VOTE & ẨN TIN VOTE)
# ==============================================================================
def guard_commands_during_game(update: Update, context: CallbackContext):
    """Khóa lệnh của thành viên không phải Admin trong quá trình diễn ra ván Ma Sói."""
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not chat or not user or not msg or chat.type not in ("group", "supergroup") or user.is_bot:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat.id)
        if not game or game.phase in ("LOBBY", "ENDED"):
            return

    if is_user_admin(chat, user.id):
        return

    try:
        msg.delete()
    except Exception:
        pass

    context.bot.send_message(
        chat_id=chat.id,
        text=f"{GAME_PREFIX} 🔒 Đang trong ván Ma Sói, tạm khóa quyền sử dụng lệnh của thành viên!",
        skip_cleanup=True,
    )
    raise DispatcherHandlerStop


def handle_group_game_messages(update: Update, context: CallbackContext):
    """Xử lý khóa miệng và bỏ phiếu bằng Reply tin nhắn treo cổ (tự xóa tin nhắn vote để ẩn phiếu)."""
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not chat or not user or not msg or not msg.text or user.is_bot:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat.id)
        if not game or game.phase in ("LOBBY", "ENDED", "PAUSED"):
            return

        p = game.players.get(user.id)

        # 1. Xóa tin nhắn nếu người chết (không phải Admin) vẫn nhắn được hoặc bị Pháp Sư Câm khóa miệng
        if p and not p.alive:
            if not is_user_admin(chat, user.id):
                try:
                    msg.delete()
                except Exception:
                    pass
            return

        if p and p.alive and game.phase in ("DAY_DISCUSS", "DAY_VOTE") and p.silenced_day == game.day_count:
            try:
                msg.delete()
            except Exception:
                pass
            return

        # 2. Xử lý pha bỏ phiếu: Reply trực tiếp tin nhắn Bảng Bỏ Phiếu của bot
        if game.phase == "DAY_VOTE" and game.vote_board_msg_id:
            reply_msg = msg.reply_to_message
            if not reply_msg or reply_msg.message_id != game.vote_board_msg_id:
                return

            # Xóa ngay tin nhắn người chơi reply vào bảng treo cổ để ẩn phiếu bầu
            try:
                msg.delete()
            except Exception:
                pass

            raw_text = msg.text.strip().lstrip("#").strip()
            if not re.fullmatch(r"\d+", raw_text):
                return

            # Người ngoài không tham gia phá đám -> cảnh cáo (warn)
            if not p:
                if not is_user_admin(chat, user.id):
                    num_warns, _ = warns_sql.warn_user(
                        user.id, chat.id, "Đừng phá đám người khác chơi"
                    )
                    context.bot.send_message(
                        chat_id=chat.id,
                        text=(
                            f"{GAME_PREFIX} ⚠️ {mention_html(user.id, html.escape(user.first_name or str(user.id)))} "
                            f"nhận 1 cảnh cáo (<b>{num_warns}</b>): <i>Đừng phá đám người khác chơi</i>!"
                        ),
                        parse_mode=ParseMode.HTML,
                        skip_cleanup=True,
                    )
                return

            if not p.alive or user.id in game.day_votes:
                return

            target_num = int(raw_text)
            target_p = game.get_by_number(target_num)
            if target_p and target_p.alive:
                game.day_votes[user.id] = target_p.user_id
                p.actions_done += 1
                _refresh_vote_board(context.bot, game, force=True)
                _send_pm_safe(
                    context.bot,
                    user.id,
                    f"{GAME_PREFIX} 🗳 Đã ghi nhận phiếu bầu treo cổ <b>#{target_p.number} {html.escape(target_p.name)}</b>!",
                )


# ==============================================================================
# KHAI BÁO MODULE & HANDLERS (TỰ ĐỘNG HIỆN TRONG NÚT "Games" CỦA /help)
# ==============================================================================
__is_game__ = True
__mod_name__ = "Ma Sói"

__help__ = """
*Trò chơi Ma Sói (5 – 30 người chơi, 26 vai trò tự động chia cân bằng):*

*Lệnh dành cho Quản trị viên:*
 ❍ /masoi*:* Tạo phòng chờ ván Ma Sói mới (tự hủy sau 10 phút nếu dưới 5 người).
 ❍ /masoivip <phần thưởng>*:* Tạo ván Ma Sói VIP có phần thưởng riêng cho MVP phe thắng.
 ❍ /huymasoi*:* Hủy ván Ma Sói hoặc phòng chờ hiện tại.
 ❍ /tamdungvan*:* Tạm dừng hoặc tiếp tục ván Ma Sói đang diễn ra.

*Lệnh chung & Luật chơi:*
 ❍ /thamgiamasoi*:* Reply tin nhắn thông báo mở phòng của bot để tham gia ván (bổ sung song song với nút Tham gia).
 ❍ /luatmasoi*:* Xem tóm tắt luật chơi và chức năng 26 vai trò.
 • Người chơi cần nhắn `/start` với bot ở chat riêng trước khi tham gia.
 • Người chết sẽ bị ẩn vai trò, không tiết lộ nguyên nhân chết và bị khóa chat đến hết ván (Admin được nhắc giữ yên lặng).
 • Ban ngày: Thảo luận 45 giây, sau đó *Reply tin nhắn thông báo treo cổ của bot* kèm số thứ tự để bỏ phiếu (tin nhắn tự xóa để ẩn vote; không reply coi như skip).
 • Thưởng XP Tu Tiên: Phe thắng *+250 XP*, tất cả người tham gia *+100 XP*.
"""

MASOI_HANDLER = CommandHandler("masoi", masoi_command, filters=Filters.chat_type.groups, run_async=True)
MASOIVIP_HANDLER = CommandHandler("masoivip", masoivip_command, filters=Filters.chat_type.groups, run_async=True)
THAMGIAMASOI_HANDLER = CommandHandler("thamgiamasoi", thamgiamasoi_command, filters=Filters.chat_type.groups, run_async=True)
HUYMASOI_HANDLER = CommandHandler("huymasoi", huymasoi_command, filters=Filters.chat_type.groups, run_async=True)
TAMDUNG_HANDLER = CommandHandler("tamdungvan", tamdungvan_command, filters=Filters.chat_type.groups, run_async=True)
LUATMASOI_HANDLER = CommandHandler("luatmasoi", luatmasoi_command, run_async=True)
WW_CALLBACK_HANDLER = CallbackQueryHandler(werewolf_callback, pattern=r"^ww_", run_async=True)
WW_CMD_GUARD_HANDLER = MessageHandler(
    Filters.command & Filters.chat_type.groups, guard_commands_during_game, run_async=True
)
WW_GROUP_MSG_HANDLER = MessageHandler(
    Filters.text & ~Filters.command & Filters.chat_type.groups, handle_group_game_messages, run_async=True
)

dispatcher.add_handler(WW_CMD_GUARD_HANDLER, group=-2)
dispatcher.add_handler(MASOI_HANDLER)
dispatcher.add_handler(MASOIVIP_HANDLER)
dispatcher.add_handler(THAMGIAMASOI_HANDLER)
dispatcher.add_handler(HUYMASOI_HANDLER)
dispatcher.add_handler(TAMDUNG_HANDLER)
dispatcher.add_handler(LUATMASOI_HANDLER)
dispatcher.add_handler(WW_CALLBACK_HANDLER)
dispatcher.add_handler(WW_GROUP_MSG_HANDLER, group=1)
