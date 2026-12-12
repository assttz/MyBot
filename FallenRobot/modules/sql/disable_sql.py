import threading
import time
from collections import OrderedDict

from sqlalchemy import Column, String, UnicodeText, distinct, func

from FallenRobot.modules.sql import BASE, SESSION


class Disable(BASE):
    __tablename__ = "disabled_commands"
    chat_id = Column(String(14), primary_key=True)
    command = Column(UnicodeText, primary_key=True)

    def __init__(self, chat_id, command):
        self.chat_id = str(chat_id)
        self.command = command

    def __repr__(self):
        return "Disabled cmd {} in {}".format(self.command, self.chat_id)


Disable.__table__.create(checkfirst=True)
DISABLE_INSERTION_LOCK = threading.RLock()

# ==============================================================================
# CACHE DANH SÁCH LỆNH BỊ TẮT TRÊN RAM (TTL 10 PHÚT + LRU EVICTION TỐI ĐA 500 NHÓM)
# ==============================================================================
_CACHE_LOCK = threading.RLock()
_CACHE_TTL = 600.0
_MAX_CACHE_CHATS = 500
_DISABLED_CACHE = OrderedDict()  # {chat_id_str: (set_of_commands, expires_at)}


def _prune_cache(now: float):
    expired = [k for k, (_, exp) in _DISABLED_CACHE.items() if now >= exp]
    for k in expired:
        _DISABLED_CACHE.pop(k, None)
    if len(_DISABLED_CACHE) >= _MAX_CACHE_CHATS:
        drop_count = max(1, len(_DISABLED_CACHE) // 5)
        for k in list(_DISABLED_CACHE.keys())[:drop_count]:
            _DISABLED_CACHE.pop(k, None)


def _invalidate_cache(chat_id):
    with _CACHE_LOCK:
        _DISABLED_CACHE.pop(str(chat_id), None)


def _get_disabled_set(chat_id) -> set:
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _DISABLED_CACHE.get(cid)
        if cached and now < cached[1]:
            _DISABLED_CACHE.move_to_end(cid)
            return cached[0]

    try:
        rows = SESSION.query(Disable).filter(Disable.chat_id == cid).all()
        cmds = {str(r.command).lower() for r in rows}
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_cache(now)
        _DISABLED_CACHE[cid] = (cmds, now + _CACHE_TTL)
        _DISABLED_CACHE.move_to_end(cid)

    return cmds


def disable_command(chat_id, disable):
    with DISABLE_INSERTION_LOCK:
        try:
            disabled = SESSION.query(Disable).get((str(chat_id), disable))
            if not disabled:
                disabled = Disable(str(chat_id), disable)
                SESSION.add(disabled)
                SESSION.commit()
                _invalidate_cache(chat_id)
                return True

            SESSION.close()
            return False
        finally:
            SESSION.remove()


def enable_command(chat_id, enable):
    with DISABLE_INSERTION_LOCK:
        try:
            disabled = SESSION.query(Disable).get((str(chat_id), enable))
            if disabled:
                SESSION.delete(disabled)
                SESSION.commit()
                _invalidate_cache(chat_id)
                return True

            SESSION.close()
            return False
        finally:
            SESSION.remove()


def is_command_disabled(chat_id, cmd):
    return str(cmd).lower() in _get_disabled_set(chat_id)


def get_all_disabled(chat_id):
    return list(_get_disabled_set(chat_id))


def num_chats():
    try:
        return SESSION.query(distinct(Disable.chat_id)).count()
    finally:
        SESSION.remove()


def num_disabled():
    try:
        return SESSION.query(Disable).count()
    finally:
        SESSION.remove()


def migrate_chat(old_chat_id, new_chat_id):
    with DISABLE_INSERTION_LOCK:
        try:
            chats = (
                SESSION.query(Disable)
                .filter(Disable.chat_id == str(old_chat_id))
                .all()
            )
            for c in chats:
                c.chat_id = str(new_chat_id)
                SESSION.add(c)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_cache(old_chat_id)
        _invalidate_cache(new_chat_id)


def __load_disabled_commands():
    pass
