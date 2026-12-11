import threading
import time
from collections import OrderedDict

from sqlalchemy import Boolean, Column, String

from FallenRobot.modules.sql import BASE, SESSION


class Permissions(BASE):
    __tablename__ = "permissions"
    chat_id = Column(String(14), primary_key=True)
    audio = Column(Boolean, default=False)
    voice = Column(Boolean, default=False)
    contact = Column(Boolean, default=False)
    video = Column(Boolean, default=False)
    document = Column(Boolean, default=False)
    photo = Column(Boolean, default=False)
    sticker = Column(Boolean, default=False)
    gif = Column(Boolean, default=False)
    url = Column(Boolean, default=False)
    bots = Column(Boolean, default=False)
    forward = Column(Boolean, default=False)
    game = Column(Boolean, default=False)
    location = Column(Boolean, default=False)
    rtl = Column(Boolean, default=False)
    button = Column(Boolean, default=False)
    egame = Column(Boolean, default=False)
    inline = Column(Boolean, default=False)

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)
        self.audio = False
        self.voice = False
        self.contact = False
        self.video = False
        self.document = False
        self.photo = False
        self.sticker = False
        self.gif = False
        self.url = False
        self.bots = False
        self.forward = False
        self.game = False
        self.location = False
        self.rtl = False
        self.button = False
        self.egame = False
        self.inline = False

    def __repr__(self):
        return "<Permissions for %s>" % self.chat_id


class Restrictions(BASE):
    __tablename__ = "restrictions"
    chat_id = Column(String(14), primary_key=True)
    messages = Column(Boolean, default=False)
    media = Column(Boolean, default=False)
    other = Column(Boolean, default=False)
    preview = Column(Boolean, default=False)

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)
        self.messages = False
        self.media = False
        self.other = False
        self.preview = False

    def __repr__(self):
        return "<Restrictions for %s>" % self.chat_id


Permissions.__table__.create(checkfirst=True)
Restrictions.__table__.create(checkfirst=True)

PERM_LOCK = threading.RLock()
RESTR_LOCK = threading.RLock()

# ==============================================================================
# CACHE TRÊN RAM (TTL 10 PHÚT + LRU EVICTION TỐI ĐA 500 NHÓM)
# ==============================================================================
_CACHE_LOCK = threading.RLock()
_CACHE_TTL = 600.0
_MAX_CACHE_CHATS = 500

_PERM_CACHE = OrderedDict()   # {chat_id_str: (dict_of_perms or None, expires_at)}
_RESTR_CACHE = OrderedDict()  # {chat_id_str: (dict_of_restrs or None, expires_at)}

_PERM_FIELDS = (
    "audio", "voice", "contact", "video", "document", "photo", "sticker",
    "gif", "url", "bots", "forward", "game", "location", "rtl", "button",
    "egame", "inline",
)
_RESTR_FIELDS = ("messages", "media", "other", "preview")


def _prune_cache(cache_dict: OrderedDict, now: float):
    expired = [k for k, (_, exp) in cache_dict.items() if now >= exp]
    for k in expired:
        cache_dict.pop(k, None)
    if len(cache_dict) >= _MAX_CACHE_CHATS:
        drop_count = max(1, len(cache_dict) // 5)
        for k in list(cache_dict.keys())[:drop_count]:
            cache_dict.pop(k, None)


def _invalidate_locks_cache(chat_id: str):
    cid = str(chat_id)
    with _CACHE_LOCK:
        _PERM_CACHE.pop(cid, None)
        _RESTR_CACHE.pop(cid, None)


def _get_perm_dict(chat_id: str):
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _PERM_CACHE.get(cid)
        if cached and now < cached[1]:
            _PERM_CACHE.move_to_end(cid)
            return cached[0]

    try:
        row = SESSION.query(Permissions).get(cid)
        data = {f: bool(getattr(row, f, False)) for f in _PERM_FIELDS} if row else None
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_cache(_PERM_CACHE, now)
        _PERM_CACHE[cid] = (data, now + _CACHE_TTL)
        _PERM_CACHE.move_to_end(cid)

    return data


def _get_restr_dict(chat_id: str):
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _RESTR_CACHE.get(cid)
        if cached and now < cached[1]:
            _RESTR_CACHE.move_to_end(cid)
            return cached[0]

    try:
        row = SESSION.query(Restrictions).get(cid)
        data = {f: bool(getattr(row, f, False)) for f in _RESTR_FIELDS} if row else None
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_cache(_RESTR_CACHE, now)
        _RESTR_CACHE[cid] = (data, now + _CACHE_TTL)
        _RESTR_CACHE.move_to_end(cid)

    return data


def init_permissions(chat_id, reset=False):
    with PERM_LOCK:
        try:
            curr_perm = SESSION.query(Permissions).get(str(chat_id))
            if reset and curr_perm:
                SESSION.delete(curr_perm)
                SESSION.flush()
            perm = Permissions(str(chat_id))
            SESSION.add(perm)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_locks_cache(chat_id)


def init_restrictions(chat_id, reset=False):
    with RESTR_LOCK:
        try:
            curr_restr = SESSION.query(Restrictions).get(str(chat_id))
            if reset and curr_restr:
                SESSION.delete(curr_restr)
                SESSION.flush()
            restr = Restrictions(str(chat_id))
            SESSION.add(restr)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_locks_cache(chat_id)


def update_lock(chat_id, lock_type, locked):
    with PERM_LOCK:
        try:
            curr_perm = SESSION.query(Permissions).get(str(chat_id))
            if not curr_perm:
                curr_perm = Permissions(str(chat_id))
            if hasattr(curr_perm, lock_type):
                setattr(curr_perm, lock_type, locked)
            SESSION.add(curr_perm)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_locks_cache(chat_id)


def update_restriction(chat_id, restr_type, locked):
    with RESTR_LOCK:
        try:
            curr_restr = SESSION.query(Restrictions).get(str(chat_id))
            if not curr_restr:
                curr_restr = Restrictions(str(chat_id))
            if restr_type == "all":
                for f in _RESTR_FIELDS:
                    setattr(curr_restr, f, locked)
            elif hasattr(curr_restr, restr_type):
                setattr(curr_restr, restr_type, locked)
            SESSION.add(curr_restr)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_locks_cache(chat_id)


def is_locked(chat_id, lock_type):
    data = _get_perm_dict(chat_id)
    if not data:
        return False
    return bool(data.get(lock_type, False))


def is_restr_locked(chat_id, restr_type):
    data = _get_restr_dict(chat_id)
    if not data:
        return False
    return bool(data.get(restr_type, False))


def get_locks(chat_id):
    try:
        return SESSION.query(Permissions).get(str(chat_id))
    finally:
        SESSION.remove()


def get_restr(chat_id):
    try:
        return SESSION.query(Restrictions).get(str(chat_id))
    finally:
        SESSION.remove()


def migrate_chat(old_chat_id, new_chat_id):
    with PERM_LOCK:
        try:
            perms = SESSION.query(Permissions).get(str(old_chat_id))
            if perms:
                perms.chat_id = str(new_chat_id)
            SESSION.commit()
        finally:
            SESSION.remove()

    with RESTR_LOCK:
        try:
            restr = SESSION.query(Restrictions).get(str(old_chat_id))
            if restr:
                restr.chat_id = str(new_chat_id)
            SESSION.commit()
        finally:
            SESSION.remove()

    _invalidate_locks_cache(old_chat_id)
    _invalidate_locks_cache(new_chat_id)
