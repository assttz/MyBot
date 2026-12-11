import threading
import time
from collections import OrderedDict

from sqlalchemy import Column, Integer, String, UnicodeText, distinct, func

from FallenRobot.modules.sql import BASE, SESSION


class BlackListFilters(BASE):
    __tablename__ = "blacklist"
    chat_id = Column(String(14), primary_key=True)
    trigger = Column(UnicodeText, primary_key=True, nullable=False)

    def __init__(self, chat_id, trigger):
        self.chat_id = str(chat_id)
        self.trigger = trigger

    def __repr__(self):
        return "<Blacklist filter '{}' for {}>".format(self.trigger, self.chat_id)

    def __eq__(self, other):
        return bool(
            isinstance(other, BlackListFilters)
            and self.chat_id == other.chat_id
            and self.trigger == other.trigger
        )


class BlacklistSettings(BASE):
    __tablename__ = "blacklist_settings"
    chat_id = Column(String(14), primary_key=True)
    blacklist_type = Column(Integer, default=1)
    value = Column(UnicodeText, default="0")

    def __init__(self, chat_id, blacklist_type=1, value="0"):
        self.chat_id = str(chat_id)
        self.blacklist_type = blacklist_type
        self.value = value

    def __repr__(self):
        return "<{} will execute {} for {}>".format(
            self.chat_id, self.blacklist_type, self.value
        )


BlackListFilters.__table__.create(checkfirst=True)
BlacklistSettings.__table__.create(checkfirst=True)

BLACKLIST_FILTER_INSERTION_LOCK = threading.RLock()
BLACKLIST_SETTINGS_INSERTION_LOCK = threading.RLock()

# ==============================================================================
# CACHE TRÊN RAM (TTL 10 PHÚT + LRU EVICTION TỐI ĐA 500 NHÓM)
# ==============================================================================
_CACHE_LOCK = threading.RLock()
_CACHE_TTL = 600.0
_MAX_CACHE_CHATS = 500

# {chat_id_str: (set_of_triggers, expires_at)}
_CHAT_BLACKLIST_CACHE = OrderedDict()
# {chat_id_str: ((blacklist_type, value), expires_at)}
_CHAT_BL_SETTINGS_CACHE = OrderedDict()


def _prune_cache(cache_dict: OrderedDict, now: float):
    expired = [k for k, (_, exp) in cache_dict.items() if now >= exp]
    for k in expired:
        cache_dict.pop(k, None)
    if len(cache_dict) >= _MAX_CACHE_CHATS:
        drop_count = max(1, len(cache_dict) // 5)
        for k in list(cache_dict.keys())[:drop_count]:
            cache_dict.pop(k, None)


def _invalidate_filter_cache(chat_id: str):
    with _CACHE_LOCK:
        _CHAT_BLACKLIST_CACHE.pop(str(chat_id), None)


def _invalidate_settings_cache(chat_id: str):
    with _CACHE_LOCK:
        _CHAT_BL_SETTINGS_CACHE.pop(str(chat_id), None)


def add_to_blacklist(chat_id, trigger):
    with BLACKLIST_FILTER_INSERTION_LOCK:
        try:
            blacklist_filt = BlackListFilters(str(chat_id), trigger)
            SESSION.merge(blacklist_filt)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_filter_cache(chat_id)


def rm_from_blacklist(chat_id, trigger):
    with BLACKLIST_FILTER_INSERTION_LOCK:
        try:
            blacklist_filt = SESSION.query(BlackListFilters).get((str(chat_id), trigger))
            if blacklist_filt:
                SESSION.delete(blacklist_filt)
                SESSION.commit()
                _invalidate_filter_cache(chat_id)
                return True
            SESSION.close()
            return False
        finally:
            SESSION.remove()


def get_chat_blacklist(chat_id):
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _CHAT_BLACKLIST_CACHE.get(cid)
        if cached and now < cached[1]:
            _CHAT_BLACKLIST_CACHE.move_to_end(cid)
            return set(cached[0])

    try:
        all_filters = (
            SESSION.query(BlackListFilters)
            .filter(BlackListFilters.chat_id == cid)
            .all()
        )
        triggers = {x.trigger for x in all_filters}
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_cache(_CHAT_BLACKLIST_CACHE, now)
        _CHAT_BLACKLIST_CACHE[cid] = (triggers, now + _CACHE_TTL)
        _CHAT_BLACKLIST_CACHE.move_to_end(cid)

    return set(triggers)


def num_blacklist_filters():
    try:
        return SESSION.query(BlackListFilters).count()
    finally:
        SESSION.remove()


def num_blacklist_chat_filters(chat_id):
    return len(get_chat_blacklist(chat_id))


def num_blacklist_filter_chats():
    try:
        return SESSION.query(distinct(BlackListFilters.chat_id)).count()
    finally:
        SESSION.remove()


def set_blacklist_strength(chat_id, blacklist_type, value):
    with BLACKLIST_SETTINGS_INSERTION_LOCK:
        try:
            curr_setting = SESSION.query(BlacklistSettings).get(str(chat_id))
            if not curr_setting:
                curr_setting = BlacklistSettings(
                    str(chat_id), blacklist_type=int(blacklist_type), value=value
                )
            else:
                curr_setting.blacklist_type = int(blacklist_type)
                curr_setting.value = str(value)

            SESSION.add(curr_setting)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_settings_cache(chat_id)


def get_blacklist_setting(chat_id):
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _CHAT_BL_SETTINGS_CACHE.get(cid)
        if cached and now < cached[1]:
            _CHAT_BL_SETTINGS_CACHE.move_to_end(cid)
            return cached[0]

    try:
        setting = SESSION.query(BlacklistSettings).get(cid)
        if setting:
            res = (setting.blacklist_type, setting.value)
        else:
            res = (1, "0")
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_cache(_CHAT_BL_SETTINGS_CACHE, now)
        _CHAT_BL_SETTINGS_CACHE[cid] = (res, now + _CACHE_TTL)
        _CHAT_BL_SETTINGS_CACHE.move_to_end(cid)

    return res


def __load_chat_blacklists():
    pass


def __load_chat_settings_blacklists():
    pass


def migrate_chat(old_chat_id, new_chat_id):
    with BLACKLIST_FILTER_INSERTION_LOCK:
        try:
            chat_filters = (
                SESSION.query(BlackListFilters)
                .filter(BlackListFilters.chat_id == str(old_chat_id))
                .all()
            )
            for filt in chat_filters:
                filt.chat_id = str(new_chat_id)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_filter_cache(old_chat_id)
        _invalidate_filter_cache(new_chat_id)
        _invalidate_settings_cache(old_chat_id)
        _invalidate_settings_cache(new_chat_id)
