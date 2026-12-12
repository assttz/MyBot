import threading
import time
from collections import OrderedDict

from sqlalchemy import BigInteger, Column, String, UnicodeText

from FallenRobot.modules.sql import BASE, SESSION

DEF_COUNT = 1
DEF_LIMIT = 0
DEF_OBJ = (None, DEF_COUNT, DEF_LIMIT)


class FloodControl(BASE):
    __tablename__ = "antiflood"
    chat_id = Column(String(14), primary_key=True)
    user_id = Column(BigInteger)
    count = Column(BigInteger, default=DEF_COUNT)
    limit = Column(BigInteger, default=DEF_LIMIT)

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)

    def __repr__(self):
        return "<flood control for %s>" % self.chat_id


class FloodSettings(BASE):
    __tablename__ = "antiflood_settings"
    chat_id = Column(String(14), primary_key=True)
    flood_type = Column(BigInteger, default=1)
    value = Column(UnicodeText, default="0")

    def __init__(self, chat_id, flood_type=1, value="0"):
        self.chat_id = str(chat_id)
        self.flood_type = flood_type
        self.value = value

    def __repr__(self):
        return "<{} will executing {} for flood.>".format(self.chat_id, self.flood_type)


FloodControl.__table__.create(checkfirst=True)
FloodSettings.__table__.create(checkfirst=True)

INSERTION_FLOOD_LOCK = threading.RLock()
INSERTION_FLOOD_SETTINGS_LOCK = threading.RLock()

# ==============================================================================
# CACHE CẤU HÌNH LIMIT, CHẾ ĐỘ XỬ PHẠT & BỘ ĐẾM TIN NHẮN TRÊN RAM
# ==============================================================================
_CACHE_LOCK = threading.RLock()
_CACHE_TTL = 600.0
_MAX_CACHE_CHATS = 500

# {chat_id_str: (limit_int, expires_at)}
_FLOOD_LIMIT_CACHE = OrderedDict()
# {chat_id_str: ((flood_type_int, value_str), expires_at)}
_FLOOD_SETTING_CACHE = OrderedDict()

# {chat_id_str: (last_user_id, current_count, limit_int)}
CHAT_FLOOD = OrderedDict()
_MAX_TRACKED_FLOOD_CHATS = 1000


def _prune_cache(cache_dict: OrderedDict, now: float):
    expired = [k for k, (_, exp) in cache_dict.items() if now >= exp]
    for k in expired:
        cache_dict.pop(k, None)
    if len(cache_dict) >= _MAX_CACHE_CHATS:
        drop_count = max(1, len(cache_dict) // 5)
        for k in list(cache_dict.keys())[:drop_count]:
            cache_dict.pop(k, None)


def _invalidate_flood_cache(chat_id):
    cid = str(chat_id)
    with _CACHE_LOCK:
        _FLOOD_LIMIT_CACHE.pop(cid, None)
        _FLOOD_SETTING_CACHE.pop(cid, None)
        CHAT_FLOOD.pop(cid, None)


def set_flood(chat_id, amount):
    cid = str(chat_id)
    limit_val = int(amount)
    with INSERTION_FLOOD_LOCK:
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
        _prune_cache(_FLOOD_LIMIT_CACHE, now)
        _FLOOD_LIMIT_CACHE[cid] = (limit_val, now + _CACHE_TTL)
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
        _prune_cache(_FLOOD_LIMIT_CACHE, now)
        _FLOOD_LIMIT_CACHE[cid] = (limit_val, now + _CACHE_TTL)
        _FLOOD_LIMIT_CACHE.move_to_end(cid)

    return limit_val


def update_flood(chat_id: str, user_id) -> bool:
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


def set_flood_strength(chat_id, flood_type, value):
    # 1 = ban, 2 = kick, 3 = mute, 4 = tban, 5 = tmute
    cid = str(chat_id)
    f_type = int(flood_type)
    f_val = str(value)
    with INSERTION_FLOOD_SETTINGS_LOCK:
        try:
            curr_setting = SESSION.query(FloodSettings).get(cid)
            if not curr_setting:
                curr_setting = FloodSettings(cid, flood_type=f_type, value=f_val)
            else:
                curr_setting.flood_type = f_type
                curr_setting.value = f_val

            SESSION.add(curr_setting)
            SESSION.commit()
        finally:
            SESSION.remove()

    now = time.time()
    with _CACHE_LOCK:
        _prune_cache(_FLOOD_SETTING_CACHE, now)
        _FLOOD_SETTING_CACHE[cid] = ((f_type, f_val), now + _CACHE_TTL)
        _FLOOD_SETTING_CACHE.move_to_end(cid)


def get_flood_setting(chat_id):
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _FLOOD_SETTING_CACHE.get(cid)
        if cached and now < cached[1]:
            _FLOOD_SETTING_CACHE.move_to_end(cid)
            return cached[0]

    try:
        setting = SESSION.query(FloodSettings).get(cid)
        if setting:
            res = (int(setting.flood_type), str(setting.value))
        else:
            res = (1, "0")
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_cache(_FLOOD_SETTING_CACHE, now)
        _FLOOD_SETTING_CACHE[cid] = (res, now + _CACHE_TTL)
        _FLOOD_SETTING_CACHE.move_to_end(cid)

    return res


def migrate_chat(old_chat_id, new_chat_id):
    with INSERTION_FLOOD_LOCK:
        try:
            flood = SESSION.query(FloodControl).get(str(old_chat_id))
            if flood:
                flood.chat_id = str(new_chat_id)
                SESSION.commit()
        finally:
            SESSION.remove()

    with INSERTION_FLOOD_SETTINGS_LOCK:
        try:
            setting = SESSION.query(FloodSettings).get(str(old_chat_id))
            if setting:
                setting.chat_id = str(new_chat_id)
                SESSION.commit()
        finally:
            SESSION.remove()

    _invalidate_flood_cache(old_chat_id)
    _invalidate_flood_cache(new_chat_id)


def __load_flood_settings():
    pass
