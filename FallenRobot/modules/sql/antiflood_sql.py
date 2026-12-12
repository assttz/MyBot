import threading
import time
from collections import OrderedDict

from sqlalchemy import Column, Integer, String

from FallenRobot.modules.sql import BASE, SESSION

DEF_COUNT = 1
DEF_LIMIT = 0
DEF_OBJ = (None, DEF_COUNT, DEF_LIMIT)


class FloodControl(BASE):
    __tablename__ = "antiflood"
    chat_id = Column(String(14), primary_key=True)
    user_id = Column(Integer)
    count = Column(Integer, default=DEF_COUNT)
    limit = Column(Integer, default=DEF_LIMIT)

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)

    def __repr__(self):
        return "<flood control for %s>" % self.chat_id


FloodControl.__table__.create(checkfirst=True)

INSERTION_LOCK = threading.RLock()

# ==============================================================================
# CACHE CẤU HÌNH LIMIT & BỘ ĐẾM TIN NHẮN TRÊN RAM (TTL + LRU EVICTION)
# ==============================================================================
_CACHE_LOCK = threading.RLock()
_LIMIT_TTL = 600.0
_MAX_CACHE_CHATS = 500

# {chat_id_str: (limit_int, expires_at)}
_FLOOD_LIMIT_CACHE = OrderedDict()

# {chat_id_str: (last_user_id, current_count, limit_int)}
CHAT_FLOOD = OrderedDict()
_MAX_TRACKED_FLOOD_CHATS = 1000


def _prune_limit_cache(now: float):
    expired = [k for k, (_, exp) in _FLOOD_LIMIT_CACHE.items() if now >= exp]
    for k in expired:
        _FLOOD_LIMIT_CACHE.pop(k, None)
    if len(_FLOOD_LIMIT_CACHE) >= _MAX_CACHE_CHATS:
        drop_count = max(1, len(_FLOOD_LIMIT_CACHE) // 5)
        for k in list(_FLOOD_LIMIT_CACHE.keys())[:drop_count]:
            _FLOOD_LIMIT_CACHE.pop(k, None)


def _invalidate_flood_cache(chat_id):
    cid = str(chat_id)
    with _CACHE_LOCK:
        _FLOOD_LIMIT_CACHE.pop(cid, None)
        CHAT_FLOOD.pop(cid, None)


def set_flood(chat_id, amount):
    cid = str(chat_id)
    limit_val = int(amount)
    with INSERTION_LOCK:
        try:
            flood = SESSION.query(FloodControl).get(cid)
            if not flood:
                flood = FloodControl(cid)

            flood.user_id = None
            flood.limit = limit_val

            SESSION.add(flood)
            SESSION.commit()
        finally:
            SESSION.remove()

    now = time.time()
    with _CACHE_LOCK:
        _prune_limit_cache(now)
        _FLOOD_LIMIT_CACHE[cid] = (limit_val, now + _LIMIT_TTL)
        _FLOOD_LIMIT_CACHE.move_to_end(cid)
        CHAT_FLOOD[cid] = (None, DEF_COUNT, limit_val)
        CHAT_FLOOD.move_to_end(cid)


def get_flood_limit(chat_id):
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _FLOOD_LIMIT_CACHE.get(cid)
        if cached and now < cached[1]:
            _FLOOD_LIMIT_CACHE.move_to_end(cid)
            return cached[0]

    try:
        flood = SESSION.query(FloodControl).get(cid)
        limit_val = int(flood.limit) if flood else DEF_LIMIT
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_limit_cache(now)
        _FLOOD_LIMIT_CACHE[cid] = (limit_val, now + _LIMIT_TTL)
        _FLOOD_LIMIT_CACHE.move_to_end(cid)

    return limit_val


def update_flood(chat_id: str, user_id: int) -> bool:
    cid = str(chat_id)
    limit = get_flood_limit(cid)
    if limit == 0:
        return False

    with _CACHE_LOCK:
        if cid not in CHAT_FLOOD:
            if len(CHAT_FLOOD) >= _MAX_TRACKED_FLOOD_CHATS:
                drop_count = max(1, len(CHAT_FLOOD) // 5)
                for k in list(CHAT_FLOOD.keys())[:drop_count]:
                    CHAT_FLOOD.pop(k, None)
            CHAT_FLOOD[cid] = (None, DEF_COUNT, limit)

        cur_user_id, count, _ = CHAT_FLOOD[cid]
        CHAT_FLOOD.move_to_end(cid)

        if cur_user_id != user_id or cur_user_id is None:
            CHAT_FLOOD[cid] = (user_id, DEF_COUNT, limit)
            return False

        count += 1
        if count > limit:
            CHAT_FLOOD[cid] = (None, DEF_COUNT, limit)
            return True

        CHAT_FLOOD[cid] = (user_id, count, limit)
        return False


def migrate_chat(old_chat_id, new_chat_id):
    with INSERTION_LOCK:
        try:
            flood = SESSION.query(FloodControl).get(str(old_chat_id))
            if flood:
                flood.chat_id = str(new_chat_id)
                SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_flood_cache(old_chat_id)
        _invalidate_flood_cache(new_chat_id)


def __load_flood_settings():
    pass
