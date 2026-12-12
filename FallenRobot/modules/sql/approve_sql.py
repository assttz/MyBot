import threading
import time
from collections import OrderedDict

from sqlalchemy import BigInteger, Column, String

from FallenRobot.modules.sql import BASE, SESSION


class Approvals(BASE):
    __tablename__ = "approval"
    chat_id = Column(String(14), primary_key=True)
    user_id = Column(BigInteger, primary_key=True)

    def __init__(self, chat_id, user_id):
        self.chat_id = str(chat_id)
        self.user_id = int(user_id)

    def __repr__(self):
        return "<Approve %s in %s>" % (self.user_id, self.chat_id)


Approvals.__table__.create(checkfirst=True)

APPROVE_INSERTION_LOCK = threading.RLock()

# ==============================================================================
# CACHE TRÊN RAM (TTL 10 PHÚT + LRU EVICTION TỐI ĐA 500 NHÓM)
# ==============================================================================
_CACHE_LOCK = threading.RLock()
_CACHE_TTL = 600.0
_MAX_CACHE_CHATS = 500
_APPROVED_CACHE = OrderedDict()  # {chat_id_str: (set_of_user_ids, expires_at)}


def _prune_cache(now: float):
    expired = [k for k, (_, exp) in _APPROVED_CACHE.items() if now >= exp]
    for k in expired:
        _APPROVED_CACHE.pop(k, None)
    if len(_APPROVED_CACHE) >= _MAX_CACHE_CHATS:
        drop_count = max(1, len(_APPROVED_CACHE) // 5)
        for k in list(_APPROVED_CACHE.keys())[:drop_count]:
            _APPROVED_CACHE.pop(k, None)


def _invalidate_cache(chat_id):
    with _CACHE_LOCK:
        _APPROVED_CACHE.pop(str(chat_id), None)


def _get_approved_set(chat_id) -> set:
    cid = str(chat_id)
    now = time.time()
    with _CACHE_LOCK:
        cached = _APPROVED_CACHE.get(cid)
        if cached and now < cached[1]:
            _APPROVED_CACHE.move_to_end(cid)
            return cached[0]

    try:
        rows = SESSION.query(Approvals).filter(Approvals.chat_id == cid).all()
        user_ids = {int(r.user_id) for r in rows}
    finally:
        SESSION.remove()

    with _CACHE_LOCK:
        _prune_cache(now)
        _APPROVED_CACHE[cid] = (user_ids, now + _CACHE_TTL)
        _APPROVED_CACHE.move_to_end(cid)

    return user_ids


def approve(chat_id, user_id):
    with APPROVE_INSERTION_LOCK:
        try:
            approve_user = Approvals(str(chat_id), int(user_id))
            SESSION.merge(approve_user)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_cache(chat_id)


def disapprove(chat_id, user_id):
    with APPROVE_INSERTION_LOCK:
        try:
            disapprove_user = SESSION.query(Approvals).get((str(chat_id), int(user_id)))
            if disapprove_user:
                SESSION.delete(disapprove_user)
                SESSION.commit()
                _invalidate_cache(chat_id)
                return True
            SESSION.close()
            return False
        finally:
            SESSION.remove()


def is_approved(chat_id, user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    return uid in _get_approved_set(chat_id)


def list_approved(chat_id):
    try:
        return (
            SESSION.query(Approvals)
            .filter(Approvals.chat_id == str(chat_id))
            .order_by(Approvals.user_id.asc())
            .all()
        )
    finally:
        SESSION.remove()


def migrate_chat(old_chat_id, new_chat_id):
    with APPROVE_INSERTION_LOCK:
        try:
            rows = (
                SESSION.query(Approvals)
                .filter(Approvals.chat_id == str(old_chat_id))
                .all()
            )
            for r in rows:
                r.chat_id = str(new_chat_id)
            SESSION.commit()
        finally:
            SESSION.remove()
        _invalidate_cache(old_chat_id)
        _invalidate_cache(new_chat_id)
