import threading
import time
from collections import OrderedDict

from sqlalchemy import Boolean, Column, Integer, String, UnicodeText, distinct, func

from FallenRobot.modules.helper_funcs.msg_types import Types
from FallenRobot.modules.sql import BASE, SESSION


class CustomFilters(BASE):
    __tablename__ = "cust_filters"
    chat_id = Column(String(14), primary_key=True)
    keyword = Column(UnicodeText, primary_key=True, nullable=False)
    reply = Column(UnicodeText, nullable=False)
    is_sticker = Column(Boolean, nullable=False, default=False)
    is_document = Column(Boolean, nullable=False, default=False)
    is_image = Column(Boolean, nullable=False, default=False)
    is_audio = Column(Boolean, nullable=False, default=False)
    is_voice = Column(Boolean, nullable=False, default=False)
    is_video = Column(Boolean, nullable=False, default=False)
    has_buttons = Column(Boolean, nullable=False, default=False)
    has_markdown = Column(Boolean, nullable=False, default=False)
    reply_text = Column(UnicodeText)
    file_id = Column(UnicodeText)
    random_respond = Column(Boolean, nullable=False, default=False)

    def __init__(
        self,
        chat_id,
        keyword,
        reply,
        is_sticker=False,
        is_document=False,
        is_image=False,
        is_audio=False,
        is_voice=False,
        is_video=False,
        has_buttons=False,
        reply_text=None,
        file_id=None,
        has_markdown=False,
        random_respond=False,
    ):
        self.chat_id = str(chat_id)
        self.keyword = keyword
        self.reply = reply
        self.is_sticker = is_sticker
        self.is_document = is_document
        self.is_image = is_image
        self.is_audio = is_audio
        self.is_voice = is_voice
        self.is_video = is_video
        self.has_buttons = has_buttons
        self.has_markdown = has_markdown
        self.reply_text = reply_text
        self.file_id = file_id
        self.random_respond = random_respond

    def __repr__(self):
        return "<Permissions for %s>" % self.chat_id

    def __eq__(self, other):
        return bool(
            isinstance(other, CustomFilters)
            and self.chat_id == other.chat_id
            and self.keyword == other.keyword
        )


class NewCustomFilters(BASE):
    __tablename__ = "cust_filters_new"
    chat_id = Column(String(14), primary_key=True)
    keyword = Column(UnicodeText, primary_key=True, nullable=False)
    text = Column(UnicodeText)
    fileid = Column(UnicodeText)
    annot = Column(UnicodeText)
    filt_type = Column(Integer, nullable=False)

    def __init__(self, chat_id, keyword, text, fileid, annot, filt_type):
        self.chat_id = str(chat_id)
        self.keyword = keyword
        self.text = text
        self.fileid = fileid
        self.annot = annot
        self.filt_type = filt_type

    def __repr__(self):
        return "<Filter '%s' for %s>" % (self.keyword, self.chat_id)

    def __eq__(self, other):
        return bool(
            isinstance(other, NewCustomFilters)
            and self.chat_id == other.chat_id
            and self.keyword == other.keyword
        )


class Buttons(BASE):
    __tablename__ = "cust_filter_urls"
    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(String(14), primary_key=True)
    keyword = Column(UnicodeText, primary_key=True)
    name = Column(UnicodeText, nullable=False)
    url = Column(UnicodeText, nullable=False)
    same_line = Column(Boolean, default=False)

    def __init__(self, chat_id, keyword, name, url, same_line=False):
        self.chat_id = str(chat_id)
        self.keyword = keyword
        self.name = name
        self.url = url
        self.same_line = same_line


CustomFilters.__table__.create(checkfirst=True)
NewCustomFilters.__table__.create(checkfirst=True)
Buttons.__table__.create(checkfirst=True)

CUST_FILT_LOCK = threading.RLock()
BUTTON_LOCK = threading.RLock()

# ==============================================================================
# CACHE DANH SÁCH TỪ KHÓA TRÊN RAM (TTL 10 PHÚT + LRU EVICTION TỐI ĐA 500 NHÓM)
# ==============================================================================
_CACHE_LOCK = threading.RLock()
_CACHE_TTL = 600.0
_MAX_CACHE_CHATS = 500
_CHAT_TRIGGERS_CACHE = OrderedDict()  # {chat_id_str: (set_of_keywords, expires_at)}


def _prune_trigger_cache(now: float):
    expired = [k for k, (_, exp) in _CHAT_TRIGGERS_CACHE.items() if now >= exp]
    for k in expired:
        _CHAT_TRIGGERS_CACHE.pop(k, None)
    if len(_CHAT_TRIGGERS_CACHE) >= _MAX_CACHE_CHATS:
        drop_count = max(1, len(_CHAT_TRIGGERS_CACHE) // 5)
        for k in list(_CHAT_TRIGGERS_CACHE.keys())[:drop_count]:
            _CHAT_TRIGGERS_CACHE.pop(k, None)


def _invalidate_trigger_cache(chat_id: str):
    with _CACHE_LOCK:
        _CHAT_TRIGGERS_CACHE.pop(str(chat_id), None)


def get_all_filters():
    try:
        return SESSION.query(NewCustomFilters).all()
    finally:
        SESSION.remove()


def add_filter(
    chat_id,
    keyword,
    reply,
    is_sticker=False,
    is_document=False,
    is_image=False,
    is_audio=False,
    is_voice=False,
    is_video=False,
    buttons=None,
):
    if buttons is None:
        buttons = []

    with CUST_FILT_LOCK:
        try:
            prev = SESSION.query(CustomFilters).get((str(chat_id), keyword))
            if prev:
                with BUTTON_LOCK:
                    prev_buttons = (
                        SESSION.query(Buttons)
                        .filter(Buttons.chat_id == str(chat_id), Buttons.keyword == keyword)
                        .all()
                    )
                    for btn in prev_buttons:
                        SESSION.delete(btn)
                SESSION.delete(prev)

            filt = CustomFilters(
                str(chat_id),
                keyword,
                reply,
                is_sticker,
                is_document,
                is_image,
                is_audio,
                is_voice,
                is_video,
                bool(buttons),
            )
            SESSION.add(filt)
            SESSION.commit()
        finally:
            SESSION.remove()

    for b_name, url, same_line in buttons:
        add_note_button_to_db(chat_id, keyword, b_name, url, same_line)

    _invalidate_trigger_cache(chat_id)


def new_add_filter(chat_id, keyword, reply_text, file_type, file_id, buttons):
    if buttons is None:
        buttons = []

    with CUST_FILT_LOCK:
        try:
            prev = SESSION.query(NewCustomFilters).get((str(chat_id), keyword))
            if prev:
                with BUTTON_LOCK:
                    prev_buttons = (
                        SESSION.query(Buttons)
                        .filter(Buttons.chat_id == str(chat_id), Buttons.keyword == keyword)
                        .all()
                    )
                    for btn in prev_buttons:
                        SESSION.delete(btn)
                SESSION.delete(prev)

            filt = NewCustomFilters(
                str(chat_id),
                keyword,
                reply_text,
                file_id,
                None,
                file_type.value,
            )
            SESSION.add(filt)
            SESSION.commit()
        finally:
            SESSION.remove()

    for b_name, url, same_line in buttons:
        add_note_button_to_db(chat_id, keyword, b_name, url, same_line)

    _invalidate_trigger_cache(chat_id)


def remove_filter(chat_id, keyword):
    with CUST_FILT_LOCK:
        try:
            filt = SESSION.query(NewCustomFilters).get((str(chat_id), keyword))
            if filt:
                with BUTTON_LOCK:
                    prev_buttons = (
                        SESSION.query(Buttons)
                        .filter(Buttons.chat_id == str(chat_id), Buttons.keyword == keyword)
                        .all()
                    )
                    for btn in prev_buttons:
                        SESSION.delete(btn)
                SESSION.delete(filt)
                SESSION.commit()
                _invalidate_trigger_cache(chat_id)
                return True
            SESSION.close()
            return False
        finally:
            SESSION.remove()


def get_chat_triggers(chat_id):
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _CHAT_TRIGGERS_CACHE.get(cid)
        if cached and now < cached[1]:
            _CHAT_TRIGGERS_CACHE.move_to_end(cid)
            return set(cached[0])

    try:
        all_filters = (
            SESSION.query(NewCustomFilters)
            .filter(NewCustomFilters.chat_id == cid)
            .all()
        )
        triggers = {x.keyword for x in all_filters}
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_trigger_cache(now)
        _CHAT_TRIGGERS_CACHE[cid] = (triggers, now + _CACHE_TTL)
        _CHAT_TRIGGERS_CACHE.move_to_end(cid)

    return set(triggers)


def get_chat_filters(chat_id):
    try:
        return (
            SESSION.query(NewCustomFilters)
            .filter(NewCustomFilters.chat_id == str(chat_id))
            .all()
        )
    finally:
        SESSION.remove()


def get_filter(chat_id, keyword):
    try:
        return SESSION.query(NewCustomFilters).get((str(chat_id), keyword))
    finally:
        SESSION.remove()


def add_note_button_to_db(chat_id, keyword, b_name, url, same_line):
    with BUTTON_LOCK:
        try:
            button = Buttons(str(chat_id), keyword, b_name, url, same_line)
            SESSION.add(button)
            SESSION.commit()
        finally:
            SESSION.remove()


def get_buttons(chat_id, keyword):
    try:
        return (
            SESSION.query(Buttons)
            .filter(Buttons.chat_id == str(chat_id), Buttons.keyword == keyword)
            .order_by(Buttons.id)
            .all()
        )
    finally:
        SESSION.remove()


def num_filters():
    try:
        return SESSION.query(NewCustomFilters).count()
    finally:
        SESSION.remove()


def num_chats():
    try:
        return SESSION.query(distinct(NewCustomFilters.chat_id)).count()
    finally:
        SESSION.remove()


def __load_chat_filters():
    pass


def __migrate_filters():
    with CUST_FILT_LOCK:
        try:
            all_filters = SESSION.query(CustomFilters).all()
            for x in all_filters:
                if x.is_sticker:
                    filt_type = Types.STICKER
                elif x.is_document:
                    filt_type = Types.DOCUMENT
                elif x.is_image:
                    filt_type = Types.PHOTO
                elif x.is_audio:
                    filt_type = Types.AUDIO
                elif x.is_voice:
                    filt_type = Types.VOICE
                elif x.is_video:
                    filt_type = Types.VIDEO
                elif x.has_buttons:
                    filt_type = Types.BUTTON_TEXT
                else:
                    filt_type = Types.TEXT

                filt = NewCustomFilters(
                    x.chat_id, x.keyword, x.reply, x.file_id, None, filt_type.value
                )
                SESSION.add(filt)
                SESSION.delete(x)
            SESSION.commit()
        finally:
            SESSION.remove()


def migrate_chat(old_chat_id, new_chat_id):
    with CUST_FILT_LOCK:
        try:
            chat_filters = (
                SESSION.query(NewCustomFilters)
                .filter(NewCustomFilters.chat_id == str(old_chat_id))
                .all()
            )
            for filt in chat_filters:
                filt.chat_id = str(new_chat_id)
            SESSION.commit()
        finally:
            SESSION.remove()

    with BUTTON_LOCK:
        try:
            chat_buttons = (
                SESSION.query(Buttons)
                .filter(Buttons.chat_id == str(old_chat_id))
                .all()
            )
            for btn in chat_buttons:
                btn.chat_id = str(new_chat_id)
            SESSION.commit()
        finally:
            SESSION.remove()

    _invalidate_trigger_cache(old_chat_id)
    _invalidate_trigger_cache(new_chat_id)
