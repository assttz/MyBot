import html
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from typing import Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from requests.adapters import HTTPAdapter
from sqlalchemy import Boolean, Column, String
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import InputMediaPhoto, MessageEntity, ParseMode, Update
from telegram.ext import CallbackContext, CommandHandler, Filters, MessageHandler
from telegram.utils.helpers import mention_html

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

from FallenRobot import LOGGER, PRIMARY_OWNER_ID, dispatcher, notify_primary_owner
from FallenRobot.modules.helper_funcs.chat_status import user_admin
from FallenRobot.modules.sql import BASE, SESSION

# ==============================================================================
# CẤU HÌNH API KEYS TỪ BIẾN MÔI TRƯỜNG RENDER (KHÔNG GẮN KEY CỨNG TRONG CODE)
# ==============================================================================
_RAW_COBALT_URLS = os.environ.get("COBALT_API_URL", "").strip()
COBALT_API_URLS: List[str] = [
    u.strip().rstrip("/") for u in _RAW_COBALT_URLS.split(",") if u.strip()
]
COBALT_API_KEY = os.environ.get("COBALT_API_KEY", "").strip()

SOCIALAPIS_API_KEY = os.environ.get("SOCIALAPIS_API_KEY", "").strip()
SOCIALAPIS_BASE_URL = (
    os.environ.get("SOCIALAPIS_BASE_URL", "").strip().rstrip("/")
    or "https://api.socialapis.io/v1"
)

APIFY_API_KEY = os.environ.get("APIFY_API_KEY", "").strip()
RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY", "").strip()

_RAW_RAPID_HOSTS = (
    os.environ.get("RAPIDAPI_HOSTS", "").strip()
    or os.environ.get("RAPIDAPI_HOST", "").strip()
)
RAPIDAPI_HOSTS: List[str] = [
    h.strip()
    for h in _RAW_RAPID_HOSTS.split(",")
    if h.strip() and "network-as-code" not in h.strip()
] or ["social-download-all-in-one.p.rapidapi.com"]

MAX_DOWNLOAD_BYTES = 32 * 1024 * 1024
MAX_AUDIO_DOWNLOAD_BYTES = 15 * 1024 * 1024
DL_USER_COOLDOWN = 5.0
_DL_SEMAPHORE = threading.Semaphore(2)

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)
_MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Mobile Safari/537.36"
)


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL (TRẠNG THÁI BẬT/TẮT THEO NHÓM - MẶC ĐỊNH BẬT)
# ==============================================================================
class SocialDLSettings(BASE):
    __tablename__ = "social_dl_settings"

    chat_id = Column(String(20), primary_key=True)
    enabled = Column(Boolean, default=True)

    def __init__(self, chat_id, enabled=True):
        self.chat_id = str(chat_id)
        self.enabled = enabled


SocialDLSettings.__table__.create(checkfirst=True)

_SETTINGS_LOCK = threading.RLock()
_DISABLED_CHATS: Set[str] = set()


def _load_disabled_chats():
    global _DISABLED_CHATS
    with _SETTINGS_LOCK:
        try:
            rows = (
                SESSION.query(SocialDLSettings)
                .filter(SocialDLSettings.enabled.is_(False))
                .all()
            )
            _DISABLED_CHATS = {str(r.chat_id) for r in rows}
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()


_load_disabled_chats()


def is_autodl_enabled(chat_id: int) -> bool:
    return str(chat_id) not in _DISABLED_CHATS


def set_autodl_enabled(chat_id: int, enabled: bool):
    cid_str = str(chat_id)
    with _SETTINGS_LOCK:
        try:
            row = SESSION.query(SocialDLSettings).get(cid_str)
            if not row:
                row = SocialDLSettings(cid_str, enabled=enabled)
                SESSION.add(row)
            else:
                row.enabled = enabled
            SESSION.commit()
            if enabled:
                _DISABLED_CHATS.discard(cid_str)
            else:
                _DISABLED_CHATS.add(cid_str)
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()


# ==============================================================================
# CẢNH BÁO LỖI API VỀ OWNER CHÍNH, CHỐNG SPAM & XOAY VÒNG CHIA TẢI
# ==============================================================================
_ERR_LOCK = threading.RLock()
_LAST_ERR_TS: Dict[str, float] = {}
_USER_CD_LOCK = threading.RLock()
_USER_LAST_DL: Dict[Tuple[int, int], float] = {}
_IN_FLIGHT_URLS: Set[Tuple[int, str]] = set()

_ROTATE_LOCK = threading.RLock()
_COBALT_IDX = 0
_RAPID_IDX = 0
_GENERAL_POOL_IDX = 0


def _report_dl_api_error(bot, provider: str, detail: str):
    LOGGER.warning(f"[SocialDL] Lỗi {provider}: {detail}")
    if not PRIMARY_OWNER_ID or not bot:
        return
    now = time.time()
    key = f"social_dl:{provider}"
    with _ERR_LOCK:
        if (now - _LAST_ERR_TS.get(key, 0.0)) < 1800.0:
            return
        if len(_LAST_ERR_TS) > 50:
            _LAST_ERR_TS.clear()
        _LAST_ERR_TS[key] = now

    msg = (
        f"⚠️ <b>CẢNH BÁO LỖI — MODULE TỰ ĐỘNG TẢI MEDIA (SOCIAL DL)</b>\n\n"
        f"• <b>Nguồn API:</b> {html.escape(provider)}\n"
        f"• <b>Chi tiết:</b> <code>{html.escape((detail or '')[:260])}</code>"
    )
    try:
        notify_primary_owner(bot, msg, parse_mode=ParseMode.HTML)
    except Exception:
        pass


def _check_user_dl_cooldown(chat_id: int, user_id: int) -> bool:
    now = time.time()
    key = (chat_id, user_id)
    with _USER_CD_LOCK:
        if (now - _USER_LAST_DL.get(key, 0.0)) < DL_USER_COOLDOWN:
            return False
        if len(_USER_LAST_DL) > 3000:
            expired = [k for k, ts in _USER_LAST_DL.items() if (now - ts) >= DL_USER_COOLDOWN]
            for k in expired:
                _USER_LAST_DL.pop(k, None)
        _USER_LAST_DL[key] = now
        return True


# ==============================================================================
# NHẬN DIỆN, CHUẨN HÓA & MỞ RỘNG LINK MẠNG XÃ HỘI
# ==============================================================================
SUPPORTED_URL_REGEX = re.compile(
    r"((?:https?://)?(?:[a-z0-9-]+\.)*"
    r"(?:tiktok\.com|douyin\.com|iesdouyin\.com|"
    r"twitter\.com|x\.com|fxtwitter\.com|vxtwitter\.com|fixupx\.com|twittpr\.com|"
    r"instagram\.com|instagr\.am|ddinstagram\.com|kkinstagram\.com|instafix\.app|"
    r"facebook\.com|fb\.watch|fb\.com|"
    r"reddit\.com|redd\.it|"
    r"threads\.net|threads\.com|"
    r"capcut\.com|soundcloud\.com|spotify\.com|spotify\.link|"
    r"youtube\.com/shorts|youtu\.be|"
    r"pinterest\.com|pin\.it|"
    r"bilibili\.com|b23\.tv|"
    r"xiaohongshu\.com|xhslink\.com)"
    r"/[^\s<>\"']+)",
    flags=re.IGNORECASE,
)

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "igsh",
    "igshid",
    "fbclid",
    "_r",
    "_t",
    "is_from_webapp",
    "sender_device",
    "share_app_id",
    "tt_from",
    "u_code",
    "si",
    "feature",
    "mibextid",
}


def _normalize_url(raw_url: str) -> str:
    u = (raw_url or "").strip().rstrip(".,;:!?)\"'")
    if u and not u.lower().startswith(("http://", "https://")):
        u = "https://" + u

    u = re.sub(
        r"://(?:www\.)?(?:fxtwitter|vxtwitter|fixupx|twittpr)\.com/",
        "://x.com/",
        u,
        flags=re.IGNORECASE,
    )
    u = re.sub(
        r"://(?:www\.|d\.)?(?:ddinstagram|kkinstagram)\.com/|://(?:www\.)?instafix\.app/",
        "://www.instagram.com/",
        u,
        flags=re.IGNORECASE,
    )
    u = re.sub(
        r"://(?:m\.|mbasic\.|web\.)facebook\.com/",
        "://www.facebook.com/",
        u,
        flags=re.IGNORECASE,
    )
    return u


def _extract_supported_url_from_message(message) -> Optional[str]:
    candidates: List[str] = []

    raw_text = (message.text or message.caption or "").strip()
    if raw_text:
        candidates.append(raw_text)

    for ent_dict in (
        message.parse_entities([MessageEntity.URL, MessageEntity.TEXT_LINK]),
        message.parse_caption_entities([MessageEntity.URL, MessageEntity.TEXT_LINK]),
    ):
        for ent, ent_text in ent_dict.items():
            if ent.url:
                candidates.append(ent.url)
            if ent_text:
                candidates.append(ent_text)

    for item in candidates:
        m = SUPPORTED_URL_REGEX.search(item)
        if m:
            return _normalize_url(m.group(1))
    return None


def _strip_tracking_query(url: str) -> str:
    try:
        parsed = urlparse(url)
        if not parsed.query:
            return url
        kept = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if k.lower() not in _TRACKING_PARAMS
        ]
        return urlunparse(parsed._replace(query=urlencode(kept)))
    except Exception:
        return url


def _detect_platform(url: str) -> str:
    u = url.lower()
    if "tiktok.com" in u:
        return "TikTok"
    if "douyin.com" in u or "iesdouyin.com" in u:
        return "Douyin"
    if "x.com" in u or "twitter.com" in u:
        return "X (Twitter)"
    if "instagram.com" in u or "instagr.am" in u:
        return "Instagram"
    if "facebook.com" in u or "fb.watch" in u or "fb.com" in u:
        return "Facebook"
    if "reddit.com" in u or "redd.it" in u:
        return "Reddit"
    if "threads.net" in u or "threads.com" in u:
        return "Threads"
    if "capcut.com" in u:
        return "CapCut"
    if "soundcloud.com" in u:
        return "SoundCloud"
    if "spotify.com" in u or "spotify.link" in u:
        return "Spotify"
    if "youtube.com" in u or "youtu.be" in u:
        return "YouTube"
    if "pinterest.com" in u or "pin.it" in u:
        return "Pinterest"
    if "bilibili.com" in u or "b23.tv" in u:
        return "Bilibili"
    if "xiaohongshu.com" in u or "xhslink.com" in u:
        return "Xiaohongshu"
    return "Social"


def _expand_short_url(url: str) -> str:
    if not re.search(
        r"(?:vt\.|vm\.|v\.|t\.)(?:tiktok|douyin)\.com|on\.soundcloud\.com|spotify\.link|fb\.watch|fb\.com|redd\.it|instagr\.am|pin\.it|b23\.tv|xhslink\.com|youtu\.be|/share/",
        url,
        flags=re.IGNORECASE,
    ):
        return _strip_tracking_query(url)
    try:
        resp = _HTTP_SESSION.get(
            url,
            headers={"User-Agent": _DEFAULT_UA},
            timeout=12,
            allow_redirects=True,
        )
        final_url = _normalize_url(_strip_tracking_query(resp.url or ""))
        if final_url and final_url.startswith("http") and "login.php" not in final_url:
            return final_url
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Không bung được link rút gọn {url}: {exc}")
    return _strip_tracking_query(url)


# ==============================================================================
# TẦNG 1: CÁC BỘ PHÂN GIẢI CHUYÊN BIỆT MIỄN PHÍ (ZERO-KEY & DIRECT SCRAPERS)
# ==============================================================================
def _resolve_tiktok_or_douyin_tikwm(url: str, platform: str) -> Optional[dict]:
    for method in ("POST", "GET"):
        try:
            if method == "POST":
                resp = _HTTP_SESSION.post(
                    "https://www.tikwm.com/api/",
                    data={"url": url, "hd": 1},
                    headers={"User-Agent": _DEFAULT_UA},
                    timeout=14,
                )
            else:
                resp = _HTTP_SESSION.get(
                    "https://www.tikwm.com/api/",
                    params={"url": url, "hd": 1},
                    headers={"User-Agent": _DEFAULT_UA},
                    timeout=14,
                )
            if resp.status_code != 200:
                continue
            res = resp.json()
            if res.get("code") != 0 or not res.get("data"):
                continue

            d = res["data"]
            author = (
                (d.get("author") or {}).get("nickname")
                or (d.get("author") or {}).get("unique_id")
                or ""
            )
            caption = (d.get("title") or "").strip()

            images = d.get("images")
            if isinstance(images, list) and images:
                clean_imgs = [
                    f"https://www.tikwm.com{u}" if u.startswith("/") else u
                    for u in images
                    if isinstance(u, str) and u
                ]
                if clean_imgs:
                    return {
                        "media_type": "photos",
                        "urls": clean_imgs[:10],
                        "caption": caption,
                        "author": author,
                        "title": "",
                        "platform": platform,
                        "force_stream": True,
                    }

            video_url = d.get("play") or d.get("hdplay") or d.get("wmplay")
            if video_url:
                if video_url.startswith("/"):
                    video_url = f"https://www.tikwm.com{video_url}"
                return {
                    "media_type": "video",
                    "urls": [video_url],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": platform,
                }
        except Exception as exc:
            LOGGER.warning(f"[SocialDL] Lỗi TikWM ({method}): {exc}")
    return None


def _resolve_tiktok_lovetik_fallback(url: str, platform: str) -> Optional[dict]:
    try:
        resp = _HTTP_SESSION.post(
            "https://lovetik.com/api/ajax/search",
            data={"query": url},
            headers={
                "User-Agent": _DEFAULT_UA,
                "Origin": "https://lovetik.com",
                "Referer": "https://lovetik.com/",
            },
            timeout=25,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        if data.get("status") != "ok":
            return None

        caption = (data.get("desc") or "").strip()
        author = (data.get("author_name") or data.get("author") or "").strip()

        images = data.get("images")
        if isinstance(images, list) and images:
            img_urls = [x.get("url") if isinstance(x, dict) else x for x in images]
            img_urls = [u for u in img_urls if isinstance(u, str) and u.startswith("http")]
            if img_urls:
                return {
                    "media_type": "photos",
                    "urls": img_urls[:10],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": platform,
                    "force_stream": True,
                }

        links = data.get("links") or []
        for item in links:
            dl_url = item.get("a") or ""
            if dl_url.startswith("http") and "mp3" not in (item.get("t") or "").lower():
                return {
                    "media_type": "video",
                    "urls": [dl_url],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": platform,
                }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Lỗi LoveTik fallback: {exc}")
    return None


def _resolve_facebook_direct(url: str) -> Optional[dict]:
    """
    Trích xuất trực tiếp video/ảnh công khai từ Facebook (hỗ trợ /share/v/, /share/r/, /reel/, watch)
    bằng cách bóc tách dữ liệu nhúng và thẻ OpenGraph mà không cần API trung gian.
    """
    headers_list = [
        {
            "User-Agent": _DEFAULT_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8",
            "Sec-Fetch-Mode": "navigate",
        },
        {
            "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
            "Accept": "text/html,application/xhtml+xml",
        },
    ]

    for hdrs in headers_list:
        try:
            resp = _HTTP_SESSION.get(url, headers=hdrs, timeout=14, allow_redirects=True)
            if resp.status_code != 200:
                continue
            raw_html = resp.text
            unescaped = raw_html.replace("\\/", "/").replace("\\u0025", "%")

            title_m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', raw_html)
            desc_m = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', raw_html)
            caption = html.unescape(desc_m.group(1) if desc_m else (title_m.group(1) if title_m else "")).strip()
            if caption.lower() in ("facebook", "log into facebook", "đăng nhập facebook"):
                caption = ""

            vid_patterns = [
                r'"playable_url_quality_hd"\s*:\s*"(https://[^"]+)"',
                r'"browser_native_hd_url"\s*:\s*"(https://[^"]+)"',
                r'"playable_url"\s*:\s*"(https://[^"]+)"',
                r'"browser_native_sd_url"\s*:\s*"(https://[^"]+)"',
                r'<meta[^>]+property=["\']og:video(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
            ]
            for pat in vid_patterns:
                m = re.search(pat, unescaped)
                if m:
                    vid_url = html.unescape(m.group(1)).encode("utf-8").decode("unicode_escape", errors="ignore")
                    if vid_url.startswith("http") and ".mp4" in vid_url:
                        return {
                            "media_type": "video",
                            "urls": [vid_url],
                            "caption": caption,
                            "author": "",
                            "title": "",
                            "platform": "Facebook",
                            "force_stream": True,
                        }

            img_m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', raw_html)
            if img_m:
                img_url = html.unescape(img_m.group(1))
                if img_url.startswith("http") and "static.xx.fbcdn.net" not in img_url:
                    return {
                        "media_type": "photos",
                        "urls": [img_url],
                        "caption": caption,
                        "author": "",
                        "title": "",
                        "platform": "Facebook",
                        "force_stream": True,
                    }
        except Exception as exc:
            LOGGER.warning(f"[SocialDL] Facebook direct scraper lỗi: {exc}")
    return None


def _resolve_instagram_embed_proxy(url: str, proxy_domain: str) -> Optional[dict]:
    try:
        parsed = urlparse(url)
        if not parsed.path or parsed.path == "/":
            return None
        proxy_url = f"https://{proxy_domain}{parsed.path}"
        resp = _HTTP_SESSION.get(
            proxy_url,
            headers={
                "User-Agent": "TelegramBot (like TwitterBot)",
                "Accept": "text/html,application/xhtml+xml",
            },
            timeout=12,
            allow_redirects=True,
        )
        if resp.status_code != 200:
            return None

        html_txt = resp.text
        desc_m = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', html_txt)
        title_m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', html_txt)
        caption = html.unescape(desc_m.group(1)).strip() if desc_m else ""
        author = html.unescape(title_m.group(1)).strip() if title_m else ""

        vid_m = re.search(
            r'<meta[^>]+property=["\']og:video(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
            html_txt,
        )
        if vid_m:
            vid_url = html.unescape(vid_m.group(1))
            if vid_url.startswith("/"):
                vid_url = f"https://{proxy_domain}{vid_url}"
            if vid_url.startswith("http"):
                return {
                    "media_type": "video",
                    "urls": [vid_url],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": "Instagram",
                    "force_stream": True,
                }

        img_m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html_txt)
        if img_m:
            img_url = html.unescape(img_m.group(1))
            if img_url.startswith("/"):
                img_url = f"https://{proxy_domain}{img_url}"
            if img_url.startswith("http"):
                return {
                    "media_type": "photos",
                    "urls": [img_url],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": "Instagram",
                    "force_stream": True,
                }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Lỗi Embed Proxy ({proxy_domain}): {exc}")
    return None


def _resolve_twitter_fx(url: str) -> Optional[dict]:
    match = re.search(r"(?:twitter\.com|x\.com)/([^/]+)/status/(\d+)", url, flags=re.IGNORECASE)
    if not match:
        return None
    screen_name, status_id = match.group(1), match.group(2)

    for api_base in ("https://api.fxtwitter.com", "https://api.vxtwitter.com"):
        try:
            resp = _HTTP_SESSION.get(
                f"{api_base}/{screen_name}/status/{status_id}",
                headers={"User-Agent": _DEFAULT_UA},
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            data = resp.json()
            tweet = data.get("tweet") or data
            author_obj = tweet.get("author")
            author = (
                author_obj.get("name")
                if isinstance(author_obj, dict)
                else (tweet.get("user_name") or screen_name)
            )
            caption = (tweet.get("text") or "").strip()

            media = tweet.get("media") or {}
            videos = media.get("videos") or []
            if videos and videos[0].get("url"):
                return {
                    "media_type": "video",
                    "urls": [videos[0]["url"]],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": "X (Twitter)",
                }

            photos = media.get("photos") or []
            photo_urls = [p["url"] for p in photos if p.get("url")]
            if photo_urls:
                return {
                    "media_type": "photos",
                    "urls": photo_urls[:10],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": "X (Twitter)",
                    "force_stream": True,
                }

            ext_media = tweet.get("media_extended") or []
            vid_ext = [m["url"] for m in ext_media if m.get("type") in ("video", "gif") and m.get("url")]
            if vid_ext:
                return {
                    "media_type": "video",
                    "urls": [vid_ext[0]],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": "X (Twitter)",
                }
            img_ext = [m["url"] for m in ext_media if m.get("type") == "image" and m.get("url")]
            if img_ext:
                return {
                    "media_type": "photos",
                    "urls": img_ext[:10],
                    "caption": caption,
                    "author": author,
                    "title": "",
                    "platform": "X (Twitter)",
                    "force_stream": True,
                }
        except Exception as exc:
            LOGGER.warning(f"[SocialDL] Lỗi {api_base}: {exc}")
    return None


def _resolve_reddit_json(url: str) -> Optional[dict]:
    try:
        clean_url = url.split("?")[0].rstrip("/")
        resp = _HTTP_SESSION.get(
            f"{clean_url}.json",
            headers={"User-Agent": "Mozilla/5.0 (compatible; TelegramMediaBot/1.0)"},
            timeout=12,
        )
        if resp.status_code != 200:
            return None
        payload = resp.json()
        post = payload[0]["data"]["children"][0]["data"]
        title = (post.get("title") or "").strip()
        author = post.get("author") or ""

        secure_media = post.get("secure_media") or post.get("media") or {}
        reddit_vid = secure_media.get("reddit_video") or {}
        if reddit_vid.get("fallback_url"):
            return {
                "media_type": "video",
                "urls": [reddit_vid["fallback_url"]],
                "caption": title,
                "author": f"u/{author}" if author else "",
                "title": "",
                "platform": "Reddit",
            }

        post_url = post.get("url_overridden_by_dest") or post.get("url") or ""
        if re.search(r"\.(?:jpg|jpeg|png|webp)$", post_url, flags=re.IGNORECASE):
            return {
                "media_type": "photos",
                "urls": [post_url],
                "caption": title,
                "author": f"u/{author}" if author else "",
                "title": "",
                "platform": "Reddit",
                "force_stream": True,
            }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Lỗi Reddit JSON: {exc}")
    return None


def _resolve_pinterest_direct(url: str) -> Optional[dict]:
    try:
        resp = _HTTP_SESSION.get(
            url,
            headers={"User-Agent": _DEFAULT_UA},
            timeout=14,
            allow_redirects=True,
        )
        if resp.status_code != 200:
            return None
        html_txt = resp.text

        title_m = re.search(r'<meta property="og:title" content="([^"]+)"', html_txt)
        title = html.unescape(title_m.group(1)).strip() if title_m else ""

        mp4_matches = re.findall(r'"url"\s*:\s*"(https://v1\.pinimg\.com/videos/[^"]+\.mp4)"', html_txt)
        if mp4_matches:
            best_mp4 = next((u for u in mp4_matches if "720p" in u), mp4_matches[0])
            return {
                "media_type": "video",
                "urls": [best_mp4],
                "caption": title,
                "author": "",
                "title": "",
                "platform": "Pinterest",
            }

        img_m = re.search(r'<meta property="og:image" content="([^"]+)"', html_txt)
        if img_m:
            img_url = img_m.group(1)
            orig_url = re.sub(r"/\d+x/", "/originals/", img_url)
            return {
                "media_type": "photos",
                "urls": [orig_url],
                "caption": title,
                "author": "",
                "title": "",
                "platform": "Pinterest",
                "force_stream": True,
            }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Lỗi Pinterest direct: {exc}")
    return None



def _resolve_threads_direct(url: str) -> Optional[dict]:
    """Trích xuất trực tiếp video/ảnh công khai từ Threads bằng crawler User-Agent (OpenGraph)."""
    headers_list = [
        {
            "User-Agent": "TelegramBot (like TwitterBot)",
            "Accept": "text/html,application/xhtml+xml",
        },
        {
            "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
            "Accept": "text/html,application/xhtml+xml",
        },
    ]

    for hdrs in headers_list:
        try:
            resp = _HTTP_SESSION.get(url, headers=hdrs, timeout=14, allow_redirects=True)
            if resp.status_code != 200:
                continue
            html_txt = resp.text
            unescaped = html_txt.replace("\\/", "/").replace("\\u0025", "%")

            title_m = re.search(
                r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
                html_txt,
            )
            desc_m = re.search(
                r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']',
                html_txt,
            )
            author = html.unescape(title_m.group(1)).strip() if title_m else ""
            author = re.sub(r"\s+on\s+Threads.*$", "", author, flags=re.IGNORECASE).strip()
            if author.lower() in ("threads", "threads • log in"):
                author = ""
            caption = html.unescape(desc_m.group(1)).strip() if desc_m else ""

            vid_patterns = [
                r'<meta[^>]+property=["\']og:video(?::secure_url)?["\'][^>]+content=["\']([^"\']+)["\']',
                r'"video_versions"\s*:\s*\[\s*\{[^\}]*"url"\s*:\s*"(https://[^"]+)"',
            ]
            for pat in vid_patterns:
                vm = re.search(pat, unescaped)
                if vm:
                    vid_url = html.unescape(vm.group(1)).encode("utf-8").decode("unicode_escape", errors="ignore")
                    if vid_url.startswith("http"):
                        return {
                            "media_type": "video",
                            "urls": [vid_url],
                            "caption": caption,
                            "author": author,
                            "title": "",
                            "platform": "Threads",
                            "force_stream": True,
                        }

            img_m = re.search(
                r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
                html_txt,
            )
            if img_m:
                img_url = html.unescape(img_m.group(1))
                if img_url.startswith("http") and "static.cdninstagram.com" not in img_url:
                    return {
                        "media_type": "photos",
                        "urls": [img_url],
                        "caption": caption,
                        "author": author,
                        "title": "",
                        "platform": "Threads",
                        "force_stream": True,
                    }
        except Exception as exc:
            LOGGER.warning(f"[SocialDL] Threads direct scraper lỗi: {exc}")
    return None


# ==============================================================================
# TẢI TRỰC TIẾP AUDIO (SOUNDCLOUD & SPOTIFY) BẰNG YT-DLP RA BỘ NHỚ TẠM
# ==============================================================================
def _download_audio_via_ytdlp_bytes(search_or_url: str, platform: str) -> Optional[dict]:
    """
    Tải trực tiếp luồng audio (kể cả HLS/m3u8 của SoundCloud) qua yt-dlp ra tệp tạm /tmp,
    đọc vào BytesIO và xóa file tạm ngay lập tức để không tốn dung lượng đĩa.
    """
    if yt_dlp is None:
        return None

    tmp_dir = tempfile.mkdtemp(prefix="thu_aud_")
    out_tmpl = os.path.join(tmp_dir, "track.%(ext)s")
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 18,
        "max_filesize": MAX_AUDIO_DOWNLOAD_BYTES,
        "match_filter": yt_dlp.utils.match_filter_func("duration < 600"),
        "outtmpl": out_tmpl,
        "extractor_args": {
            "youtube": {
                "player_client": ["tv_embedded", "ios", "android"],
                "player_skip": ["webpage", "configs"],
            }
        },
        "format": "bestaudio[ext=m4a][filesize<15M]/bestaudio[abr<=128]/bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best",
        "http_headers": {"User-Agent": _DEFAULT_UA},
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(search_or_url, download=True)
            if not info:
                return None
            if "entries" in info and info["entries"]:
                info = next((e for e in info["entries"] if e), None)
                if not info:
                    return None

            downloaded_file = None
            for fname in os.listdir(tmp_dir):
                fpath = os.path.join(tmp_dir, fname)
                if os.path.isfile(fpath) and os.path.getsize(fpath) > 2048:
                    downloaded_file = fpath
                    break

            if not downloaded_file:
                return None

            if os.path.getsize(downloaded_file) > MAX_AUDIO_DOWNLOAD_BYTES:
                return None

            bio = BytesIO()
            with open(downloaded_file, "rb") as f:
                bio.write(f.read())

            ext = os.path.splitext(downloaded_file)[1].lstrip(".") or "m4a"
            if ext not in ("mp3", "m4a", "ogg", "opus", "wav"):
                ext = "m4a"
            bio.name = f"audio.{ext}"
            bio.seek(0)

            title = (info.get("title") or "Audio").strip()
            author = (info.get("uploader") or info.get("channel") or info.get("artist") or platform).strip()

            return {
                "media_type": "audio",
                "urls": ["local_bytes"],
                "audio_bytes": bio,
                "caption": title,
                "author": author,
                "title": title[:64],
                "platform": platform,
            }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Lỗi tải audio yt-dlp ({platform}): {exc}")
        return None
    finally:
        try:
            for fname in os.listdir(tmp_dir):
                os.remove(os.path.join(tmp_dir, fname))
            os.rmdir(tmp_dir)
        except Exception:
            pass


def _resolve_spotify_direct(url: str) -> Optional[dict]:
    """Lấy đủ tên bài hát + ca sĩ gốc từ Spotify rồi tải audio qua SoundCloud/YouTube."""
    track_title = ""
    artist_name = ""

    def _is_generic_spotify_title(t: str) -> bool:
        low = re.sub(r"\s+", " ", (t or "").strip().lower())
        return (
            not low
            or low in ("spotify", "spotify – web player", "spotify - web player", "web player")
            or low.startswith("spotify – web player")
            or low.startswith("spotify - web player")
        )

    # 1. Dùng User-Agent crawler (giống Telegram preview) để Spotify trả về HTML có OpenGraph
    crawler_uas = (
        "TelegramBot (like TwitterBot)",
        "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
    )
    for ua in crawler_uas:
        try:
            page = _HTTP_SESSION.get(
                url,
                headers={"User-Agent": ua, "Accept": "text/html,application/xhtml+xml"},
                timeout=10,
                allow_redirects=True,
            )
            if page.status_code != 200:
                continue
            html_txt = page.text

            og_title = re.search(
                r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
                html_txt,
            )
            if og_title:
                cand = html.unescape(og_title.group(1)).strip()
                if not _is_generic_spotify_title(cand):
                    track_title = cand

            og_desc = re.search(
                r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']',
                html_txt,
            )
            if og_desc:
                desc_txt = html.unescape(og_desc.group(1)).strip()
                parts = [p.strip() for p in re.split(r"[·•]", desc_txt) if p.strip()]
                if parts and not parts[0].lower().startswith("listen to "):
                    artist_name = parts[0]

            if not track_title or not artist_name:
                tm = re.search(r"<title>([^<]+)</title>", html_txt)
                if tm:
                    raw_t = html.unescape(tm.group(1)).strip()
                    if not _is_generic_spotify_title(raw_t):
                        raw_t = re.sub(r"\s*\|\s*Spotify.*$", "", raw_t, flags=re.IGNORECASE).strip()
                        m_by = re.split(
                            r"\s*[-–|]\s*song(?:\s+and\s+lyrics)?\s+by\s+",
                            raw_t,
                            maxsplit=1,
                            flags=re.IGNORECASE,
                        )
                        if len(m_by) == 2:
                            if not track_title and not _is_generic_spotify_title(m_by[0]):
                                track_title = m_by[0].strip()
                            if not artist_name:
                                artist_name = m_by[1].strip()
                        elif not track_title and not _is_generic_spotify_title(raw_t):
                            track_title = raw_t

            if track_title:
                break
        except Exception:
            continue

    # 2. Dự phòng oEmbed nếu không đọc được từ OpenGraph
    if not track_title:
        try:
            resp = _HTTP_SESSION.get(
                "https://open.spotify.com/oembed",
                params={"url": url},
                headers={"User-Agent": _DEFAULT_UA},
                timeout=10,
            )
            if resp.status_code == 200:
                meta = resp.json()
                cand = (meta.get("title") or "").strip()
                if not _is_generic_spotify_title(cand):
                    track_title = cand
        except Exception:
            pass

    if not track_title:
        return None

    search_query = f"{track_title} {artist_name}".strip()

    for search_prefix in (f"scsearch1:{search_query}", f"ytsearch1:{search_query} official audio"):
        res = _download_audio_via_ytdlp_bytes(search_prefix, "Spotify")
        if res:
            res["title"] = track_title[:64]
            res["caption"] = track_title
            if artist_name:
                res["author"] = artist_name
            return res
    return None


def _resolve_soundcloud_direct(url: str) -> Optional[dict]:
    return _download_audio_via_ytdlp_bytes(url, "SoundCloud")


# ==============================================================================
# TẦNG 2: CÁC NGUỒN ĐA NỀN TẢNG (COBALT / SOCIALAPIS / RAPIDAPI / YT-DLP / APIFY)
# ==============================================================================
def _resolve_via_ytdlp(bot, url: str, platform: str) -> Optional[dict]:
    if yt_dlp is None or platform in ("Spotify", "SoundCloud"):
        return None

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 15,
        "extract_flat": False,
        "extractor_args": {
            "youtube": {
                "player_client": ["tv_embedded", "ios", "android"],
                "player_skip": ["webpage", "configs"],
            }
        },
        "format": "best[ext=mp4][filesize<48M]/best[ext=mp4][height<=720]/best[height<=720]/best",
        "http_headers": {"User-Agent": _DEFAULT_UA},
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return None

            if "entries" in info and info["entries"]:
                info = next((e for e in info["entries"] if e), None)
                if not info:
                    return None

            media_url = info.get("url")
            if not media_url and info.get("requested_formats"):
                media_url = info["requested_formats"][0].get("url")
            if not media_url:
                return None

            title = (info.get("title") or info.get("description") or "").strip()
            author = (info.get("uploader") or info.get("channel") or info.get("creator") or "").strip()

            return {
                "media_type": "video",
                "urls": [media_url],
                "caption": title,
                "author": author,
                "title": title[:64],
                "platform": platform,
                "force_stream": True,
            }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] yt-dlp lỗi với {url}: {exc}")
    return None


def _resolve_via_socialapis(bot, url: str, platform: str) -> Optional[dict]:
    if not SOCIALAPIS_API_KEY:
        return None

    headers = {
        "Authorization": f"Bearer {SOCIALAPIS_API_KEY}",
        "x-api-key": SOCIALAPIS_API_KEY,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": _DEFAULT_UA,
    }

    endpoints = [
        f"{SOCIALAPIS_BASE_URL}/download",
        f"{SOCIALAPIS_BASE_URL}/social/download",
    ]
    last_err = ""

    for ep in endpoints:
        try:
            resp = _HTTP_SESSION.post(ep, headers=headers, json={"url": url}, timeout=20)
            if resp.status_code == 404:
                continue
            if resp.status_code != 200:
                last_err = f"HTTP {resp.status_code}: {resp.text[:140]}"
                continue

            payload = resp.json()
            data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
            if not isinstance(data, dict):
                continue

            title = (data.get("title") or data.get("caption") or data.get("description") or "").strip()
            author = (data.get("author") or data.get("username") or "").strip()

            medias = data.get("medias") or data.get("links") or []
            if isinstance(medias, list) and medias:
                if platform in ("SoundCloud", "Spotify"):
                    aud = next(
                        (m.get("url") for m in medias if isinstance(m, dict) and m.get("type") == "audio" and m.get("url")),
                        None,
                    )
                    if aud:
                        return {
                            "media_type": "audio",
                            "urls": [aud],
                            "caption": title,
                            "author": author,
                            "title": title or platform,
                            "platform": platform,
                            "force_stream": True,
                        }

                vids = [m.get("url") for m in medias if isinstance(m, dict) and m.get("type") == "video" and m.get("url")]
                if vids:
                    return {
                        "media_type": "video",
                        "urls": [vids[0]],
                        "caption": title,
                        "author": author,
                        "title": "",
                        "platform": platform,
                    }

                imgs = [m.get("url") for m in medias if isinstance(m, dict) and m.get("type") == "image" and m.get("url")]
                if imgs:
                    return {
                        "media_type": "photos",
                        "urls": imgs[:10],
                        "caption": title,
                        "author": author,
                        "title": "",
                        "platform": platform,
                        "force_stream": True,
                    }

            direct_vid = data.get("video") or data.get("video_url") or data.get("url")
            if isinstance(direct_vid, str) and direct_vid.startswith("http"):
                return {
                    "media_type": "audio" if platform in ("SoundCloud", "Spotify") else "video",
                    "urls": [direct_vid],
                    "caption": title,
                    "author": author,
                    "title": title or platform,
                    "platform": platform,
                    "force_stream": True,
                }

            direct_imgs = data.get("images") or data.get("photos")
            if isinstance(direct_imgs, list) and direct_imgs:
                valid_imgs = [u for u in direct_imgs if isinstance(u, str) and u.startswith("http")]
                if valid_imgs:
                    return {
                        "media_type": "photos",
                        "urls": valid_imgs[:10],
                        "caption": title,
                        "author": author,
                        "title": "",
                        "platform": platform,
                        "force_stream": True,
                    }
        except Exception as exc:
            last_err = str(exc)

    if last_err:
        _report_dl_api_error(bot, "SocialAPIs", last_err)
    return None


def _parse_cobalt_response(data: dict, base_url: str, platform: str, is_audio_only: bool) -> Optional[dict]:
    status = data.get("status")
    if status in ("tunnel", "redirect", "stream") and data.get("url"):
        media_url = data["url"]
        if media_url.startswith("/"):
            media_url = f"{base_url}{media_url}"
        return {
            "media_type": "audio" if is_audio_only else "video",
            "urls": [media_url],
            "caption": "",
            "author": "",
            "title": data.get("filename", ""),
            "platform": platform,
            "force_stream": True,
        }
    if status == "picker" and data.get("picker"):
        items = data["picker"]
        photo_urls = []
        for x in items:
            if x.get("type") == "photo" and x.get("url"):
                u = x["url"]
                photo_urls.append(f"{base_url}{u}" if u.startswith("/") else u)
        if photo_urls:
            return {
                "media_type": "photos",
                "urls": photo_urls[:10],
                "caption": "",
                "author": "",
                "title": "",
                "platform": platform,
                "force_stream": True,
            }
        first_vid = next((x["url"] for x in items if x.get("url")), None)
        if first_vid:
            if first_vid.startswith("/"):
                first_vid = f"{base_url}{first_vid}"
            return {
                "media_type": "video",
                "urls": [first_vid],
                "caption": "",
                "author": "",
                "title": "",
                "platform": platform,
                "force_stream": True,
            }
    return None


def _resolve_via_cobalt(bot, url: str, platform: str) -> Optional[dict]:
    global _COBALT_IDX
    if not COBALT_API_URLS or platform in ("YouTube", "Spotify"):
        return None

    with _ROTATE_LOCK:
        start_idx = _COBALT_IDX % len(COBALT_API_URLS)
        _COBALT_IDX += 1

    ordered_urls = COBALT_API_URLS[start_idx:] + COBALT_API_URLS[:start_idx]
    is_audio_only = platform == "SoundCloud"
    payload = {
        "url": url,
        "videoQuality": "720",
        "audioFormat": "mp3",
        "downloadMode": "audio" if is_audio_only else "auto",
        "filenameStyle": "basic",
    }

    last_err = ""
    for base_url in ordered_urls:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": _DEFAULT_UA,
        }
        if COBALT_API_KEY:
            headers["Authorization"] = f"Api-Key {COBALT_API_KEY}"

        for path in ("/", "/api/json"):
            try:
                resp = _HTTP_SESSION.post(
                    f"{base_url}{path}",
                    headers=headers,
                    json=payload,
                    timeout=20,
                )
                if resp.status_code == 404:
                    continue
                if resp.status_code != 200:
                    body_txt = resp.text[:180]
                    if not any(
                        ignored in body_txt
                        for ignored in ("error.api.link.invalid", "error.api.fetch.empty", "error.api.content")
                    ):
                        last_err = f"{base_url}{path} -> HTTP {resp.status_code}: {body_txt}"
                    break

                data = resp.json()
                parsed = _parse_cobalt_response(data, base_url, platform, is_audio_only)
                if parsed:
                    return parsed
                break
            except Exception as exc:
                last_err = f"{base_url}{path} -> {exc}"

    if last_err:
        _report_dl_api_error(bot, "Cobalt API", last_err)
    return None


def _resolve_via_rapidapi(bot, url: str, platform: str) -> Optional[dict]:
    global _RAPID_IDX
    if not RAPIDAPI_KEY:
        return None

    with _ROTATE_LOCK:
        start_idx = _RAPID_IDX % len(RAPIDAPI_HOSTS)
        _RAPID_IDX += 1

    ordered_hosts = RAPIDAPI_HOSTS[start_idx:] + RAPIDAPI_HOSTS[:start_idx]
    last_err = ""

    for host in ordered_hosts:
        endpoint = f"https://{host}/v1/social/autolink"
        headers = {
            "x-rapidapi-key": RAPIDAPI_KEY,
            "x-rapidapi-host": host,
            "Content-Type": "application/json",
        }
        for attempt in range(2):
            try:
                resp = _HTTP_SESSION.post(
                    endpoint, headers=headers, json={"url": url}, timeout=18
                )
                if resp.status_code in (502, 503, 504) and attempt == 0:
                    time.sleep(1.0)
                    continue
                if resp.status_code != 200:
                    last_err = f"{host} -> HTTP {resp.status_code}: {resp.text[:140]}"
                    break

                data = resp.json()
                medias = data.get("medias") or []
                if not medias:
                    break

                title = (data.get("title") or "").strip()
                author = (data.get("author") or "").strip()

                if platform in ("Spotify", "SoundCloud"):
                    aud = next(
                        (m["url"] for m in medias if m.get("type") == "audio" and m.get("url")),
                        None,
                    )
                    if aud:
                        return {
                            "media_type": "audio",
                            "urls": [aud],
                            "caption": title,
                            "author": author,
                            "title": title or platform,
                            "platform": platform,
                            "force_stream": True,
                        }

                vids = [m for m in medias if m.get("type") == "video" and m.get("url")]
                if vids:
                    best_vid = next(
                        (
                            v["url"]
                            for v in vids
                            if any(
                                tag in str(v.get("quality", "")).lower()
                                for tag in ("hd", "no_watermark", "720", "1080")
                            )
                        ),
                        vids[0]["url"],
                    )
                    return {
                        "media_type": "video",
                        "urls": [best_vid],
                        "caption": title,
                        "author": author,
                        "title": "",
                        "platform": platform,
                    }

                imgs = [m["url"] for m in medias if m.get("type") == "image" and m.get("url")]
                if imgs:
                    return {
                        "media_type": "photos",
                        "urls": imgs[:10],
                        "caption": title,
                        "author": author,
                        "title": "",
                        "platform": platform,
                        "force_stream": True,
                    }
                break
            except requests.exceptions.Timeout:
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                last_err = f"{host} -> Request timed out"
            except Exception as exc:
                last_err = f"{host} -> {exc}"
                break

    if last_err:
        _report_dl_api_error(bot, "RapidAPI", last_err)
    return None


def _resolve_via_apify(bot, url: str, platform: str) -> Optional[dict]:
    if not APIFY_API_KEY:
        return None

    actor_map = {
        "Instagram": ("apify~instagram-reel-scraper", {"username": [url], "resultsLimit": 1}),
        "Facebook": ("apify~facebook-reels-scraper", {"startUrls": [{"url": url}], "resultsLimit": 1}),
        "TikTok": ("clockworks~free-tiktok-scraper", {"postURLs": [url], "resultsPerPage": 1}),
    }

    actor_cfg = actor_map.get(platform)
    if not actor_cfg:
        return None

    actor_id, run_input = actor_cfg
    endpoint = (
        f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
        f"?token={APIFY_API_KEY}&timeout=24&memory=256"
    )
    try:
        resp = _HTTP_SESSION.post(endpoint, json=run_input, timeout=26)
        if resp.status_code not in (200, 201):
            _report_dl_api_error(bot, f"Apify ({platform})", f"HTTP {resp.status_code}: {resp.text[:140]}")
            return None

        items = resp.json()
        if not isinstance(items, list) or not items:
            return None

        item = items[0]
        caption = (
            item.get("caption")
            or item.get("text")
            or item.get("description")
            or item.get("title")
            or ""
        ).strip()
        author = (
            item.get("ownerUsername")
            or item.get("authorName")
            or (item.get("authorMeta") or {}).get("name")
            or ""
        )

        video_url = (
            item.get("videoUrl")
            or item.get("video_url")
            or item.get("playable_url")
            or item.get("downloadAddr")
        )
        if video_url:
            return {
                "media_type": "video",
                "urls": [video_url],
                "caption": caption,
                "author": author,
                "title": "",
                "platform": platform,
            }

        images = item.get("images") or item.get("displayUrl")
        if isinstance(images, str):
            images = [images]
        if isinstance(images, list) and images:
            return {
                "media_type": "photos",
                "urls": [u for u in images if isinstance(u, str)][:10],
                "caption": caption,
                "author": author,
                "title": "",
                "platform": platform,
                "force_stream": True,
            }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Apify ({platform}) lỗi với {url}: {exc}")
    return None


# ==============================================================================
# BỘ ĐIỀU PHỐI PHÂN TẢI THÔNG MINH (CHẠY SONG SONG THEO ĐỢT + XOAY VÒNG)
# ==============================================================================
def _race_resolvers(tasks: List[Tuple[str, Callable[[], Optional[dict]]]]) -> Optional[dict]:
    if not tasks:
        return None
    if len(tasks) == 1:
        try:
            return tasks[0][1]()
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        future_map = {pool.submit(fn): name for name, fn in tasks}
        for fut in as_completed(future_map):
            try:
                res = fut.result()
                if res and res.get("urls"):
                    LOGGER.info(f"[SocialDL] Trích xuất thành công qua nguồn: {future_map[fut]}")
                    return res
            except Exception:
                continue
    return None


def _resolve_social_media(bot, url: str, platform: str) -> Optional[dict]:
    global _GENERAL_POOL_IDX
    url = _expand_short_url(url)
    platform = _detect_platform(url)

    if platform in ("TikTok", "Douyin"):
        res = _race_resolvers(
            [
                ("TikWM", lambda: _resolve_tiktok_or_douyin_tikwm(url, platform)),
                ("LoveTik", lambda: _resolve_tiktok_lovetik_fallback(url, platform)),
            ]
        )
        if res:
            return res
    elif platform == "Facebook":
        fb_tasks: List[Tuple[str, Callable[[], Optional[dict]]]] = [
            ("FacebookDirect", lambda: _resolve_facebook_direct(url)),
        ]
        if yt_dlp is not None:
            fb_tasks.append(("yt-dlp", lambda: _resolve_via_ytdlp(bot, url, platform)))
        if SOCIALAPIS_API_KEY:
            fb_tasks.append(("SocialAPIs", lambda: _resolve_via_socialapis(bot, url, platform)))
        res = _race_resolvers(fb_tasks)
        if res:
            return res
    elif platform == "Instagram":
        res = _race_resolvers(
            [
                ("ddinstagram", lambda: _resolve_instagram_embed_proxy(url, "www.ddinstagram.com")),
                ("instafix", lambda: _resolve_instagram_embed_proxy(url, "www.instafix.app")),
            ]
        )
        if res:
            return res
    elif platform == "X (Twitter)":
        res = _resolve_twitter_fx(url)
        if res:
            return res
    elif platform == "Reddit":
        res = _resolve_reddit_json(url)
        if res:
            return res
    elif platform == "Pinterest":
        res = _resolve_pinterest_direct(url)
        if res:
            return res
    elif platform == "Threads":
        res = _resolve_threads_direct(url)
        if res:
            return res
    elif platform == "SoundCloud":
        sc_tasks: List[Tuple[str, Callable[[], Optional[dict]]]] = [
            ("SoundCloudDirect", lambda: _resolve_soundcloud_direct(url)),
        ]
        if COBALT_API_URLS:
            sc_tasks.append(("Cobalt", lambda: _resolve_via_cobalt(bot, url, platform)))
        res = _race_resolvers(sc_tasks)
        if res:
            return res
    elif platform == "Spotify":
        res = _resolve_spotify_direct(url)
        if res:
            return res
    elif platform == "YouTube":
        yt_tasks: List[Tuple[str, Callable[[], Optional[dict]]]] = []
        if yt_dlp is not None:
            yt_tasks.append(("yt-dlp", lambda: _resolve_via_ytdlp(bot, url, platform)))
        if SOCIALAPIS_API_KEY:
            yt_tasks.append(("SocialAPIs", lambda: _resolve_via_socialapis(bot, url, platform)))
        res = _race_resolvers(yt_tasks)
        if res:
            return res

    general_pool: List[Tuple[str, Callable[[], Optional[dict]]]] = []
    if COBALT_API_URLS and platform not in ("YouTube", "Spotify", "SoundCloud"):
        general_pool.append(("Cobalt", lambda: _resolve_via_cobalt(bot, url, platform)))
    if SOCIALAPIS_API_KEY:
        general_pool.append(("SocialAPIs", lambda: _resolve_via_socialapis(bot, url, platform)))
    if RAPIDAPI_KEY:
        general_pool.append(("RapidAPI", lambda: _resolve_via_rapidapi(bot, url, platform)))
    if yt_dlp is not None and platform not in ("Spotify", "SoundCloud", "YouTube", "Facebook", "Threads"):
        general_pool.append(("yt-dlp", lambda: _resolve_via_ytdlp(bot, url, platform)))
    if APIFY_API_KEY and platform in ("Instagram", "Facebook", "TikTok"):
        general_pool.append(("Apify", lambda: _resolve_via_apify(bot, url, platform)))

    if not general_pool:
        return None

    with _ROTATE_LOCK:
        start_idx = _GENERAL_POOL_IDX % len(general_pool)
        _GENERAL_POOL_IDX += 1

    rotated_pool = general_pool[start_idx:] + general_pool[:start_idx]

    for i in range(0, len(rotated_pool), 2):
        wave = rotated_pool[i : i + 2]
        res = _race_resolvers(wave)
        if res:
            return res

    return None


# ==============================================================================
# TẢI LUỒNG AN TOÀN RAM, CHUẨN HÓA ẢNH JPEG & GỬI MEDIA LÊN TELEGRAM
# ==============================================================================
def _download_stream_to_bytesio(
    media_url: str, filename: str, referer: str = "", convert_to_jpeg: bool = False
) -> Optional[BytesIO]:
    try:
        headers = {"User-Agent": _DEFAULT_UA}
        if referer:
            headers["Referer"] = referer
        with _HTTP_SESSION.get(
            media_url,
            headers=headers,
            stream=True,
            timeout=28,
            allow_redirects=True,
        ) as resp:
            if resp.status_code != 200:
                return None

            content_len = resp.headers.get("Content-Length")
            if content_len and int(content_len) > MAX_DOWNLOAD_BYTES:
                return None

            buf = BytesIO()
            downloaded = 0
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                downloaded += len(chunk)
                if downloaded > MAX_DOWNLOAD_BYTES:
                    buf.close()
                    return None
                buf.write(chunk)

            if downloaded < 1024:
                buf.close()
                return None

            buf.seek(0)
            if convert_to_jpeg and Image is not None:
                try:
                    with Image.open(buf) as im:
                        rgb_im = im.convert("RGB")
                        rgb_im.thumbnail((1280, 1280), Image.LANCZOS)
                        jpg_buf = BytesIO()
                        rgb_im.save(jpg_buf, format="JPEG", quality=80, optimize=True)
                        jpg_buf.name = filename
                        jpg_buf.seek(0)
                        buf.close()
                        return jpg_buf
                except Exception:
                    buf.seek(0)

            buf.name = filename
            return buf
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Lỗi tải stream: {exc}")
        return None


def _build_post_caption(
    sender_mention: str,
    platform: str,
    author: str,
    raw_caption: str,
    source_url: str,
    extra_user_note: str = "",
) -> str:
    icon = "🎵" if platform in ("Spotify", "SoundCloud") else "🎬"
    header = f"{icon} <b>{html.escape(platform)}</b> • Chia sẻ bởi {sender_mention}"
    if author:
        header += f"\n👤 <b>Tác giả:</b> {html.escape(author)}"

    body_parts = [header]
    if extra_user_note:
        body_parts.append(f"💬 <i>{html.escape(extra_user_note[:200])}</i>")

    if raw_caption:
        clean_cap = html.escape(raw_caption.strip())
        if len(clean_cap) > 720:
            clean_cap = clean_cap[:717] + "..."
        body_parts.append(f"\n📝 {clean_cap}")

    body_parts.append(f'\n🔗 <a href="{html.escape(source_url)}">Xem bài gốc</a>')
    final_caption = "\n".join(body_parts)
    return final_caption[:1020]


def _send_resolved_media(
    bot,
    chat_id: int,
    media_info: dict,
    caption_html: str,
    reply_to_id: Optional[int] = None,
) -> bool:
    mtype = media_info["media_type"]
    urls: List[str] = media_info["urls"]
    force_stream = bool(media_info.get("force_stream", False))
    platform = media_info.get("platform", "")

    if platform == "Douyin":
        referer = "https://www.douyin.com/"
    elif platform == "TikTok":
        referer = "https://www.tiktok.com/"
    else:
        referer = ""

    if not urls and "audio_bytes" not in media_info:
        return False

    if mtype == "video":
        vid_url = urls[0]
        if not force_stream:
            try:
                bot.send_video(
                    chat_id=chat_id,
                    video=vid_url,
                    caption=caption_html,
                    parse_mode=ParseMode.HTML,
                    supports_streaming=True,
                    reply_to_message_id=reply_to_id,
                    skip_cleanup=True,
                )
                return True
            except Exception as exc:
                LOGGER.info(f"[SocialDL] Gửi trực tiếp URL video thất bại ({exc}), chuyển sang tải stream...")

        bio = _download_stream_to_bytesio(vid_url, "video.mp4", referer=referer)
        if bio:
            try:
                bot.send_video(
                    chat_id=chat_id,
                    video=bio,
                    caption=caption_html,
                    parse_mode=ParseMode.HTML,
                    supports_streaming=True,
                    reply_to_message_id=reply_to_id,
                    skip_cleanup=True,
                )
                return True
            except Exception as exc:
                LOGGER.warning(f"[SocialDL] Upload stream video thất bại: {exc}")
            finally:
                bio.close()
        return False

    if mtype == "photos":
        if len(urls) == 1:
            bio = _download_stream_to_bytesio(
                urls[0], "image.jpg", referer=referer, convert_to_jpeg=True
            )
            if bio:
                try:
                    bot.send_photo(
                        chat_id=chat_id,
                        photo=bio,
                        caption=caption_html,
                        parse_mode=ParseMode.HTML,
                        reply_to_message_id=reply_to_id,
                        skip_cleanup=True,
                    )
                    return True
                except Exception as exc:
                    LOGGER.warning(f"[SocialDL] Gửi ảnh đơn stream thất bại: {exc}")
                finally:
                    bio.close()
            return False

        # Với album >= 2 ảnh: tải song song về JPEG chuẩn rồi gửi MediaGroup
        target_urls = urls[:10]
        downloaded_map: Dict[int, BytesIO] = {}
        with ThreadPoolExecutor(max_workers=min(4, len(target_urls))) as pool:
            fut_to_idx = {
                pool.submit(
                    _download_stream_to_bytesio,
                    p_url,
                    f"photo_{idx}.jpg",
                    referer,
                    True,
                ): idx
                for idx, p_url in enumerate(target_urls)
            }
            for fut in as_completed(fut_to_idx):
                idx = fut_to_idx[fut]
                try:
                    b = fut.result()
                    if b:
                        downloaded_map[idx] = b
                except Exception:
                    continue

        stream_bufs: List[BytesIO] = [
            downloaded_map[i] for i in sorted(downloaded_map.keys())
        ]
        try:
            stream_group = []
            for idx, b in enumerate(stream_bufs):
                if idx == 0:
                    stream_group.append(
                        InputMediaPhoto(media=b, caption=caption_html, parse_mode=ParseMode.HTML)
                    )
                else:
                    stream_group.append(InputMediaPhoto(media=b))

            if len(stream_group) == 1:
                stream_bufs[0].seek(0)
                bot.send_photo(
                    chat_id=chat_id,
                    photo=stream_bufs[0],
                    caption=caption_html,
                    parse_mode=ParseMode.HTML,
                    reply_to_message_id=reply_to_id,
                    skip_cleanup=True,
                )
                return True
            elif len(stream_group) >= 2:
                try:
                    bot.send_media_group(
                        chat_id=chat_id,
                        media=stream_group,
                        reply_to_message_id=reply_to_id,
                        timeout=120,
                    )
                    return True
                except Exception as exc:
                    LOGGER.warning(f"[SocialDL] Gửi album ảnh stream thất bại ({exc}), thử dự phòng...")
                    # Dự phòng 1: gửi trực tiếp bằng URL (phù hợp với X/Twitter)
                    if not referer:
                        try:
                            url_group = [
                                InputMediaPhoto(media=u, caption=caption_html, parse_mode=ParseMode.HTML)
                                if i == 0
                                else InputMediaPhoto(media=u)
                                for i, u in enumerate(target_urls)
                            ]
                            bot.send_media_group(
                                chat_id=chat_id,
                                media=url_group,
                                reply_to_message_id=reply_to_id,
                                timeout=120,
                            )
                            return True
                        except Exception as url_exc:
                            LOGGER.warning(f"[SocialDL] Gửi album ảnh bằng URL thất bại: {url_exc}")

                    # Dự phòng 2: gửi lẻ từng ảnh
                    sent_any = False
                    for idx, b in enumerate(stream_bufs):
                        try:
                            b.seek(0)
                            bot.send_photo(
                                chat_id=chat_id,
                                photo=b,
                                caption=caption_html if idx == 0 else None,
                                parse_mode=ParseMode.HTML if idx == 0 else None,
                                reply_to_message_id=reply_to_id if idx == 0 else None,
                                skip_cleanup=True,
                            )
                            sent_any = True
                        except Exception:
                            continue
                    return sent_any
        finally:
            for b in stream_bufs:
                try:
                    b.close()
                except Exception:
                    pass
        return False

    if mtype == "audio":
        title = media_info.get("title") or "Audio"
        performer = media_info.get("author") or media_info.get("platform")

        # 1. Nếu đã tải sẵn file audio từ yt-dlp (SoundCloud / Spotify)
        local_bio: Optional[BytesIO] = media_info.get("audio_bytes")
        if local_bio is not None:
            try:
                for attempt in range(2):
                    try:
                        local_bio.seek(0)
                        bot.send_audio(
                            chat_id=chat_id,
                            audio=local_bio,
                            caption=caption_html,
                            parse_mode=ParseMode.HTML,
                            title=title[:64],
                            performer=performer[:64],
                            reply_to_message_id=reply_to_id,
                            timeout=150,
                        )
                        return True
                    except Exception as exc:
                        if attempt == 0 and "timed out" in str(exc).lower():
                            time.sleep(1.5)
                            continue
                        LOGGER.warning(f"[SocialDL] Gửi audio từ yt-dlp thất bại: {exc}")
                        break
            finally:
                try:
                    local_bio.close()
                except Exception:
                    pass
            return False

        # 2. Nếu nhận được URL audio từ Cobalt / SocialAPIs / RapidAPI
        aud_url = urls[0]
        ext = "m4a" if "m4a" in aud_url.lower() else "mp3"
        bio = _download_stream_to_bytesio(aud_url, f"audio.{ext}", referer=referer)
        if bio:
            try:
                for attempt in range(2):
                    try:
                        bio.seek(0)
                        bot.send_audio(
                            chat_id=chat_id,
                            audio=bio,
                            caption=caption_html,
                            parse_mode=ParseMode.HTML,
                            title=title[:64],
                            performer=performer[:64],
                            reply_to_message_id=reply_to_id,
                            timeout=150,
                        )
                        return True
                    except Exception as exc:
                        if attempt == 0 and "timed out" in str(exc).lower():
                            time.sleep(1.5)
                            continue
                        LOGGER.warning(f"[SocialDL] Upload stream audio thất bại: {exc}")
                        break
            finally:
                bio.close()
        return False

    return False


# ==============================================================================
# XỬ LÝ TỰ ĐỘNG TẢI LINK MẠNG XÃ HỘI TRONG NHÓM & LỆNH QUẢN TRỊ /autodl
# ==============================================================================
def auto_social_download_handler(update: Update, context: CallbackContext):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not message:
        return
    if chat.type not in ("group", "supergroup"):
        return
    if user and user.is_bot:
        return

    raw_text = (message.text or message.caption or "").strip()
    if raw_text.startswith(("/", "!")):
        return

    if not is_autodl_enabled(chat.id):
        return

    target_url = _extract_supported_url_from_message(message)
    if not target_url:
        return

    sender_id = user.id if user else chat.id
    platform = _detect_platform(target_url)
    flight_key = (chat.id, target_url)

    with _USER_CD_LOCK:
        if flight_key in _IN_FLIGHT_URLS:
            return
        if not _check_user_dl_cooldown(chat.id, sender_id):
            LOGGER.info(f"[SocialDL_DEBUG] Bỏ qua do cooldown user {sender_id}: {target_url}")
            return
        _IN_FLIGHT_URLS.add(flight_key)

    if not _DL_SEMAPHORE.acquire(blocking=False):
        with _USER_CD_LOCK:
            _IN_FLIGHT_URLS.discard(flight_key)
        return

    try:
        LOGGER.info(f"[SocialDL_DEBUG] Bắt đầu tải ({platform}) tại {chat.id}: {target_url}")
        try:
            action = "upload_audio" if platform in ("Spotify", "SoundCloud") else "upload_video"
            context.bot.send_chat_action(chat.id, action=action)
        except Exception:
            pass

        resolved = _resolve_social_media(context.bot, target_url, platform)
        if not resolved:
            LOGGER.warning(f"[SocialDL_DEBUG] Không trích xuất được media cho link: {target_url}")
            return

        extra_note = SUPPORTED_URL_REGEX.sub("", raw_text).strip()
        if user:
            sender_name = user.full_name or user.first_name or str(user.id)
            sender_mention = mention_html(user.id, html.escape(sender_name))
        else:
            sender_name = chat.title or "Quản trị viên"
            sender_mention = f"<b>{html.escape(sender_name)}</b>"

        caption_html = _build_post_caption(
            sender_mention=sender_mention,
            platform=resolved.get("platform", platform),
            author=resolved.get("author", ""),
            raw_caption=resolved.get("caption", ""),
            source_url=target_url,
            extra_user_note=extra_note,
        )

        # Chỉ xóa tin nhắn gốc SAU KHI gửi media thành công để không làm mất link của người dùng
        sent_ok = _send_resolved_media(
            bot=context.bot,
            chat_id=chat.id,
            media_info=resolved,
            caption_html=caption_html,
            reply_to_id=None,
        )

        if sent_ok:
            try:
                message.delete()
            except Exception:
                pass
    finally:
        with _USER_CD_LOCK:
            _IN_FLIGHT_URLS.discard(flight_key)
        _DL_SEMAPHORE.release()


@user_admin
def autodl_toggle_command(update: Update, context: CallbackContext):
    chat = update.effective_chat
    message = update.effective_message
    args = context.args or []

    if not chat or chat.type not in ("group", "supergroup"):
        message.reply_text("Lệnh /autodl chỉ sử dụng được trong nhóm chat.")
        return

    if not args:
        status = "Đang bật ✅" if is_autodl_enabled(chat.id) else "Đang tắt ❌"
        message.reply_text(
            f"📥 <b>Tự động tải video/ảnh/nhạc từ link mạng xã hội:</b> {status}\n"
            f"• Hỗ trợ: TikTok (video & album ảnh), Douyin, X (Twitter), Instagram, Facebook, Reddit, Threads, Pinterest, YouTube Shorts, Bilibili, Xiaohongshu, CapCut, SoundCloud, Spotify.\n"
            f"• Cú pháp: <code>/autodl on</code> hoặc <code>/autodl off</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    val = args[0].lower()
    if val in ("on", "yes", "bat", "bật"):
        set_autodl_enabled(chat.id, True)
        message.reply_text(
            "✅ Đã <b>bật</b> tính năng tự động tải video/ảnh/nhạc khi thành viên gửi link mạng xã hội.",
            parse_mode=ParseMode.HTML,
        )
    elif val in ("off", "no", "tat", "tắt"):
        set_autodl_enabled(chat.id, False)
        message.reply_text(
            "🛑 Đã <b>tắt</b> tính năng tự động tải link mạng xã hội trong nhóm này.",
            parse_mode=ParseMode.HTML,
        )
    else:
        message.reply_text(
            "Tham số không hợp lệ. Vui lòng chọn: <code>/autodl on</code> hoặc <code>/autodl off</code>",
            parse_mode=ParseMode.HTML,
        )


__mod_name__ = "Tải Media"

__help__ = """
*Tự động tải video, album ảnh và nhạc kèm caption khi gửi link vào nhóm (mặc định bật, không cần dùng lệnh):*

 ❍ *Nền tảng hỗ trợ:* TikTok (video & album ảnh), Douyin, X (Twitter), Instagram, Facebook, Reddit, Threads, Pinterest, YouTube Shorts, Bilibili, Xiaohongshu, CapCut, SoundCloud, Spotify.
 ❍ Khi thành viên hoặc quản trị viên gửi link vào nhóm, bot tự động nhận diện, tải trực tiếp video/ảnh/nhạc kèm caption gốc và dọn gọn tin nhắn link cũ.

*Chỉ dành cho Quản trị viên:*
 ❍ /autodl <on/off>*:* Bật hoặc tắt tính năng tự động tải link trong nhóm.
"""

AUTODL_CMD_HANDLER = CommandHandler(
    "autodl", autodl_toggle_command, filters=Filters.chat_type.groups, run_async=True
)
AUTODL_MSG_HANDLER = MessageHandler(
    Filters.all & ~Filters.status_update & Filters.chat_type.groups,
    auto_social_download_handler,
    run_async=True,
)

dispatcher.add_handler(AUTODL_CMD_HANDLER)
dispatcher.add_handler(AUTODL_MSG_HANDLER, group=-4)

__handlers__ = [AUTODL_CMD_HANDLER, AUTODL_MSG_HANDLER]
