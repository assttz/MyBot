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

from FallenRobot import BOT_USERNAME, LOGGER, OWNER_IDS, PRIMARY_OWNER_ID, dispatcher, is_bot_owner, updater
from FallenRobot.modules.helper_funcs.chat_status import is_user_admin

# ==============================================================================
# CẤU HÌNH THỜI GIAN, TIỀN TỐ & GIỚI HẠN HỆ THỐNG
# ==============================================================================
GAME_PREFIX = "[Ma Sói]"
MIN_PLAYERS = 5
MAX_PLAYERS = 30
LOBBY_TIMEOUT_SECONDS = 600      # 10 phút chờ mở phòng
PAUSE_TIMEOUT_SECONDS = 1800     # 30 phút tạm dừng tối đa trước khi tự hủy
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
# KHO 44 VAI TRÒ MA SÓI (26 VAI CŨ + 18 VAI MỚI)
# ==============================================================================
ROLES: Dict[str, dict] = {
    # --- PHE MA SÓI (11 VAI TRÒ) ---
    "werewolf": {
        "name": "Ma Sói Thường",
        "team": "wolf",
        "tier": "basic",
        "desc": "Mỗi đêm thức dậy cùng bầy, bỏ phiếu cắn chết 1 người chơi.",
    },
    "alpha_wolf": {
        "name": "Sói Trùm",
        "team": "wolf",
        "tier": "basic",
        "desc": "Thức dậy cùng bầy đi săn và bỏ phiếu cắn nạn nhân mỗi đêm.",
    },
    "wolf_cub": {
        "name": "Sói Con",
        "team": "wolf",
        "tier": "basic",
        "desc": "Đi săn cùng bầy. Nếu bạn chết, đêm ngay sau đó bầy Sói được cắn 2 người.",
    },
    "infectious_wolf": {
        "name": "Sói Nguyền",
        "team": "wolf",
        "tier": "intermediate",
        "desc": "Có 1 lần duy nhất cả ván biến nạn nhân bị Sói cắn đêm đó thành Ma Sói thay vì giết chết.",
    },
    "wolf_seer": {
        "name": "Sói Pháp Sư",
        "team": "wolf",
        "tier": "intermediate",
        "desc": "Mỗi đêm soi 1 người để biết họ có phải Tiên Tri / vai chức năng hay không.",
    },
    "lycan": {
        "name": "Sói Ẩn Mình (Sói Lai)",
        "team": "wolf",
        "tier": "intermediate",
        "desc": "Thuộc phe Sói nhưng khi bị Tiên Tri soi sẽ hiện kết quả là Phe Dân.",
    },
    "framer_wolf": {
        "name": "Sói Bậc Thầy Ngụy Trang",
        "team": "wolf",
        "tier": "intermediate",
        "desc": "Mỗi đêm chọn 1 người; nếu Tiên Tri soi người đó đêm nay, kết quả sẽ bị bẻ thành Phe Ma Sói.",
    },
    "kamikaze_wolf": {
        "name": "Sói Tử Đạo (Sói Cảm Tử)",
        "team": "wolf",
        "tier": "intermediate",
        "desc": "Nếu bị Dân Làng treo cổ vào ban ngày, bạn kéo theo 1 người chơi bất kỳ chết cùng mình.",
    },
    "parasite_wolf": {
        "name": "Sói Ký Sinh",
        "team": "wolf",
        "tier": "advanced",
        "desc": "Đêm 1 bám vào 1 vật chủ; mọi đòn tấn công nhắm vào bạn sẽ chuyển sang vật chủ cho đến khi vật chủ chết.",
    },
    "howler_wolf": {
        "name": "Sói Gầm Rú",
        "team": "wolf",
        "tier": "advanced",
        "desc": "Có 1 lần duy nhất hú vào ban đêm, vô hiệu hóa toàn bộ chức năng điều tra/soi của Phe Dân đêm đó.",
    },
    "janitor": {
        "name": "Kẻ Dọn Dẹp",
        "team": "wolf",
        "tier": "advanced",
        "desc": "Đồng phạm của Sói (không cắn). Có 2 lần/ván phi tang nạn nhân bị Sói cắn đêm đó, ẩn danh tính với cả làng và báo riêng vai trò cho phe Sói.",
    },

    # --- PHE DÂN LÀNG (23 VAI TRÒ) ---
    "villager": {
        "name": "Dân Làng",
        "team": "village",
        "tier": "basic",
        "desc": "Không có năng lực ban đêm; dùng lập luận và lá phiếu ban ngày để tìm Sói.",
    },
    "seer": {
        "name": "Tiên Tri",
        "team": "village",
        "tier": "basic",
        "desc": "Mỗi đêm soi 1 người để biết họ thuộc Phe Sói hay Phe Dân.",
    },
    "bodyguard": {
        "name": "Bảo Vệ",
        "team": "village",
        "tier": "basic",
        "desc": "Mỗi đêm bảo vệ 1 người khỏi đòn cắn của Sói (không bảo vệ cùng 1 người 2 đêm liên tiếp).",
    },
    "witch": {
        "name": "Phù Thủy",
        "team": "village",
        "tier": "basic",
        "desc": "Có 1 Bình Cứu (chặn đòn cắn đêm đó) và 1 Bình Độc (giết 1 người bất kỳ).",
    },
    "hunter": {
        "name": "Thợ Săn",
        "team": "village",
        "tier": "basic",
        "desc": "Khi chết, bạn được quyền kéo theo 1 người chơi khác chết cùng.",
    },
    "two_sisters": {
        "name": "Hai Chị Em",
        "team": "village",
        "tier": "intermediate",
        "desc": "Đêm đầu tiên nhận diện người chị/em còn lại chắc chắn thuộc phe Dân.",
    },
    "apprentice_seer": {
        "name": "Tiên Tri Tập Sự",
        "team": "village",
        "tier": "intermediate",
        "desc": "Ngủ suốt đêm cho đến khi Tiên Tri thật chết đi, bạn sẽ kế thừa năng lực soi.",
    },
    "elder": {
        "name": "Già Làng",
        "team": "village",
        "tier": "intermediate",
        "desc": "Có 2 mạng trước đòn cắn của Sói. Nếu bị Dân treo cổ hoặc Phù Thủy/Thợ Săn giết nhầm, cả phe Dân mất hết chức năng.",
    },
    "silence_mage": {
        "name": "Pháp Sư Câm",
        "team": "village",
        "tier": "intermediate",
        "desc": "Mỗi đêm khóa miệng 1 người; người đó bị mute trong nhóm suốt ngày hôm sau.",
    },
    "scapegoat": {
        "name": "Kẻ Thế Mạng",
        "team": "village",
        "tier": "intermediate",
        "desc": "Nếu bỏ phiếu ban ngày hòa phiếu, bạn tự động bị treo cổ thay cho tất cả mọi người.",
    },
    "little_girl": {
        "name": "Cô Bé Ngây Thơ",
        "team": "village",
        "tier": "intermediate",
        "desc": "Mỗi đêm có thể chọn hé mắt nhìn trộm để thấy 1 Ma Sói (nhưng có 30% rủi ro bị Sói phát hiện giết chết).",
    },
    "priest": {
        "name": "Mục Sư",
        "team": "village",
        "tier": "intermediate",
        "desc": "Có 1 lần duy nhất tạt nước thánh: nếu đúng Ma Sói sẽ giết Sói ngay lập tức, nếu sai bạn sẽ chết ngược.",
    },
    "troublemaker": {
        "name": "Cậu Bé Ngổ Ngáo",
        "team": "village",
        "tier": "intermediate",
        "desc": "Có 1 lần duy nhất kích hoạt hỗn loạn vào ban ngày để làng treo cổ 2 người cao phiếu nhất.",
    },
    "veteran": {
        "name": "Cựu Chiến Binh",
        "team": "village",
        "tier": "intermediate",
        "desc": "Có 3 lần bật Cảnh giác ban đêm; bất kỳ ai (Sói lẫn Dân) đến thăm nhà bạn đêm đó đều sẽ bị bắn chết.",
    },
    "messenger": {
        "name": "Người Truyền Tin (Cú Đêm)",
        "team": "village",
        "tier": "intermediate",
        "desc": "Mỗi đêm được gửi 1 tin nhắn ẩn danh ngắn qua bot tới 1 người chơi bất kỳ.",
    },
    "coroner": {
        "name": "Bác Sĩ Pháp Y",
        "team": "village",
        "tier": "intermediate",
        "desc": "Mỗi đêm khám nghiệm 1 người đã chết để biết chính xác họ bị giết bởi thế lực/vai trò nào.",
    },
    "agitator": {
        "name": "Kẻ Gây Rối",
        "team": "village",
        "tier": "intermediate",
        "desc": "Mỗi đêm chọn 1 người; người đó bắt buộc phải bỏ phiếu treo cổ ngày hôm sau, nếu không vote sẽ mất mạng.",
    },
    "crusader": {
        "name": "Người Bảo Hộ (Vệ Sĩ)",
        "team": "village",
        "tier": "intermediate",
        "desc": "Canh trước nhà 1 người; nếu Sói đến cắn người đó, bạn hy sinh thân mình và hạ gục ngược 1 con Sói.",
    },
    "three_brothers": {
        "name": "Ba Anh Em",
        "team": "village",
        "tier": "advanced",
        "desc": "Đêm đầu tiên nhận diện 2 người anh/em còn lại chắc chắn thuộc phe Dân.",
    },
    "blacksmith": {
        "name": "Kỹ Sư (Thợ Rèn)",
        "team": "village",
        "tier": "advanced",
        "desc": "Sở hữu 3 vật phẩm dùng 1 lần để phát cho người khác ban đêm: Kiếm (giết), Khiên (chặn cắn), Quả Cầu (soi).",
    },
    "judge": {
        "name": "Thẩm Phán",
        "team": "village",
        "tier": "advanced",
        "desc": "Có 1 lần duy nhất vào ban ngày kích hoạt phiên tòa đặc biệt — tự mình chỉ định treo cổ 1 người thay cho kết quả vote.",
    },
    "psychic": {
        "name": "Nhà Ngoại Cảm",
        "team": "village",
        "tier": "advanced",
        "desc": "Đêm lẻ nhận 3 cái tên (có ít nhất 1 phe Ác); đêm chẵn nhận 2 cái tên (có ít nhất 1 phe Thiện).",
    },
    "sleepwalker": {
        "name": "Kẻ Mộng Du",
        "team": "village",
        "tier": "advanced",
        "desc": "Thuộc phe Dân nhưng mỗi đêm tự động đi lang thang ngẫu nhiên sang nhà người khác (dễ dính bẫy đêm).",
    },

    # --- PHE THỨ 3 / ĐỘC LẬP (10 VAI TRÒ) ---
    "cupid": {
        "name": "Thần Tình Yêu",
        "team": "village",
        "tier": "basic",
        "desc": "Đêm đầu tiên ghép đôi 2 người sống chết có nhau. Nếu ghép 1 Sói + 1 Dân, họ thành Phe Cặp Đôi độc lập.",
    },
    "tanner": {
        "name": "Kẻ Chán Đời",
        "team": "tanner",
        "tier": "basic",
        "desc": "Thắng ngay lập tức nếu lừa được Dân Làng treo cổ mình vào ban ngày.",
    },
    "pied_piper": {
        "name": "Kẻ Thổi Sáo",
        "team": "piper",
        "tier": "intermediate",
        "desc": "Mỗi đêm thôi miên 2 người. Thắng ngay khi toàn bộ người chơi còn sống đều bị thôi miên.",
    },
    "amnesiac": {
        "name": "Kẻ Đánh Cắp Danh Tính",
        "team": "amnesiac",
        "tier": "intermediate",
        "desc": "Ban đêm chọn 1 người đã chết trong nghĩa địa để kế thừa vai trò và gia nhập phe của người đó.",
    },
    "white_wolf": {
        "name": "Sói Trắng",
        "team": "white_wolf",
        "tier": "advanced",
        "desc": "Đi săn cùng bầy Sói, nhưng vào đêm lẻ có thể giết thêm 1 con Sói khác. Thắng khi sống sót duy nhất.",
    },
    "arsonist": {
        "name": "Kẻ Phóng Hỏa",
        "team": "arsonist",
        "tier": "advanced",
        "desc": "Mỗi đêm tẩm xăng 1 người hoặc châm lửa đốt chết toàn bộ người đã tẩm xăng. Thắng khi sống sót cuối cùng.",
    },
    "thief": {
        "name": "Kẻ Trộm",
        "team": "village",
        "tier": "advanced",
        "desc": "Đêm đầu tiên được xem 2 lá bài dư và chọn đổi lấy 1 lá để nhập vai đó suốt ván.",
    },
    "plaguebearer": {
        "name": "Kẻ Dịch Bệnh",
        "team": "plague",
        "tier": "advanced",
        "desc": "Lây bệnh cho người khác mỗi đêm. Khi toàn bộ người sống đều nhiễm bệnh, bạn tiến hóa thành Thần Chết!",
    },
    "pestilence": {
        "name": "Thần Chết (Hóa Thân Dịch Bệnh)",
        "team": "plague",
        "tier": "advanced",
        "desc": "Miễn nhiễm mọi đòn tấn công ban đêm, giết bất kỳ ai đến thăm và mỗi đêm đồ sát 1 người. Thắng khi sống sót cuối cùng.",
    },
    "kidnapper": {
        "name": "Kẻ Bắt Cóc",
        "team": "kidnapper",
        "tier": "advanced",
        "desc": "Mỗi đêm giam giữ 1 người (vô hiệu hóa chức năng & khóa miệng buổi sáng). Thắng khi sống sót cuối cùng hoặc bắt cóc đủ 3 người.",
    },
    "lone_wolf": {
        "name": "Người Sói Cô Độc",
        "team": "lone_wolf",
        "tier": "advanced",
        "desc": "Đi săn cùng bầy Sói nhưng chỉ thắng khi sống sót cuối cùng mà không còn con Sói đồng minh nào khác.",
    },
}

WOLF_PACK_ROLES = {
    "werewolf",
    "alpha_wolf",
    "infectious_wolf",
    "wolf_cub",
    "wolf_seer",
    "lycan",
    "framer_wolf",
    "kamikaze_wolf",
    "parasite_wolf",
    "howler_wolf",
    "janitor",
    "white_wolf",
    "lone_wolf",
}

VILLAGE_INVESTIGATE_ROLES = {"seer", "psychic", "coroner"}
VILLAGE_PROTECT_ROLES = {"bodyguard", "witch", "crusader", "veteran"}

DEATH_CAUSE_LABELS = {
    "wolf": "Bị bầy Ma Sói cắn xé",
    "poison": "Bị đầu độc bởi Bình Độc của Phù Thủy",
    "white_wolf": "Bị Sói Trắng thanh trừng trong đêm",
    "priest": "Bị Nước Thánh của Mục Sư thiêu rụi",
    "priest_backfire": "Chết ngược do tạt nhầm Nước Thánh lên người vô tội",
    "peek_caught": "Bị bầy Sói phát hiện khi nhìn trộm",
    "burn": "Bị Kẻ Phóng Hỏa châm lửa thiêu rụi",
    "veteran": "Bị Cựu Chiến Binh bắn hạ khi đột nhập ban đêm",
    "crusader": "Bị Vệ Sĩ (Người Bảo Hộ) chém hạ khi tấn công mục tiêu",
    "blacksmith_sword": "Bị kết liễu bởi Thanh Kiếm của Kỹ Sư",
    "pestilence": "Bị Thần Chết đoạt mạng trong đêm",
    "lynch": "Bị Dân Làng treo cổ trên giá treo cổ",
    "judge": "Bị Thẩm Phán tuyên án tử hình",
    "hunter": "Bị Thợ Săn bắn kéo theo trước lúc lâm chung",
    "kamikaze": "Bị Sói Cảm Tử kéo theo khi bị treo cổ",
    "agitator_fail": "Mất mạng do không chịu bỏ phiếu theo lời kích động của Kẻ Gây Rối",
    "lover": "Chết theo người tình do lời nguyền của Thần Tình Yêu",
}


# ==============================================================================
# CƠ CHẾ CHIA 3 DECK (SƠ CẤP / TRUNG CẤP / CAO CẤP) & PHÂN CHIA CÂN BẰNG
# ==============================================================================
def get_deck_tier_info(num_players: int) -> Tuple[str, str]:
    """Xác định tên Deck dựa trên số lượng người tham gia."""
    if num_players <= 8:
        return "basic", "Deck Sơ Cấp (5–8 người)"
    elif num_players <= 14:
        return "intermediate", "Deck Trung Cấp (9–14 người)"
    return "advanced", "Deck Cao Cấp (15–30 người)"


def build_role_deck(num_players: int) -> Tuple[List[str], List[str], str]:
    """
    Phân chia vai trò theo 3 tầng Deck dựa trên số lượng người chơi:
    - Deck Sơ Cấp (5-8 người): Các vai trò cơ bản, phổ thông.
    - Deck Trung Cấp (9-14 người): Bổ sung nhóm vai trò chiến thuật tầm trung (> 1/2 tổng số vai trò hiện có).
    - Deck Cao Cấp (15-30 người): Toàn bộ 44 vai trò hiện có.
    """
    n = max(MIN_PLAYERS, min(MAX_PLAYERS, num_players))
    tier_code, tier_label = get_deck_tier_info(n)

    if n <= 6:
        wolf_count = 1
    elif n <= 9:
        wolf_count = 2
    elif n <= 13:
        wolf_count = 3
    elif n <= 17:
        wolf_count = 4
    elif n <= 22:
        wolf_count = 5
    elif n <= 26:
        wolf_count = 6
    else:
        wolf_count = 7

    deck: List[str] = []

    if tier_code == "basic":
        allowed_wolves = ["alpha_wolf", "werewolf", "wolf_cub"]
        allowed_village = ["seer", "bodyguard", "witch", "hunter", "villager"]
        allowed_third = ["tanner", "cupid"]
    elif tier_code == "intermediate":
        allowed_wolves = [
            "alpha_wolf",
            "werewolf",
            "wolf_cub",
            "infectious_wolf",
            "wolf_seer",
            "lycan",
            "framer_wolf",
            "kamikaze_wolf",
        ]
        allowed_village = [
            "seer",
            "bodyguard",
            "witch",
            "hunter",
            "elder",
            "silence_mage",
            "apprentice_seer",
            "priest",
            "troublemaker",
            "scapegoat",
            "little_girl",
            "veteran",
            "messenger",
            "coroner",
            "agitator",
            "crusader",
        ]
        allowed_third = ["tanner", "cupid", "pied_piper", "amnesiac"]
    else:
        allowed_wolves = [
            r for r, info in ROLES.items()
            if r in WOLF_PACK_ROLES and r not in ("werewolf", "lone_wolf")
        ]
        allowed_village = [
            r for r, info in ROLES.items()
            if info["team"] == "village" and r not in ("villager", "two_sisters", "three_brothers", "cupid", "thief")
        ]
        allowed_third = [
            "tanner",
            "cupid",
            "pied_piper",
            "amnesiac",
            "arsonist",
            "thief",
            "plaguebearer",
            "kidnapper",
            "lone_wolf",
        ]

    chosen_wolves: List[str] = ["alpha_wolf"] if wolf_count >= 2 else []
    special_wolf_candidates = [w for w in allowed_wolves if w not in ("alpha_wolf", "werewolf")]
    random.shuffle(special_wolf_candidates)

    max_special_wolves = max(0, wolf_count - (1 if wolf_count >= 3 else 0))
    for w_role in special_wolf_candidates[:max_special_wolves]:
        if len(chosen_wolves) < wolf_count:
            chosen_wolves.append(w_role)
    while len(chosen_wolves) < wolf_count:
        chosen_wolves.append("werewolf")

    deck.extend(chosen_wolves)

    max_third = 0 if n < 7 else (1 if n <= 10 else (2 if n <= 16 else (3 if n <= 23 else 4)))
    third_pool = list(allowed_third)
    random.shuffle(third_pool)
    for t_role in third_pool[:max_third]:
        if len(deck) < n - 2:
            deck.append(t_role)

    if tier_code == "basic":
        core_village = ["seer", "bodyguard"]
        if n >= 6:
            core_village.append("witch")
        if n >= 7:
            core_village.append("hunter")
        for v_role in core_village:
            if len(deck) < n:
                deck.append(v_role)
    else:
        inv_choice = random.choice([r for r in allowed_village if r in VILLAGE_INVESTIGATE_ROLES])
        prot_choice = random.choice([r for r in allowed_village if r in VILLAGE_PROTECT_ROLES])
        for v_role in (inv_choice, prot_choice):
            if len(deck) < n:
                deck.append(v_role)

        if tier_code in ("intermediate", "advanced") and n >= 11 and random.random() < 0.45 and len(deck) + 2 <= n - 2:
            deck.extend(["two_sisters", "two_sisters"])
        if tier_code == "advanced" and n >= 16 and random.random() < 0.45 and len(deck) + 3 <= n - 2:
            deck.extend(["three_brothers", "three_brothers", "three_brothers"])

        min_plain_villagers = max(1, n // 6)
        remaining_village_pool = [r for r in allowed_village if r not in deck and r != "villager"]
        random.shuffle(remaining_village_pool)
        for v_role in remaining_village_pool:
            if len(deck) >= n - min_plain_villagers:
                break
            deck.append(v_role)

    while len(deck) < n:
        deck.append("villager")

    deck = deck[:n]
    random.shuffle(deck)

    extra_cards: List[str] = []
    if "thief" in deck:
        extra_pool = ["villager", "werewolf", "hunter", "bodyguard", "priest", "tanner", "veteran", "coroner"]
        extra_cards = random.sample(extra_pool, 2)

    return deck, extra_cards, tier_label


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
        self.plague_infected: bool = False
        self.silenced_day: int = 0
        self.kidnapped_day: int = 0
        self.must_vote_day: int = 0
        self.lover_id: Optional[int] = None
        self.parasite_host_id: Optional[int] = None
        self.hunter_target: Optional[int] = None
        self.death_cause: str = "unknown"
        self.janitor_cleaned: bool = False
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
        self.paused_at_ts: float = 0.0
        self.phase_end_ts: float = 0.0
        self.day_count: int = 0
        self.deck_tier_label: str = ""
        self.lobby_msg_id: Optional[int] = None

        self.players: Dict[int, PlayerState] = {}
        self.player_order: List[int] = []
        self.muted_dead_users: Set[int] = set()
        self.temp_muted_users: Set[int] = set()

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

        # Tài nguyên cho các vai trò mở rộng
        self.howler_used: bool = False
        self.janitor_uses_left: int = 2
        self.veteran_alerts_left: int = 3
        self.blacksmith_items_left: Set[str] = {"sword", "shield", "crystal"}
        self.judge_used: bool = False
        self.kidnap_count: int = 0

        # Dữ liệu hành động của Đêm hiện tại
        self.night_pending_actors: set = set()
        self.night_visits: Dict[int, List[int]] = {}
        self.wolf_votes: Dict[int, int] = {}
        self.wolf_infect_choice: bool = False
        self.guard_target: Optional[int] = None
        self.crusader_target: Optional[int] = None
        self.seer_target: Optional[int] = None
        self.wolf_seer_target: Optional[int] = None
        self.framer_target: Optional[int] = None
        self.howler_active_night: bool = False
        self.janitor_active_night: bool = False
        self.witch_heal_choice: bool = False
        self.witch_poison_target: Optional[int] = None
        self.silence_target: Optional[int] = None
        self.priest_target: Optional[int] = None
        self.white_wolf_target: Optional[int] = None
        self.piper_targets: List[int] = []
        self.arsonist_action: Optional[Tuple[str, Optional[int]]] = None
        self.little_girl_peek: bool = False
        self.cupid_picks: List[int] = []

        self.veteran_alert_night: bool = False
        self.blacksmith_action: Optional[Tuple[str, int]] = None
        self.coroner_target: Optional[int] = None
        self.agitator_target: Optional[int] = None
        self.plague_target: Optional[int] = None
        self.pestilence_target: Optional[int] = None
        self.kidnapper_target: Optional[int] = None
        self.amnesiac_target: Optional[int] = None
        self.messenger_target: Optional[int] = None
        self.pending_messenger_pm_users: Set[int] = set()

        # Dữ liệu bỏ phiếu Ban Ngày (qua PM nút bấm, ẩn danh hoàn toàn, không thể đổi vote)
        self.day_votes: Dict[int, int] = {}
        self.judge_forced_target: Optional[int] = None

    def alive_players(self) -> List[PlayerState]:
        return [self.players[uid] for uid in self.player_order if self.players[uid].alive]

    def dead_players(self) -> List[PlayerState]:
        return [self.players[uid] for uid in self.player_order if not self.players[uid].alive]

    def get_by_number(self, num: int) -> Optional[PlayerState]:
        if 1 <= num <= len(self.player_order):
            return self.players[self.player_order[num - 1]]
        return None

    def record_visit(self, visitor_uid: int, target_uid: int):
        if visitor_uid == target_uid:
            return
        self.night_visits.setdefault(target_uid, []).append(visitor_uid)

    def clear_night_actions(self):
        self.night_pending_actors.clear()
        self.night_visits.clear()
        self.wolf_votes.clear()
        self.wolf_infect_choice = False
        self.guard_target = None
        self.crusader_target = None
        self.seer_target = None
        self.wolf_seer_target = None
        self.framer_target = None
        self.howler_active_night = False
        self.janitor_active_night = False
        self.witch_heal_choice = False
        self.witch_poison_target = None
        self.silence_target = None
        self.priest_target = None
        self.white_wolf_target = None
        self.piper_targets.clear()
        self.arsonist_action = None
        self.little_girl_peek = False
        self.cupid_picks.clear()
        self.veteran_alert_night = False
        self.blacksmith_action = None
        self.coroner_target = None
        self.agitator_target = None
        self.plague_target = None
        self.pestilence_target = None
        self.kidnapper_target = None
        self.amnesiac_target = None
        self.messenger_target = None
        self.pending_messenger_pm_users.clear()


GAMES_LOCK = threading.RLock()
ACTIVE_GAMES: Dict[int, WerewolfGame] = {}
PM_MESSENGER_CHAT_MAP: Dict[int, int] = {}


# ==============================================================================
# TIỆN ÍCH HỖ TRỢ (MUTE/UNMUTE ƯU TIÊN CAO NHẤT, RAM CHECK, XP, TAG ẨN)
# ==============================================================================
def _is_admin_safe(chat, user_id: int) -> bool:
    """Kiểm tra Admin/Creator trực tiếp (tránh miss khi ADMIN_CACHE chưa nạp)."""
    if is_bot_owner(user_id):
        return True
    if user_id == 1087968824:
        return True
    try:
        member = chat.get_member(user_id)
        if member and member.status in ("administrator", "creator"):
            return True
    except Exception:
        pass
    return is_user_admin(chat, user_id)


def _is_role_active(
    game: WerewolfGame, role_name: str, kidnapped_uid: Optional[int]
) -> Optional[PlayerState]:
    """Trả về người giữ vai trò nếu họ còn sống và KHÔNG bị Kẻ Bắt Cóc giam giữ đêm nay."""
    return next(
        (p for p in game.alive_players() if p.role == role_name and p.user_id != kidnapped_uid),
        None,
    )


def _cleanup_messenger_map(chat_id: int):
    """Dọn dẹp trạng thái chờ thư ẩn danh của Cú Đêm khi ván kết thúc/hủy."""
    stale_users = [uid for uid, cid in PM_MESSENGER_CHAT_MAP.items() if cid == chat_id]
    for uid in stale_users:
        PM_MESSENGER_CHAT_MAP.pop(uid, None)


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


def _notify_group_admins_pm(bot, chat_id: int, text: str):
    """Gửi thông báo PM tới tất cả Admin của nhóm và OWNER_ID."""
    notified: Set[int] = set()
    try:
        admins = bot.get_chat_administrators(chat_id)
        for adm in admins:
            if adm.user and not adm.user.is_bot:
                notified.add(adm.user.id)
    except Exception:
        pass

    for oid in OWNER_IDS:
        notified.add(int(oid))

    for admin_uid in notified:
        _send_pm_safe(bot, admin_uid, text)


def _get_restore_permissions(bot, chat_id: int) -> ChatPermissions:
    try:
        chat_obj = bot.get_chat(chat_id)
        if chat_obj and chat_obj.permissions:
            return chat_obj.permissions
    except Exception:
        pass
    return UNMUTE_FALLBACK_PERMS


def _apply_role_chat_lock(
    bot,
    game: WerewolfGame,
    user_id: int,
    is_permanent_death: bool = False,
):
    """Khóa chat người chơi trong nhóm với mức ưu tiên cao nhất (tác động lên cả Admin, Owner, Creator)."""
    if is_permanent_death:
        game.muted_dead_users.add(user_id)
    else:
        game.temp_muted_users.add(user_id)

    try:
        bot.restrict_chat_member(
            chat_id=game.chat_id,
            user_id=user_id,
            permissions=MUTE_PERMS,
        )
    except Exception as exc:
        LOGGER.debug(
            f"[Ma Sói] Telegram hạn chế restrict_chat_member với {user_id} (Creator/Admin), đã bật chặn xóa tin ưu tiên cao nhất: {exc}"
        )


def _release_temp_role_locks(bot, game: WerewolfGame):
    """Mở lại quyền nhắn tin cho các người chơi bị khóa miệng tạm thời ban ngày (Pháp Sư Câm / Kẻ Bắt Cóc)."""
    if not game.temp_muted_users:
        return
    restore_perms = _get_restore_permissions(bot, game.chat_id)
    for uid in list(game.temp_muted_users):
        if uid in game.muted_dead_users:
            continue
        try:
            bot.restrict_chat_member(
                chat_id=game.chat_id,
                user_id=uid,
                permissions=restore_perms,
            )
        except Exception:
            pass
    game.temp_muted_users.clear()


def _mute_dead_player(bot, game: WerewolfGame, player: PlayerState):
    """Khóa chat người chơi đã chết đến hết ván (áp dụng cho cả Admin, Owner và Creator)."""
    _apply_role_chat_lock(bot, game, player.user_id, is_permanent_death=True)


def _remute_players_on_resume(bot, game: WerewolfGame):
    """Khóa lại chat các người chơi đã chết và người đang bị hiệu ứng khóa miệng khi tiếp tục ván."""
    for p in game.dead_players():
        _apply_role_chat_lock(bot, game, p.user_id, is_permanent_death=True)

    if game.phase in ("DAY_DISCUSS", "DAY_VOTE"):
        for p in game.alive_players():
            if p.silenced_day == game.day_count:
                _apply_role_chat_lock(bot, game, p.user_id, is_permanent_death=False)
            elif p.kidnapped_day == game.day_count and game.phase == "DAY_DISCUSS":
                _apply_role_chat_lock(bot, game, p.user_id, is_permanent_death=False)


def _unmute_all_locked_players(bot, game: WerewolfGame):
    """Mở lại quyền nhắn tin cho toàn bộ người chơi bị mute khi ván kết thúc, tạm dừng hoặc bị hủy."""
    all_locked = game.muted_dead_users | game.temp_muted_users
    if not all_locked:
        return

    restore_perms = _get_restore_permissions(bot, game.chat_id)
    for uid in list(all_locked):
        try:
            bot.restrict_chat_member(
                chat_id=game.chat_id,
                user_id=uid,
                permissions=restore_perms,
            )
        except Exception:
            pass
    game.muted_dead_users.clear()
    game.temp_muted_users.clear()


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
    current_count = len(game.player_order)
    _, preview_tier = get_deck_tier_info(max(MIN_PLAYERS, current_count))

    players_lines = []
    for idx, uid in enumerate(game.player_order, start=1):
        p = game.players[uid]
        players_lines.append(f"  {idx}. {mention_html(p.user_id, html.escape(p.name))}")
    players_str = "\n".join(players_lines) if players_lines else "  <i>Chưa có ai tham gia...</i>"

    return (
        f"{title}{vip_line}\n"
        f"• Số người chơi: <b>{current_count}/{MAX_PLAYERS}</b> (Tối thiểu {MIN_PLAYERS})\n"
        f"• Bộ bài dự kiến: <b>{preview_tier}</b>\n"
        f"• Danh sách tham gia:\n{players_str}\n\n"
        f"💡 <i>Bấm nút <b>Tham gia</b> bên dưới hoặc gõ <code>/thamgiamasoi</code> trong nhóm để vào phòng (dùng <code>/roimasoi</code> nếu muốn thoát).</i>\n"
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


def _build_pm_vote_keyboard(chat_id: int, candidates: List[PlayerState]) -> InlineKeyboardMarkup:
    """Tạo bàn phím nút bấm tên người chơi để bỏ phiếu ẩn danh trong PM (không hiện số vote)."""
    btns = [
        InlineKeyboardButton(
            text=f"#{p.number} {p.name[:20]}",
            callback_data=f"ww_vote({chat_id},{p.user_id})",
        )
        for p in candidates
    ]
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]
    rows.append([InlineKeyboardButton("🏳 Bỏ phiếu trắng (Skip)", callback_data=f"ww_vote({chat_id},0)")])
    return InlineKeyboardMarkup(rows)


# ==============================================================================
# LỆNH QUẢN TRỊ, THAM GIA, RỜI PHÒNG & TRA CỨU LUẬT
# ==============================================================================
def thamgiamasoi_command(update: Update, context: CallbackContext):
    """Tham gia phòng chờ Ma Sói trực tiếp trong nhóm mà không cần reply tin nhắn của bot."""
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


def roimasoi_command(update: Update, context: CallbackContext):
    """Thoát khỏi phòng chờ Ma Sói hiện tại (/roimasoi)."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or not message or user.is_bot:
        return

    if chat.type not in ("group", "supergroup"):
        message.reply_text(
            f"{GAME_PREFIX} Lệnh /roimasoi chỉ sử dụng được trong nhóm chat!",
            skip_cleanup=True,
        )
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat.id)
        if not game or game.phase != "LOBBY":
            message.reply_text(
                f"{GAME_PREFIX} Hiện không có phòng chờ Ma Sói nào đang mở để rời khỏi!",
                skip_cleanup=True,
            )
            return

        if user.id not in game.players:
            message.reply_text(
                f"{GAME_PREFIX} Bạn hiện không có mặt trong phòng chờ Ma Sói này!",
                skip_cleanup=True,
            )
            return

        game.players.pop(user.id, None)
        game.player_order.remove(user.id)
        for idx, uid in enumerate(game.player_order, start=1):
            game.players[uid].number = idx
        _update_lobby_message(context.bot, game)

    display_name = user.full_name or user.first_name or str(user.id)
    message.reply_text(
        f"{GAME_PREFIX} 🚪 {mention_html(user.id, html.escape(display_name))} đã rời khỏi phòng chờ Ma Sói.",
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )


def luatmasoi_command(update: Update, context: CallbackContext):
    """Hiển thị tóm tắt luật chơi, cơ chế 3 Deck & 44 vai trò Ma Sói."""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or not message:
        return

    rules_text = (
        f"{GAME_PREFIX} 🐺 <b>LUẬT CHƠI, 3 TẦNG DECK & 44 VAI TRÒ MA SÓI</b>\n\n"
        f"📌 <b>1. Quy tắc & Phân tầng Deck tự động:</b>\n"
        f"• <b>Tham gia / Rời phòng:</b> Bấm nút trên bảng phòng chờ hoặc gõ <code>/thamgiamasoi</code> / <code>/roimasoi</code>.\n"
        f"• <b>Bỏ phiếu ban ngày:</b> Bấm nút chọn tên người chơi trong <b>tin nhắn riêng (PM) với bot</b> — ẩn số vote, ẩn danh người vote và <b>không thể đổi phiếu</b>.\n"
        f"• <b>Hòa phiếu ban đêm (Ma Sói):</b> Nếu nhiều mục tiêu có cùng số phiếu cắn cao nhất, bầy Sói sẽ chọn ngẫu nhiên 1 trong số các mục tiêu hòa phiếu.\n"
        f"• <b>Hiệu lực vai trò tối cao:</b> Mọi hiệu ứng khóa miệng, giam giữ, tử vong đều áp dụng cho tất cả người chơi (bao gồm cả Admin, Owner và Creator nhóm).\n"
        f"• <b>Deck Sơ Cấp (5–8 người):</b> Ma Sói, Sói Trùm, Sói Con, Tiên Tri, Bảo Vệ, Phù Thủy, Thợ Săn, Dân Làng, Kẻ Chán Đời, Thần Tình Yêu.\n"
        f"• <b>Deck Trung Cấp (9–14 người):</b> Bổ sung Sói Nguyền, Sói Pháp Sư, Sói Lai, Sói Ngụy Trang, Sói Cảm Tử, Già Làng, Pháp Sư Câm, Tiên Tri Tập Sự, Mục Sư, Cậu Bé Ngổ Ngáo, Kẻ Thế Mạng, Cô Bé Ngây Thơ, Hai Chị Em, Cựu Chiến Binh, Cú Đêm, Pháp Y, Kẻ Gây Rối, Vệ Sĩ, Kẻ Thổi Sáo, Kẻ Đánh Cắp Danh Tính.\n"
        f"• <b>Deck Cao Cấp (15–30 người):</b> Mở khóa toàn bộ <b>44 vai trò</b> (thêm Sói Ký Sinh, Sói Gầm Rú, Kẻ Dọn Dẹp, Sói Trắng, Ba Anh Em, Kỹ Sư, Thẩm Phán, Nhà Ngoại Cảm, Kẻ Mộng Du, Kẻ Phóng Hỏa, Kẻ Trộm, Kẻ Dịch Bệnh ➔ Thần Chết, Kẻ Bắt Cóc, Sói Cô Độc).\n\n"
        f"🩸 <b>2. Phe Ma Sói (11 vai trò):</b>\n"
        f"• <b>Ma Sói Thường / Sói Trùm / Sói Con:</b> Cắn 1 người/đêm (hòa phiếu chọn ngẫu nhiên); Sói Con chết giúp bầy cắn 2 người đêm sau.\n"
        f"• <b>Sói Nguyền / Sói Pháp Sư / Sói Lai:</b> Biến nạn nhân thành Sói (1 lần); soi chức năng; Tiên Tri soi ra Dân.\n"
        f"• <b>Sói Ngụy Trang / Sói Cảm Tử:</b> Bẻ kết quả soi thành Sói; kéo theo 1 người chết cùng nếu bị treo cổ.\n"
        f"• <b>Sói Ký Sinh / Sói Gầm Rú / Kẻ Dọn Dẹp:</b> Chuyển sát thương sang vật chủ; hú khóa soi Phe Dân (1 lần); phi tang giấu xác & vai trò nạn nhân (2 lần).\n\n"
        f"🏡 <b>3. Phe Dân Làng (23 vai trò):</b>\n"
        f"• <b>Tiên Tri / Tập Sự / Bảo Vệ / Phù Thủy / Thợ Săn:</b> Soi phe; chặn cắn; Bình Cứu + Bình Độc; ngắm & kéo theo 1 người khi chết.\n"
        f"• <b>Già Làng / Pháp Sư Câm / Mục Sư / Ngổ Ngáo / Thế Mạng / Cô Bé Ngây Thơ / Hai Chị Em / Ba Anh Em:</b> 2 mạng; khóa chat trong nhóm; tạt nước thánh; treo 2 người; chịu tội thay; nhìn trộm Sói; nhận diện anh chị em.\n"
        f"• <b>Cựu Chiến Binh / Cú Đêm / Pháp Y / Kẻ Gây Rối / Vệ Sĩ:</b> Cảnh giác bắn kẻ ghé thăm (3 lần); nhắn tin ẩn danh; khám nghiệm xác; ép bỏ phiếu; hy sinh giết ngược Sói.\n"
        f"• <b>Kỹ Sư / Thẩm Phán / Nhà Ngoại Cảm / Kẻ Mộng Du:</b> Phát Kiếm/Khiên/Quả Cầu; tự tuyên án treo cổ (1 lần); nhận danh sách nghi phạm; đi lang thang ban đêm.\n\n"
        f"🎭 <b>4. Phe Thứ 3 / Độc Lập (10 vai trò):</b>\n"
        f"• <b>Thần Tình Yêu / Kẻ Chán Đời / Kẻ Thổi Sáo / Kẻ Trộm:</b> Ghép đôi; thắng khi bị treo cổ; thôi miên toàn làng; đổi bài dư.\n"
        f"• <b>Sói Trắng / Kẻ Phóng Hỏa / Sói Cô Độc:</b> Thắng khi sống sót cuối cùng (Sói Trắng giết Sói đêm lẻ; Phóng Hỏa tẩm xăng & đốt).\n"
        f"• <b>Kẻ Dịch Bệnh ➔ Thần Chết:</b> Lây bệnh toàn làng để tiến hóa thành Thần Chết bất tử ban đêm.\n"
        f"• <b>Kẻ Bắt Cóc / Kẻ Đánh Cắp Danh Tính:</b> Giam giữ & thắng khi bắt đủ 3 người hoặc sống cuối; cướp vai trò từ nghĩa địa."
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

    if not _is_admin_safe(chat, user.id):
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
    if not _is_admin_safe(chat, user.id):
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
    if not _is_admin_safe(chat, user.id):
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
    _cleanup_messenger_map(chat.id)
    _unmute_all_locked_players(context.bot, game)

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


def _pause_timeout_job(context: CallbackContext):
    """Tự động hủy ván Ma Sói nếu đã tạm dừng quá 30 phút và thông báo cho nhóm + PM Admins."""
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "PAUSED":
            return
        ACTIVE_GAMES.pop(chat_id, None)
        chat_title = game.chat_title

    _cancel_game_jobs(chat_id)
    _cleanup_messenger_map(chat_id)
    _unmute_all_locked_players(context.bot, game)

    try:
        context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"{GAME_PREFIX} ⏰ <b>VÁN MA SÓI ĐÃ TỰ ĐỘNG HỦY</b>\n"
                f"Ván đấu đã tạm dừng quá <b>30 phút</b> mà không được tiếp tục. "
                f"Bot đã dọn dẹp dữ liệu ván và giữ trạng thái hoạt động bình thường."
            ),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
    except Exception:
        pass

    _notify_group_admins_pm(
        context.bot,
        chat_id,
        f"{GAME_PREFIX} ⏰ <b>Thông báo tự động hủy ván Ma Sói</b>\n"
        f"• Nhóm: <b>{html.escape(chat_title)}</b> (<code>{chat_id}</code>)\n"
        f"• Lý do: Ván đấu đã bị tạm dừng quá <b>30 phút</b> nên hệ thống tự động hủy.",
    )


def _resume_paused_game(bot, game: WerewolfGame):
    """Khôi phục ván Ma Sói từ trạng thái PAUSED."""
    chat_id = game.chat_id
    resume_phase = game.paused_from_phase or "DAY_DISCUSS"
    game.phase = resume_phase
    game.paused_from_phase = None
    game.paused_at_ts = 0.0
    _cancel_game_jobs(chat_id)
    _remute_players_on_resume(bot, game)

    bot.send_message(
        chat_id=chat_id,
        text=(
            f"{GAME_PREFIX} ▶️ <b>Ván Ma Sói đã được tiếp tục!</b>\n"
            f"🔒 <i>Đã khôi phục trạng thái khóa chat người chơi chết / bị khống chế và khóa lệnh thường trong nhóm.</i>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )
    if resume_phase == "NIGHT":
        game.phase_end_ts = time.time() + NIGHT_DURATION_SECONDS
        _schedule_job(
            chat_id,
            "night_remind",
            max(5.0, NIGHT_DURATION_SECONDS - REMINDER_BEFORE_END_SEC),
            _night_reminder_job,
        )
        _schedule_job(chat_id, "resolve_night", NIGHT_DURATION_SECONDS, _resolve_night_job)
    elif resume_phase == "DAY_DISCUSS":
        game.phase_end_ts = time.time() + DISCUSS_DURATION_SECONDS
        _schedule_job(chat_id, "start_vote", DISCUSS_DURATION_SECONDS, _start_vote_phase_job)
    elif resume_phase == "DAY_VOTE":
        game.phase_end_ts = time.time() + VOTE_DURATION_SECONDS
        _schedule_job(
            chat_id,
            "vote_remind",
            max(5.0, VOTE_DURATION_SECONDS - REMINDER_BEFORE_END_SEC),
            _vote_reminder_job,
        )
        _schedule_job(chat_id, "resolve_vote", VOTE_DURATION_SECONDS, _resolve_vote_job)


def tieptucvan_command(update: Update, context: CallbackContext):
    """Tiếp tục ván Ma Sói đang tạm dừng (/tieptucvan hoặc /tieptucmasoi)."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type not in ("group", "supergroup"):
        return
    if not _is_admin_safe(chat, user.id):
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat.id)
        if not game or game.phase == "LOBBY":
            message.reply_text(
                f"{GAME_PREFIX} Hiện không có ván Ma Sói nào trong nhóm.",
                skip_cleanup=True,
            )
            return

        if game.phase != "PAUSED":
            message.reply_text(
                f"{GAME_PREFIX} Ván Ma Sói hiện vẫn đang diễn ra bình thường, không ở trạng thái tạm dừng!",
                skip_cleanup=True,
            )
            return

        _resume_paused_game(context.bot, game)


def tamdungvan_command(update: Update, context: CallbackContext):
    """Tạm dừng / tiếp tục ván Ma Sói (/tamdungvan hoặc /tamdungmasoi). Tự hủy sau 30 phút nếu không tiếp tục."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or chat.type not in ("group", "supergroup"):
        return
    if not _is_admin_safe(chat, user.id):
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
            _resume_paused_game(context.bot, game)
            return

        game.paused_from_phase = game.phase
        game.phase = "PAUSED"
        game.paused_at_ts = time.time()
        _cancel_game_jobs(chat.id)
        _unmute_all_locked_players(context.bot, game)
        _schedule_job(chat.id, "pause_timeout", PAUSE_TIMEOUT_SECONDS, _pause_timeout_job)

    context.bot.send_message(
        chat_id=chat.id,
        text=(
            f"{GAME_PREFIX} ⏸ <b>Ván Ma Sói đã được tạm dừng</b> bởi "
            f"{mention_html(user.id, html.escape(user.first_name or 'Admin'))}.\n"
            f"🔊 <i>Toàn bộ người chơi đã được mở mute và bot quay trở lại hoạt động bình thường.\n"
            f"⏳ Ván sẽ tự động hủy sau <b>30 phút</b> nếu không tiếp tục. Dùng <code>/tieptucmasoi</code> hoặc <code>/tieptucvan</code> để tiếp tục.</i>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    if PRIMARY_OWNER_ID and user.id != int(PRIMARY_OWNER_ID):
    _send_pm_safe(
        context.bot,
        int(PRIMARY_OWNER_ID),
            f"{GAME_PREFIX} ⏸ <b>Thông báo tạm dừng Ma Sói</b>\n"
            f"• Nhóm: <b>{html.escape(game.chat_title)}</b> (<code>{chat.id}</code>)\n"
            f"• Người thực hiện: {mention_html(user.id, html.escape(user.full_name or str(user.id)))}\n"
            f"• Lưu ý: Tự động hủy sau 30 phút nếu không tiếp tục.",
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

        deck, extra_cards, tier_label = build_role_deck(len(game.player_order))
        game.extra_thief_cards = extra_cards
        game.deck_tier_label = tier_label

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
            f"• Bộ bài áp dụng: <b>{html.escape(game.deck_tier_label)}</b>\n"
            f"• Danh sách người chơi ({len(game.player_order)} người):\n{player_list}\n\n"
            f"📖 <i>Dùng /luatmasoi nếu cần xem nhanh luật và chức năng 44 vai trò.</i>\n"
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
            game.paused_at_ts = time.time()
            _cancel_game_jobs(chat_id)
            _cleanup_messenger_map(chat_id)
            _unmute_all_locked_players(bot, game)
            _schedule_job(chat_id, "pause_timeout", PAUSE_TIMEOUT_SECONDS, _pause_timeout_job)
            bot.send_message(
                chat_id=chat_id,
                text=(
                    f"{GAME_PREFIX} ⚠️ Bot đang quá tải bộ nhớ tạm thời nên tự động tạm dừng ván Ma Sói để ổn định. "
                    f"Admin dùng /tieptucmasoi để tiếp tục sau ít phút (tự hủy sau 30 phút)."
                ),
                skip_cleanup=True,
            )
                        if PRIMARY_OWNER_ID:
                _send_pm_safe(
                    bot,
                    int(PRIMARY_OWNER_ID),
                    f"{GAME_PREFIX} ⚠️ Bot tự tạm dừng Ma Sói tại nhóm <code>{chat_id}</code> do RAM cao ({rss_mb:.1f} MB).",
                )
            return

        _release_temp_role_locks(bot, game)

        game.phase = "NIGHT"
        game.phase_end_ts = time.time() + NIGHT_DURATION_SECONDS
        game.clear_night_actions()
        alive = game.alive_players()
        dead = game.dead_players()
        day_num = game.day_count

        for sw in alive:
            if sw.role == "sleepwalker" and len(alive) > 1:
                rand_host = random.choice([x for x in alive if x.user_id != sw.user_id])
                game.record_visit(sw.user_id, rand_host.user_id)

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

        if p.is_wolf_team and p.role != "janitor" and non_wolves:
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

        if p.role == "framer_wolf":
            has_action = True
            others = [x for x in alive if not x.is_wolf_team]
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🎭 <b>Đêm {day_num} — Sói Ngụy Trang:</b> Chọn 1 người để bẻ kết quả soi của Tiên Tri thành Phe Ma Sói đêm nay:",
                reply_markup=_build_target_keyboard(chat_id, "framer", others),
            )

        if p.role == "howler_wolf" and not game.howler_used:
            has_action = True
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🌕 Gầm rú khóa soi đêm nay", callback_data=f"ww_act({chat_id},howler,1)")]]
            )
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🌕 <b>Sói Gầm Rú (1 lần/ván):</b> Bấm nút dưới để vô hiệu hóa toàn bộ chức năng điều tra/soi của Phe Dân đêm nay.",
                reply_markup=kb,
            )

        if p.role == "janitor" and game.janitor_uses_left > 0:
            has_action = True
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton(f"🧹 Phi tang nạn nhân đêm nay (còn {game.janitor_uses_left} lần)", callback_data=f"ww_act({chat_id},janitor,1)")]]
            )
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🧹 <b>Kẻ Dọn Dẹp:</b> Bấm nút dưới nếu muốn phi tang nạn nhân bị Sói cắn đêm nay (giấu danh tính với cả làng, báo riêng vai trò cho bầy Sói).",
                reply_markup=kb,
            )

        if p.role == "parasite_wolf" and day_num == 1 and not p.parasite_host_id:
            has_action = True
            others = [x for x in alive if x.user_id != p.user_id]
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🦠 <b>Đêm 1 — Sói Ký Sinh:</b> Chọn 1 vật chủ để ký sinh (mọi đòn tấn công nhắm vào bạn sẽ chuyển sang vật chủ):",
                reply_markup=_build_target_keyboard(chat_id, "parasite", others),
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
                    f"{GAME_PREFIX} 👁 <b>Đêm {day_num} — Tiên Tri:</b> Chọn 1 người để soi phe (kết quả gửi vào cuối đêm):",
                    reply_markup=_build_target_keyboard(chat_id, "seer", others),
                )
            elif p.role == "hunter":
                has_action = True
                others = [x for x in alive if x.user_id != p.user_id]
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 🏹 <b>Đêm {day_num} — Thợ Săn:</b> Chọn 1 người để ngắm sẵn (nếu bạn chết, người này sẽ bị bắn kéo theo):",
                    reply_markup=_build_target_keyboard(chat_id, "hunter_aim", others),
                )
            elif p.role == "coroner" and dead:
                has_action = True
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 🔬 <b>Đêm {day_num} — Bác Sĩ Pháp Y:</b> Chọn 1 người đã chết trong nghĩa địa để khám nghiệm nguyên nhân tử vong:",
                    reply_markup=_build_target_keyboard(chat_id, "coroner", dead),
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
            elif p.role == "crusader":
                has_action = True
                others = [x for x in alive if x.user_id != p.user_id]
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} ⚔️ <b>Đêm {day_num} — Vệ Sĩ (Người Bảo Hộ):</b> Chọn 1 người để đứng canh (nếu Sói cắn người đó, bạn hy sinh và giết ngược 1 con Sói):",
                    reply_markup=_build_target_keyboard(chat_id, "crusader", others),
                )
            elif p.role == "veteran" and game.veteran_alerts_left > 0:
                has_action = True
                kb = InlineKeyboardMarkup(
                    [[InlineKeyboardButton(f"🎖 Bật Cảnh Giác đêm nay (còn {game.veteran_alerts_left} lần)", callback_data=f"ww_act({chat_id},veteran,1)")]]
                )
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 🎖 <b>Cựu Chiến Binh:</b> Bấm nút dưới để bật Cảnh giác — bắn hạ bất kỳ ai ghé thăm nhà bạn đêm nay:",
                    reply_markup=kb,
                )
            elif p.role == "blacksmith" and game.blacksmith_items_left:
                has_action = True
                item_btns = []
                if "shield" in game.blacksmith_items_left:
                    item_btns.append(InlineKeyboardButton("🛡 Phát Khiên", callback_data=f"ww_act({chat_id},bs_pick_shield,1)"))
                if "sword" in game.blacksmith_items_left:
                    item_btns.append(InlineKeyboardButton("🗡 Phát Kiếm", callback_data=f"ww_act({chat_id},bs_pick_sword,1)"))
                if "crystal" in game.blacksmith_items_left:
                    item_btns.append(InlineKeyboardButton("🔮 Phát Quả Cầu", callback_data=f"ww_act({chat_id},bs_pick_crystal,1)"))
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} ⚒ <b>Đêm {day_num} — Kỹ Sư (Thợ Rèn):</b> Chọn 1 vật phẩm còn lại để chế tác và phát cho người chơi khác:",
                    reply_markup=InlineKeyboardMarkup([item_btns]),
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
                    f"{GAME_PREFIX} 🤐 <b>Đêm {day_num} — Pháp Sư Câm:</b> Chọn 1 người để khóa miệng (mute trong nhóm) suốt ngày mai:",
                    reply_markup=_build_target_keyboard(chat_id, "silence", others),
                )
            elif p.role == "agitator":
                has_action = True
                others = [x for x in alive if x.user_id != p.user_id]
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 📢 <b>Đêm {day_num} — Kẻ Gây Rối:</b> Chọn 1 người bắt buộc phải bỏ phiếu treo cổ ngày mai (nếu không vote sẽ mất mạng):",
                    reply_markup=_build_target_keyboard(chat_id, "agitator", others),
                )
            elif p.role == "messenger":
                has_action = True
                others = [x for x in alive if x.user_id != p.user_id]
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} 🦉 <b>Đêm {day_num} — Người Truyền Tin (Cú Đêm):</b> Chọn 1 người nhận tin nhắn ẩn danh đêm nay:",
                    reply_markup=_build_target_keyboard(chat_id, "messenger", others),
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
        elif p.role == "plaguebearer":
            uninfected = [x for x in alive if x.user_id != p.user_id and not x.plague_infected]
            if uninfected:
                has_action = True
                _send_pm_safe(
                    bot,
                    p.user_id,
                    f"{GAME_PREFIX} ☣️ <b>Đêm {day_num} — Kẻ Dịch Bệnh:</b> Chọn 1 người để phát tán mầm bệnh:",
                    reply_markup=_build_target_keyboard(chat_id, "plague", uninfected),
                )
        elif p.role == "pestilence":
            has_action = True
            others = [x for x in alive if x.user_id != p.user_id]
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} ☠️ <b>Đêm {day_num} — Thần Chết:</b> Chọn 1 người để đoạt mạng đêm nay:",
                reply_markup=_build_target_keyboard(chat_id, "pestilence", others),
            )
        elif p.role == "kidnapper":
            has_action = True
            others = [x for x in alive if x.user_id != p.user_id]
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} ⛓ <b>Đêm {day_num} — Kẻ Bắt Cóc (đã bắt {game.kidnap_count}/3):</b> Chọn 1 người để giam giữ & khóa kỹ năng đêm nay:",
                reply_markup=_build_target_keyboard(chat_id, "kidnap", others),
            )
        elif p.role == "amnesiac" and dead:
            has_action = True
            _send_pm_safe(
                bot,
                p.user_id,
                f"{GAME_PREFIX} 🪞 <b>Đêm {day_num} — Kẻ Đánh Cắp Danh Tính:</b> Chọn 1 người đã chết trong nghĩa địa để kế thừa vai trò của họ:",
                reply_markup=_build_target_keyboard(chat_id, "amnesiac", dead),
            )

        if has_action:
            game.night_pending_actors.add(p.user_id)

    _schedule_job(chat_id, "night_remind", NIGHT_DURATION_SECONDS - REMINDER_BEFORE_END_SEC, _night_reminder_job)
    _schedule_job(chat_id, "resolve_night", NIGHT_DURATION_SECONDS, _resolve_night_job)


def _send_psychic_vision(bot, game: WerewolfGame, psychic_player: PlayerState):
    """Gửi linh cảm Nhà Ngoại Cảm (đêm lẻ 3 tên có >=1 Ác; đêm chẵn 2 tên có >=1 Thiện)."""
    others = [x for x in game.alive_players() if x.user_id != psychic_player.user_id]
    if len(others) < 2:
        return
    if game.day_count % 2 == 1:
        evils = [x for x in others if x.is_wolf_team or ROLES[x.role]["team"] not in ("village",)]
        if not evils:
            return
        anchor = random.choice(evils)
        rest = [x for x in others if x.user_id != anchor.user_id]
        sample = [anchor] + random.sample(rest, min(2, len(rest)))
        random.shuffle(sample)
        names = ", ".join(f"<b>#{x.number} {html.escape(x.name)}</b>" for x in sample)
        _send_pm_safe(
            bot,
            psychic_player.user_id,
            f"{GAME_PREFIX} 🔮 <b>Linh cảm Đêm lẻ {game.day_count} (Nhà Ngoại Cảm):</b> Trong nhóm {names} có ít nhất <b>1 người thuộc Phe Ác / Độc Lập</b>.",
        )
    else:
        goods = [x for x in others if not x.is_wolf_team and ROLES[x.role]["team"] == "village"]
        if not goods:
            return
        anchor = random.choice(goods)
        rest = [x for x in others if x.user_id != anchor.user_id]
        sample = [anchor] + random.sample(rest, min(1, len(rest)))
        random.shuffle(sample)
        names = ", ".join(f"<b>#{x.number} {html.escape(x.name)}</b>" for x in sample)
        _send_pm_safe(
            bot,
            psychic_player.user_id,
            f"{GAME_PREFIX} 🔮 <b>Linh cảm Đêm chẵn {game.day_count} (Nhà Ngoại Cảm):</b> Trong nhóm {names} có ít nhất <b>1 người thuộc Phe Dân Làng</b>.",
        )


# ==============================================================================
# TỔNG KẾT BAN ĐÊM -> CHUYỂN SANG BAN NGÀY (HIỆU ỨNG MUTE THẬT TRÊN NHÓM)
# ==============================================================================
def _apply_death(
    game: WerewolfGame,
    bot,
    victim_id: int,
    cause_code: str,
    dead_log: List[str],
    cleaned_by_janitor: bool = False,
):
    p = game.players.get(victim_id)
    if not p or not p.alive:
        return

    # Thần Chết miễn nhiễm mọi đòn tấn công ban đêm (chỉ tử vong ban ngày hoặc chết theo người tình)
    if p.role == "pestilence" and cause_code not in ("lynch", "judge", "agitator_fail", "lover"):
        return

    if p.role == "parasite_wolf" and p.parasite_host_id:
        host = game.players.get(p.parasite_host_id)
        if host and host.alive:
            _apply_death(game, bot, host.user_id, cause_code, dead_log, cleaned_by_janitor=False)
            return

    p.alive = False
    p.death_cause = cause_code
    p.janitor_cleaned = cleaned_by_janitor

    if cleaned_by_janitor:
        dead_log.append("🧹 <b>Một nạn nhân đã biến mất không dấu vết trong đêm!</b> <i>(Đã bị Kẻ Dọn Dẹp phi tang)</i>")
        wolves = [w for w in game.players.values() if w.is_wolf_team]
        for w in wolves:
            _send_pm_safe(
                bot,
                w.user_id,
                f"{GAME_PREFIX} 🧹 <b>Báo cáo Kẻ Dọn Dẹp:</b> Nạn nhân bị phi tang đêm qua là <b>#{p.number} {html.escape(p.name)}</b> — Vai trò: <b>{ROLES[p.role]['name']}</b>.",
            )
    else:
        dead_log.append(f"💀 <b>#{p.number} {html.escape(p.name)}</b> — đã chết.")

    # Khóa chat vĩnh viễn đến hết ván (áp dụng cho cả Admin, Owner và Creator)
    _mute_dead_player(bot, game, p)

    if p.role == "wolf_cub":
        game.wolf_cub_rage_night = game.day_count + 1

    if p.role == "elder" and cause_code in ("lynch", "poison", "hunter", "judge"):
        game.village_powers_lost = True
        dead_log.append("⚠️ <i>Một biến cố lớn vừa xảy ra! Toàn bộ chức năng đặc biệt của Phe Dân đã bị vô hiệu hóa!</i>")

    if p.role == "hunter" and not game.village_powers_lost:
        target_id = p.hunter_target
        if not target_id or not game.players.get(target_id) or not game.players[target_id].alive:
            others = [x.user_id for x in game.alive_players() if x.user_id != p.user_id]
            target_id = random.choice(others) if others else None
        if target_id:
            _apply_death(game, bot, target_id, "hunter", dead_log)

    if p.role == "kamikaze_wolf" and cause_code in ("lynch", "judge"):
        others = [x.user_id for x in game.alive_players() if x.user_id != p.user_id and not x.is_wolf_team]
        if not others:
            others = [x.user_id for x in game.alive_players() if x.user_id != p.user_id]
        if others:
            victim_k = random.choice(others)
            dead_log.append("💣 <i>Sói Cảm Tử kích nổ kéo theo một người chơi xuống mồ cùng mình!</i>")
            _apply_death(game, bot, victim_k, "kamikaze", dead_log)

    if p.lover_id and game.players.get(p.lover_id) and game.players[p.lover_id].alive:
        _apply_death(game, bot, p.lover_id, "lover", dead_log)


def _resolve_night_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    bot = context.bot
    dead_log: List[str] = []
    status_effects_log: List[str] = []

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "NIGHT":
            return

        # 1. Kẻ Bắt Cóc khóa kỹ năng mục tiêu trước tiên
        kidnapped_uid = game.kidnapper_target
        if kidnapped_uid and game.players.get(kidnapped_uid) and game.players[kidnapped_uid].alive:
            game.kidnap_count += 1
            kp_target = game.players[kidnapped_uid]
            kp_target.kidnapped_day = game.day_count
            _send_pm_safe(
                bot,
                kidnapped_uid,
                f"{GAME_PREFIX} ⛓ Bạn đã bị <b>Kẻ Bắt Cóc</b> giam giữ suốt đêm qua nên mọi kỹ năng đêm nay bị vô hiệu hóa và bạn bị khóa miệng trong buổi thảo luận sáng nay!",
            )

        # 2. Cựu Chiến Binh & Thần Chết phản đòn những kẻ ghé thăm
        vet = _is_role_active(game, "veteran", kidnapped_uid)
        if vet and game.veteran_alert_night and game.veteran_alerts_left > 0:
            game.veteran_alerts_left -= 1
            for visitor_id in list(game.night_visits.get(vet.user_id, [])):
                if visitor_id != vet.user_id:
                    _apply_death(game, bot, visitor_id, "veteran", dead_log)

        pest = next((p for p in game.alive_players() if p.role == "pestilence"), None)
        if pest:
            for visitor_id in list(game.night_visits.get(pest.user_id, [])):
                if visitor_id != pest.user_id:
                    _apply_death(game, bot, visitor_id, "pestilence", dead_log)

        # 3. Sói Gầm Rú (chỉ có hiệu lực nếu không bị bắt cóc)
        howler_p = _is_role_active(game, "howler_wolf", kidnapped_uid)
        howler_effective = bool(howler_p and game.howler_active_night and not game.howler_used)
        if howler_effective:
            game.howler_used = True

        # 4. Kỹ Sư phát vật phẩm
        bs_shield_target = None
        bs_player = _is_role_active(game, "blacksmith", kidnapped_uid)
        if game.blacksmith_action and not game.village_powers_lost and bs_player:
            bs_item, bs_tid = game.blacksmith_action
            if bs_item in game.blacksmith_items_left:
                game.blacksmith_items_left.discard(bs_item)
                if bs_item == "shield":
                    bs_shield_target = bs_tid
                    t_shield = game.players.get(bs_tid)
                    if t_shield and t_shield.alive:
                        _send_pm_safe(
                            bot,
                            bs_tid,
                            f"{GAME_PREFIX} 🛡 Bạn vừa nhận được <b>Chiếc Khiên Bảo Hộ</b> từ Kỹ Sư trong đêm qua!",
                        )
                elif bs_item == "sword":
                    _apply_death(game, bot, bs_tid, "blacksmith_sword", dead_log)
                elif bs_item == "crystal":
                    t_obj = game.players.get(bs_tid)
                    if t_obj:
                        framer_ok = _is_role_active(game, "framer_wolf", kidnapped_uid) is not None
                        is_w = (t_obj.is_wolf_team and t_obj.role != "lycan") or (
                            framer_ok and bs_tid == game.framer_target
                        )
                        _send_pm_safe(
                            bot,
                            bs_player.user_id,
                            f"{GAME_PREFIX} 🔮 <b>Quả Cầu Pha Lê:</b> <b>#{t_obj.number} {html.escape(t_obj.name)}</b> thuộc <b>{'🐺 PHE MA SÓI' if is_w else '🏡 PHE DÂN LÀNG'}</b>.",
                        )

        # 5. Bầy Sói cắn (nếu hòa phiếu -> chọn ngẫu nhiên trong nhóm đồng phiếu cao nhất)
        bite_targets: List[int] = []
        if game.wolf_votes:
            tally: Dict[int, int] = {}
            for w_uid, t_uid in game.wolf_votes.items():
                if w_uid == kidnapped_uid:
                    continue
                w_player = game.players.get(w_uid)
                if not w_player or not w_player.alive:
                    continue
                tally[t_uid] = tally.get(t_uid, 0) + 1

            if tally:
                vote_groups: Dict[int, List[int]] = {}
                for tid, count in tally.items():
                    vote_groups.setdefault(count, []).append(tid)

                max_bites = 2 if game.wolf_cub_rage_night == game.day_count else 1
                for count in sorted(vote_groups.keys(), reverse=True):
                    tied_targets = vote_groups[count]
                    random.shuffle(tied_targets)
                    for tid in tied_targets:
                        bite_targets.append(tid)
                        if len(bite_targets) >= max_bites:
                            break
                    if len(bite_targets) >= max_bites:
                        break

        guard_active = _is_role_active(game, "bodyguard", kidnapped_uid) is not None
        effective_guard_target = game.guard_target if guard_active else None
        game.last_guard_target = effective_guard_target

        crusader_p = _is_role_active(game, "crusader", kidnapped_uid)
        witch_active = _is_role_active(game, "witch", kidnapped_uid) is not None
        infect_active = _is_role_active(game, "infectious_wolf", kidnapped_uid) is not None
        janitor_active = _is_role_active(game, "janitor", kidnapped_uid) is not None
        framer_active = _is_role_active(game, "framer_wolf", kidnapped_uid) is not None
        effective_framer_target = game.framer_target if framer_active else None

        for idx, tid in enumerate(bite_targets):
            victim = game.players.get(tid)
            if not victim or not victim.alive or victim.role == "pestilence":
                continue

            if crusader_p and crusader_p.alive and game.crusader_target == tid and not game.village_powers_lost:
                _apply_death(game, bot, crusader_p.user_id, "crusader", dead_log)
                alive_wolves = [w for w in game.alive_players() if w.is_wolf_team]
                if alive_wolves:
                    slain_wolf = random.choice(alive_wolves)
                    _apply_death(game, bot, slain_wolf.user_id, "crusader", dead_log)
                continue

            if tid == effective_guard_target or tid == bs_shield_target:
                continue
            if idx == 0 and witch_active and game.witch_heal_choice and not game.witch_heal_used:
                game.witch_heal_used = True
                continue
            if idx == 0 and infect_active and game.wolf_infect_choice and not game.infectious_used:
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

            should_clean = (
                idx == 0
                and janitor_active
                and game.janitor_active_night
                and game.janitor_uses_left > 0
            )
            if should_clean:
                game.janitor_uses_left -= 1

            _apply_death(game, bot, tid, "wolf", dead_log, cleaned_by_janitor=should_clean)

        # 6. Các đòn tấn công & kỹ năng ban đêm khác
        if witch_active and game.witch_poison_target and not game.witch_poison_used:
            t_p = game.players.get(game.witch_poison_target)
            if t_p and t_p.role != "pestilence":
                game.witch_poison_used = True
                _apply_death(game, bot, game.witch_poison_target, "poison", dead_log)

        if _is_role_active(game, "white_wolf", kidnapped_uid) and game.white_wolf_target:
            _apply_death(game, bot, game.white_wolf_target, "white_wolf", dead_log)

        if pest and game.pestilence_target:
            _apply_death(game, bot, game.pestilence_target, "pestilence", dead_log)

        priest_p = _is_role_active(game, "priest", kidnapped_uid)
        if priest_p and game.priest_target and not game.priest_used:
            game.priest_used = True
            target_p = game.players.get(game.priest_target)
            if target_p and target_p.alive:
                if target_p.is_wolf_team:
                    _apply_death(game, bot, target_p.user_id, "priest", dead_log)
                else:
                    _apply_death(game, bot, priest_p.user_id, "priest_backfire", dead_log)

        lg = _is_role_active(game, "little_girl", kidnapped_uid)
        if lg and game.little_girl_peek:
            wolves_alive = [p for p in game.alive_players() if p.is_wolf_team]
            if wolves_alive:
                if random.random() < 0.30:
                    _apply_death(game, bot, lg.user_id, "peek_caught", dead_log)
                else:
                    seen_wolf = random.choice(wolves_alive)
                    _send_pm_safe(
                        bot,
                        lg.user_id,
                        f"{GAME_PREFIX} 👀 Bạn hé mắt nhìn trộm và thoáng thấy <b>#{seen_wolf.number} {html.escape(seen_wolf.name)}</b> là Ma Sói!",
                    )

        # 7. Trả kết quả điều tra cuối đêm (Tiên Tri, Sói Pháp Sư, Nhà Ngoại Cảm, Pháp Y)
        if not game.village_powers_lost:
            seer_p = _is_role_active(game, "seer", kidnapped_uid) or (
                _is_role_active(game, "apprentice_seer", kidnapped_uid)
                if not any(p.role == "seer" and p.alive for p in game.alive_players())
                else None
            )
            if seer_p and game.seer_target:
                if howler_effective:
                    _send_pm_safe(
                        bot,
                        seer_p.user_id,
                        f"{GAME_PREFIX} 👁 Một tiếng hú vang vọng khiến quả cầu tiên tri mờ mịt, không thể nhìn rõ đêm nay!",
                    )
                else:
                    t = game.players.get(game.seer_target)
                    if t:
                        seen_as_wolf = (t.is_wolf_team and t.role != "lycan") or (
                            game.seer_target == effective_framer_target
                        )
                        res = "🐺 PHE MA SÓI" if seen_as_wolf else "🏡 PHE DÂN LÀNG"
                        _send_pm_safe(
                            bot,
                            seer_p.user_id,
                            f"{GAME_PREFIX} 👁 Kết quả soi <b>#{t.number} {html.escape(t.name)}</b>: <b>{res}</b>.",
                        )

            psychic_p = _is_role_active(game, "psychic", kidnapped_uid)
            if psychic_p:
                if howler_effective:
                    _send_pm_safe(
                        bot,
                        psychic_p.user_id,
                        f"{GAME_PREFIX} 🔮 Tiếng hú quái dị đêm qua làm nhiễu loạn hoàn toàn linh cảm của bạn!",
                    )
                else:
                    _send_psychic_vision(bot, game, psychic_p)

            cor_p = _is_role_active(game, "coroner", kidnapped_uid)
            if cor_p and game.coroner_target:
                dead_subject = game.players.get(game.coroner_target)
                if dead_subject and not dead_subject.alive:
                    if howler_effective:
                        _send_pm_safe(
                            bot,
                            cor_p.user_id,
                            f"{GAME_PREFIX} 🔬 <b>Bác Sĩ Pháp Y:</b> Tiếng hú quái dị đêm qua làm nhiễu loạn toàn bộ dấu vết khám nghiệm!",
                        )
                    else:
                        cause_desc = DEATH_CAUSE_LABELS.get(dead_subject.death_cause, "Nguyên nhân bí ẩn")
                        _send_pm_safe(
                            bot,
                            cor_p.user_id,
                            f"{GAME_PREFIX} 🔬 <b>Kết quả khám nghiệm #{dead_subject.number} {html.escape(dead_subject.name)}:</b>\n"
                            f"• Nguyên nhân tử vong: <b>{cause_desc}</b>\n"
                            f"• Vai trò thật: <b>{ROLES[dead_subject.role]['name']}</b>",
                        )

        wseer_p = _is_role_active(game, "wolf_seer", kidnapped_uid)
        if wseer_p and game.wolf_seer_target:
            t = game.players.get(game.wolf_seer_target)
            if t:
                is_special = t.role in ("seer", "apprentice_seer", "witch", "bodyguard", "hunter", "psychic", "coroner")
                res = "có chức năng đặc biệt (Tiên Tri / Trụ cột)" if is_special else "không phải Tiên Tri"
                _send_pm_safe(
                    bot,
                    wseer_p.user_id,
                    f"{GAME_PREFIX} 🔮 Kết quả soi <b>#{t.number} {html.escape(t.name)}</b>: Người này <b>{res}</b>.",
                )

        amn_p = _is_role_active(game, "amnesiac", kidnapped_uid)
        if amn_p and game.amnesiac_target:
            dead_copy = game.players.get(game.amnesiac_target)
            if dead_copy and not dead_copy.alive:
                new_role = dead_copy.role
                amn_p.role = new_role
                _send_pm_safe(
                    bot,
                    amn_p.user_id,
                    f"{GAME_PREFIX} 🪞 <b>Bạn đã nhớ lại danh tính của #{dead_copy.number} {html.escape(dead_copy.name)}!</b>\n"
                    f"• Vai trò mới của bạn: <b>{ROLES[new_role]['name']}</b> — {ROLES[new_role]['desc']}",
                )

        pb = next((p for p in game.alive_players() if p.role == "plaguebearer"), None)
        if pb:
            pb.plague_infected = True
            if pb.user_id != kidnapped_uid and game.plague_target and game.players.get(game.plague_target):
                game.players[game.plague_target].plague_infected = True
            for host_uid, visitors in game.night_visits.items():
                host_p = game.players.get(host_uid)
                if not host_p:
                    continue
                any_infected = host_p.plague_infected or any(
                    game.players.get(v) and game.players[v].plague_infected for v in visitors
                )
                if any_infected:
                    host_p.plague_infected = True
                    for v in visitors:
                        if game.players.get(v):
                            game.players[v].plague_infected = True

            if all(x.plague_infected for x in game.alive_players()):
                pb.role = "pestilence"
                dead_log.append("☣️ <b>MỘT DỊCH BỆNH ĐÁNG SỢ ĐÃ BÙNG PHÁT KHẮP LÀNG! KẺ DỊCH BỆNH ĐÃ TIẾN HÓA THÀNH THẦN CHẾT!</b>")
                _send_pm_safe(
                    bot,
                    pb.user_id,
                    f"{GAME_PREFIX} ☠️ <b>BẠN ĐÃ TIẾN HÓA THÀNH THẦN CHẾT!</b> Từ giờ bạn miễn nhiễm mọi đòn tấn công ban đêm và đi đồ sát mỗi đêm.",
                )

        # 8. Hiệu ứng khống chế ban ngày
        if _is_role_active(game, "silence_mage", kidnapped_uid) and game.silence_target:
            sp = game.players.get(game.silence_target)
            if sp and sp.alive:
                sp.silenced_day = game.day_count
                _apply_role_chat_lock(bot, game, sp.user_id, is_permanent_death=False)
                status_effects_log.append(
                    f"🤐 {mention_html(sp.user_id, html.escape(f'#{sp.number} {sp.name}'))} đã bị <b>Pháp Sư Câm</b> khóa miệng (mute) suốt ngày hôm nay!"
                )

        if kidnapped_uid and game.players.get(kidnapped_uid) and game.players[kidnapped_uid].alive:
            kp = game.players[kidnapped_uid]
            _apply_role_chat_lock(bot, game, kp.user_id, is_permanent_death=False)
            status_effects_log.append(
                f"⛓ {mention_html(kp.user_id, html.escape(f'#{kp.number} {kp.name}'))} đang bị <b>Kẻ Bắt Cóc</b> giam giữ (mute) trong suốt buổi thảo luận sáng nay!"
            )

        if _is_role_active(game, "agitator", kidnapped_uid) and game.agitator_target:
            ap = game.players.get(game.agitator_target)
            if ap and ap.alive:
                ap.must_vote_day = game.day_count
                status_effects_log.append(
                    f"📢 {mention_html(ap.user_id, html.escape(f'#{ap.number} {ap.name}'))} bị <b>Kẻ Gây Rối</b> kích động — bắt buộc phải bỏ phiếu hôm nay!"
                )

        if _is_role_active(game, "pied_piper", kidnapped_uid):
            for tid in game.piper_targets[:2]:
                if game.players.get(tid) and game.players[tid].alive:
                    game.players[tid].charmed = True
                    _send_pm_safe(
                        bot,
                        tid,
                        f"{GAME_PREFIX} 🪈 Bạn vừa nghe thấy tiếng sáo ma mị và đã bị <b>Kẻ Thổi Sáo</b> thôi miên!",
                    )

        if _is_role_active(game, "arsonist", kidnapped_uid) and game.arsonist_action:
            act_type, tid = game.arsonist_action
            if act_type == "douse" and tid and game.players.get(tid):
                game.players[tid].doused = True
            elif act_type == "burn":
                for p in list(game.alive_players()):
                    if p.doused and p.role != "pestilence":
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
    effects_block = ("\n\n" + "\n".join(status_effects_log)) if status_effects_log else ""
    alive_list = "\n".join(f"  <b>{p.number}.</b> {html.escape(p.name)}" for p in alive)

    bot.send_message(
        chat_id=chat_id,
        text=(
            f"{GAME_PREFIX} ☀️ <b>TRỜI ĐÃ SÁNG — NGÀY THỨ {game.day_count}</b>\n\n"
            f"{night_summary}{effects_block}\n\n"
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

    jdg = next((p for p in alive if p.role == "judge"), None)
    if jdg and not game.judge_used and not game.village_powers_lost:
        _send_pm_safe(
            bot,
            jdg.user_id,
            f"{GAME_PREFIX} ⚖️ <b>Thẩm Phán (1 lần/ván):</b> Chọn 1 người bên dưới nếu muốn mở phiên tòa đặc biệt tự tuyên án treo cổ thay cho kết quả bỏ phiếu hôm nay:",
            reply_markup=_build_target_keyboard(chat_id, "judge", alive),
        )

    _schedule_job(chat_id, "start_vote", DISCUSS_DURATION_SECONDS, _start_vote_phase_job)


# ==============================================================================
# PHA BỎ PHIẾU BAN NGÀY (GỬI NÚT BẤM VÀO PM TỪNG NGƯỜI CHƠI, ẨN VOTE, KHÔNG ĐỔI VOTE)
# ==============================================================================
def _vote_reminder_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "DAY_VOTE":
            return
        unvoted_ids = [
            p.user_id for p in game.alive_players() if p.user_id not in game.day_votes
        ]

    for uid in unvoted_ids:
        _send_pm_safe(
            context.bot,
            uid,
            f"{GAME_PREFIX} ⏰ <b>Nhắc nhở bỏ phiếu Ngày {game.day_count}:</b> Chỉ còn <b>{REMINDER_BEFORE_END_SEC} giây</b> cuối để bấm nút chọn người treo cổ!",
        )


def _start_vote_phase_job(context: CallbackContext):
    chat_id = (context.job.context or {}).get("chat_id")
    if not chat_id:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat_id)
        if not game or game.phase != "DAY_DISCUSS":
            return

        restore_perms = _get_restore_permissions(context.bot, chat_id)
        for uid in list(game.temp_muted_users):
            p_obj = game.players.get(uid)
            if p_obj and p_obj.alive and p_obj.silenced_day != game.day_count:
                game.temp_muted_users.discard(uid)
                try:
                    context.bot.restrict_chat_member(
                        chat_id=chat_id,
                        user_id=uid,
                        permissions=restore_perms,
                    )
                except Exception:
                    pass

        game.phase = "DAY_VOTE"
        game.phase_end_ts = time.time() + VOTE_DURATION_SECONDS
        game.day_votes.clear()
        alive = game.alive_players()
        day_num = game.day_count
        chat_title = game.chat_title

    context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"{GAME_PREFIX} ⚖️ <b>GIỜ BỎ PHIẾU TREO CỔ — NGÀY {day_num} ({VOTE_DURATION_SECONDS} GIÂY)</b>\n\n"
            f"📩 <i>Bot đã gửi bảng nút bấm bỏ phiếu vào <b>tin nhắn riêng (PM)</b> của từng người chơi còn sống.\n"
            f"🔒 Phiếu bầu và số vote được <b>ẩn hoàn toàn</b> và <b>không thể thay đổi</b> sau khi bấm!</i>"
        ),
        parse_mode=ParseMode.HTML,
        skip_cleanup=True,
    )

    for voter in alive:
        candidates = [x for x in alive if x.user_id != voter.user_id]
        kb = _build_pm_vote_keyboard(chat_id, candidates)
        urgent_note = (
            "\n⚠️ <b>CẢNH BÁO KẺ GÂY RỐI:</b> Bạn bắt buộc phải bỏ phiếu hôm nay, nếu không sẽ tự động mất mạng!"
            if voter.must_vote_day == day_num
            else ""
        )
        _send_pm_safe(
            context.bot,
            voter.user_id,
            f"{GAME_PREFIX} ⚖️ <b>BỎ PHIẾU TREO CỔ — NGÀY {day_num} ({html.escape(chat_title)})</b>\n"
            f"⏳ Thời gian: <b>{VOTE_DURATION_SECONDS} giây</b>\n"
            f"• Bấm nút tên người chơi bên dưới để bỏ phiếu (ẩn danh, <b>chỉ được chọn 1 lần, không thể đổi phiếu</b>):{urgent_note}",
            reply_markup=kb,
        )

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

        for p in list(game.alive_players()):
            if p.must_vote_day == game.day_count and p.user_id not in game.day_votes:
                dead_log.append(f"💥 <b>#{p.number} {html.escape(p.name)}</b> không bỏ phiếu theo lời kích động của Kẻ Gây Rối!")
                _apply_death(game, bot, p.user_id, "agitator_fail", dead_log)

        lynch_targets: List[int] = []
        lynch_cause = "lynch"

        if game.judge_forced_target and game.players.get(game.judge_forced_target) and game.players[game.judge_forced_target].alive:
            lynch_targets = [game.judge_forced_target]
            lynch_cause = "judge"
            game.judge_forced_target = None
            dead_log.append("⚖️ <i>Thẩm Phán đã mở phiên tòa đặc biệt và tự mình tuyên án treo cổ!</i>")
        else:
            tally: Dict[int, int] = {}
            for _, target_id in game.day_votes.items():
                if target_id > 0:
                    tally[target_id] = tally.get(target_id, 0) + 1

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
                dead_log.append("⚖️ <i>Không có phiếu treo cổ nào được chọn, hôm nay không ai bị treo cổ.</i>")

        tanner_won = False
        for tid in lynch_targets:
            victim = game.players.get(tid)
            if victim and victim.alive:
                if victim.role == "tanner":
                    tanner_won = True
                _apply_death(game, bot, tid, lynch_cause, dead_log)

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

    kidnapper = next((p for p in alive if p.role == "kidnapper"), None)
    if kidnapper and game.kidnap_count >= 3:
        return "kidnapper"

    if len(alive) == 1:
        sole = alive[0]
        if sole.role == "white_wolf":
            return "white_wolf"
        if sole.role == "arsonist":
            return "arsonist"
        if sole.role == "pestilence":
            return "pestilence"
        if sole.role == "kidnapper":
            return "kidnapper"
        if sole.role == "lone_wolf":
            return "lone_wolf"

    wolves_alive = [p for p in alive if p.is_wolf_team]
    non_wolves_alive = [p for p in alive if not p.is_wolf_team]

    dangerous_third = [p for p in alive if p.role in ("arsonist", "pied_piper", "plaguebearer", "pestilence", "kidnapper")]
    if not wolves_alive and not dangerous_third:
        return "village"

    if wolves_alive and len(wolves_alive) >= len(non_wolves_alive):
        if len(wolves_alive) == 1 and wolves_alive[0].role == "lone_wolf":
            return "lone_wolf"
        return "wolf"

    return None


def _finish_game(bot, game: WerewolfGame, winner: str, final_log: List[str]):
    with GAMES_LOCK:
        game.phase = "ENDED"
        ACTIVE_GAMES.pop(game.chat_id, None)
    _cancel_game_jobs(game.chat_id)
    _cleanup_messenger_map(game.chat_id)
    _unmute_all_locked_players(bot, game)

    win_titles = {
        "village": "🏡 <b>PHE DÂN LÀNG CHIẾN THẮNG!</b>",
        "wolf": "🐺 <b>PHE MA SÓI CHIẾN THẮNG!</b>",
        "tanner": "🤡 <b>KẺ CHÁN ĐỜI CHIẾN THẮNG!</b>",
        "lovers": "💘 <b>PHE CẶP ĐÔI CHIẾN THẮNG!</b>",
        "piper": "🪈 <b>KẺ THỔI SÁO CHIẾN THẮNG!</b>",
        "white_wolf": "🤍 <b>SÓI TRẮNG CHIẾN THẮNG!</b>",
        "arsonist": "🔥 <b>KẺ PHÓNG HỎA CHIẾN THẮNG!</b>",
        "pestilence": "☠️ <b>THẦN CHẾT (DỊCH BỆNH) CHIẾN THẮNG!</b>",
        "kidnapper": "⛓ <b>KẺ BẮT CÓC CHIẾN THẮNG!</b>",
        "lone_wolf": "🌘 <b>NGƯỜI SÓI CÔ ĐỘC CHIẾN THẮNG!</b>",
        "draw": "⚖️ <b>TRẬN ĐẤU HÒA!</b>",
    }

    winners_list: List[PlayerState] = []
    xp_map: Dict[int, int] = {}

    for uid in game.player_order:
        p = game.players[uid]
        won = False
        if winner == "village" and not p.is_wolf_team and ROLES[p.role]["team"] == "village":
            won = True
        elif winner == "wolf" and p.is_wolf_team and p.role not in ("white_wolf", "lone_wolf"):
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
        elif winner == "pestilence" and p.role in ("plaguebearer", "pestilence"):
            won = True
        elif winner == "kidnapper" and p.role == "kidnapper":
            won = True
        elif winner == "lone_wolf" and p.role == "lone_wolf":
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
# CALLBACK HANDLERS (PHÒNG CHỜ, BỎ PHIẾU PM & HÀNH ĐỘNG BAN ĐÊM / BAN NGÀY)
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
                if not _is_admin_safe(chat_obj, user.id):
                    query.answer("Chỉ Quản trị viên mới có thể bấm bắt đầu ván!", show_alert=True)
                    return
                if len(game.player_order) < MIN_PLAYERS:
                    query.answer(f"Cần tối thiểu {MIN_PLAYERS} người chơi để bắt đầu!", show_alert=True)
                    return
                query.answer("Đang chia bài và bắt đầu ván Ma Sói!")

        _start_game_flow(context.bot, cid)
        return

    # Bỏ phiếu ban ngày qua nút bấm trong PM (không thể đổi vote, ẩn số vote)
    vote_match = re.match(r"^ww_vote\((-?\d+),(\d+)\)$", data)
    if vote_match:
        cid, target_uid = int(vote_match.group(1)), int(vote_match.group(2))
        with GAMES_LOCK:
            game = ACTIVE_GAMES.get(cid)
            if not game or game.phase != "DAY_VOTE":
                query.answer("Đã hết thời gian bỏ phiếu!", show_alert=True)
                return

            voter = game.players.get(user.id)
            if not voter or not voter.alive:
                query.answer("Bạn không có quyền bỏ phiếu!", show_alert=True)
                return

            if user.id in game.day_votes:
                query.answer("Bạn đã bỏ phiếu rồi, không thể thay đổi lá phiếu!", show_alert=True)
                return

            if target_uid == 0:
                game.day_votes[user.id] = 0
                voter.actions_done += 1
                query.answer("Đã ghi nhận bỏ phiếu trắng!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🏳 Bạn đã chọn <b>Bỏ phiếu trắng (Skip)</b> cho ngày hôm nay.\n"
                    f"🔒 <i>Lá phiếu đã được khóa và ẩn danh hoàn toàn.</i>",
                    parse_mode=ParseMode.HTML,
                )
                return

            target_p = game.players.get(target_uid)
            if not target_p or not target_p.alive or target_uid == user.id:
                query.answer("Người chơi được chọn không hợp lệ!", show_alert=True)
                return

            game.day_votes[user.id] = target_uid
            voter.actions_done += 1
            query.answer("Đã ghi nhận phiếu bầu!")
            query.message.edit_text(
                f"{GAME_PREFIX} 🗳 Bạn đã bỏ phiếu treo cổ <b>#{target_p.number} {html.escape(target_p.name)}</b>.\n"
                f"🔒 <i>Lá phiếu đã được khóa và ẩn danh hoàn toàn (không thể thay đổi).</i>",
                parse_mode=ParseMode.HTML,
            )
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

            if (
                act == "judge"
                and game.phase in ("DAY_DISCUSS", "DAY_VOTE")
                and p.role == "judge"
                and not game.judge_used
            ):
                t = game.players.get(val)
                if t and t.alive:
                    game.judge_used = True
                    game.judge_forced_target = val
                    p.actions_done += 1
                    query.answer("Đã tuyên án đặc biệt!")
                    query.message.edit_text(
                        f"{GAME_PREFIX} ⚖️ Bạn đã mở phiên tòa đặc biệt tuyên án treo cổ <b>#{t.number} {html.escape(t.name)}</b> cuối ngày hôm nay.",
                        parse_mode=ParseMode.HTML,
                    )
                return

            if game.phase != "NIGHT":
                query.answer("Đã hết thời gian hành động ban đêm!", show_alert=True)
                return

            p.actions_done += 1
            game.night_pending_actors.discard(user.id)

            if act == "wolf_bite" and p.is_wolf_team:
                game.wolf_votes[user.id] = val
                game.record_visit(user.id, val)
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
            elif act == "framer" and p.role == "framer_wolf":
                game.framer_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã ngụy trang mục tiêu!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🎭 Bạn đã ngụy trang cho <b>#{t.number} {html.escape(t.name)}</b> đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "howler" and p.role == "howler_wolf":
                game.howler_active_night = True
                query.answer("Đã kích hoạt tiếng hú!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🌕 Bạn đã gầm rú khóa toàn bộ chức năng điều tra của Phe Dân đêm nay!",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "janitor" and p.role == "janitor":
                game.janitor_active_night = True
                query.answer("Đã chuẩn bị phi tang!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🧹 Bạn sẽ phi tang nạn nhân bị Sói cắn đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "parasite" and p.role == "parasite_wolf":
                p.parasite_host_id = val
                t = game.players.get(val)
                query.answer("Đã bám ký sinh!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🦠 Bạn đã ký sinh thành công lên vật chủ <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "wolf_seer" and p.role == "wolf_seer":
                game.wolf_seer_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã chọn mục tiêu soi!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🔮 Bạn sẽ soi <b>#{t.number} {html.escape(t.name)}</b> vào cuối đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "white_wolf" and p.role == "white_wolf":
                game.white_wolf_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã chọn mục tiêu!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🤍 Bạn đã chọn thủ tiêu <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "seer":
                game.seer_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã chọn mục tiêu soi!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 👁 Bạn sẽ soi <b>#{t.number} {html.escape(t.name)}</b> vào cuối đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "hunter_aim" and p.role == "hunter":
                p.hunter_target = val
                t = game.players.get(val)
                query.answer("Đã lên đạn ngắm mục tiêu!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🏹 Bạn đã ngắm sẵn <b>#{t.number} {html.escape(t.name)}</b> (sẽ bắn kéo theo nếu bạn tử vong).",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "guard" and p.role == "bodyguard":
                game.guard_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã chọn người bảo vệ!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🛡 Bạn đang bảo vệ <b>#{t.number} {html.escape(t.name)}</b> đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "crusader" and p.role == "crusader":
                game.crusader_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã đứng canh trước cửa!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ⚔️ Bạn đang đứng canh trước nhà <b>#{t.number} {html.escape(t.name)}</b> đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "veteran" and p.role == "veteran":
                game.veteran_alert_night = True
                query.answer("Đã bật trạng thái Cảnh giác!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🎖 Bạn đã lên đạn <b>Cảnh Giác</b> suốt đêm nay!",
                    parse_mode=ParseMode.HTML,
                )
            elif act.startswith("bs_pick_") and p.role == "blacksmith":
                item_type = act.replace("bs_pick_", "")
                others = [x for x in game.alive_players() if x.user_id != p.user_id]
                game.night_pending_actors.add(user.id)
                query.answer("Chọn người nhận vật phẩm!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ⚒ Chọn người chơi để phát vật phẩm này:",
                    reply_markup=_build_target_keyboard(cid, f"bs_give_{item_type}", others),
                )
            elif act.startswith("bs_give_") and p.role == "blacksmith":
                item_type = act.replace("bs_give_", "")
                game.blacksmith_action = (item_type, val)
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã phát vật phẩm!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ⚒ Đã gửi vật phẩm cho <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "coroner" and p.role == "coroner":
                game.coroner_target = val
                t = game.players.get(val)
                query.answer("Đã ghi nhận lịch khám nghiệm!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🔬 Bạn sẽ khám nghiệm thi thể <b>#{t.number} {html.escape(t.name)}</b> trong đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "agitator" and p.role == "agitator":
                game.agitator_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã kích động mục tiêu!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 📢 <b>#{t.number} {html.escape(t.name)}</b> sẽ bắt buộc phải bỏ phiếu treo cổ ngày mai!",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "messenger" and p.role == "messenger":
                game.messenger_target = val
                game.record_visit(user.id, val)
                game.pending_messenger_pm_users.add(user.id)
                PM_MESSENGER_CHAT_MAP[user.id] = cid
                t = game.players.get(val)
                query.answer("Hãy gõ nội dung tin nhắn ẩn danh ngay tại đây!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🦉 Bạn đã chọn gửi thư ẩn danh cho <b>#{t.number} {html.escape(t.name)}</b>.\n"
                    f"✍️ <i>Hãy nhắn nội dung tin nhắn (tối đa 200 ký tự) ngay trong khung chat riêng này để Cú Đêm chuyển đi!</i>",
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
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã chọn mục tiêu Bình Độc!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ☠️ Bạn đã hạ độc <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "silence" and p.role == "silence_mage":
                game.silence_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã khóa miệng!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🤐 Bạn đã khóa miệng <b>#{t.number} {html.escape(t.name)}</b> vào ngày mai.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "priest" and p.role == "priest":
                game.priest_target = val
                game.record_visit(user.id, val)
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
                if val in game.cupid_picks:
                    game.night_pending_actors.add(user.id)
                    query.answer("Bạn đã chọn người này rồi, hãy chọn người thứ 2 khác!")
                    return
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
                if val in game.piper_targets:
                    game.night_pending_actors.add(user.id)
                    query.answer("Bạn đã chọn người này rồi, hãy chọn người khác!")
                    return
                if len(game.piper_targets) < 2:
                    game.piper_targets.append(val)
                    game.record_visit(user.id, val)
                if len(game.piper_targets) < 2:
                    game.night_pending_actors.add(user.id)
                    query.answer("Đã chọn người thứ 1 (có thể chọn thêm người thứ 2)!")
                else:
                    query.answer("Đã chọn đủ 2 người thôi miên!")
                    query.message.edit_text(f"{GAME_PREFIX} 🪈 Đã ghi nhận 2 mục tiêu thôi miên đêm nay.")
            elif act == "arson_douse" and p.role == "arsonist":
                game.arsonist_action = ("douse", val)
                game.record_visit(user.id, val)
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
            elif act == "plague" and p.role == "plaguebearer":
                game.plague_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã phát tán mầm bệnh!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ☣️ Bạn đã lây dịch bệnh cho <b>#{t.number} {html.escape(t.name)}</b>.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "pestilence" and p.role == "pestilence":
                game.pestilence_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã chọn mục tiêu đoạt mạng!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ☠️ Thần Chết đã nhắm vào <b>#{t.number} {html.escape(t.name)}</b> đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "kidnap" and p.role == "kidnapper":
                game.kidnapper_target = val
                game.record_visit(user.id, val)
                t = game.players.get(val)
                query.answer("Đã bắt cóc & giam giữ!")
                query.message.edit_text(
                    f"{GAME_PREFIX} ⛓ Bạn đã giam giữ <b>#{t.number} {html.escape(t.name)}</b> suốt đêm nay.",
                    parse_mode=ParseMode.HTML,
                )
            elif act == "amnesiac" and p.role == "amnesiac":
                game.amnesiac_target = val
                t = game.players.get(val)
                query.answer("Đã chọn linh hồn kế thừa!")
                query.message.edit_text(
                    f"{GAME_PREFIX} 🪞 Bạn sẽ kế thừa vai trò của <b>#{t.number} {html.escape(t.name)}</b> vào rạng sáng.",
                    parse_mode=ParseMode.HTML,
                )


def handle_pm_messenger_note(update: Update, context: CallbackContext):
    """Nhận nội dung tin nhắn ẩn danh của Người Truyền Tin (Cú Đêm) qua PM."""
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not chat or not user or not msg or not msg.text or chat.type != "private":
        return

    cid = PM_MESSENGER_CHAT_MAP.get(user.id)
    if not cid:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(cid)
        if not game or game.phase != "NIGHT" or user.id not in game.pending_messenger_pm_users:
            PM_MESSENGER_CHAT_MAP.pop(user.id, None)
            return

        target_id = game.messenger_target
        game.pending_messenger_pm_users.discard(user.id)
        PM_MESSENGER_CHAT_MAP.pop(user.id, None)

    if target_id:
        safe_note = html.escape(msg.text.strip()[:200])
        _send_pm_safe(
            context.bot,
            target_id,
            f"{GAME_PREFIX} 🦉 <b>Cú Đêm mang tới cho bạn một lá thư ẩn danh:</b>\n<i>“{safe_note}”</i>",
        )
        msg.reply_text(f"{GAME_PREFIX} ✅ Cú Đêm đã chuyển lá thư ẩn danh của bạn thành công!")


# ==============================================================================
# XỬ LÝ TIN NHẮN TRONG NHÓM (KHÓA LỆNH & THỰC THI HIỆU ỨNG KHÓA MIỆNG ƯU TIÊN CAO NHẤT)
# ==============================================================================
def guard_commands_during_game(update: Update, context: CallbackContext):
    """Khóa lệnh của thành viên không phải Admin trong quá trình diễn ra ván Ma Sói (mở lại khi PAUSED)."""
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not chat or not user or not msg or chat.type not in ("group", "supergroup") or user.is_bot:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat.id)
        if not game or game.phase in ("LOBBY", "ENDED", "PAUSED"):
            return

    if _is_admin_safe(chat, user.id):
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


def enforce_game_chat_locks(update: Update, context: CallbackContext):
    """
    Thực thi hiệu ứng khóa miệng/tử vong ở mức ưu tiên cao nhất (group=-3):
    Tác động lên TẤT CẢ người chơi (bao gồm cả Admin, Owner và Creator nhóm) nếu họ đã chết
    hoặc đang bị hiệu ứng của Pháp Sư Câm / Kẻ Bắt Cóc khóa miệng.
    """
    chat = update.effective_chat
    user = update.effective_user
    msg = update.effective_message

    if not chat or not user or not msg or user.is_bot:
        return

    with GAMES_LOCK:
        game = ACTIVE_GAMES.get(chat.id)
        if not game or game.phase in ("LOBBY", "ENDED", "PAUSED"):
            return

        p = game.players.get(user.id)
        if not p:
            return

        is_locked = (
            not p.alive
            or user.id in game.muted_dead_users
            or user.id in game.temp_muted_users
            or (
                p.alive
                and game.phase in ("DAY_DISCUSS", "DAY_VOTE")
                and p.silenced_day == game.day_count
            )
            or (
                p.alive
                and game.phase == "DAY_DISCUSS"
                and p.kidnapped_day == game.day_count
            )
        )

    if is_locked:
        try:
            msg.delete()
        except Exception:
            pass
        raise DispatcherHandlerStop


# ==============================================================================
# KHAI BÁO MODULE & HANDLERS (TỰ ĐỘNG HIỆN TRONG NÚT "Games" CỦA /help)
# ==============================================================================
__is_game__ = True
__mod_name__ = "Ma Sói"

__help__ = """
*Trò chơi Ma Sói (5 – 30 người chơi, 44 vai trò tự động chia theo 3 tầng Deck):*

*Lệnh dành cho Quản trị viên:*
 ❍ /masoi*:* Tạo phòng chờ ván Ma Sói mới (tự hủy sau 10 phút nếu dưới 5 người).
 ❍ /masoivip <phần thưởng>*:* Tạo ván Ma Sói VIP có phần thưởng riêng cho MVP phe thắng.
 ❍ /huymasoi*:* Hủy ván Ma Sói hoặc phòng chờ hiện tại.
 ❍ /tamdungmasoi (hoặc /tamdungvan)*:* Tạm dừng ván Ma Sói đang diễn ra (mở mute người chơi & trả bot về bình thường; tự động hủy sau 30 phút nếu không tiếp tục).
 ❍ /tieptucmasoi (hoặc /tieptucvan)*:* Tiếp tục ván Ma Sói đang tạm dừng.

*Lệnh chung & Luật chơi:*
 ❍ /thamgiamasoi*:* Tham gia phòng chờ Ma Sói hiện tại (gõ trực tiếp trong nhóm, không cần reply).
 ❍ /roimasoi*:* Thoát khỏi phòng chờ Ma Sói hiện tại.
 ❍ /luatmasoi*:* Xem tóm tắt cơ chế 3 tầng Deck và chức năng 44 vai trò.
 • *Phân tầng Deck:* Sơ Cấp (5–8 người) • Trung Cấp (9–14 người) • Cao Cấp (15–30 người).
 • *Bỏ phiếu ban ngày:* Bấm nút chọn tên người chơi trong *tin nhắn riêng (PM) với bot* — ẩn số vote, ẩn người vote và *không thể đổi phiếu*.
 • *Hiệu lực vai trò tối cao:* Mọi hiệu ứng khóa miệng, giam giữ, tử vong đều tác động lên cả Admin, Owner và Creator nhóm.
 • Thưởng XP Tu Tiên: Phe thắng *+250 XP*, tất cả người tham gia *+100 XP*.
"""

MASOI_HANDLER = CommandHandler("masoi", masoi_command, filters=Filters.chat_type.groups, run_async=True)
MASOIVIP_HANDLER = CommandHandler("masoivip", masoivip_command, filters=Filters.chat_type.groups, run_async=True)
THAMGIAMASOI_HANDLER = CommandHandler("thamgiamasoi", thamgiamasoi_command, filters=Filters.chat_type.groups, run_async=True)
ROIMASOI_HANDLER = CommandHandler("roimasoi", roimasoi_command, filters=Filters.chat_type.groups, run_async=True)
HUYMASOI_HANDLER = CommandHandler("huymasoi", huymasoi_command, filters=Filters.chat_type.groups, run_async=True)
TAMDUNG_HANDLER = CommandHandler(["tamdungvan", "tamdungmasoi"], tamdungvan_command, filters=Filters.chat_type.groups, run_async=True)
TIEPTUC_HANDLER = CommandHandler(["tieptucvan", "tieptucmasoi"], tieptucvan_command, filters=Filters.chat_type.groups, run_async=True)
LUATMASOI_HANDLER = CommandHandler("luatmasoi", luatmasoi_command, run_async=True)
WW_CALLBACK_HANDLER = CallbackQueryHandler(werewolf_callback, pattern=r"^ww_", run_async=True)
WW_PM_MSG_HANDLER = MessageHandler(
    Filters.text & ~Filters.command & Filters.chat_type.private, handle_pm_messenger_note, run_async=True
)
WW_LOCK_ENFORCER_HANDLER = MessageHandler(
    Filters.all & ~Filters.status_update & Filters.chat_type.groups, enforce_game_chat_locks, run_async=True
)
WW_CMD_GUARD_HANDLER = MessageHandler(
    Filters.command & Filters.chat_type.groups, guard_commands_during_game, run_async=True
)

dispatcher.add_handler(WW_LOCK_ENFORCER_HANDLER, group=-3)
dispatcher.add_handler(WW_CMD_GUARD_HANDLER, group=-2)
dispatcher.add_handler(MASOI_HANDLER)
dispatcher.add_handler(MASOIVIP_HANDLER)
dispatcher.add_handler(THAMGIAMASOI_HANDLER)
dispatcher.add_handler(ROIMASOI_HANDLER)
dispatcher.add_handler(HUYMASOI_HANDLER)
dispatcher.add_handler(TAMDUNG_HANDLER)
dispatcher.add_handler(TIEPTUC_HANDLER)
dispatcher.add_handler(LUATMASOI_HANDLER)
dispatcher.add_handler(WW_CALLBACK_HANDLER)
dispatcher.add_handler(WW_PM_MSG_HANDLER, group=1)
