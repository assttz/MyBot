import threading

from sqlalchemy import BigInteger, Column, ForeignKey, String, UnicodeText, func
from sqlalchemy.exc import OperationalError, PendingRollbackError

from FallenRobot.modules.sql import BASE, SESSION


class Users(BASE):
    __tablename__ = "users"
    user_id = Column(BigInteger, primary_key=True)
    username = Column(UnicodeText)

    def __init__(self, user_id, username=None):
        self.user_id = user_id
        self.username = username

    def __repr__(self):
        return "<User {} ({})>".format(self.username, self.user_id)


class Chats(BASE):
    __tablename__ = "chats"
    chat_id = Column(String(14), primary_key=True)
    chat_name = Column(UnicodeText, nullable=False)

    def __init__(self, chat_id, chat_name):
        self.chat_id = str(chat_id)
        self.chat_name = chat_name

    def __repr__(self):
        return "<Chat {} ({})>".format(self.chat_name, self.chat_id)


class ChatMembers(BASE):
    __tablename__ = "chat_members"
    priv_chat_id = Column(BigInteger, primary_key=True)
    chat = Column(
        String(14),
        ForeignKey("chats.chat_id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    user = Column(
        BigInteger,
        ForeignKey("users.user_id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )

    def __init__(self, chat, user):
        self.chat = chat
        self.user = user

    def __repr__(self):
        return "<Chat user {} ({}) in chat {} ({})>".format(
            self.user.username,
            self.user.user_id,
            self.chat.chat_name,
            self.chat.chat_id,
        )


Users.__table__.create(checkfirst=True)
Chats.__table__.create(checkfirst=True)
ChatMembers.__table__.create(checkfirst=True)

INSERTION_LOCK = threading.RLock()


def ensure_bot_in_db(bot):
    with INSERTION_LOCK:
        for attempt in range(2):
            try:
                bot_user = Users(bot.id, bot.username)
                SESSION.merge(bot_user)
                SESSION.commit()
                break
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
            finally:
                SESSION.remove()


def update_user(user_id, username, chat_id=None, chat_name=None):
    with INSERTION_LOCK:
        for attempt in range(2):
            try:
                user = SESSION.query(Users).get(user_id)
                if not user:
                    user = Users(user_id, username)
                    SESSION.add(user)
                    SESSION.flush()
                else:
                    user.username = username

                if not chat_id or not chat_name:
                    SESSION.commit()
                    return

                chat = SESSION.query(Chats).get(str(chat_id))
                if not chat:
                    chat = Chats(str(chat_id), chat_name)
                    SESSION.add(chat)
                    SESSION.flush()
                else:
                    chat.chat_name = chat_name

                member = (
                    SESSION.query(ChatMembers)
                    .filter(
                        ChatMembers.chat == str(chat_id),
                        ChatMembers.user == user_id,
                    )
                    .first()
                )
                if not member:
                    chat_member = ChatMembers(str(chat_id), user_id)
                    SESSION.add(chat_member)

                SESSION.commit()
                return
            except (OperationalError, PendingRollbackError):
                SESSION.rollback()
                SESSION.remove()
                if attempt == 1:
                    return
            finally:
                SESSION.remove()


def get_userid_by_name(username):
    try:
        return (
            SESSION.query(Users)
            .filter(func.lower(Users.username) == username.lower())
            .all()
        )
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return []
    finally:
        SESSION.remove()


def get_name_by_userid(user_id):
    try:
        return SESSION.query(Users).get(int(user_id))
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return None
    finally:
        SESSION.remove()


def get_chat_members(chat_id):
    try:
        return SESSION.query(ChatMembers).filter(ChatMembers.chat == str(chat_id)).all()
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return []
    finally:
        SESSION.remove()


def get_all_chats():
    try:
        return SESSION.query(Chats).all()
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return []
    finally:
        SESSION.remove()


def get_all_users():
    try:
        return SESSION.query(Users).all()
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return []
    finally:
        SESSION.remove()


def get_user_num_chats(user_id):
    try:
        return (
            SESSION.query(ChatMembers)
            .filter(ChatMembers.user == int(user_id))
            .count()
        )
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return 0
    finally:
        SESSION.remove()


def get_user_com_chats(user_id):
    try:
        chat_members = (
            SESSION.query(ChatMembers)
            .filter(ChatMembers.user == int(user_id))
            .all()
        )
        return [i.chat for i in chat_members]
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return []
    finally:
        SESSION.remove()


def num_chats():
    try:
        return SESSION.query(Chats).count()
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return 0
    finally:
        SESSION.remove()


def num_users():
    try:
        return SESSION.query(Users).count()
    except (OperationalError, PendingRollbackError):
        SESSION.rollback()
        return 0
    finally:
        SESSION.remove()


def migrate_chat(old_chat_id, new_chat_id):
    with INSERTION_LOCK:
        try:
            chat = SESSION.query(Chats).get(str(old_chat_id))
            if chat:
                chat.chat_id = str(new_chat_id)
                SESSION.add(chat)

            SESSION.flush()

            chat_members = (
                SESSION.query(ChatMembers)
                .filter(ChatMembers.chat == str(old_chat_id))
                .all()
            )
            for member in chat_members:
                member.chat = str(new_chat_id)
                SESSION.add(member)

            SESSION.commit()
        except (OperationalError, PendingRollbackError):
            SESSION.rollback()
        finally:
            SESSION.remove()
