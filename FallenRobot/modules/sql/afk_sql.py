import threading

from sqlalchemy import BigInteger, Boolean, Column, UnicodeText

from FallenRobot.modules.sql import BASE, SESSION


class AFK(BASE):
    __tablename__ = "afk_users"

    user_id = Column(BigInteger, primary_key=True)
    is_afk = Column(Boolean)
    reason = Column(UnicodeText)

    def __init__(self, user_id, reason="", is_afk=True):
        self.user_id = int(user_id)
        self.reason = reason
        self.is_afk = is_afk

    def __repr__(self):
        return "afk_status for {}".format(self.user_id)


AFK.__table__.create(checkfirst=True)
INSERTION_LOCK = threading.RLock()

# {user_id_int: reason_str} - Cache trạng thái AFK đang bật trực tiếp trên RAM
AFK_USERS = {}


def is_afk(user_id):
    return int(user_id) in AFK_USERS


def check_afk_status(user_id):
    uid = int(user_id)
    if uid in AFK_USERS:
        return AFK(uid, reason=AFK_USERS[uid], is_afk=True)
    return None


def set_afk(user_id, reason=""):
    uid = int(user_id)
    with INSERTION_LOCK:
        try:
            curr = SESSION.query(AFK).get(uid)
            if not curr:
                curr = AFK(uid, reason, True)
            else:
                curr.is_afk = True
                curr.reason = reason

            AFK_USERS[uid] = reason
            SESSION.add(curr)
            SESSION.commit()
        finally:
            SESSION.remove()


def rm_afk(user_id):
    uid = int(user_id)
    # Kiểm tra nhanh trên RAM trước; nếu không AFK thì thoát ngay không chạm DB
    if uid not in AFK_USERS:
        return False

    with INSERTION_LOCK:
        AFK_USERS.pop(uid, None)
        try:
            curr = SESSION.query(AFK).get(uid)
            if curr:
                SESSION.delete(curr)
                SESSION.commit()
                return True
            SESSION.close()
            return True
        finally:
            SESSION.remove()


def toggle_afk(user_id, reason=""):
    uid = int(user_id)
    with INSERTION_LOCK:
        try:
            curr = SESSION.query(AFK).get(uid)
            if not curr:
                curr = AFK(uid, reason, True)
                AFK_USERS[uid] = reason
            elif curr.is_afk:
                curr.is_afk = False
                AFK_USERS.pop(uid, None)
            elif not curr.is_afk:
                curr.is_afk = True
                curr.reason = reason
                AFK_USERS[uid] = reason

            SESSION.add(curr)
            SESSION.commit()
        finally:
            SESSION.remove()


def __load_afk_users():
    global AFK_USERS
    try:
        all_afk = SESSION.query(AFK).all()
        AFK_USERS = {int(user.user_id): (user.reason or "") for user in all_afk if user.is_afk}
    finally:
        SESSION.remove()


__load_afk_users()
