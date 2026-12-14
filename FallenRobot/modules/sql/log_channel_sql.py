import threading

from sqlalchemy import Column, String, distinct, func
from sqlalchemy.exc import OperationalError, PendingRollbackError

from FallenRobot.modules.sql import BASE, SESSION


class GroupLogs(BASE):
    __tablename__ = "log_channels"
    chat_id = Column(String(20), primary_key=True)
    log_channel = Column(String(20), nullable=False)

    def __init__(self, chat_id, log_channel):
        self.chat_id = str(chat_id)
        self.log_channel = str(log_channel)


GroupLogs.__table__.create(checkfirst=True)

LOGS_INSERTION_LOCK = threading.RLock()
CHANNELS = {}


def set_chat_log_channel(chat_id, log_channel):
    cid_str = str(chat_id)
    log_str = str(log_channel)
    with LOGS_INSERTION_LOCK:
        try:
            res = SESSION.query(GroupLogs).get(cid_str)
            if res:
                res.log_channel = log_str
            else:
                res = GroupLogs(cid_str, log_str)
                SESSION.add(res)

            SESSION.commit()
            CHANNELS[cid_str] = log_str
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()


def get_chat_log_channel(chat_id):
    return CHANNELS.get(str(chat_id))


def stop_chat_logging(chat_id):
    cid_str = str(chat_id)
    with LOGS_INSERTION_LOCK:
        try:
            res = SESSION.query(GroupLogs).get(cid_str)
            if res:
                CHANNELS.pop(cid_str, None)
                log_channel = res.log_channel
                SESSION.delete(res)
                SESSION.commit()
                return log_channel
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()
    return None


def num_logchannels():
    try:
        return SESSION.query(func.count(distinct(GroupLogs.chat_id))).scalar() or 0
    except Exception:
        SESSION.rollback()
        return 0
    finally:
        SESSION.remove()


def migrate_chat(old_chat_id, new_chat_id):
    old_str = str(old_chat_id)
    new_str = str(new_chat_id)
    with LOGS_INSERTION_LOCK:
        try:
            chat = SESSION.query(GroupLogs).get(old_str)
            if chat:
                chat.chat_id = new_str
                SESSION.add(chat)
                if old_str in CHANNELS:
                    CHANNELS[new_str] = CHANNELS.pop(old_str)
            SESSION.commit()
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()


def __load_log_channels():
    global CHANNELS
    with LOGS_INSERTION_LOCK:
        try:
            all_chats = SESSION.query(GroupLogs).all()
            CHANNELS = {str(chat.chat_id): str(chat.log_channel) for chat in all_chats}
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()


__load_log_channels()
