import threading
from sqlalchemy import Column, String
from FallenRobot.modules.sql import BASE, SESSION


class FallenChats(BASE):
    __tablename__ = "fallen_chats"
    chat_id = Column(String(20), primary_key=True)

    def __init__(self, chat_id):
        self.chat_id = str(chat_id)


FallenChats.__table__.create(checkfirst=True)
INSERTION_LOCK = threading.RLock()


def is_fallen(chat_id):
    try:
        chat = SESSION.query(FallenChats).get(str(chat_id))
        return bool(chat)
    finally:
        SESSION.close()


def set_fallen(chat_id):
    with INSERTION_LOCK:
        try:
            chat = SESSION.query(FallenChats).get(str(chat_id))
            if not chat:
                chat = FallenChats(str(chat_id))
                SESSION.add(chat)
                SESSION.commit()
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.close()


def rem_fallen(chat_id):
    with INSERTION_LOCK:
        try:
            chat = SESSION.query(FallenChats).get(str(chat_id))
            if chat:
                SESSION.delete(chat)
                SESSION.commit()
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.close()


def get_all_fallen_chats():
    try:
        return [chat.chat_id for chat in SESSION.query(FallenChats).all()]
    finally:
        SESSION.close()
