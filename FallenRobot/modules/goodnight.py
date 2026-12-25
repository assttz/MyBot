import datetime
import hashlib
import html
import os
import random
import re
import threading
import time
from typing import Dict, List, Optional, Set, Tuple

import requests
from requests.adapters import HTTPAdapter
from sqlalchemy import BigInteger, Boolean, Column, Float, Integer, String, Text
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import ParseMode, Update
from telegram.error import BadRequest, Unauthorized
from telegram.ext import CallbackContext, CommandHandler, Filters

from FallenRobot import LOGGER, dispatcher, is_bot_owner, updater
from FallenRobot.modules.sql import BASE, SESSION
import FallenRobot.modules.sql.users_sql as users_sql

# ==============================================================================
# CẤU HÌNH ĐỐI TƯỢNG ĐẶC BIỆT & MÚI GIỜ VIỆT NAM (UTC+7)
# ==============================================================================
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))

SPECIAL_TARGET_ID = 8230693625
SPECIAL_TARGET_USERNAME = "juleschulz"

MAX_REMINDERS_PER_MIN = 6.0  # Tối đa 6 lần/phút (mỗi 10 giây) để tránh Telegram flood limit
MIN_INTERVAL_SECONDS = 10.0

# 20 mẫu lời chúc ngọt ngào, dịu dàng, tinh tế (chỉ dùng cho 8230693625 / @juleschulz)
SPECIAL_SAMPLE_WISHES: List[str] = [
    "Muộn rồi, em đừng thức khuya nữa nhé. Hôm nay dù có chuyện gì xảy ra thì cũng hãy tạm gác lại, nghỉ ngơi thật tốt. Chúc em ngủ ngon và có những giấc mơ thật đẹp.",
    "Anh nghĩ em nên đi ngủ sớm một chút rồi đấy. Đừng mải mê với điện thoại mà quên mất thời gian nghỉ ngơi nhé. Chúc em một đêm thật bình yên.",
    "Ngày hôm nay chắc em cũng đã mệt rồi, vậy nên đừng cố thức thêm nữa nhé. Hãy ngủ thật ngon, ngày mai thức dậy với thật nhiều năng lượng và một tâm trạng vui vẻ.",
    "Anh không biết hôm nay em đã trải qua những gì, nhưng mong rằng khi đêm xuống, mọi muộn phiền đều có thể tạm thời khép lại. Ngủ ngon nhé, em.",
    "Đừng thức khuya quá nhé, anh vẫn muốn em có đủ thời gian nghỉ ngơi để ngày mai có thể bắt đầu một ngày thật tốt. Chúc em ngủ ngon.",
    "Trời cũng khuya rồi, em nên đặt điện thoại xuống và đi ngủ thôi. Những chuyện chưa kịp làm thì ngày mai vẫn còn thời gian, đừng để bản thân mệt mỏi nhé.",
    "Chúc em một đêm ngon giấc. Mong rằng giấc ngủ hôm nay sẽ xoa dịu những mệt mỏi, còn ngày mai sẽ mang đến cho em thật nhiều niềm vui.",
    "Anh biết đôi khi em có nhiều chuyện muốn làm, nhiều điều muốn nghĩ, nhưng cũng đừng quên dành thời gian chăm sóc bản thân nhé. Ngủ sớm đi em, chúc em mơ đẹp.",
    "Đêm nay trời đã muộn, anh mong em đừng thức thêm nữa. Hãy để mọi thứ sang ngày mai, còn bây giờ thì nghỉ ngơi thật tốt nhé.",
    "Không cần phải cố gắng thêm trong hôm nay nữa đâu em. Em đã có một ngày của riêng mình rồi, giờ hãy dành thời gian cho một giấc ngủ thật ngon nhé.",
    "Anh chúc em ngủ ngon, mong những điều không vui của hôm nay sẽ không theo em vào giấc ngủ. Ngày mai thức dậy, hy vọng em vẫn sẽ luôn giữ được nụ cười của mình.",
    "Em nhớ ngủ sớm nhé, đừng đợi đến khi thật buồn ngủ mới chịu nghỉ ngơi. Anh mong em luôn biết yêu thương và chăm sóc bản thân mình từ những điều nhỏ nhất.",
    "Có thể ngày mai vẫn còn nhiều việc phải làm, nhưng tối nay em cứ nghỉ ngơi thật thoải mái nhé. Chúc em ngủ ngon, có một đêm thật dịu dàng.",
    "Anh chẳng mong gì nhiều, chỉ mong em mỗi ngày đều ăn uống đầy đủ, ngủ đúng giờ và luôn vui vẻ. Tối nay cũng vậy nhé, ngủ sớm và mơ đẹp em nhé.",
    "Điện thoại có thể để ngày mai tiếp tục, những câu chuyện cũng có thể kể vào một lúc khác. Còn bây giờ, em nên ngủ rồi. Chúc em một đêm thật ngon giấc.",
    "Anh hy vọng em sẽ không vì những chuyện nhỏ nhặt mà thức khuya suy nghĩ quá nhiều. Có những chuyện cứ để thời gian trả lời, em chỉ cần nghỉ ngơi thật tốt thôi.",
    "Đêm đã muộn, gửi em một lời chúc ngủ ngon và một chút quan tâm từ anh. Mong em có giấc ngủ thật sâu, không phải bận lòng vì bất cứ điều gì.",
    "Em ngủ sớm nhé, đừng để ngày mai phải bắt đầu trong trạng thái mệt mỏi chỉ vì tối nay thức quá khuya. Chúc em luôn có những ngày bình yên và những đêm ngon giấc.",
    "Dù hôm nay có vui hay buồn, có thuận lợi hay không như mong đợi thì cũng đã đến lúc em được nghỉ ngơi rồi. Hãy ngủ thật ngon nhé, ngày mai mọi thứ lại bắt đầu.",
    "Thôi nào, cô gái nhỏ cũng nên đi ngủ rồi đấy. Anh mong em khép lại một ngày thật nhẹ nhàng, gác lại những lo toan và chìm vào một giấc ngủ bình yên. Chúc em ngủ ngon, mơ đẹp và ngày mai thức dậy luôn có thật nhiều điều đáng mong chờ.",
]

# Kho dự phòng chung chung cho người dùng khác (không dùng xưng hô anh - em)
GENERIC_FALLBACK_WISHES: List[str] = [
    "Đã đến giờ đi ngủ rồi, bạn hãy tạm gác lại mọi việc và nghỉ ngơi thật tốt nhé. Chúc bạn ngủ ngon!",
    "Trời cũng đã khuya rồi, đừng thức quá muộn nhé. Chúc bạn có một giấc ngủ thật sâu và nhiều năng lượng cho ngày mai.",
    "Nhắc nhẹ là đã tới giờ nghỉ ngơi rồi đấy. Đặt điện thoại xuống và ngủ một giấc thật ngon nhé!",
    "Hôm nay bạn đã vất vả rồi, giờ là lúc dành thời gian cho giấc ngủ. Chúc bạn một đêm bình yên và ngon giấc.",
    "Đừng cố thức thêm nữa nhé, ngủ đủ giấc sẽ giúp ngày mai tỉnh táo và vui vẻ hơn nhiều. Chúc bạn ngủ ngon!",
    "Một ngày nữa sắp khép lại, mong bạn gác lại mọi bộn bề để nghỉ ngơi thật thoải mái. Ngủ ngon nhé!",
]


# ==============================================================================
# CẤU HÌNH API AI CAO CẤP (CHUNG VỚI CHATBOT — ƯU TIÊN CODEX FOSTA & GEMINI)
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


def _normalize_url(raw_url: str) -> str:
    u = (raw_url or "").strip().rstrip("/")
    if not u:
        return ""
    u = re.sub(r"^(https?)//", r"\1://", u, flags=re.IGNORECASE)
    if not u.lower().startswith(("http://", "https://")):
        u = "https://" + u
    return u


CODEX_FOSTA_BASE_URL = (
    _normalize_url(os.environ.get("CODEX_FOSTA_BASE_URL", ""))
    or "https://codex.fosta.app/v1"
)
CODEX_FOSTA_KEYS = [
    k
    for k in (
        os.environ.get("CODEX_FOSTA_TANH_KEY", "").strip(),
        os.environ.get("CODEX_FOSTA_SANG1_KEY", "").strip(),
        os.environ.get("CODEX_FOSTA_SANG2_KEY", "").strip(),
        os.environ.get("CODEX_FOSTA_MANHQN_KEY", "").strip(),
    )
    if k
]

GEMINI_API_KEYS = _parse_csv_env("GEMINI_API_KEYS", "GEMINI_API_KEY")
GROQ_API_KEYS = _parse_csv_env("GROQ_API_KEYS", "GROQ_API_KEY")
OPENROUTER_API_KEYS = _parse_csv_env("OPENROUTER_API_KEYS", "OPENROUTER_API_KEY")
GITHUB_MODELS_KEYS = _parse_csv_env(
    "GITHUB_MODELS_API_KEYS", "GITHUB_MODELS_API_KEY", "GITHUB_TOKEN"
)
CLOUDFLARE_API_KEYS = _parse_csv_env("CLOUDFLARE_API_KEYS", "CLOUDFLARE_API_KEY")
CLOUDFLARE_ACCOUNT_IDS = _parse_csv_env("CLOUDFLARE_ACCOUNT_IDS", "CLOUDFLARE_ACCOUNT_ID")
AI_PROXY_URLS = [
    norm
    for norm in (_normalize_url(u) for u in _parse_csv_env("AI_PROXY_URLS", "AI_PROXY_URL"))
    if norm
]
AI_PROXY_SECRET = os.environ.get("AI_PROXY_SECRET", "").strip()
ZAI_API_KEY = os.environ.get("ZAI_API_KEY", "").strip()
KILO_API_KEY = os.environ.get("KILO_API_KEY", "").strip()

# Thứ tự ưu tiên model từ cao cấp nhất xuống thấp dần
CODEX_PRIORITY_MODELS = [
    "gpt-6.2-sol",
    "gpt-6-luna",
]
GEMINI_PRIORITY_MODELS = [
    "gemini-3.6-flash",
    "gemini-2.5-pro",
    "gemini-2.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite-preview",
    "gemini-2.5-flash-lite",
]
GROQ_PRIORITY_MODELS = [
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
]
GITHUB_PRIORITY_MODELS = [
    "openai/gpt-4.1",
    "openai/gpt-4.1-mini",
]
OPENROUTER_PRIORITY_MODELS = [
    "google/gemma-4-31b-it:free",
    "openrouter/free",
]
CLOUDFLARE_PRIORITY_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
ZAI_PRIORITY_MODELS = ["glm-4.5-flash"]
KILO_PRIORITY_MODELS = ["stepfun/step-3.5-flash:free"]

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=12, pool_maxsize=24, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)

_G9_LOCK = threading.RLock()
_ACTIVE_JOBS: Dict[int, object] = {}


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL (LỊCH HẸN & LỊCH SỬ LỜI CHÚC CHỐNG LẶP)
# ==============================================================================
class GoodnightSchedule(BASE):
    __tablename__ = "goodnight_schedules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_id = Column(BigInteger, nullable=False)
    target_id = Column(BigInteger, nullable=False)
    target_username = Column(String(64), default="")
    start_ts = Column(Float, nullable=False)
    end_ts = Column(Float, nullable=False)
    interval_sec = Column(Float, default=0.0)  # 0 = gửi 1 lần duy nhất
    per_min = Column(Float, default=0.0)
    sent_count = Column(Integer, default=0)
    active = Column(Boolean, default=True)

    def __init__(
        self,
        owner_id: int,
        target_id: int,
        target_username: str,
        start_ts: float,
        end_ts: float,
        interval_sec: float = 0.0,
        per_min: float = 0.0,
    ):
        self.owner_id = owner_id
        self.target_id = target_id
        self.target_username = target_username or ""
        self.start_ts = start_ts
        self.end_ts = end_ts
        self.interval_sec = interval_sec
        self.per_min = per_min
        self.sent_count = 0
        self.active = True


class GoodnightSentHistory(BASE):
    __tablename__ = "goodnight_sent_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, index=True, nullable=False)
    msg_hash = Column(String(64), index=True, nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(Float, nullable=False)

    def __init__(self, user_id: int, msg_hash: str, content: str, created_at: float):
        self.user_id = user_id
        self.msg_hash = msg_hash
        self.content = content
        self.created_at = created_at


GoodnightSchedule.__table__.create(checkfirst=True)
GoodnightSentHistory.__table__.create(checkfirst=True)


def _normalize_wish_for_hash(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip().lower())
    return cleaned


def _hash_wish(text: str) -> str:
    return hashlib.sha256(_normalize_wish_for_hash(text).encode("utf-8")).hexdigest()


def _get_user_sent_hashes_and_recent(user_id: int, recent_limit: int = 12) -> Tuple[Set[str], List[str]]:
    hashes: Set[str] = set()
    recent: List[str] = []
    with _G9_LOCK:
        try:
            rows = (
                SESSION.query(GoodnightSentHistory)
                .filter(GoodnightSentHistory.user_id == user_id)
                .order_by(GoodnightSentHistory.id.desc())
                .all()
            )
            for idx, r in enumerate(rows):
                if r.msg_hash:
                    hashes.add(r.msg_hash)
                if idx < recent_limit and r.content:
                    recent.append(r.content)
        except Exception as exc:
            LOGGER.warning(f"[Goodnight] Lỗi đọc lịch sử lời chúc user {user_id}: {exc}")
            SESSION.rollback()
        finally:
            SESSION.remove()
    return hashes, recent


def _record_sent_wish(user_id: int, text: str):
    h = _hash_wish(text)
    with _G9_LOCK:
        try:
            SESSION.add(GoodnightSentHistory(user_id, h, text, time.time()))
            SESSION.commit()
        except Exception as exc:
            LOGGER.warning(f"[Goodnight] Lỗi lưu lịch sử lời chúc user {user_id}: {exc}")
            SESSION.rollback()
        finally:
            SESSION.remove()


def _is_special_target(target_id: int, target_username: str = "") -> bool:
    uname = (target_username or "").strip().lstrip("@").lower()
    return int(target_id) == SPECIAL_TARGET_ID or uname == SPECIAL_TARGET_USERNAME


# ==============================================================================
# GỌI AI TẠO LỜI CHÚC (ƯU TIÊN CODEX FOSTA gpt-6.2-sol -> GEMINI -> FALLBACKS)
# ==============================================================================
def _clean_generated_wish(raw: str) -> str:
    txt = (raw or "").strip()
    txt = txt.strip('"“”\'`')
    txt = re.sub(r"^(?:Lời chúc(?:\s+ngủ ngon)?\s*[:\-–]\s*)", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def _call_openai_compat(
    url: str,
    api_key: str,
    models: List[str],
    system_prompt: str,
    user_prompt: str,
    extra_headers: Optional[dict] = None,
    timeout: int = 16,
) -> Optional[str]:
    if not api_key:
        return None
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    for model_name in models:
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.95,
            "max_tokens": 220,
        }
        try:
            resp = _HTTP_SESSION.post(url, headers=headers, json=payload, timeout=timeout)
            if resp.status_code != 200 or not resp.text.strip():
                continue
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                continue
            text = _clean_generated_wish(choices[0].get("message", {}).get("content") or "")
            if len(text) >= 15:
                return text
        except Exception as exc:
            LOGGER.debug(f"[Goodnight] Lỗi gọi {url} ({model_name}): {exc}")
            continue
    return None


def _call_gemini_highest(system_prompt: str, user_prompt: str) -> Optional[str]:
    if not GEMINI_API_KEYS:
        return None
    keys = list(GEMINI_API_KEYS)
    random.shuffle(keys)

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.95,
            "maxOutputTokens": 220,
        },
    }

    for model_name in GEMINI_PRIORITY_MODELS:
        for api_key in keys[:2]:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{model_name}:generateContent?key={api_key}"
            )
            try:
                resp = _HTTP_SESSION.post(url, json=payload, timeout=16)
                if resp.status_code != 200 or not resp.text.strip():
                    continue
                data = resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    continue
                parts = candidates[0].get("content", {}).get("parts") or []
                text = _clean_generated_wish("".join(p.get("text", "") for p in parts))
                if len(text) >= 15:
                    return text
            except Exception as exc:
                LOGGER.debug(f"[Goodnight] Lỗi Gemini ({model_name}): {exc}")
                continue
    return None


def _generate_wish_via_ai(system_prompt: str, user_prompt: str) -> Optional[str]:
    # 1. Ưu tiên cao nhất: Codex Fosta (gpt-6.2-sol -> gpt-6-luna)
    if CODEX_FOSTA_KEYS:
        fosta_keys = list(CODEX_FOSTA_KEYS)
        random.shuffle(fosta_keys)
        for key in fosta_keys:
            res = _call_openai_compat(
                url=f"{CODEX_FOSTA_BASE_URL}/chat/completions",
                api_key=key,
                models=CODEX_PRIORITY_MODELS,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                timeout=18,
            )
            if res:
                return res

    # 2. Ưu tiên thứ hai: Gemini từ model cao cấp nhất xuống
    res = _call_gemini_highest(system_prompt, user_prompt)
    if res:
        return res

    # 3. Các API dự phòng dùng chung với chatbot
    # 3a. Groq (ưu tiên qua proxy nếu có)
    if GROQ_API_KEYS or AI_PROXY_URLS:
        p_url = random.choice(AI_PROXY_URLS) if AI_PROXY_URLS else ""
        g_key = random.choice(GROQ_API_KEYS) if GROQ_API_KEYS else ("proxy_managed" if p_url else "")
        extra = {"x-proxy-secret": AI_PROXY_SECRET} if (p_url and AI_PROXY_SECRET) else None
        url = f"{p_url}/groq/v1/chat/completions" if p_url else "https://api.groq.com/openai/v1/chat/completions"
        res = _call_openai_compat(url, g_key, GROQ_PRIORITY_MODELS, system_prompt, user_prompt, extra, timeout=14)
        if res:
            return res

    # 3b. GitHub Models
    if GITHUB_MODELS_KEYS:
        res = _call_openai_compat(
            url="https://models.github.ai/inference/chat/completions",
            api_key=random.choice(GITHUB_MODELS_KEYS),
            models=GITHUB_PRIORITY_MODELS,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            extra_headers={"X-GitHub-Api-Version": "2022-11-28"},
            timeout=14,
        )
        if res:
            return res

    # 3c. OpenRouter
    if OPENROUTER_API_KEYS or AI_PROXY_URLS:
        p_url = random.choice(AI_PROXY_URLS) if AI_PROXY_URLS else ""
        or_key = random.choice(OPENROUTER_API_KEYS) if OPENROUTER_API_KEYS else ("proxy_managed" if p_url else "")
        extra = {"X-Title": "GoodnightReminder"}
        if p_url and AI_PROXY_SECRET:
            extra["x-proxy-secret"] = AI_PROXY_SECRET
        url = f"{p_url}/openrouter/v1/chat/completions" if p_url else "https://openrouter.ai/api/v1/chat/completions"
        res = _call_openai_compat(url, or_key, OPENROUTER_PRIORITY_MODELS, system_prompt, user_prompt, extra, timeout=15)
        if res:
            return res

    # 3d. Cloudflare Workers AI
    if CLOUDFLARE_ACCOUNT_IDS:
        idx = random.randrange(len(CLOUDFLARE_ACCOUNT_IDS))
        acc_id = CLOUDFLARE_ACCOUNT_IDS[idx]
        p_url = AI_PROXY_URLS[idx % len(AI_PROXY_URLS)] if AI_PROXY_URLS else ""
        cf_key = (
            CLOUDFLARE_API_KEYS[idx % len(CLOUDFLARE_API_KEYS)]
            if CLOUDFLARE_API_KEYS
            else ("proxy_managed" if p_url else "")
        )
        extra = {"x-proxy-secret": AI_PROXY_SECRET} if (p_url and AI_PROXY_SECRET) else None
        base = f"{p_url}/cloudflare" if p_url else "https://api.cloudflare.com/client/v4"
        res = _call_openai_compat(
            url=f"{base}/accounts/{acc_id}/ai/v1/chat/completions",
            api_key=cf_key,
            models=[CLOUDFLARE_PRIORITY_MODEL],
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            extra_headers=extra,
            timeout=14,
        )
        if res:
            return res

    # 3e. Z.AI & Kilo
    if ZAI_API_KEY:
        res = _call_openai_compat(
            url="https://api.z.ai/api/paas/v4/chat/completions",
            api_key=ZAI_API_KEY,
            models=ZAI_PRIORITY_MODELS,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            timeout=13,
        )
        if res:
            return res

    if KILO_API_KEY:
        res = _call_openai_compat(
            url="https://api.kilo.ai/api/gateway/chat/completions",
            api_key=KILO_API_KEY,
            models=KILO_PRIORITY_MODELS,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            timeout=13,
        )
        if res:
            return res

    return None


def _build_unique_goodnight_message(target_id: int, target_username: str = "") -> str:
    is_special = _is_special_target(target_id, target_username)
    sent_hashes, recent_texts = _get_user_sent_hashes_and_recent(target_id, recent_limit=10)

    if is_special:
        sample_refs = random.sample(SPECIAL_SAMPLE_WISHES, k=min(4, len(SPECIAL_SAMPLE_WISHES)))
        samples_block = "\n".join(f"- {s}" for s in sample_refs)
        system_prompt = (
            "Bạn viết một lời nhắc đi ngủ ngắn gọn (2–3 câu) bằng tiếng Việt theo cách xưng hô 'anh – em'.\n"
            "Phong cách: ngọt ngào, dịu dàng, tinh tế, ấm áp; vừa nhắc em ngủ sớm vừa thể hiện sự quan tâm tự nhiên, "
            "tuyệt đối không sến súa, không dùng emoji thừa thãi, không mở ngoặc giải thích, không đánh số.\n"
            "Tham khảo sắc thái từ các mẫu sau (tuyệt đối không chép nguyên văn):\n"
            f"{samples_block}"
        )
    else:
        system_prompt = (
            "Bạn viết một lời nhắc đi ngủ ngắn gọn (1–2 câu) bằng tiếng Việt, lịch sự, thân thiện và tự nhiên.\n"
            "Xưng hô chung chung (dùng 'bạn', tuyệt đối KHÔNG dùng 'anh – em' hay lời lẽ tình cảm lãng mạn). "
            "Chỉ trả về đúng nội dung lời chúc, không giải thích thêm."
        )

    avoid_block = ""
    if recent_texts:
        avoid_lines = "\n".join(f"- {t}" for t in recent_texts[:8])
        avoid_block = f"\nKhông được lặp lại ý hoặc câu chữ giống các lời chúc đã gửi gần đây:\n{avoid_lines}"

    now_vn = datetime.datetime.now(VN_TZ).strftime("%H:%M")
    user_prompt = (
        f"Hiện tại là {now_vn} giờ Việt Nam. Hãy viết 1 lời chúc ngủ ngon hoàn toàn mới, tự nhiên.{avoid_block}"
    )

    # Thử sinh bằng AI tối đa 3 lần để đảm bảo không trùng lặp
    for attempt in range(3):
        candidate = _generate_wish_via_ai(
            system_prompt,
            user_prompt + (f" (Biến thể mới #{attempt + 1})" if attempt > 0 else ""),
        )
        if candidate and _hash_wish(candidate) not in sent_hashes:
            _record_sent_wish(target_id, candidate)
            return candidate

    # Fallback khi tất cả API AI đều bận/lỗi: lấy từ kho mẫu chưa từng gửi
    pool = SPECIAL_SAMPLE_WISHES if is_special else GENERIC_FALLBACK_WISHES
    unused = [w for w in pool if _hash_wish(w) not in sent_hashes]
    if unused:
        chosen = random.choice(unused)
        _record_sent_wish(target_id, chosen)
        return chosen

    # Nếu đã dùng hết toàn bộ kho mẫu -> biến tấu nhẹ kèm mốc giờ để không bao giờ trùng y đúc
    base_choice = random.choice(pool)
    suffix = f" ({now_vn} rồi đó, ngủ ngoan nhé.)" if is_special else f" ({now_vn} rồi, nghỉ ngơi nhé!)"
    varied = f"{base_choice}{suffix}"
    _record_sent_wish(target_id, varied)
    return varied


# ==============================================================================
# PHÂN TÍCH THỜI GIAN & THỜI HẠN (GIỜ VIỆT NAM UTC+7)
# ==============================================================================
def _parse_duration_seconds(token: str) -> Optional[float]:
    m = re.fullmatch(
        r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)(?:m|p))?(?:(\d+(?:\.\d+)?)s)?",
        (token or "").strip().lower(),
    )
    if not m or not any(m.groups()):
        return None
    hours = float(m.group(1) or 0)
    mins = float(m.group(2) or 0)
    secs = float(m.group(3) or 0)
    total = hours * 3600.0 + mins * 60.0 + secs
    return total if total > 0 else None


def _parse_time_spec(token: str, ref_dt: datetime.datetime) -> Optional[datetime.datetime]:
    raw = (token or "").strip()
    if not raw:
        return None

    # 1. Khoảng thời gian tương đối: 10s, 5m, 1h30m
    dur = _parse_duration_seconds(raw)
    if dur is not None:
        return ref_dt + datetime.timedelta(seconds=dur)

    # 2. Dạng HH:MM (vd: 23:00, 00:15)
    m_hm = re.fullmatch(r"(\d{1,2}):(\d{2})", raw)
    if m_hm:
        hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            candidate = ref_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if candidate <= ref_dt:
                candidate += datetime.timedelta(days=1)
            return candidate
        return None

    # 3. Dạng HH:MM-DD/MM hoặc DD/MM-HH:MM
    for fmt in ("%H:%M-%d/%m/%Y", "%H:%M-%d/%m", "%d/%m/%Y-%H:%M", "%d/%m-%H:%M"):
        try:
            dt = datetime.datetime.strptime(raw, fmt)
            if "%Y" not in fmt:
                dt = dt.replace(year=ref_dt.year)
            dt = dt.replace(tzinfo=VN_TZ)
            if dt <= ref_dt and "%Y" not in fmt:
                dt = dt.replace(year=ref_dt.year + 1)
            return dt
        except ValueError:
            continue

    return None


def _resolve_target_user(bot, raw_target: str) -> Tuple[Optional[int], str]:
    token = (raw_target or "").strip()
    if not token:
        return None, ""

    if re.fullmatch(r"-?\d+", token):
        uid = int(token)
        uname = SPECIAL_TARGET_USERNAME if uid == SPECIAL_TARGET_ID else ""
        if not uname:
            try:
                chat_obj = bot.get_chat(uid)
                uname = (getattr(chat_obj, "username", None) or "").lstrip("@")
            except Exception:
                pass
        return uid, uname

    uname_clean = token.lstrip("@").strip()
    if uname_clean.lower() == SPECIAL_TARGET_USERNAME:
        return SPECIAL_TARGET_ID, SPECIAL_TARGET_USERNAME

    # Tra trong bảng users của bot
    try:
        rows = users_sql.get_userid_by_name(uname_clean)
        if rows:
            first_row = rows[0]
            uid = getattr(first_row, "user_id", None)
            if uid:
                return int(uid), uname_clean
    except Exception:
        pass

    # Fallback gọi Telegram API
    try:
        chat_obj = bot.get_chat(f"@{uname_clean}")
        if chat_obj and chat_obj.id:
            return int(chat_obj.id), (getattr(chat_obj, "username", None) or uname_clean)
    except Exception:
        pass

    return None, uname_clean


# ==============================================================================
# QUẢN LÝ JOB NHẮC NHỞ & TỰ KHÔI PHỤC KHI RESTART
# ==============================================================================
def _mark_schedule_inactive(sched_id: int):
    with _G9_LOCK:
        job = _ACTIVE_JOBS.pop(sched_id, None)
        if job:
            try:
                job.schedule_removal()
            except Exception:
                pass
        try:
            row = SESSION.query(GoodnightSchedule).get(sched_id)
            if row and row.active:
                row.active = False
                SESSION.commit()
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()


def _schedule_next_tick(job_queue, sched_id: int, run_at_ts: float):
    delay = max(0.5, run_at_ts - time.time())
    with _G9_LOCK:
        old_job = _ACTIVE_JOBS.pop(sched_id, None)
        if old_job:
            try:
                old_job.schedule_removal()
            except Exception:
                pass
        new_job = job_queue.run_once(
            _goodnight_reminder_job,
            when=delay,
            context=sched_id,
            name=f"goodnight_{sched_id}",
        )
        _ACTIVE_JOBS[sched_id] = new_job


def _goodnight_reminder_job(context: CallbackContext):
    sched_id = context.job.context
    now_ts = time.time()

    with _G9_LOCK:
        try:
            row = SESSION.query(GoodnightSchedule).get(sched_id)
            if not row or not row.active:
                _ACTIVE_JOBS.pop(sched_id, None)
                return
            owner_id = int(row.owner_id)
            target_id = int(row.target_id)
            target_username = row.target_username or ""
            interval_sec = float(row.interval_sec or 0.0)
            end_ts = float(row.end_ts or 0.0)
            sent_count = int(row.sent_count or 0)
        except Exception as exc:
            LOGGER.warning(f"[Goodnight] Lỗi đọc lịch #{sched_id}: {exc}")
            SESSION.rollback()
            return
        finally:
            SESSION.remove()

    # Nếu là lịch lặp và đã quá thời hạn -> kết thúc
    if interval_sec > 0 and now_ts > (end_ts + 2.0):
        _mark_schedule_inactive(sched_id)
        return

    wish_text = _build_unique_goodnight_message(target_id, target_username)

    try:
        context.bot.send_message(
            chat_id=target_id,
            text=wish_text,
            skip_cleanup=True,
        )
    except (Unauthorized, BadRequest) as exc:
        LOGGER.warning(f"[Goodnight] Không thể gửi PM cho {target_id} (lịch #{sched_id}): {exc}")
        _mark_schedule_inactive(sched_id)
        try:
            context.bot.send_message(
                chat_id=owner_id,
                text=(
                    f"⚠️ <b>Lịch nhắc ngủ #{sched_id} đã dừng</b>\n"
                    f"Không thể gửi tin nhắn riêng cho <code>{target_id}</code> "
                    f"(người nhận chưa bấm /start với bot hoặc đã chặn bot)."
                ),
                parse_mode=ParseMode.HTML,
                skip_cleanup=True,
            )
        except Exception:
            pass
        return
    except Exception as exc:
        LOGGER.warning(f"[Goodnight] Lỗi gửi tin nhắn lịch #{sched_id}: {exc}")
        if interval_sec > 0 and (now_ts + interval_sec) <= end_ts:
            _schedule_next_tick(context.job_queue, sched_id, now_ts + interval_sec)
        else:
            _mark_schedule_inactive(sched_id)
        return

    new_sent_count = sent_count + 1
    with _G9_LOCK:
        try:
            row = SESSION.query(GoodnightSchedule).get(sched_id)
            if row:
                row.sent_count = new_sent_count
                if interval_sec <= 0 or (now_ts + interval_sec) > (end_ts + 1.0):
                    row.active = False
                SESSION.commit()
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()

    if interval_sec > 0 and (now_ts + interval_sec) <= (end_ts + 1.0):
        _schedule_next_tick(context.job_queue, sched_id, now_ts + interval_sec)
    else:
        with _G9_LOCK:
            _ACTIVE_JOBS.pop(sched_id, None)


def _restore_pending_schedules():
    if not updater or not updater.job_queue:
        return
    now_ts = time.time()
    restored = 0
    with _G9_LOCK:
        try:
            rows = (
                SESSION.query(GoodnightSchedule)
                .filter(GoodnightSchedule.active.is_(True))
                .all()
            )
            for row in rows:
                if row.interval_sec <= 0:
                    if row.start_ts < (now_ts - 300):
                        row.active = False
                        continue
                    next_ts = max(now_ts + 2.0, row.start_ts)
                else:
                    if row.end_ts <= now_ts:
                        row.active = False
                        continue
                    next_ts = max(now_ts + 2.0, row.start_ts)
                _schedule_next_tick(updater.job_queue, row.id, next_ts)
                restored += 1
            SESSION.commit()
        except Exception as exc:
            LOGGER.warning(f"[Goodnight] Lỗi khôi phục lịch nhắc ngủ: {exc}")
            SESSION.rollback()
        finally:
            SESSION.remove()
    if restored:
        LOGGER.info(f"[Goodnight] Đã khôi phục {restored} lịch nhắc ngủ từ PostgreSQL.")


# ==============================================================================
# CÁC LỆNH TRONG CHAT RIÊNG (CHỈ OWNER / CO-OWNER)
# ==============================================================================
def g9_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args or []

    if not chat or not user or not message:
        return
    if chat.type != "private":
        return
    if not is_bot_owner(user.id):
        return

    if len(args) < 2:
        message.reply_text(
            "🌙 <b>LỆNH NHẮC NGỦ NGON (/g9)</b>\n\n"
            "• <b>Cú pháp:</b>\n"
            "<code>/g9 &lt;@username/id&gt; &lt;thời_gian&gt; [số_lần/phút] [thời_hạn]</code>\n\n"
            "• <b>Ví dụ:</b>\n"
            "  – Nhắc 1 lần lúc 23:00: <code>/g9 @juleschulz 23:00</code>\n"
            "  – Nhắc 2 lần/phút trong 15 phút: <code>/g9 @juleschulz 23:00 2 15m</code>\n"
            "  – Nhắc 1 lần/phút đến 23:30: <code>/g9 8230693625 23:00 1 23:30</code>\n"
            "  – Nhắc sau 10 giây (test): <code>/g9 @juleschulz 10s</code>\n\n"
            "• <b>Quản lý:</b> <code>/g9list</code> • <code>/g9cancel &lt;id|all&gt;</code> • <code>/g9test &lt;@username/id&gt;</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    target_id, target_username = _resolve_target_user(context.bot, args[0])
    if not target_id:
        message.reply_text(
            f"❌ Không tìm thấy ID Telegram của <code>{html.escape(args[0])}</code>.\n"
            f"Hãy thử nhập trực tiếp <b>ID Telegram</b> của người đó.",
            parse_mode=ParseMode.HTML,
        )
        return

    now_dt = datetime.datetime.now(VN_TZ)
    start_dt = _parse_time_spec(args[1], now_dt)
    if not start_dt:
        message.reply_text(
            "❌ Định dạng <code>thời_gian</code> không hợp lệ.\n"
            "Hỗ trợ: <code>HH:MM</code> (vd <code>23:00</code>), <code>HH:MM-DD/MM</code>, hoặc tương đối như <code>10s</code>, <code>5m</code>, <code>1h</code>.",
            parse_mode=ParseMode.HTML,
        )
        return

    per_min = 0.0
    interval_sec = 0.0
    end_dt = start_dt

    if len(args) >= 4:
        try:
            per_min = float(args[2].replace(",", "."))
            if per_min <= 0 or per_min > MAX_REMINDERS_PER_MIN:
                raise ValueError
        except ValueError:
            message.reply_text(
                f"❌ <code>số lần nhắc/phút</code> phải là số lớn hơn 0 và tối đa <b>{int(MAX_REMINDERS_PER_MIN)}</b> lần/phút.",
                parse_mode=ParseMode.HTML,
            )
            return

        interval_sec = max(MIN_INTERVAL_SECONDS, 60.0 / per_min)
        end_dt = _parse_time_spec(args[3], start_dt)
        if not end_dt or end_dt <= start_dt:
            message.reply_text(
                "❌ <code>thời_hạn</code> không hợp lệ hoặc nhỏ hơn thời gian bắt đầu.\n"
                "Ví dụ: <code>15m</code>, <code>1h</code>, hoặc mốc giờ như <code>23:30</code>.",
                parse_mode=ParseMode.HTML,
            )
            return
    elif len(args) == 3:
        message.reply_text(
            "⚠️ Nếu muốn nhắc lặp lại, hãy nhập đủ cả <b>số lần nhắc/phút</b> và <b>thời hạn</b>.\n"
            "Ví dụ: <code>/g9 @juleschulz 23:00 1 15m</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    with _G9_LOCK:
        try:
            sched = GoodnightSchedule(
                owner_id=user.id,
                target_id=target_id,
                target_username=target_username,
                start_ts=start_dt.timestamp(),
                end_ts=end_dt.timestamp(),
                interval_sec=interval_sec,
                per_min=per_min,
            )
            SESSION.add(sched)
            SESSION.commit()
            sched_id = sched.id
        except (OperationalError, PendingRollbackError) as exc:
            SESSION.rollback()
            message.reply_text(f"❌ Lỗi lưu lịch vào PostgreSQL: <code>{html.escape(str(exc))}</code>", parse_mode=ParseMode.HTML)
            return
        finally:
            SESSION.remove()

    _schedule_next_tick(context.job_queue, sched_id, start_dt.timestamp())

    target_label = f"@{html.escape(target_username)} (<code>{target_id}</code>)" if target_username else f"<code>{target_id}</code>"
    mode_label = (
        "✨ <i>Chế độ đặc biệt (anh – em, dịu dàng)</i>"
        if _is_special_target(target_id, target_username)
        else "💬 <i>Chế độ lời chúc chung</i>"
    )
    start_str = start_dt.strftime("%H:%M:%S %d/%m/%Y")

    if interval_sec > 0:
        end_str = end_dt.strftime("%H:%M:%S %d/%m/%Y")
        repeat_line = f"• <b>Lặp lại:</b> {per_min:g} lần/phút (mỗi {interval_sec:g}s) đến <b>{end_str}</b>\n"
    else:
        repeat_line = "• <b>Chế độ gửi:</b> Nhắc 1 lần duy nhất\n"

    message.reply_text(
        f"🌙 <b>ĐÃ TẠO LỊCH NHẮC NGỦ #{sched_id}</b>\n\n"
        f"• <b>Người nhận:</b> {target_label}\n"
        f"• <b>Bắt đầu:</b> <b>{start_str}</b> (UTC+7)\n"
        f"{repeat_line}"
        f"• <b>Phong cách:</b> {mode_label}\n\n"
        f"<i>Hủy lịch bằng lệnh:</i> <code>/g9cancel {sched_id}</code>",
        parse_mode=ParseMode.HTML,
    )


def g9_list_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or not message or chat.type != "private":
        return
    if not is_bot_owner(user.id):
        return

    with _G9_LOCK:
        try:
            rows = (
                SESSION.query(GoodnightSchedule)
                .filter(GoodnightSchedule.active.is_(True))
                .order_by(GoodnightSchedule.start_ts.asc())
                .all()
            )
            items = [
                (r.id, r.target_id, r.target_username, r.start_ts, r.end_ts, r.per_min, r.sent_count)
                for r in rows
            ]
        except Exception:
            SESSION.rollback()
            items = []
        finally:
            SESSION.remove()

    if not items:
        message.reply_text("🌙 Hiện chưa có lịch nhắc ngủ nào đang hoạt động.")
        return

    lines = ["🌙 <b>DANH SÁCH LỊCH NHẮC NGỦ ĐANG CHẠY</b>\n"]
    for sid, tid, tuname, st, et, pmin, scount in items:
        st_str = datetime.datetime.fromtimestamp(st, VN_TZ).strftime("%H:%M %d/%m")
        t_lbl = f"@{html.escape(tuname)}" if tuname else f"<code>{tid}</code>"
        if pmin and pmin > 0:
            et_str = datetime.datetime.fromtimestamp(et, VN_TZ).strftime("%H:%M %d/%m")
            info = f"{pmin:g} lần/phút tới {et_str} (đã gửi {scount})"
        else:
            info = "1 lần duy nhất"
        lines.append(f"• <b>#{sid}</b> | {t_lbl} | {st_str} — {info}")

    lines.append("\n<i>Dùng</i> <code>/g9cancel &lt;id|all&gt;</code> <i>để hủy.</i>")
    message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


def g9_cancel_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args or []

    if not chat or not user or not message or chat.type != "private":
        return
    if not is_bot_owner(user.id):
        return

    if not args:
        message.reply_text("Cú pháp: <code>/g9cancel &lt;id&gt;</code> hoặc <code>/g9cancel all</code>", parse_mode=ParseMode.HTML)
        return

    if args[0].lower() == "all":
        count = 0
        with _G9_LOCK:
            try:
                rows = (
                    SESSION.query(GoodnightSchedule)
                    .filter(GoodnightSchedule.active.is_(True))
                    .all()
                )
                for r in rows:
                    r.active = False
                    job = _ACTIVE_JOBS.pop(r.id, None)
                    if job:
                        try:
                            job.schedule_removal()
                        except Exception:
                            pass
                    count += 1
                SESSION.commit()
            except Exception:
                SESSION.rollback()
            finally:
                SESSION.remove()
        message.reply_text(f"🛑 Đã hủy toàn bộ <b>{count}</b> lịch nhắc ngủ đang chạy.", parse_mode=ParseMode.HTML)
        return

    try:
        sched_id = int(args[0].lstrip("#"))
    except ValueError:
        message.reply_text("❌ ID lịch không hợp lệ.")
        return

    _mark_schedule_inactive(sched_id)
    message.reply_text(f"🛑 Đã hủy lịch nhắc ngủ <b>#{sched_id}</b>.", parse_mode=ParseMode.HTML)


def g9_test_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    args = context.args or []

    if not chat or not user or not message or chat.type != "private":
        return
    if not is_bot_owner(user.id):
        return

    if not args:
        message.reply_text("Cú pháp: <code>/g9test &lt;@username/id&gt;</code>", parse_mode=ParseMode.HTML)
        return

    target_id, target_username = _resolve_target_user(context.bot, args[0])
    if not target_id:
        message.reply_text("❌ Không tìm thấy người dùng này.")
        return

    wish = _build_unique_goodnight_message(target_id, target_username)
    try:
        context.bot.send_message(chat_id=target_id, text=wish, skip_cleanup=True)
        message.reply_text(
            f"✅ Đã gửi thử tới <code>{target_id}</code>:\n\n<i>{html.escape(wish)}</i>",
            parse_mode=ParseMode.HTML,
        )
    except (Unauthorized, BadRequest) as exc:
        message.reply_text(
            f"❌ Không thể gửi PM cho <code>{target_id}</code> ({html.escape(str(exc))}).\n"
            f"Người nhận cần bấm /start với bot trước.",
            parse_mode=ParseMode.HTML,
        )


# Không khai báo __help__ để module riêng tư này không xuất hiện trong menu /help của nhóm
G9_HANDLER = CommandHandler("g9", g9_command, filters=Filters.chat_type.private, run_async=True)
G9_LIST_HANDLER = CommandHandler("g9list", g9_list_command, filters=Filters.chat_type.private, run_async=True)
G9_CANCEL_HANDLER = CommandHandler("g9cancel", g9_cancel_command, filters=Filters.chat_type.private, run_async=True)
G9_TEST_HANDLER = CommandHandler("g9test", g9_test_command, filters=Filters.chat_type.private, run_async=True)

dispatcher.add_handler(G9_HANDLER)
dispatcher.add_handler(G9_LIST_HANDLER)
dispatcher.add_handler(G9_CANCEL_HANDLER)
dispatcher.add_handler(G9_TEST_HANDLER)

__handlers__ = [G9_HANDLER, G9_LIST_HANDLER, G9_CANCEL_HANDLER, G9_TEST_HANDLER]

_restore_pending_schedules()
