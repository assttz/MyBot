import threading
import time
from typing import Dict, Optional

from sqlalchemy import BigInteger, Column, String, UnicodeText, text
from sqlalchemy.exc import OperationalError, PendingRollbackError

from FallenRobot.modules.sql import BASE, SESSION


class BlacklistUsers(BASE):
    __tablename__ = "blacklistusers"
    user_id = Column(String(20), primary_key=True)
    reason = Column(UnicodeText)
    username = Column(UnicodeText)
    full_name = Column(UnicodeText)
    blocked_at = Column(BigInteger, default=0)

    def __init__(
        self,
        user_id,
        reason=None,
        username=None,
        full_name=None,
        blocked_at=None,
    ):
        self.user_id = str(user_id)
        self.reason = reason
        self.username = username
        self.full_name = full_name
        self.blocked_at = int(blocked_at or time.time())


BlacklistUsers.__table__.create(checkfirst=True)

# Bổ sung cột mới tự động nếu bảng cũ trên Neon PostgreSQL đã tồn tại
for _alter_sql in (
    "ALTER TABLE blacklistusers ADD COLUMN IF NOT EXISTS username TEXT;",
    "ALTER TABLE blacklistusers ADD COLUMN IF NOT EXISTS full_name TEXT;",
    "ALTER TABLE blacklistusers ADD COLUMN IF NOT EXISTS blocked_at BIGINT DEFAULT 0;",
):
    try:
        SESSION.execute(text(_alter_sql))
        SESSION.commit()
    except Exception:
        SESSION.rollback()
    finally:
        SESSION.remove()

BLACKLIST_LOCK = threading.RLock()
# {user_id_int: {"reason": str, "username": str, "full_name": str, "blocked_at": int}}
BLACKLIST_USERS: Dict[int, dict] = {}


def blacklist_user(
    user_id: int,
    reason: Optional[str] = None,
    username: Optional[str] = None,
    full_name: Optional[str] = None,
):
    uid = int(user_id)
    now_ts = int(time.time())
    clean_reason = (reason or "").strip() or None
    clean_uname = (username or "").lstrip("@").strip() or None
    clean_name = (full_name or "").strip() or None

    with BLACKLIST_LOCK:
        for attempt in range(2):
            try:
                user = SESSION.query(BlacklistUsers).get(str(uid))
                if not user:
                    user = BlacklistUsers(
                        user_id=str(uid),
                        reason=clean_reason,
                        username=clean_uname,
                        full_name=clean_name,
                        blocked_at=now_ts,
                    )
                else:
                    user.reason = clean_reason
                    if clean_uname:
                        user.username = clean_uname
                    if clean_name:
                        user.full_name = clean_name
                    user.blocked_at = now_ts

                SESSION.add(user)
                SESSION.commit()
                BLACKLIST_USERS[uid] = {
                    "reason": user.reason or "",
                    "username": user.username or "",
                    "full_name": user.full_name or "",
                    "blocked_at": int(user.blocked_at or now_ts),
                }
                break
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
            finally:
                SESSION.remove()


def unblacklist_user(user_id: int) -> bool:
    uid = int(user_id)
    with BLACKLIST_LOCK:
        removed = uid in BLACKLIST_USERS
        for attempt in range(2):
            try:
                user = SESSION.query(BlacklistUsers).get(str(uid))
                if user:
                    SESSION.delete(user)
                    removed = True
                SESSION.commit()
                BLACKLIST_USERS.pop(uid, None)
                break
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
            finally:
                SESSION.remove()
        return removed


def get_reason(user_id: int) -> str:
    info = BLACKLIST_USERS.get(int(user_id))
    return info.get("reason", "") if info else ""


def get_blocked_info(user_id: int) -> Optional[dict]:
    return BLACKLIST_USERS.get(int(user_id))


def get_all_blocked() -> Dict[int, dict]:
    with BLACKLIST_LOCK:
        return dict(BLACKLIST_USERS)


def is_user_blacklisted(user_id: int) -> bool:
    if not user_id:
        return False
    return int(user_id) in BLACKLIST_USERS


def __load_blacklist_userid_list():
    global BLACKLIST_USERS
    with BLACKLIST_LOCK:
        try:
            rows = SESSION.query(BlacklistUsers).all()
            BLACKLIST_USERS = {
                int(x.user_id): {
                    "reason": x.reason or "",
                    "username": x.username or "",
                    "full_name": x.full_name or "",
                    "blocked_at": int(x.blocked_at or 0),
                }
                for x in rows
                if str(x.user_id).lstrip("-").isdigit()
            }
        finally:
            SESSION.remove()


__load_blacklist_userid_list()
