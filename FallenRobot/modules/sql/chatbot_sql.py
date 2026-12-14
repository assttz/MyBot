import threading

from sqlalchemy import Column, String
from sqlalchemy.exc import OperationalError, PendingRollbackError

from FallenRobot.modules.sql import BASE, SESSION


class FallenChats(BASE):
    __tablename__ = "fallen_chats"
    chat_id = Column(String(20), primary_key=True)

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)


FallenChats.__table__.create(checkfirst=True)
INSERTION_LOCK = threading.RLock()
_DISABLED_CHATS: set = set()


def _load_disabled_chats():
    global _DISABLED_CHATS
    with INSERTION_LOCK:
        try:
            rows = SESSION.query(FallenChats).all()
            _DISABLED_CHATS = {str(r.chat_id) for r in rows}
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()


_load_disabled_chats()


def is_fallen(chat_id) -> bool:
    return str(chat_id) in _DISABLED_CHATS


def set_fallen(chat_id):
    cid_str = str(chat_id)
    with INSERTION_LOCK:
        try:
            fallenchat = SESSION.query(FallenChats).get(cid_str)
            if not fallenchat:
                fallenchat = FallenChats(cid_str)
                SESSION.add(fallenchat)
            SESSION.commit()
            _DISABLED_CHATS.add(cid_str)
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()


def rem_fallen(chat_id):
    cid_str = str(chat_id)
    with INSERTION_LOCK:
        try:
            fallenchat = SESSION.query(FallenChats).get(cid_str)
            if fallenchat:
                SESSION.delete(fallenchat)
            SESSION.commit()
            _DISABLED_CHATS.discard(cid_str)
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()
