import threading

from sqlalchemy import Column, String, UnicodeText, distinct, func
from sqlalchemy.exc import OperationalError, PendingRollbackError

from FallenRobot.modules.sql import BASE, SESSION


class Rules(BASE):
    __tablename__ = "rules"
    chat_id = Column(String(20), primary_key=True)
    rules = Column(UnicodeText, default="")

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)

    def __repr__(self):
        return "<Chat {} rules: {}>".format(self.chat_id, self.rules)


Rules.__table__.create(checkfirst=True)

INSERTION_LOCK = threading.RLock()
_RULES_CACHE = {}


def _load_rules():
    global _RULES_CACHE
    with INSERTION_LOCK:
        try:
            all_rules = SESSION.query(Rules).all()
            _RULES_CACHE = {
                str(r.chat_id): (r.rules or "") for r in all_rules if r.rules
            }
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()


_load_rules()


def set_rules(chat_id, rules_text):
    cid_str = str(chat_id)
    with INSERTION_LOCK:
        try:
            rules = SESSION.query(Rules).get(cid_str)
            if not rules:
                rules = Rules(cid_str)
                SESSION.add(rules)
            rules.rules = rules_text
            SESSION.commit()

            if rules_text:
                _RULES_CACHE[cid_str] = rules_text
            else:
                _RULES_CACHE.pop(cid_str, None)
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()


def get_rules(chat_id) -> str:
    return _RULES_CACHE.get(str(chat_id), "")


def num_chats() -> int:
    return len(_RULES_CACHE)


def migrate_chat(old_chat_id, new_chat_id):
    old_str = str(old_chat_id)
    new_str = str(new_chat_id)
    with INSERTION_LOCK:
        try:
            chat = SESSION.query(Rules).get(old_str)
            if chat:
                chat.chat_id = new_str
                SESSION.add(chat)
                if old_str in _RULES_CACHE:
                    _RULES_CACHE[new_str] = _RULES_CACHE.pop(old_str)
            SESSION.commit()
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()
