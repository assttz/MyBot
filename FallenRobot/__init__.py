import logging
import os
import sys
import time

import spamwatch
import telegram.ext as tg

StartTime = time.time()

# Bật ghi log hệ thống
logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
    handlers=[logging.FileHandler("log.txt"), logging.StreamHandler()],
    level=logging.INFO,
)

logging.getLogger("apscheduler").setLevel(logging.ERROR)
logging.getLogger("pyrate_limiter").setLevel(logging.ERROR)
LOGGER = logging.getLogger(__name__)

# Yêu cầu Python phiên bản 3.6 trở lên
if sys.version_info[0] < 3 or sys.version_info[1] < 6:
    LOGGER.error(
        "Bạn cần sử dụng Python từ phiên bản 3.6 trở lên để chạy bot này. Đang dừng chương trình."
    )
    quit(1)

ENV = bool(os.environ.get("ENV", False))


def _parse_int_id_set(raw_value) -> set:
    """Chuyển chuỗi hoặc iterable chứa ID (ngăn cách bằng dấu phẩy/khoảng trắng) thành set[int]."""
    if not raw_value:
        return set()
    if isinstance(raw_value, (list, tuple, set)):
        items = raw_value
    else:
        items = str(raw_value).replace(",", " ").split()
    result = set()
    for item in items:
        s = str(item).strip()
        if s and s.lstrip("-").isdigit():
            result.add(int(s))
    return result


if ENV:
    TOKEN = os.environ.get("TOKEN", None)

    try:
        OWNER_ID = int(os.environ.get("OWNER_ID", None))
    except (ValueError, TypeError):
        raise Exception("Biến môi trường OWNER_ID của bạn không phải là số nguyên hợp lệ.")

    CO_OWNER_IDS = _parse_int_id_set(os.environ.get("CO_OWNER_IDS", ""))

    JOIN_LOGGER = os.environ.get("JOIN_LOGGER", None)
    OWNER_USERNAME = os.environ.get("OWNER_USERNAME", None)

    try:
        DRAGONS = {int(x) for x in os.environ.get("DRAGONS", "").split()}
        DEV_USERS = {int(x) for x in os.environ.get("DEV_USERS", "").split()}
    except ValueError:
        raise Exception("Danh sách DRAGONS hoặc DEV_USERS chứa ID không hợp lệ.")

    try:
        DEMONS = {int(x) for x in os.environ.get("DEMONS", "").split()}
    except ValueError:
        raise Exception("Danh sách DEMONS chứa ID không hợp lệ.")

    try:
        WOLVES = {int(x) for x in os.environ.get("WOLVES", "").split()}
    except ValueError:
        raise Exception("Danh sách WOLVES chứa ID không hợp lệ.")

    try:
        TIGERS = {int(x) for x in os.environ.get("TIGERS", "").split()}
    except ValueError:
        raise Exception("Danh sách TIGERS chứa ID không hợp lệ.")

    INFOPIC = bool(os.environ.get("INFOPIC", True))
    EVENT_LOGS = os.environ.get("EVENT_LOGS", None)
    WEBHOOK = bool(os.environ.get("WEBHOOK", False))
    URL = os.environ.get("URL", "")
    PORT = int(os.environ.get("PORT", 5000))
    CERT_PATH = os.environ.get("CERT_PATH")
    API_ID = os.environ.get("API_ID", None)
    API_HASH = os.environ.get("API_HASH", None)

    DB_URI = os.environ.get("DATABASE_URL")
    if DB_URI and DB_URI.startswith("postgres://"):
        DB_URI = DB_URI.replace("postgres://", "postgresql://", 1)

    MONGO_DB_URI = os.environ.get("MONGO_DB_URI", None)
    DONATION_LINK = os.environ.get("DONATION_LINK")
    LOAD = os.environ.get("LOAD", "").split()
    NO_LOAD = os.environ.get("NO_LOAD", "").split()
    DEL_CMDS = bool(os.environ.get("DEL_CMDS", False))
    STRICT_GBAN = bool(os.environ.get("STRICT_GBAN", False))
    WORKERS = int(os.environ.get("WORKERS", 8))
    BAN_STICKER = os.environ.get("BAN_STICKER", "CAADAgADOwADPPEcAXkko5EB3YGYAg")
    ALLOW_EXCL = bool(os.environ.get("ALLOW_EXCL", False))
    CASH_API_KEY = os.environ.get("CASH_API_KEY", None)
    TIME_API_KEY = os.environ.get("TIME_API_KEY", None)
    WALL_API = os.environ.get("WALL_API", None)
    SUPPORT_CHAT = os.environ.get("SUPPORT_CHAT", "FallenSupport")
    SPAMWATCH_SUPPORT_CHAT = os.environ.get("SPAMWATCH_SUPPORT_CHAT", None)
    SPAMWATCH_API = os.environ.get("SPAMWATCH_API", None)
    LASTFM_API_KEY = os.environ.get("LASTFM_API_KEY", None)
    CF_API_KEY = os.environ.get("CF_API_KEY", None)
    BOT_ID = int(os.environ.get("BOT_ID", "0"))
    ARQ_API_URL = "https://arq.hamker.in"
    ARQ_API_KEY = os.environ.get("ARQ_API_KEY", None)
    ALLOW_CHATS = os.environ.get("ALLOW_CHATS", True)
    START_IMG = os.environ.get("START_IMG", "")
    SIBYL_KEY = os.environ.get("SIBYL_KEY", None)

    try:
        BL_CHATS = {int(x) for x in os.environ.get("BL_CHATS", "").split()}
    except ValueError:
        raise Exception("Danh sách BL_CHATS chứa ID nhóm không hợp lệ.")

else:
    from FallenRobot.config import Development as Config

    TOKEN = Config.TOKEN

    try:
        OWNER_ID = int(Config.OWNER_ID)
    except (ValueError, TypeError):
        raise Exception("Biến OWNER_ID trong config không phải là số nguyên hợp lệ.")

    CO_OWNER_IDS = _parse_int_id_set(getattr(Config, "CO_OWNER_IDS", set()))

    JOIN_LOGGER = Config.JOIN_LOGGER
    OWNER_USERNAME = Config.OWNER_USERNAME
    ALLOW_CHATS = Config.ALLOW_CHATS
    try:
        DRAGONS = {int(x) for x in Config.DRAGONS or []}
        DEV_USERS = {int(x) for x in Config.DEV_USERS or []}
    except ValueError:
        raise Exception("Danh sách DRAGONS hoặc DEV_USERS chứa ID không hợp lệ.")

    try:
        DEMONS = {int(x) for x in Config.DEMONS or []}
    except ValueError:
        raise Exception("Danh sách DEMONS chứa ID không hợp lệ.")

    try:
        WOLVES = {int(x) for x in Config.WOLVES or []}
    except ValueError:
        raise Exception("Danh sách WOLVES chứa ID không hợp lệ.")

    try:
        TIGERS = {int(x) for x in Config.TIGERS or []}
    except ValueError:
        raise Exception("Danh sách TIGERS chứa ID không hợp lệ.")

    EVENT_LOGS = Config.EVENT_LOGS
    WEBHOOK = Config.WEBHOOK
    URL = Config.URL
    PORT = Config.PORT
    CERT_PATH = Config.CERT_PATH
    API_ID = Config.API_ID
    API_HASH = Config.API_HASH

    DB_URI = Config.DATABASE_URL
    if DB_URI and DB_URI.startswith("postgres://"):
        DB_URI = DB_URI.replace("postgres://", "postgresql://", 1)

    MONGO_DB_URI = Config.MONGO_DB_URI
    ARQ_API_KEY = Config.ARQ_API_KEY
    ARQ_API_URL = Config.ARQ_API_URL
    DONATION_LINK = Config.DONATION_LINK
    LOAD = Config.LOAD
    NO_LOAD = Config.NO_LOAD
    DEL_CMDS = Config.DEL_CMDS
    STRICT_GBAN = Config.STRICT_GBAN
    WORKERS = Config.WORKERS
    BAN_STICKER = Config.BAN_STICKER
    ALLOW_EXCL = Config.ALLOW_EXCL
    CASH_API_KEY = Config.CASH_API_KEY
    TIME_API_KEY = Config.TIME_API_KEY
    WALL_API = Config.WALL_API
    SUPPORT_CHAT = Config.SUPPORT_CHAT
    SPAMWATCH_SUPPORT_CHAT = Config.SPAMWATCH_SUPPORT_CHAT
    SPAMWATCH_API = Config.SPAMWATCH_API
    INFOPIC = Config.INFOPIC
    LASTFM_API_KEY = Config.LASTFM_API_KEY
    CF_API_KEY = Config.CF_API_KEY
    SIBYL_KEY = getattr(Config, "SIBYL_KEY", None)
    START_IMG = getattr(Config, "START_IMG", "")
    BOT_ID = getattr(Config, "BOT_ID", 0)

    try:
        BL_CHATS = {int(x) for x in Config.BL_CHATS or []}
    except ValueError:
        raise Exception("Danh sách BL_CHATS chứa ID nhóm không hợp lệ.")

# Tách rõ Owner chính (nhận báo lỗi) và tập OWNER_IDS (toàn bộ quyền Owner + Co-Owner)
PRIMARY_OWNER_ID = int(OWNER_ID) if OWNER_ID else 0
OWNER_IDS = ({PRIMARY_OWNER_ID} if PRIMARY_OWNER_ID else set()) | CO_OWNER_IDS


def is_bot_owner(user_id) -> bool:
    """Trả về True nếu user_id là Owner chính hoặc Co-Owner."""
    if user_id is None:
        return False
    try:
        return int(user_id) in OWNER_IDS
    except (TypeError, ValueError):
        return False


def notify_primary_owner(bot, text: str, parse_mode=None, reply_markup=None):
    """Chỉ gửi cảnh báo lỗi/hệ thống tới Owner chính (không gửi cho Co-Owner)."""
    if not PRIMARY_OWNER_ID or not bot:
        return None
    kwargs = {"chat_id": PRIMARY_OWNER_ID, "text": text}
    if parse_mode is not None:
        kwargs["parse_mode"] = parse_mode
    if reply_markup is not None:
        kwargs["reply_markup"] = reply_markup
    return bot.send_message(**kwargs)


# Cấp đầy đủ quyền DRAGONS & DEV_USERS cho cả Owner chính và Co-Owner
DRAGONS.update(OWNER_IDS)
DEV_USERS.update(OWNER_IDS)

if not SPAMWATCH_API:
    sw = None
    LOGGER.warning("Thiếu biến SPAMWATCH_API! Vui lòng kiểm tra lại cấu hình.")
else:
    try:
        sw = spamwatch.Client(SPAMWATCH_API)
    except Exception:
        sw = None
        LOGGER.warning("Không thể kết nối đến SpamWatch API.")

psycho = None
aiohttpsession = None
arq = None

updater = tg.Updater(
    TOKEN,
    workers=WORKERS,
    use_context=True,
    request_kwargs={"read_timeout": 15, "connect_timeout": 15},
)
dispatcher = updater.dispatcher

LOGGER.info("[INFO]: Đang lấy thông tin khởi tạo của Bot...")
BOT_ID = dispatcher.bot.id
BOT_NAME = dispatcher.bot.first_name
BOT_USERNAME = dispatcher.bot.username

DRAGONS = list(set(DRAGONS) | set(DEV_USERS))
DEV_USERS = list(set(DEV_USERS))
WOLVES = list(WOLVES)
DEMONS = list(DEMONS)
TIGERS = list(TIGERS)
CO_OWNER_IDS = list(CO_OWNER_IDS)
OWNER_IDS = list(OWNER_IDS)

# Ép toàn bộ CommandHandler / MessageHandler / RegexHandler của telegram.ext dùng Custom*Handler
from FallenRobot.modules.helper_funcs.handlers import (
    CustomCommandHandler,
    CustomMessageHandler,
    CustomRegexHandler,
)

tg.RegexHandler = CustomRegexHandler
tg.CommandHandler = CustomCommandHandler
tg.MessageHandler = CustomMessageHandler
