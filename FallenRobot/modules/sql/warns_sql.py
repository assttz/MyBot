import threading

from sqlalchemy import BigInteger, Boolean, Column, String, UnicodeText, distinct, func
from sqlalchemy.dialects import postgresql

from FallenRobot.modules.sql import BASE, SESSION


class Warns(BASE):
    __tablename__ = "warns"

    user_id = Column(BigInteger, primary_key=True)
    chat_id = Column(String(14), primary_key=True)
    num_warns = Column(BigInteger, default=0)
    reasons = Column(postgresql.ARRAY(UnicodeText))

    def __init__(self, user_id, chat_id):
        self.user_id = user_id
        self.chat_id = str(chat_id)
        self.num_warns = 0
        self.reasons = []

    def __repr__(self):
        return "<{} warns for {} in {} for reasons {}>".format(
            self.num_warns, self.user_id, self.chat_id, self.reasons
        )


class WarnFilters(BASE):
    __tablename__ = "warn_filters"
    chat_id = Column(String(14), primary_key=True)
    keyword = Column(UnicodeText, primary_key=True, nullable=False)
    reply = Column(UnicodeText, nullable=False)

    def __init__(self, chat_id, keyword, reply):
        self.chat_id = str(chat_id)
        self.keyword = keyword
        self.reply = reply

    def __repr__(self):
        return "<WarnFilter %s for>" % self.chat_id

    def __eq__(self, other):
        return bool(
            isinstance(other, WarnFilters)
            and self.chat_id == other.chat_id
            and self.keyword == other.keyword
        )


class WarnSettings(BASE):
    __tablename__ = "warn_settings"
    chat_id = Column(String(14), primary_key=True)
    warn_limit = Column(BigInteger, default=3)
    soft_warn = Column(Boolean, default=False)

    def __init__(self, chat_id, warn_limit=3, soft_warn=False):
        self.chat_id = str(chat_id)
        self.warn_limit = warn_limit
        self.soft_warn = soft_warn

    def __repr__(self):
        return "<{} has {} possible warns.>".format(self.chat_id, self.warn_limit)


Warns.__table__.create(checkfirst=True)
WarnFilters.__table__.create(checkfirst=True)
WarnSettings.__table__.create(checkfirst=True)

WARN_INSERTION_LOCK = threading.RLock()
WARN_FILTER_INSERTION_LOCK = threading.RLock()
WARN_SETTINGS_LOCK = threading.RLock()

WARN_FILTERS = {}


def warn_user(user_id, chat_id, reason=None):
    with WARN_INSERTION_LOCK:
        try:
            warned_user = SESSION.query(Warns).get((user_id, str(chat_id)))
            if not warned_user:
                warned_user = Warns(user_id, str(chat_id))

            warned_user.num_warns += 1
            if reason:
                warned_user.reasons = list(warned_user.reasons or []) + [reason]

            reasons = list(warned_user.reasons or [])
            num = warned_user.num_warns

            SESSION.add(warned_user)
            SESSION.commit()
            return num, reasons
        finally:
            SESSION.remove()


def remove_warn(user_id, chat_id):
    with WARN_INSERTION_LOCK:
        try:
            removed = False
            warned_user = SESSION.query(Warns).get((user_id, str(chat_id)))

            if warned_user and warned_user.num_warns > 0:
                warned_user.num_warns -= 1
                warned_user.reasons = list(warned_user.reasons or [])[:-1]
                SESSION.add(warned_user)
                SESSION.commit()
                removed = True

            return removed
        finally:
            SESSION.remove()


def reset_warns(user_id, chat_id):
    with WARN_INSERTION_LOCK:
        try:
            warned_user = SESSION.query(Warns).get((user_id, str(chat_id)))
            if warned_user:
                warned_user.num_warns = 0
                warned_user.reasons = []
                SESSION.add(warned_user)
                SESSION.commit()
        finally:
            SESSION.remove()


def get_warns(user_id, chat_id):
    try:
        user = SESSION.query(Warns).get((user_id, str(chat_id)))
        if not user:
            return None
        return user.num_warns, list(user.reasons or [])
    finally:
        SESSION.remove()


def add_warn_filter(chat_id, keyword, reply):
    with WARN_FILTER_INSERTION_LOCK:
        try:
            warn_filt = WarnFilters(str(chat_id), keyword, reply)

            if keyword not in WARN_FILTERS.get(str(chat_id), []):
                WARN_FILTERS[str(chat_id)] = sorted(
                    WARN_FILTERS.get(str(chat_id), []) + [keyword],
                    key=lambda x: (-len(x), x),
                )

            SESSION.merge(warn_filt)
            SESSION.commit()
        finally:
            SESSION.remove()


def remove_warn_filter(chat_id, keyword):
    with WARN_FILTER_INSERTION_LOCK:
        try:
            warn_filt = SESSION.query(WarnFilters).get((str(chat_id), keyword))
            if warn_filt:
                if keyword in WARN_FILTERS.get(str(chat_id), []):
                    WARN_FILTERS.get(str(chat_id), []).remove(keyword)

                SESSION.delete(warn_filt)
                SESSION.commit()
                return True
            return False
        finally:
            SESSION.remove()


def get_chat_warn_triggers(chat_id):
    return WARN_FILTERS.get(str(chat_id), set())


def get_chat_warn_filters(chat_id):
    try:
        return (
            SESSION.query(WarnFilters)
            .filter(WarnFilters.chat_id == str(chat_id))
            .all()
        )
    finally:
        SESSION.remove()


def get_warn_filter(chat_id, keyword):
    try:
        return SESSION.query(WarnFilters).get((str(chat_id), keyword))
    finally:
        SESSION.remove()


def set_warn_limit(chat_id, warn_limit):
    with WARN_SETTINGS_LOCK:
        try:
            curr_setting = SESSION.query(WarnSettings).get(str(chat_id))
            if not curr_setting:
                curr_setting = WarnSettings(chat_id, warn_limit=warn_limit)

            curr_setting.warn_limit = warn_limit
            SESSION.add(curr_setting)
            SESSION.commit()
        finally:
            SESSION.remove()


def set_warn_strength(chat_id, soft_warn):
    with WARN_SETTINGS_LOCK:
        try:
            curr_setting = SESSION.query(WarnSettings).get(str(chat_id))
            if not curr_setting:
                curr_setting = WarnSettings(chat_id, soft_warn=soft_warn)

            curr_setting.soft_warn = soft_warn
            SESSION.add(curr_setting)
            SESSION.commit()
        finally:
            SESSION.remove()


def get_warn_setting(chat_id):
    try:
        setting = SESSION.query(WarnSettings).get(str(chat_id))
        if setting:
            return setting.warn_limit, setting.soft_warn
        return 3, False
    finally:
        SESSION.remove()


def num_warns():
    try:
        return SESSION.query(func.sum(Warns.num_warns)).scalar() or 0
    finally:
        SESSION.remove()


def num_warn_chats():
    try:
        return SESSION.query(func.count(distinct(Warns.chat_id))).scalar()
    finally:
        SESSION.remove()


def num_warn_filters():
    try:
        return SESSION.query(WarnFilters).count()
    finally:
        SESSION.remove()


def num_warn_chat_filters(chat_id):
    try:
        return (
            SESSION.query(WarnFilters.chat_id)
            .filter(WarnFilters.chat_id == str(chat_id))
            .count()
        )
    finally:
        SESSION.remove()


def num_warn_filter_chats():
    try:
        return SESSION.query(func.count(distinct(WarnFilters.chat_id))).scalar()
    finally:
        SESSION.remove()


def __load_chat_warn_filters():
    global WARN_FILTERS
    try:
        chats = SESSION.query(WarnFilters.chat_id).distinct().all()
        for (chat_id,) in chats:
            WARN_FILTERS[chat_id] = []

        all_filters = SESSION.query(WarnFilters).all()
        for x in all_filters:
            WARN_FILTERS[x.chat_id] += [x.keyword]

        WARN_FILTERS = {
            x: sorted(set(y), key=lambda i: (-len(i), i))
            for x, y in WARN_FILTERS.items()
        }
    finally:
        SESSION.remove()


def migrate_chat(old_chat_id, new_chat_id):
    with WARN_INSERTION_LOCK:
        try:
            chat_notes = (
                SESSION.query(Warns).filter(Warns.chat_id == str(old_chat_id)).all()
            )
            for note in chat_notes:
                note.chat_id = str(new_chat_id)
            SESSION.commit()
        finally:
            SESSION.remove()

    with WARN_FILTER_INSERTION_LOCK:
        try:
            chat_filters = (
                SESSION.query(WarnFilters)
                .filter(WarnFilters.chat_id == str(old_chat_id))
                .all()
            )
            for filt in chat_filters:
                filt.chat_id = str(new_chat_id)
            SESSION.commit()
            old_warn_filt = WARN_FILTERS.get(str(old_chat_id))
            if old_warn_filt is not None:
                WARN_FILTERS[str(new_chat_id)] = old_warn_filt
                del WARN_FILTERS[str(old_chat_id)]
        finally:
            SESSION.remove()

    with WARN_SETTINGS_LOCK:
        try:
            chat_settings = (
                SESSION.query(WarnSettings)
                .filter(WarnSettings.chat_id == str(old_chat_id))
                .all()
            )
            for setting in chat_settings:
                setting.chat_id = str(new_chat_id)
            SESSION.commit()
        finally:
            SESSION.remove()


__load_chat_warn_filters()
