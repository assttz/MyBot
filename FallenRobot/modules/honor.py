import html
import re
import threading
from typing import Dict, List, Optional, Tuple

from sqlalchemy import BigInteger, Column, String, UnicodeText
from sqlalchemy.exc import OperationalError, PendingRollbackError
from telegram import MessageEntity, ParseMode, Update
from telegram.error import BadRequest
from telegram.ext import CallbackContext, CommandHandler, Filters
from telegram.utils.helpers import mention_html

from FallenRobot import dispatcher
from FallenRobot.modules.helper_funcs.chat_status import user_admin
from FallenRobot.modules.sql import BASE, SESSION
from FallenRobot.modules.users import get_user_id


# ==============================================================================
# CƠ SỞ DỮ LIỆU POSTGRESQL & CACHE RAM CHO BẢNG VINH DANH
# ==============================================================================
class HonorBoard(BASE):
    __tablename__ = "honor_boards"

    chat_id = Column(String(20), primary_key=True)
    board_key = Column(String(120), primary_key=True)
    board_title = Column(UnicodeText, nullable=False)

    def __init__(self, chat_id: str, board_key: str, board_title: str):
        self.chat_id = str(chat_id)
        self.board_key = board_key
        self.board_title = board_title


class HonorEntry(BASE):
    __tablename__ = "honor_board_entries"

    chat_id = Column(String(20), primary_key=True)
    board_key = Column(String(120), primary_key=True)
    member_key = Column(String(120), primary_key=True)
    user_id = Column(BigInteger, nullable=True)
    username = Column(String(64), nullable=True)
    display_name = Column(UnicodeText, nullable=False)

    def __init__(
        self,
        chat_id: str,
        board_key: str,
        member_key: str,
        display_name: str,
        user_id: Optional[int] = None,
        username: Optional[str] = None,
    ):
        self.chat_id = str(chat_id)
        self.board_key = board_key
        self.member_key = member_key
        self.user_id = user_id
        self.username = username
        self.display_name = display_name


HonorBoard.__table__.create(checkfirst=True)
HonorEntry.__table__.create(checkfirst=True)

HONOR_LOCK = threading.RLock()
# Cấu trúc cache: {chat_id_str: {board_key: {"title": str, "entries": [dict, ...]}}}
_HONOR_CACHE: Dict[str, Dict[str, dict]] = {}


def _load_honor_cache():
    global _HONOR_CACHE
    with HONOR_LOCK:
        try:
            boards = SESSION.query(HonorBoard).all()
            entries = SESSION.query(HonorEntry).all()
            cache: Dict[str, Dict[str, dict]] = {}
            for b in boards:
                cid = str(b.chat_id)
                cache.setdefault(cid, {})[b.board_key] = {
                    "title": b.board_title,
                    "entries": [],
                }
            for e in entries:
                cid = str(e.chat_id)
                if cid in cache and e.board_key in cache[cid]:
                    cache[cid][e.board_key]["entries"].append(
                        {
                            "member_key": e.member_key,
                            "user_id": int(e.user_id) if e.user_id else None,
                            "username": e.username,
                            "display_name": e.display_name,
                        }
                    )
            _HONOR_CACHE = cache
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()


_load_honor_cache()


def _delete_msg_job(context: CallbackContext):
    chat_id, msg_id = context.job.context
    try:
        context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
    except BadRequest:
        pass


def _resolve_member_token(
    bot, chat, token: str, text_mentions: Dict[str, int]
) -> Optional[dict]:
    """Chuẩn hóa một mục người chơi (@username, id_tele, text_mention hoặc tên thuần)."""
    raw = (token or "").strip()
    if not raw:
        return None

    # 1. Kiểm tra text_mention (khi tag người không có username)
    if raw in text_mentions:
        uid = text_mentions[raw]
        try:
            member = chat.get_member(uid)
            u = member.user
            dname = u.full_name or u.first_name or raw
            uname = u.username.lower() if u.username else None
            return {
                "member_key": f"id:{uid}",
                "user_id": uid,
                "username": uname,
                "display_name": dname,
            }
        except Exception:
            return {
                "member_key": f"id:{uid}",
                "user_id": uid,
                "username": None,
                "display_name": raw,
            }

    # 2. Nhập ID số Telegram
    if raw.lstrip("-").isdigit():
        uid = int(raw)
        dname = str(uid)
        uname = None
        try:
            member = chat.get_member(uid)
            if member and member.user:
                dname = member.user.full_name or member.user.first_name or str(uid)
                uname = member.user.username.lower() if member.user.username else None
        except Exception:
            try:
                u_chat = bot.get_chat(uid)
                dname = u_chat.full_name or u_chat.first_name or str(uid)
                uname = u_chat.username.lower() if u_chat.username else None
            except Exception:
                pass
        return {
            "member_key": f"id:{uid}",
            "user_id": uid,
            "username": uname,
            "display_name": dname,
        }

    # 3. Nhập @username
    if raw.startswith("@") and len(raw) > 1:
        uname_clean = raw[1:].strip().lower()
        uid = get_user_id(f"@{uname_clean}")
        dname = f"@{uname_clean}"
        if uid:
            try:
                member = chat.get_member(uid)
                if member and member.user:
                    dname = member.user.full_name or member.user.first_name or dname
                    if member.user.username:
                        uname_clean = member.user.username.lower()
            except Exception:
                pass
            return {
                "member_key": f"id:{uid}",
                "user_id": int(uid),
                "username": uname_clean,
                "display_name": dname,
            }
        return {
            "member_key": f"user:{uname_clean}",
            "user_id": None,
            "username": uname_clean,
            "display_name": f"@{uname_clean}",
        }

    # 4. Nhập tên hiển thị tự do (cho phép trong /taobangvinhdanh Test người1-người2)
    return {
        "member_key": f"name:{raw.lower()}",
        "user_id": None,
        "username": None,
        "display_name": raw,
    }


def _extract_text_mentions(message) -> Dict[str, int]:
    res: Dict[str, int] = {}
    if not message:
        return res
    try:
        ents = message.parse_entities([MessageEntity.TEXT_MENTION])
        for ent, ent_txt in ents.items():
            if ent.user and ent_txt:
                res[ent_txt.strip()] = ent.user.id
    except Exception:
        pass
    return res


def _find_board_key(cid_str: str, raw_board_name: str) -> Optional[str]:
    target = (raw_board_name or "").strip().lower()
    if not target:
        return None
    chat_boards = _HONOR_CACHE.get(cid_str, {})
    if target in chat_boards:
        return target
    for b_key, b_data in chat_boards.items():
        if b_data["title"].strip().lower() == target:
            return b_key
    return None


def _entry_matches_query(entry: dict, query_token: str, text_mentions: Dict[str, int]) -> bool:
    q = (query_token or "").strip()
    if not q:
        return False
    if q in text_mentions:
        return entry.get("user_id") == text_mentions[q]
    if q.lstrip("-").isdigit():
        return entry.get("user_id") == int(q)
    if q.startswith("@"):
        uname = q[1:].strip().lower()
        if entry.get("username") and entry["username"].lower() == uname:
            return True
        uid = get_user_id(f"@{uname}")
        if uid and entry.get("user_id") == int(uid):
            return True
        return entry.get("member_key") == f"user:{uname}"
    return (
        entry.get("display_name", "").strip().lower() == q.lower()
        or entry.get("member_key") == f"name:{q.lower()}"
    )


# ==============================================================================
# CÁC LỆNH QUẢN TRỊ & TRA CỨU BẢNG VINH DANH (CHỈ ADMINS)
# ==============================================================================
@user_admin
def taobangvinhdanh_command(update: Update, context: CallbackContext):
    """/taobangvinhdanh <tên bảng> <người1-người2-...>"""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        message.reply_text("Lệnh này chỉ sử dụng được trong nhóm chat!")
        return

    raw_text = (message.text or "").strip()
    parts = raw_text.split(None, 2)
    if len(parts) < 3:
        message.reply_text(
            "Cú pháp: <code>/taobangvinhdanh &lt;tên_bảng&gt; &lt;người1-người2-...&gt;</code>\n"
            "Ví dụ: <code>/taobangvinhdanh Test người1-người2</code> hoặc <code>/taobangvinhdanh MVP @user1-123456789</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    board_title = parts[1].strip()
    board_key = board_title.lower()
    raw_members_str = parts[2].strip()
    tokens = [t.strip() for t in raw_members_str.split("-") if t.strip()]

    if not tokens:
        message.reply_text("Vui lòng nhập ít nhất 1 thành viên vào bảng vinh danh!")
        return

    text_mentions = _extract_text_mentions(message)
    resolved_list: List[dict] = []
    seen_keys = set()
    for tok in tokens:
        item = _resolve_member_token(context.bot, chat, tok, text_mentions)
        if item and item["member_key"] not in seen_keys:
            seen_keys.add(item["member_key"])
            resolved_list.append(item)

    if not resolved_list:
        message.reply_text("Không nhận diện được danh sách thành viên hợp lệ!")
        return

    cid_str = str(chat.id)
    with HONOR_LOCK:
        try:
            SESSION.query(HonorEntry).filter(
                HonorEntry.chat_id == cid_str, HonorEntry.board_key == board_key
            ).delete()
            board_row = (
                SESSION.query(HonorBoard)
                .filter(HonorBoard.chat_id == cid_str, HonorBoard.board_key == board_key)
                .first()
            )
            if not board_row:
                board_row = HonorBoard(cid_str, board_key, board_title)
                SESSION.add(board_row)
            else:
                board_row.board_title = board_title

            for item in resolved_list:
                SESSION.add(
                    HonorEntry(
                        chat_id=cid_str,
                        board_key=board_key,
                        member_key=item["member_key"],
                        display_name=item["display_name"],
                        user_id=item["user_id"],
                        username=item["username"],
                    )
                )
            SESSION.commit()
            _HONOR_CACHE.setdefault(cid_str, {})[board_key] = {
                "title": board_title,
                "entries": resolved_list,
            }
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
            message.reply_text("Lỗi kết nối cơ sở dữ liệu khi tạo bảng vinh danh, vui lòng thử lại!")
            return
        finally:
            SESSION.remove()

    names_preview = ", ".join(html.escape(x["display_name"]) for x in resolved_list)
    message.reply_text(
        f"🏅 Đã tạo bảng vinh danh <b>{html.escape(board_title)}</b> thành công với <b>{len(resolved_list)}</b> thành viên:\n"
        f"• {names_preview}",
        parse_mode=ParseMode.HTML,
    )


@user_admin
def addvinhdanh_command(update: Update, context: CallbackContext):
    """/addvinhdanh <tên bảng> <@username_tele/id_tele>"""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        return

    raw_text = (message.text or "").strip()
    parts = raw_text.split(None, 2)
    if len(parts) < 3:
        message.reply_text(
            "Cú pháp: <code>/addvinhdanh &lt;tên_bảng&gt; &lt;@username_tele/id_tele&gt;</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    cid_str = str(chat.id)
    board_key = _find_board_key(cid_str, parts[1])
    if not board_key:
        message.reply_text(
            f"❌ Không tìm thấy bảng vinh danh <b>{html.escape(parts[1])}</b> trong nhóm!",
            parse_mode=ParseMode.HTML,
        )
        return

    text_mentions = _extract_text_mentions(message)
    tokens = [t.strip() for t in parts[2].split("-") if t.strip()]
    added_names: List[str] = []

    with HONOR_LOCK:
        board_data = _HONOR_CACHE[cid_str][board_key]
        existing_keys = {e["member_key"] for e in board_data["entries"]}
        try:
            for tok in tokens:
                item = _resolve_member_token(context.bot, chat, tok, text_mentions)
                if not item or item["member_key"] in existing_keys:
                    continue
                SESSION.add(
                    HonorEntry(
                        chat_id=cid_str,
                        board_key=board_key,
                        member_key=item["member_key"],
                        display_name=item["display_name"],
                        user_id=item["user_id"],
                        username=item["username"],
                    )
                )
                board_data["entries"].append(item)
                existing_keys.add(item["member_key"])
                added_names.append(item["display_name"])
            SESSION.commit()
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
            message.reply_text("Lỗi cơ sở dữ liệu khi thêm vào bảng vinh danh!")
            return
        finally:
            SESSION.remove()

    if not added_names:
        message.reply_text("Thành viên này đã có mặt trong bảng vinh danh hoặc không hợp lệ!")
        return

    message.reply_text(
        f"✅ Đã thêm <b>{html.escape(', '.join(added_names))}</b> vào bảng vinh danh <b>{html.escape(board_data['title'])}</b>!",
        parse_mode=ParseMode.HTML,
    )


@user_admin
def xoabangvinhdanh_command(update: Update, context: CallbackContext):
    """/xoabangvinhdanh <tên bảng>"""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        return

    parts = (message.text or "").strip().split(None, 1)
    if len(parts) < 2:
        message.reply_text(
            "Cú pháp: <code>/xoabangvinhdanh &lt;tên_bảng&gt;</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    cid_str = str(chat.id)
    board_key = _find_board_key(cid_str, parts[1])
    if not board_key:
        message.reply_text(
            f"❌ Không tìm thấy bảng vinh danh <b>{html.escape(parts[1])}</b>!",
            parse_mode=ParseMode.HTML,
        )
        return

    with HONOR_LOCK:
        board_title = _HONOR_CACHE[cid_str][board_key]["title"]
        try:
            SESSION.query(HonorEntry).filter(
                HonorEntry.chat_id == cid_str, HonorEntry.board_key == board_key
            ).delete()
            SESSION.query(HonorBoard).filter(
                HonorBoard.chat_id == cid_str, HonorBoard.board_key == board_key
            ).delete()
            SESSION.commit()
            _HONOR_CACHE[cid_str].pop(board_key, None)
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
            message.reply_text("Lỗi cơ sở dữ liệu khi xóa bảng vinh danh!")
            return
        finally:
            SESSION.remove()

    message.reply_text(
        f"🗑 Đã xóa bảng vinh danh <b>{html.escape(board_title)}</b> thành công.",
        parse_mode=ParseMode.HTML,
    )


@user_admin
def xoavinhdanh_command(update: Update, context: CallbackContext):
    """/xoavinhdanh <tên bảng> <@username_tele/id_tele>"""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        return

    parts = (message.text or "").strip().split(None, 2)
    if len(parts) < 3:
        message.reply_text(
            "Cú pháp: <code>/xoavinhdanh &lt;tên_bảng&gt; &lt;@username_tele/id_tele&gt;</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    cid_str = str(chat.id)
    board_key = _find_board_key(cid_str, parts[1])
    if not board_key:
        message.reply_text(
            f"❌ Không tìm thấy bảng vinh danh <b>{html.escape(parts[1])}</b>!",
            parse_mode=ParseMode.HTML,
        )
        return

    text_mentions = _extract_text_mentions(message)
    target_query = parts[2].strip()

    with HONOR_LOCK:
        board_data = _HONOR_CACHE[cid_str][board_key]
        matched_entry = next(
            (e for e in board_data["entries"] if _entry_matches_query(e, target_query, text_mentions)),
            None,
        )
        if not matched_entry:
            message.reply_text(
                f"❌ Không tìm thấy người này trong bảng vinh danh <b>{html.escape(board_data['title'])}</b>!",
                parse_mode=ParseMode.HTML,
            )
            return

        try:
            SESSION.query(HonorEntry).filter(
                HonorEntry.chat_id == cid_str,
                HonorEntry.board_key == board_key,
                HonorEntry.member_key == matched_entry["member_key"],
            ).delete()
            SESSION.commit()
            board_data["entries"].remove(matched_entry)
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
            message.reply_text("Lỗi cơ sở dữ liệu khi xóa thành viên khỏi bảng vinh danh!")
            return
        finally:
            SESSION.remove()

    message.reply_text(
        f"✅ Đã xóa <b>{html.escape(matched_entry['display_name'])}</b> khỏi bảng vinh danh <b>{html.escape(board_data['title'])}</b>.",
        parse_mode=ParseMode.HTML,
    )


@user_admin
def vinhdanh_command(update: Update, context: CallbackContext):
    """
    - /vinhdanh: Xem danh sách các bảng vinh danh hiện tại.
    - /vinhdanh <tên bảng>: Hiển thị bảng vinh danh bằng text đẹp như lệnh /rank.
    - /vinhdanh <@username_tele/id_tele>: Hiển thị các bảng vinh danh mà người đó góp mặt.
    """
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        return

    cid_str = str(chat.id)
    chat_boards = _HONOR_CACHE.get(cid_str, {})
    parts = (message.text or "").strip().split(None, 1)

    # 1. /vinhdanh (không tham số -> liệt kê danh sách các bảng hiện có)
    if len(parts) < 2:
        if not chat_boards:
            message.reply_text("Hiện chưa có bảng vinh danh nào được tạo trong nhóm này.")
            return

        lines = [f"🏆 <b>DANH SÁCH BẢNG VINH DANH — {html.escape(chat.title or '')}</b>\n"]
        for idx, (_, bdata) in enumerate(chat_boards.items(), start=1):
            lines.append(
                f"  <b>{idx}.</b> <b>{html.escape(bdata['title'])}</b> ({len(bdata['entries'])} thành viên)"
            )
        lines.append("\n💡 <i>Dùng <code>/vinhdanh &lt;tên_bảng&gt;</code> để xem chi tiết từng bảng.</i>")
        message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
        return

    arg_str = parts[1].strip()
    text_mentions = _extract_text_mentions(message)

    # 2. Kiểm tra xem tham số có khớp với <tên bảng> không
    board_key = _find_board_key(cid_str, arg_str)
    if board_key:
        bdata = chat_boards[board_key]
        entries = bdata["entries"]
        medals = ["🥇", "🥈", "🥉"]
        lines = [
            f"🎖 <b>BẢNG VINH DANH: {html.escape(bdata['title']).upper()}</b>",
            f"🏛 Nhóm: <b>{html.escape(chat.title or '')}</b>\n",
        ]
        if not entries:
            lines.append("<i>(Bảng này hiện chưa có thành viên nào)</i>")
        else:
            for idx, ent in enumerate(entries, start=1):
                prefix = medals[idx - 1] if idx <= 3 else f"<b>#{idx}</b>"
                dname = html.escape(ent["display_name"])
                if ent.get("user_id"):
                    user_tag = mention_html(ent["user_id"], dname)
                else:
                    user_tag = f"<b>{dname}</b>"
                lines.append(f"{prefix} {user_tag} — 👑 <b>Vinh Danh</b>")

        lines.append("\n⏱ <i>Bảng vinh danh tự xóa sau 25 giây.</i>")
        sent = message.reply_text(
            "\n".join(lines),
            parse_mode=ParseMode.HTML,
            skip_cleanup=True,
        )
        if context.job_queue and sent:
            context.job_queue.run_once(
                _delete_msg_job,
                when=25,
                context=(chat.id, sent.message_id),
            )
        return

    # 3. Kiểm tra theo <@username_tele/id_tele>
    matched_boards: List[str] = []
    resolved_display_name: Optional[str] = None

    for _, bdata in chat_boards.items():
        for ent in bdata["entries"]:
            if _entry_matches_query(ent, arg_str, text_mentions):
                matched_boards.append(bdata["title"])
                if not resolved_display_name:
                    resolved_display_name = ent["display_name"]
                break

    if matched_boards:
        if not resolved_display_name:
            resolved_item = _resolve_member_token(context.bot, chat, arg_str, text_mentions)
            resolved_display_name = resolved_item["display_name"] if resolved_item else arg_str
        boards_str = ", ".join(html.escape(b) for b in matched_boards)
        message.reply_text(
            f"🏅 <b>{html.escape(resolved_display_name)}</b> đang xuất hiện trong các bảng vinh danh <b>{boards_str}</b>",
            parse_mode=ParseMode.HTML,
        )
        return

    message.reply_text(
        f"❌ Không tìm thấy bảng vinh danh hoặc thành viên nào khớp với <code>{html.escape(arg_str)}</code>.",
        parse_mode=ParseMode.HTML,
    )


def __stats__():
    total_boards = sum(len(v) for v in _HONOR_CACHE.values())
    return f"• {total_boards} bảng vinh danh đang lưu trữ."


def __migrate__(old_chat_id, new_chat_id):
    old_str = str(old_chat_id)
    new_str = str(new_chat_id)
    with HONOR_LOCK:
        try:
            SESSION.query(HonorBoard).filter(HonorBoard.chat_id == old_str).update(
                {"chat_id": new_str}
            )
            SESSION.query(HonorEntry).filter(HonorEntry.chat_id == old_str).update(
                {"chat_id": new_str}
            )
            SESSION.commit()
            if old_str in _HONOR_CACHE:
                _HONOR_CACHE[new_str] = _HONOR_CACHE.pop(old_str)
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()


__mod_name__ = "Vinh Danh"

__help__ = """
*Quản lý & Hiển thị Bảng Vinh Danh thành viên trong nhóm (Chỉ dành cho Quản trị viên):*

 ❍ /taobangvinhdanh <tên bảng> <người1-người2-...>*:* Tạo mới hoặc cập nhật bảng vinh danh (ngăn cách nhiều người bằng dấu `-`, hỗ trợ `@username`, `id_tele` hoặc tên).
 ❍ /addvinhdanh <tên bảng> <@username_tele/id_tele>*:* Thêm thành viên vào bảng vinh danh đã có.
 ❍ /xoavinhdanh <tên bảng> <@username_tele/id_tele>*:* Xóa một thành viên khỏi bảng vinh danh.
 ❍ /xoabangvinhdanh <tên bảng>*:* Xóa toàn bộ bảng vinh danh.
 ❍ /vinhdanh*:* Xem danh sách các bảng vinh danh hiện có.
 ❍ /vinhdanh <tên bảng>*:* Hiển thị bảng vinh danh dạng thẻ đẹp (tự xóa sau 25 giây).
 ❍ /vinhdanh <@username_tele/id_tele>*:* Kiểm tra người đó đang góp mặt trong những bảng vinh danh nào.
"""

TAO_VINHDANH_HANDLER = CommandHandler(
    "taobangvinhdanh", taobangvinhdanh_command, filters=Filters.chat_type.groups, run_async=True
)
ADD_VINHDANH_HANDLER = CommandHandler(
    "addvinhdanh", addvinhdanh_command, filters=Filters.chat_type.groups, run_async=True
)
XOA_BANG_VINHDANH_HANDLER = CommandHandler(
    "xoabangvinhdanh", xoabangvinhdanh_command, filters=Filters.chat_type.groups, run_async=True
)
XOA_VINHDANH_HANDLER = CommandHandler(
    "xoavinhdanh", xoavinhdanh_command, filters=Filters.chat_type.groups, run_async=True
)
VINHDANH_HANDLER = CommandHandler(
    "vinhdanh", vinhdanh_command, filters=Filters.chat_type.groups, run_async=True
)

dispatcher.add_handler(TAO_VINHDANH_HANDLER)
dispatcher.add_handler(ADD_VINHDANH_HANDLER)
dispatcher.add_handler(XOA_BANG_VINHDANH_HANDLER)
dispatcher.add_handler(XOA_VINHDANH_HANDLER)
dispatcher.add_handler(VINHDANH_HANDLER)

__handlers__ = [
    TAO_VINHDANH_HANDLER,
    ADD_VINHDANH_HANDLER,
    XOA_BANG_VINHDANH_HANDLER,
    XOA_VINHDANH_HANDLER,
    VINHDANH_HANDLER,
]
