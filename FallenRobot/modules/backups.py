import json
import threading
import time
from io import BytesIO

from telegram import ParseMode
from telegram.error import BadRequest
from telegram.ext import CommandHandler

import FallenRobot.modules.sql.blacklist_sql as blacklistsql
import FallenRobot.modules.sql.locks_sql as locksql
import FallenRobot.modules.sql.notes_sql as sql
import FallenRobot.modules.sql.rules_sql as rulessql
from FallenRobot import EVENT_LOGS, LOGGER, OWNER_ID, dispatcher
from FallenRobot.__main__ import DATA_IMPORT
from FallenRobot.modules.connection import connected
from FallenRobot.modules.helper_funcs.alternate import typing_action
from FallenRobot.modules.helper_funcs.chat_status import user_admin
from FallenRobot.modules.sql import disable_sql as disabledsql

# Giới hạn tần suất xuất backup trên RAM (3 giờ / lần / nhóm, trừ Owner)
_EXPORT_COOLDOWN_SECONDS = 10800
_EXPORT_LOCK = threading.Lock()
_LAST_EXPORT_TS = {}


@user_admin
@typing_action
def import_data(update, context):
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    conn = connected(context.bot, update, chat, user.id, need_admin=True)
    if conn:
        chat = dispatcher.bot.getChat(conn)
        chat_name = chat.title
    else:
        if msg.chat.type == "private":
            msg.reply_text("Lệnh này chỉ sử dụng được trong nhóm chat (hoặc qua /connect)!")
            return ""
        chat = update.effective_chat
        chat_name = msg.chat.title

    if not (msg.reply_to_message and msg.reply_to_message.document):
        msg.reply_text("Vui lòng reply trực tiếp vào tệp `.backup` kèm lệnh `/import` để khôi phục dữ liệu!")
        return

    try:
        file_info = context.bot.get_file(msg.reply_to_message.document.file_id)
    except BadRequest:
        msg.reply_text("Không thể tải tệp sao lưu này. Hãy thử tải về và gửi lại tệp khác!")
        return

    try:
        with BytesIO() as file_buf:
            file_info.download(out=file_buf)
            file_buf.seek(0)
            data = json.load(file_buf)
    except Exception:
        msg.reply_text("Tệp sao lưu không đúng định dạng JSON hoặc đã bị hỏng!")
        return

    if len(data) > 1 and str(chat.id) not in data:
        msg.reply_text("Tệp sao lưu chứa dữ liệu của nhiều nhóm khác nhau và không khớp với ID nhóm hiện tại!")
        return

    if data.get(str(chat.id)) is None:
        if conn:
            text = f"Tệp sao lưu này thuộc về một nhóm khác, không thể khôi phục vào *{chat_name}*."
        else:
            text = "Tệp sao lưu này thuộc về một nhóm khác, không thể khôi phục vào nhóm hiện tại."
        msg.reply_text(text, parse_mode=ParseMode.MARKDOWN)
        return

    try:
        if str(context.bot.id) != str(data[str(chat.id)]["bot"]):
            msg.reply_text(
                "⚠️ Lưu ý: Tệp sao lưu được tạo từ một bot khác, các tệp đính kèm (ảnh, video, sticker) có thể không hoạt động."
            )
    except Exception:
        pass

    hashes = data[str(chat.id)].get("hashes", {})
    try:
        for mod in DATA_IMPORT:
            mod.__import_data__(str(chat.id), hashes)
    except Exception:
        msg.reply_text("Đã xảy ra lỗi trong quá trình khôi phục dữ liệu. Vui lòng thử lại sau!")
        LOGGER.exception("Khôi phục backup thất bại cho nhóm %s (%s).", str(chat.id), str(chat.title))
        return

    if conn:
        text = f"✅ Đã khôi phục toàn bộ dữ liệu sao lưu cho nhóm *{chat_name}*."
    else:
        text = "✅ Đã khôi phục toàn bộ dữ liệu sao lưu cho nhóm."
    msg.reply_text(text, parse_mode=ParseMode.MARKDOWN)


@user_admin
@typing_action
def export_data(update, context):
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    current_chat_id = chat.id

    conn = connected(context.bot, update, chat, user.id, need_admin=True)
    if conn:
        chat = dispatcher.bot.getChat(conn)
        chat_id = conn
    else:
        if msg.chat.type == "private":
            msg.reply_text("Lệnh này chỉ sử dụng được trong nhóm chat (hoặc qua /connect)!")
            return ""
        chat_id = chat.id

    now = time.time()
    if user.id != OWNER_ID:
        with _EXPORT_LOCK:
            next_allowed = _LAST_EXPORT_TS.get(chat_id, 0)
            if now < next_allowed:
                time_fmt = time.strftime("%H:%M:%S %d/%m/%Y", time.localtime(next_allowed))
                msg.reply_text(
                    f"⏳ Nhóm chỉ có thể xuất sao lưu mỗi 3 giờ một lần!\nBạn có thể sao lưu lại vào lúc `{time_fmt}`.",
                    parse_mode=ParseMode.MARKDOWN,
                )
                return
            if len(_LAST_EXPORT_TS) > 500:
                _LAST_EXPORT_TS.clear()
            _LAST_EXPORT_TS[chat_id] = now + _EXPORT_COOLDOWN_SECONDS

    note_list = sql.get_all_chat_notes(chat_id)
    notes = {}
    for note in note_list:
        key = f"#{note.name}"
        if note.msgtype == 1:
            buttons = sql.get_buttons(chat_id, note.name)
            btn_list = [(btn.name, btn.url, bool(btn.same_line)) for btn in buttons]
            notes[key] = f"###button###: {note.value}<###button###>{btn_list}"
        elif note.msgtype == 2:
            notes[key] = f"###sticker###:{note.file}"
        elif note.msgtype == 3:
            notes[key] = f"###file###:{note.file}<###TYPESPLIT###>{note.value}"
        elif note.msgtype == 4:
            notes[key] = f"###photo###:{note.file}<###TYPESPLIT###>{note.value}"
        elif note.msgtype == 5:
            notes[key] = f"###audio###:{note.file}<###TYPESPLIT###>{note.value}"
        elif note.msgtype == 6:
            notes[key] = f"###voice###:{note.file}<###TYPESPLIT###>{note.value}"
        elif note.msgtype == 7:
            notes[key] = f"###video###:{note.file}<###TYPESPLIT###>{note.value}"
        elif note.msgtype == 8:
            notes[key] = f"###video_note###:{note.file}<###TYPESPLIT###>{note.value}"
        else:
            notes[key] = str(note.value)

    rules = rulessql.get_rules(chat_id)
    bl = list(blacklistsql.get_chat_blacklist(chat_id))
    disabledcmd = list(disabledsql.get_all_disabled(chat_id))

    curr_locks = locksql.get_locks(chat_id)
    curr_restr = locksql.get_restr(chat_id)

    locked_lock = (
        {
            "sticker": curr_locks.sticker,
            "audio": curr_locks.audio,
            "voice": curr_locks.voice,
            "document": curr_locks.document,
            "video": curr_locks.video,
            "contact": curr_locks.contact,
            "photo": curr_locks.photo,
            "gif": curr_locks.gif,
            "url": curr_locks.url,
            "bots": curr_locks.bots,
            "forward": curr_locks.forward,
            "game": curr_locks.game,
            "location": curr_locks.location,
            "rtl": curr_locks.rtl,
        }
        if curr_locks
        else {}
    )

    locked_restr = (
        {
            "messages": curr_restr.messages,
            "media": curr_restr.media,
            "other": curr_restr.other,
            "previews": curr_restr.preview,
            "all": all(
                [curr_restr.messages, curr_restr.media, curr_restr.other, curr_restr.preview]
            ),
        }
        if curr_restr
        else {}
    )

    backup = {
        str(chat_id): {
            "bot": context.bot.id,
            "hashes": {
                "info": {"rules": rules},
                "extra": notes,
                "blacklist": bl,
                "disabled": disabledcmd,
                "locks": {"locks": locked_lock, "restrict": locked_restr},
            },
        }
    }

    # Tạo tệp sao lưu trực tiếp trên RAM bằng BytesIO (không ghi tệp rác ra ổ đĩa)
    backup_bytes = BytesIO(json.dumps(backup, indent=4, ensure_ascii=False).encode("utf-8"))
    backup_bytes.name = f"Backup_{chat_id}.backup"

    context.bot.send_chat_action(current_chat_id, "upload_document")
    tgl = time.strftime("%H:%M:%S - %d/%m/%Y", time.localtime(now))

    if EVENT_LOGS:
        try:
            context.bot.send_message(
                EVENT_LOGS,
                f"📤 *Đã xuất bản sao lưu nhóm:*\n• Nhóm: `{chat.title}`\n• ID: `{chat_id}`\n• Thời gian: `{tgl}`",
                parse_mode=ParseMode.MARKDOWN,
            )
        except BadRequest:
            pass

    context.bot.send_document(
        current_chat_id,
        document=backup_bytes,
        caption=(
            f"📤 *Xuất dữ liệu sao lưu thành công!*\n"
            f"• Nhóm: `{chat.title}`\n"
            f"• ID nhóm: `{chat_id}`\n"
            f"• Thời gian: `{tgl}`\n\n"
            f"_Bao gồm: Nội quy, Ghi chú, Từ cấm, Lệnh tắt và Cài đặt khóa._"
        ),
        timeout=120,
        reply_to_message_id=msg.message_id,
        parse_mode=ParseMode.MARKDOWN,
    )


__mod_name__ = "Sao Lưu"

__help__ = """
*Chỉ dành cho Quản trị viên nhóm:*

 ❍ /export*:* Xuất dữ liệu cài đặt của nhóm (Nội quy, Ghi chú, Từ cấm, Lệnh tắt, Khóa) thành tệp `.backup`.
 ❍ /import*:* Reply vào tệp `.backup` để khôi phục dữ liệu vào nhóm.
"""

IMPORT_HANDLER = CommandHandler("import", import_data, run_async=True)
EXPORT_HANDLER = CommandHandler("export", export_data, run_async=True)

dispatcher.add_handler(IMPORT_HANDLER)
dispatcher.add_handler(EXPORT_HANDLER)
