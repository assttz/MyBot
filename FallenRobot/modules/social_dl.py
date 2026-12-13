import html
import os
import re
import threading
import time
from io import BytesIO
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from requests.adapters import HTTPAdapter
from sqlalchemy import Boolean, Column, String
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import InputMediaPhoto, ParseMode, Update
from telegram.ext import CallbackContext, CommandHandler, Filters, MessageHandler
from telegram.utils.helpers import mention_html

from FallenRobot import LOGGER, OWNER_ID, dispatcher
from FallenRobot.modules.helper_funcs.chat_status import user_admin
from FallenRobot.modules.sql import BASE, SESSION

# ==============================================================================
# CẤU HÌNH API KEYS TỪ BIẾN MÔI TRƯỜNG RENDER (ENVIRONMENT VARIABLES)
# ==============================================================================
COBALT_API_URL = os.environ.get("COBALT_API_URL", "").strip().rstrip("/")
COBALT_API_KEY = os.environ.get("COBALT_API_KEY", "").strip()
APIFY_API_KEY = os.environ.get("APIFY_API_KEY", "").strip()
RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY", "").strip()
RAPIDAPI_HOST = os.environ.get("RAPIDAPI_HOST", "").strip()

MAX_DOWNLOAD_BYTES = 48 * 1024 * 1024  # Giới hạn 48MB (dưới ngưỡng 50MB của Telegram)
DL_USER_COOLDOWN = 5.0
_DL_SEMAPHORE = threading.Semaphore(2)

_HTTP_SESSION = requests.Session()
_HTTP_ADAPTER = HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=0)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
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
_DISABLED_CHATS: set = set()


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
# CẢNH BÁO LỖI API VỀ OWNER & CHỐNG SPAM
# ==============================================================================
_ERR_LOCK = threading.Lock()
_LAST_ERR_TS: Dict[str, float] = {}
_USER_CD_LOCK = threading.Lock()
_USER_LAST_DL: Dict[Tuple[int, int], float] = {}


def _report_dl_api_error(bot, provider: str, detail: str):
    LOGGER.warning(f"[SocialDL] Lỗi {provider}: {detail}")
    if not OWNER_ID or not bot:
        return
    now = time.time()
    key = f"social_dl:{provider}"
    with _ERR_LOCK:
        if (now - _LAST_ERR_TS.get(key, 0.0)) < 900.0:
            return
        if len(_LAST_ERR_TS) > 50:
            _LAST_ERR_TS.clear()
        _LAST_ERR_TS[key] = now

    msg = (
        f"⚠️ <b>CẢNH BÁO LỖI API — MODULE TẢI VIDEO (SOCIAL DL)</b>\n\n"
        f"• <b>Nguồn API:</b> {html.escape(provider)}\n"
        f"• <b>Chi tiết:</b> <code>{html.escape((detail or '')[:260])}</code>"
    )
    try:
        bot.send_message(chat_id=int(OWNER_ID), text=msg, parse_mode=ParseMode.HTML)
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
# NHẬN DIỆN & MỞ RỘNG LINK MẠNG XÃ HỘI
# ==============================================================================
SUPPORTED_URL_REGEX = re.compile(
    r"(https?://(?:www\.|m\.|vm\.|vt\.|v\.|t\.|open\.|music\.|mobile\.|l\.)?"
    r"(?:tiktok\.com|douyin\.com|twitter\.com|x\.com|instagram\.com|instagr\.am|"
    r"facebook\.com|fb\.watch|fb\.com|reddit\.com|redd\.it|threads\.net|threads\.com|"
    r"capcut\.com|soundcloud\.com|spotify\.com)/[^\s<>\"']+)",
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
}


def _strip_tracking_query(url: str) -> str:
    """Chỉ xóa các tham số tracking thừa, giữ lại query định danh bài viết/video (như ?v=)."""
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
    if "douyin.com" in u:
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
    if "spotify.com" in u:
        return "Spotify"
    return "Social"


def _expand_short_url(url: str) -> str:
    """Bung các link rút gọn (vt.tiktok.com, vm.tiktok.com, v.douyin.com, fb.watch, redd.it) sang link đầy đủ."""
    if not re.search(
        r"(?:vt\.|vm\.|v\.|t\.)(?:tiktok|douyin)\.com|fb\.watch|redd\.it|instagr\.am",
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
        final_url = _strip_tracking_query(resp.url or "")
        if final_url and final_url.startswith("http"):
            LOGGER.info(f"[SocialDL] Bung link rút gọn {url} -> {final_url}")
            return final_url
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Không bung được link rút gọn {url}: {exc}")
    return _strip_tracking_query(url)


# ==============================================================================
# CÁC BỘ PHÂN GIẢI LINK (NGUỒN MIỄN PHÍ / COBALT / RAPIDAPI / APIFY)
# ==============================================================================
def _resolve_via_cobalt(bot, url: str, platform: str) -> Optional[dict]:
    """Sử dụng Cobalt API self-host (ghcr.io/imputnet/cobalt:latest) nếu có cấu hình COBALT_API_URL."""
    if not COBALT_API_URL:
        return None

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": _DEFAULT_UA,
    }
    if COBALT_API_KEY:
        headers["Authorization"] = f"Api-Key {COBALT_API_KEY}"

    is_audio_only = platform in ("SoundCloud", "Spotify")
    payload = {
        "url": url,
        "videoQuality": "720",
        "downloadMode": "audio" if is_audio_only else "auto",
        "filenameStyle": "basic",
    }

    try:
        resp = _HTTP_SESSION.post(
            f"{COBALT_API_URL}/",
            headers=headers,
            json=payload,
            timeout=35,
        )
        if resp.status_code != 200:
            _report_dl_api_error(bot, "Cobalt API", f"HTTP {resp.status_code}: {resp.text[:140]}")
            return None

        data = resp.json()
        status = data.get("status")
        if status in ("tunnel", "redirect", "stream") and data.get("url"):
            return {
                "media_type": "audio" if is_audio_only else "video",
                "urls": [data["url"]],
                "caption": "",
                "author": "",
                "title": data.get("filename", ""),
                "platform": platform,
                "force_stream": True,
            }
        if status == "picker" and data.get("picker"):
            items = data["picker"]
            photo_urls = [x["url"] for x in items if x.get("type") == "photo" and x.get("url")]
            if photo_urls:
                return {
                    "media_type": "photos",
                    "urls": photo_urls[:10],
                    "caption": "",
                    "author": "",
                    "title": "",
                    "platform": platform,
                }
            first_vid = next((x["url"] for x in items if x.get("url")), None)
            if first_vid:
                return {
                    "media_type": "video",
                    "urls": [first_vid],
                    "caption": "",
                    "author": "",
                    "title": "",
                    "platform": platform,
                    "force_stream": True,
                }
        LOGGER.info(f"[SocialDL] Cobalt trả về status={status} cho {url}: {str(data)[:160]}")
    except Exception as exc:
        _report_dl_api_error(bot, "Cobalt API", str(exc))
    return None


def _resolve_tiktok_or_douyin_tikwm(url: str, platform: str) -> Optional[dict]:
    """Lấy video MP4 không logo hoặc album ảnh + caption TikTok/Douyin qua TikWM."""
    try:
        resp = _HTTP_SESSION.post(
            "https://www.tikwm.com/api/",
            data={"url": url, "hd": 1},
            headers={"User-Agent": _DEFAULT_UA},
            timeout=15,
        )
        if resp.status_code != 200:
            LOGGER.warning(f"[SocialDL] TikWM HTTP {resp.status_code} cho {url}")
            return None
        res = resp.json()
        if res.get("code") != 0 or not res.get("data"):
            LOGGER.info(f"[SocialDL] TikWM không hỗ trợ link {url}: {res.get('msg')}")
            return None

        d = res["data"]
        author = (d.get("author") or {}).get("nickname") or (d.get("author") or {}).get("unique_id") or ""
        caption = (d.get("title") or "").strip()

        images = d.get("images")
        if isinstance(images, list) and images:
            return {
                "media_type": "photos",
                "urls": images[:10],
                "caption": caption,
                "author": author,
                "title": "",
                "platform": platform,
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
        LOGGER.warning(f"[SocialDL] Lỗi TikWM: {exc}")
    return None


def _resolve_twitter_fx(url: str) -> Optional[dict]:
    """Lấy video/GIF hoặc ảnh + nội dung bài viết X/Twitter qua FxTwitter / VxTwitter."""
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
                }
        except Exception as exc:
            LOGGER.warning(f"[SocialDL] Lỗi {api_base}: {exc}")
    return None


def _resolve_reddit_json(url: str) -> Optional[dict]:
    """Lấy video/ảnh + tiêu đề bài viết Reddit qua endpoint .json công cộng."""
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
            }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Lỗi Reddit JSON: {exc}")
    return None


def _resolve_via_rapidapi(bot, url: str, platform: str) -> Optional[dict]:
    """Dự phòng qua RapidAPI All-in-One Social Downloader."""
    if not RAPIDAPI_KEY:
        return None

    host = (
        RAPIDAPI_HOST
        if (RAPIDAPI_HOST and "network-as-code" not in RAPIDAPI_HOST)
        else "social-download-all-in-one.p.rapidapi.com"
    )
    endpoint = f"https://{host}/v1/social/autolink"
    headers = {
        "x-rapidapi-key": RAPIDAPI_KEY,
        "x-rapidapi-host": host,
        "Content-Type": "application/json",
    }
    try:
        resp = _HTTP_SESSION.post(endpoint, headers=headers, json={"url": url}, timeout=16)
        if resp.status_code != 200:
            _report_dl_api_error(bot, f"RapidAPI ({host})", f"HTTP {resp.status_code}: {resp.text[:140]}")
            return None

        data = resp.json()
        medias = data.get("medias") or []
        if not medias:
            LOGGER.info(f"[SocialDL] RapidAPI không tìm thấy media cho {url}")
            return None

        title = (data.get("title") or "").strip()
        author = (data.get("author") or "").strip()

        if platform in ("Spotify", "SoundCloud"):
            aud = next((m["url"] for m in medias if m.get("type") == "audio" and m.get("url")), None)
            if aud:
                return {
                    "media_type": "audio",
                    "urls": [aud],
                    "caption": title,
                    "author": author,
                    "title": title or platform,
                    "platform": platform,
                }

        vids = [m for m in medias if m.get("type") == "video" and m.get("url")]
        if vids:
            return {
                "media_type": "video",
                "urls": [vids[0]["url"]],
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
            }
    except Exception as exc:
        _report_dl_api_error(bot, f"RapidAPI ({host})", str(exc))
    return None


def _resolve_via_apify(bot, url: str, platform: str) -> Optional[dict]:
    """Sử dụng Apify API làm nguồn dự phòng đa nền tảng."""
    if not APIFY_API_KEY:
        return None

    actor_map = {
        "Instagram": ("apify~instagram-reel-scraper", {"username": [url], "resultsLimit": 1}),
        "Facebook": ("apify~facebook-reels-scraper", {"startUrls": [{"url": url}], "resultsLimit": 1}),
        "TikTok": ("clockworks~free-tiktok-scraper", {"postURLs": [url], "resultsPerPage": 1}),
        "Threads": ("apify~threads-scraper", {"startUrls": [{"url": url}], "maxItems": 1}),
    }

    actor_cfg = actor_map.get(platform)
    if not actor_cfg:
        return None

    actor_id, run_input = actor_cfg
    endpoint = (
        f"https://api.apify.com/v2/acts/{actor_id}/run-sync-get-dataset-items"
        f"?token={APIFY_API_KEY}&timeout=25&memory=256"
    )
    try:
        resp = _HTTP_SESSION.post(endpoint, json=run_input, timeout=28)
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
            }
    except Exception as exc:
        LOGGER.warning(f"[SocialDL] Apify ({platform}) lỗi với {url}: {exc}")
    return None


def _resolve_social_media(bot, url: str, platform: str) -> Optional[dict]:
    """Điều phối luồng phân giải link theo thứ tự tối ưu tốc độ & độ ổn định."""
    url = _expand_short_url(url)
    platform = _detect_platform(url)

    # 1. Nguồn miễn phí siêu nhanh cho TikTok / Douyin / X / Reddit
    if platform in ("TikTok", "Douyin"):
        res = _resolve_tiktok_or_douyin_tikwm(url, platform)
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

    # 2. Cobalt self-host (nếu đã cấu hình COBALT_API_URL)
    res = _resolve_via_cobalt(bot, url, platform)
    if res:
        return res

    # 3. Nguồn dự phòng RapidAPI & Apify
    res = _resolve_via_rapidapi(bot, url, platform)
    if res:
        return res

    res = _resolve_via_apify(bot, url, platform)
    if res:
        return res

    return None


# ==============================================================================
# TẢI LUỒNG AN TOÀN RAM & GỬI MEDIA LÊN TELEGRAM
# ==============================================================================
def _download_stream_to_bytesio(media_url: str, filename: str) -> Optional[BytesIO]:
    try:
        with _HTTP_SESSION.get(
            media_url,
            headers={
                "User-Agent": _DEFAULT_UA,
                "Referer": "https://www.tiktok.com/",
            },
            stream=True,
            timeout=28,
            allow_redirects=True,
        ) as resp:
            if resp.status_code != 200:
                LOGGER.warning(f"[SocialDL] Tải stream HTTP {resp.status_code} từ {media_url[:80]}")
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

            buf.name = filename
            buf.seek(0)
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
    header = f"🎬 <b>{html.escape(platform)}</b> • Chia sẻ bởi {sender_mention}"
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
    if not urls:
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

        bio = _download_stream_to_bytesio(vid_url, "video.mp4")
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
            try:
                bot.send_photo(
                    chat_id=chat_id,
                    photo=urls[0],
                    caption=caption_html,
                    parse_mode=ParseMode.HTML,
                    reply_to_message_id=reply_to_id,
                    skip_cleanup=True,
                )
                return True
            except Exception:
                bio = _download_stream_to_bytesio(urls[0], "image.jpg")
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
                    except Exception:
                        pass
                    finally:
                        bio.close()
                return False

        media_group = []
        for idx, p_url in enumerate(urls[:10]):
            if idx == 0:
                media_group.append(
                    InputMediaPhoto(media=p_url, caption=caption_html, parse_mode=ParseMode.HTML)
                )
            else:
                media_group.append(InputMediaPhoto(media=p_url))
        try:
            bot.send_media_group(
                chat_id=chat_id,
                media=media_group,
                reply_to_message_id=reply_to_id,
                skip_cleanup=True,
            )
            return True
        except Exception:
            return False

    if mtype == "audio":
        aud_url = urls[0]
        title = media_info.get("title") or "Audio"
        performer = media_info.get("author") or media_info.get("platform")
        if not force_stream:
            try:
                bot.send_audio(
                    chat_id=chat_id,
                    audio=aud_url,
                    caption=caption_html,
                    parse_mode=ParseMode.HTML,
                    title=title[:64],
                    performer=performer[:64],
                    reply_to_message_id=reply_to_id,
                    skip_cleanup=True,
                )
                return True
            except Exception:
                pass

        bio = _download_stream_to_bytesio(aud_url, "audio.mp3")
        if bio:
            try:
                bot.send_audio(
                    chat_id=chat_id,
                    audio=bio,
                    caption=caption_html,
                    parse_mode=ParseMode.HTML,
                    title=title[:64],
                    performer=performer[:64],
                    reply_to_message_id=reply_to_id,
                    skip_cleanup=True,
                )
                return True
            except Exception:
                pass
            finally:
                bio.close()
        return False

    return False


# ==============================================================================
# XỬ LÝ TIN NHẮN TỰ ĐỘNG & LỆNH QUẢN TRỊ /autodl, /dl
# ==============================================================================
def _process_social_link_message(
    update: Update, context: CallbackContext, manual_mode: bool = False
):
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message

    if not chat or not user or not message or user.is_bot:
        return

    if not manual_mode:
        if chat.type not in ("group", "supergroup"):
            return
        if not is_autodl_enabled(chat.id):
            return

    text = message.text or message.caption or ""
    if not text and message.reply_to_message:
        text = message.reply_to_message.text or message.reply_to_message.caption or ""

    match = SUPPORTED_URL_REGEX.search(text)
    if not match:
        if manual_mode:
            message.reply_text(
                "Vui lòng gửi kèm (hoặc reply) một link hợp lệ từ TikTok, Douyin, X, Instagram, Facebook, Reddit, Threads, CapCut, SoundCloud hoặc Spotify."
            )
        return

    target_url = match.group(1).rstrip(".,;:!?)\"'")
    platform = _detect_platform(target_url)
    LOGGER.info(
        f"[SocialDL] Phát hiện link {platform} từ user {user.id} trong chat {chat.id}: {target_url}"
    )

    if not manual_mode and not _check_user_dl_cooldown(chat.id, user.id):
        return

    if not _DL_SEMAPHORE.acquire(blocking=False):
        if manual_mode:
            message.reply_text("Hệ thống đang xử lý lượt tải khác, vui lòng thử lại sau vài giây.")
        return

    try:
        try:
            context.bot.send_chat_action(chat.id, action="upload_video")
        except Exception:
            pass

        resolved = _resolve_social_media(context.bot, target_url, platform)
        if not resolved:
            LOGGER.warning(f"[SocialDL] Không trích xuất được media cho link: {target_url}")
            if manual_mode:
                message.reply_text(
                    f"❌ Không thể tải media từ link {platform} này (bài viết riêng tư, đã xóa hoặc API tạm gián đoạn)."
                )
            return

        extra_note = SUPPORTED_URL_REGEX.sub("", text)
        extra_note = re.sub(r"^[!/]dl(?:@\w+)?\s*", "", extra_note, flags=re.IGNORECASE).strip()

        sender_name = user.full_name or user.first_name or str(user.id)
        sender_mention = mention_html(user.id, html.escape(sender_name))

        caption_html = _build_post_caption(
            sender_mention=sender_mention,
            platform=platform,
            author=resolved.get("author", ""),
            raw_caption=resolved.get("caption", ""),
            source_url=target_url,
            extra_user_note=extra_note,
        )

        # Xóa tin nhắn gốc chứa link và đăng trực tiếp media + caption
        deleted_original = False
        try:
            message.delete()
            deleted_original = True
        except Exception:
            deleted_original = False

        reply_id = None if deleted_original else message.message_id
        sent_ok = _send_resolved_media(
            bot=context.bot,
            chat_id=chat.id,
            media_info=resolved,
            caption_html=caption_html,
            reply_to_id=reply_id,
        )

        if sent_ok:
            LOGGER.info(
                f"[SocialDL] Đã gửi thành công {platform} ({resolved['media_type']}) vào nhóm {chat.id}"
            )
        elif deleted_original:
            try:
                context.bot.send_message(
                    chat_id=chat.id,
                    text=f"🔗 {sender_mention}: {html.escape(target_url)}",
                    parse_mode=ParseMode.HTML,
                    skip_cleanup=True,
                )
            except Exception:
                pass
        elif manual_mode:
            message.reply_text("❌ Đã lấy được dữ liệu nhưng file vượt quá 48MB hoặc Telegram từ chối gửi.")
    finally:
        _DL_SEMAPHORE.release()


def auto_social_download_handler(update: Update, context: CallbackContext):
    _process_social_link_message(update, context, manual_mode=False)


def manual_social_download_command(update: Update, context: CallbackContext):
    _process_social_link_message(update, context, manual_mode=True)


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
            f"📥 <b>Tự động tải video/nhạc từ link mạng xã hội:</b> {status}\n"
            f"• Hỗ trợ: TikTok, Douyin, X (Twitter), Instagram Reels, Facebook Reels, Reddit, Threads, CapCut, SoundCloud, Spotify.\n"
            f"• Cú pháp: <code>/autodl on</code> hoặc <code>/autodl off</code>\n"
            f"• Tải thủ công: <code>/dl &lt;link&gt;</code>",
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
*Tự động tải video, album ảnh và nhạc kèm caption khi gửi link vào nhóm (mặc định bật):*

 ❍ *Nền tảng hỗ trợ:* TikTok, Douyin, X (Twitter), Instagram Reels, Facebook Reels, Reddit, Threads, CapCut, SoundCloud, Spotify.
 ❍ Khi thành viên gửi link, bot tự động xóa tin nhắn link gốc và gửi trực tiếp video/ảnh/nhạc kèm caption gốc.
 ❍ /dl <link>*:* Tải thủ công video/ảnh/nhạc từ đường dẫn (hoặc reply tin nhắn chứa link).

*Chỉ dành cho Quản trị viên:*
 ❍ /autodl <on/off>*:* Bật hoặc tắt tính năng tự động tải link trong nhóm.
"""

AUTODL_CMD_HANDLER = CommandHandler(
    "autodl", autodl_toggle_command, filters=Filters.chat_type.groups, run_async=True
)
MANUAL_DL_HANDLER = CommandHandler(
    "dl", manual_social_download_command, run_async=True
)
AUTODL_MSG_HANDLER = MessageHandler(
    (Filters.text | Filters.caption) & ~Filters.command & Filters.chat_type.groups,
    auto_social_download_handler,
    run_async=True,
)

dispatcher.add_handler(AUTODL_CMD_HANDLER)
dispatcher.add_handler(MANUAL_DL_HANDLER)
dispatcher.add_handler(AUTODL_MSG_HANDLER, group=1)

__handlers__ = [AUTODL_CMD_HANDLER, MANUAL_DL_HANDLER, AUTODL_MSG_HANDLER]
