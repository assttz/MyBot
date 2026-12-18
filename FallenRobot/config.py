class Config(object):
    LOGGER = True

    # ==========================================================================
    # CẤU HÌNH CƠ BẢN CỦA BOT (DÙNG KHI CHẠY LOCAL VỚI ENV=False)
    # Lưu ý: Khi deploy trên Render (ENV=True), bot sẽ ưu tiên đọc từ Environment Variables.
    # ==========================================================================
    TOKEN = ""  # Token bot lấy từ @BotFather
    OWNER_ID = 8488872625  # ID Telegram của chủ sở hữu chính (nhận cảnh báo lỗi API)
    CO_OWNER_IDS = []  # Danh sách ID Telegram của Co-Owner (đầy đủ quyền trừ nhận báo lỗi)
    OWNER_USERNAME = "assttz"  # Username Telegram của chủ sở hữu bot (không có @)
    BOT_ID = 0  # ID của bot (tự động nhận diện khi khởi động)

    # Cơ sở dữ liệu PostgreSQL (Neon / Render)
    DATABASE_URL = ""  # Chuỗi kết nối postgresql://...

    # Kênh / Nhóm ghi nhận log hệ thống
    EVENT_LOGS = None  # ID kênh nhận thông báo lỗi và sự kiện hệ thống (ví dụ: -100...)
    JOIN_LOGGER = None  # ID kênh ghi nhận khi bot được thêm vào nhóm mới
    SUPPORT_CHAT = ""  # Username nhóm hỗ trợ (nếu có, không kèm @)
    START_IMG = ""  # Link ảnh hiển thị ở lệnh /start (để trống nếu chỉ dùng chữ)

    # ==========================================================================
    # PHÂN QUYỀN HỆ THỐNG (NHẬP DANH SÁCH USER ID CÁCH NHAU BỞI DẤU PHẨY)
    # ==========================================================================
    BL_CHATS = []  # Danh sách ID các nhóm bị cấm sử dụng bot
    DEV_USERS = []  # Nhà phát triển bot (toàn quyền hệ thống)
    DRAGONS = []  # Quản trị viên cấp cao (Sudo users)
    DEMONS = []  # Đội ngũ hỗ trợ (Support users)
    TIGERS = []  # Thành viên đặc quyền bậc Tiger
    WOLVES = []  # Thành viên miễn nhiễm cấm/cảnh cáo (Whitelist)

    # ==========================================================================
    # TÙY CHỌN VẬN HÀNH & TỐI ƯU BỘ NHỚ
    # ==========================================================================
    ALLOW_CHATS = True  # Cho phép bot hoạt động trong các nhóm
    ALLOW_EXCL = True  # Cho phép dùng dấu "!" thay cho "/" ở đầu lệnh
    DEL_CMDS = True  # Tự động xóa tin nhắn lệnh của thành viên không đủ quyền
    INFOPIC = True  # Hiển thị ảnh đại diện khi xem thông tin
    STRICT_GBAN = True  # Tự động chặn người dùng nằm trong danh sách Global Ban
    WORKERS = 4  # Số luồng xử lý song song (4 luồng tối ưu cho 512MB RAM)
    BAN_STICKER = ""  # File ID sticker gửi kèm khi ban thành viên (tùy chọn)
    TEMP_DOWNLOAD_DIRECTORY = "./"

    # Danh sách module nạp / bỏ qua
    LOAD = []
    NO_LOAD = []

    # ==========================================================================
    # CẤU HÌNH WEBHOOK & API PHỤ TRỢ (ĐỂ TRỐNG NẾU KHÔNG DÙNG)
    # ==========================================================================
    WEBHOOK = False
    URL = ""
    PORT = 5000
    CERT_PATH = None

    API_ID = None
    API_HASH = None
    MONGO_DB_URI = None
    ARQ_API_KEY = None
    ARQ_API_URL = "https://arq.hamker.in"
    SPAMWATCH_API = None
    SPAMWATCH_SUPPORT_CHAT = None
    SIBYL_KEY = None
    CASH_API_KEY = None
    TIME_API_KEY = None
    WALL_API = None
    LASTFM_API_KEY = None
    CF_API_KEY = None
    DONATION_LINK = None


class Production(Config):
    LOGGER = True


class Development(Config):
    LOGGER = True
