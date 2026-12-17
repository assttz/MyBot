import threading
import time
from typing import Union

from sqlalchemy import BigInteger, Boolean, Column, String, UnicodeText, text

from FallenRobot.modules.sql import BASE, SESSION


class ChatAccessConnectionSettings(BASE):
    __tablename__ = "access_connection"
    chat_id = Column(String(20), primary_key=True)
    allow_connect_to_chat = Column(Boolean, default=True)

    def __init__(self, chat_id, allow_connect_to_chat):
        self.chat_id = str(chat_id)
        self.allow_connect_to_chat = bool(allow_connect_to_chat)

    def __repr__(self):
        return "<Chat access settings ({}) is {}>".format(
            self.chat_id, self.allow_connect_to_chat
        )


class ApprovedConnectionChats(BASE):
    __tablename__ = "approved_connection_chats"
    chat_id = Column(String(20), primary_key=True)
    approved = Column(Boolean, default=True)

    def __init__(self, chat_id, approved=True):
        self.chat_id = str(chat_id)
        self.approved = bool(approved)


class Connection(BASE):
    __tablename__ = "connection"
    user_id = Column(BigInteger, primary_key=True)
    chat_id = Column(String(20))

    def __init__(self, user_id, chat_id):
        self.user_id = user_id
        self.chat_id = str(chat_id)


class ConnectionHistory(BASE):
    __tablename__ = "connection_history"
    user_id = Column(BigInteger, primary_key=True)
    chat_id = Column(String(20), primary_key=True)
    chat_name = Column(UnicodeText)
    conn_time = Column(BigInteger)

    def __init__(self, user_id, chat_id, chat_name, conn_time):
        self.user_id = user_id
        self.chat_id = str(chat_id)
        self.chat_name = str(chat_name)
        self.conn_time = int(conn_time)

    def __repr__(self):
        return "<connection user {} history {}>".format(self.user_id, self.chat_id)


ChatAccessConnectionSettings.__table__.create(checkfirst=True)
ApprovedConnectionChats.__table__.create(checkfirst=True)
Connection.__table__.create(checkfirst=True)
ConnectionHistory.__table__.create(checkfirst=True)


def _ensure_chat_id_varchar20():
    """Tự động mở rộng cột chat_id lên VARCHAR(20) cho các bảng đã tạo từ trước trên PostgreSQL."""
    tables = (
        "access_connection",
        "approved_connection_chats",
        "connection",
        "connection_history",
    )
    try:
        for tbl in tables:
            SESSION.execute(
                text(f"ALTER TABLE {tbl} ALTER COLUMN chat_id TYPE VARCHAR(20)")
            )
        SESSION.commit()
    except Exception:
        SESSION.rollback()
    finally:
        SESSION.remove()


_ensure_chat_id_varchar20()

CHAT_ACCESS_LOCK = threading.RLock()
APPROVED_CHAT_LOCK = threading.RLock()
CONNECTION_INSERTION_LOCK = threading.RLock()
CONNECTION_HISTORY_LOCK = threading.RLock()

HISTORY_CONNECT = {}
APPROVED_CHATS_CACHE = set()
ALLOW_CONNECT_CACHE = {}


def is_chat_connection_approved(chat_id: Union[str, int]) -> bool:
    return str(chat_id) in APPROVED_CHATS_CACHE


def set_chat_connection_approved(chat_id: Union[str, int], approved: bool = True):
    cid = str(chat_id)
    with APPROVED_CHAT_LOCK:
        try:
            row = SESSION.query(ApprovedConnectionChats).get(cid)
            if approved:
                if not row:
                    row = ApprovedConnectionChats(cid, True)
                else:
                    row.approved = True
                SESSION.add(row)
                APPROVED_CHATS_CACHE.add(cid)
            else:
                if row:
                    SESSION.delete(row)
                APPROVED_CHATS_CACHE.discard(cid)
            SESSION.commit()
        except Exception:
            SESSION.rollback()
            raise
        finally:
            SESSION.remove()


def allow_connect_to_chat(chat_id: Union[str, int]) -> bool:
    cid = str(chat_id)
    if cid in ALLOW_CONNECT_CACHE:
        return ALLOW_CONNECT_CACHE[cid]
    try:
        chat_setting = SESSION.query(ChatAccessConnectionSettings).get(cid)
        val = bool(chat_setting.allow_connect_to_chat) if chat_setting else False
        ALLOW_CONNECT_CACHE[cid] = val
        return val
    except Exception:
        SESSION.rollback()
        return False
    finally:
        SESSION.remove()


def set_allow_connect_to_chat(chat_id: Union[int, str], setting: bool):
    cid = str(chat_id)
    val = bool(setting)
    with CHAT_ACCESS_LOCK:
        try:
            chat_setting = SESSION.query(ChatAccessConnectionSettings).get(cid)
            if not chat_setting:
                chat_setting = ChatAccessConnectionSettings(cid, val)

            chat_setting.allow_connect_to_chat = val
            SESSION.add(chat_setting)
            SESSION.commit()
            ALLOW_CONNECT_CACHE[cid] = val
        except Exception:
            SESSION.rollback()
            raise
        finally:
            SESSION.remove()


def connect(user_id, chat_id):
    with CONNECTION_INSERTION_LOCK:
        try:
            prev = SESSION.query(Connection).get(int(user_id))
            if prev:
                SESSION.delete(prev)
            connect_to_chat = Connection(int(user_id), str(chat_id))
            SESSION.add(connect_to_chat)
            SESSION.commit()
            return True
        except Exception:
            SESSION.rollback()
            return False
        finally:
            SESSION.remove()


def get_connected_chat(user_id):
    try:
        return SESSION.query(Connection).get(int(user_id))
    except Exception:
        SESSION.rollback()
        return None
    finally:
        SESSION.remove()


def curr_connection(chat_id):
    try:
        return SESSION.query(Connection).get(str(chat_id))
    except Exception:
        SESSION.rollback()
        return None
    finally:
        SESSION.remove()


def disconnect(user_id):
    with CONNECTION_INSERTION_LOCK:
        try:
            disconnect_obj = SESSION.query(Connection).get(int(user_id))
            if disconnect_obj:
                SESSION.delete(disconnect_obj)
                SESSION.commit()
                return True
            return False
        except Exception:
            SESSION.rollback()
            return False
        finally:
            SESSION.remove()


def add_history_conn(user_id, chat_id, chat_name):
    global HISTORY_CONNECT
    with CONNECTION_HISTORY_LOCK:
        try:
            conn_time = int(time.time())
            uid = int(user_id)
            cid = str(chat_id)

            if HISTORY_CONNECT.get(uid):
                counting = (
                    SESSION.query(ConnectionHistory.user_id)
                    .filter(ConnectionHistory.user_id == uid)
                    .count()
                )
                getchat_id = {}
                for x in HISTORY_CONNECT[uid]:
                    getchat_id[HISTORY_CONNECT[uid][x]["chat_id"]] = x
                if cid in getchat_id:
                    todeltime = getchat_id[cid]
                    delold = SESSION.query(ConnectionHistory).get((uid, cid))
                    if delold:
                        SESSION.delete(delold)
                        HISTORY_CONNECT[uid].pop(todeltime, None)
                elif counting >= 5:
                    todel = list(HISTORY_CONNECT[uid])
                    todel.reverse()
                    todel = todel[4:]
                    for x in todel:
                        chat_old = HISTORY_CONNECT[uid][x]["chat_id"]
                        delold = SESSION.query(ConnectionHistory).get(
                            (uid, str(chat_old))
                        )
                        if delold:
                            SESSION.delete(delold)
                            HISTORY_CONNECT[uid].pop(x, None)
            else:
                HISTORY_CONNECT[uid] = {}

            delold = SESSION.query(ConnectionHistory).get((uid, cid))
            if delold:
                SESSION.delete(delold)
            history = ConnectionHistory(uid, cid, chat_name, conn_time)
            SESSION.add(history)
            SESSION.commit()
            HISTORY_CONNECT[uid][conn_time] = {
                "chat_name": chat_name,
                "chat_id": cid,
            }
        except Exception:
            SESSION.rollback()
        finally:
            SESSION.remove()


def get_history_conn(user_id):
    uid = int(user_id)
    if not HISTORY_CONNECT.get(uid):
        HISTORY_CONNECT[uid] = {}
    return HISTORY_CONNECT[uid]


def clear_history_conn(user_id):
    global HISTORY_CONNECT
    with CONNECTION_HISTORY_LOCK:
        try:
            uid = int(user_id)
            todel = list(HISTORY_CONNECT.get(uid, {}))
            for x in todel:
                chat_old = HISTORY_CONNECT[uid][x]["chat_id"]
                delold = SESSION.query(ConnectionHistory).get((uid, str(chat_old)))
                if delold:
                    SESSION.delete(delold)
                    HISTORY_CONNECT[uid].pop(x, None)
            SESSION.commit()
            return True
        except Exception:
            SESSION.rollback()
            return False
        finally:
            SESSION.remove()


def __load_user_history():
    global HISTORY_CONNECT, APPROVED_CHATS_CACHE, ALLOW_CONNECT_CACHE
    try:
        qall = SESSION.query(ConnectionHistory).all()
        HISTORY_CONNECT = {}
        for x in qall:
            check = HISTORY_CONNECT.get(x.user_id)
            if check is None:
                HISTORY_CONNECT[x.user_id] = {}
            HISTORY_CONNECT[x.user_id][x.conn_time] = {
                "chat_name": x.chat_name,
                "chat_id": x.chat_id,
            }

        approved_rows = SESSION.query(ApprovedConnectionChats).all()
        APPROVED_CHATS_CACHE = {
            str(r.chat_id) for r in approved_rows if r.approved
        }

        access_rows = SESSION.query(ChatAccessConnectionSettings).all()
        ALLOW_CONNECT_CACHE = {
            str(r.chat_id): bool(r.allow_connect_to_chat) for r in access_rows
        }
    except Exception:
        SESSION.rollback()
    finally:
        SESSION.remove()


__load_user_history()
