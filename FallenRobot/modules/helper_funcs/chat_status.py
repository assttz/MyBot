from functools import wraps
from threading import RLock
from time import perf_counter

from cachetools import TTLCache
from telegram import Bot, Chat, ChatMember, ParseMode, Update
from telegram.ext import CallbackContext

from FallenRobot import (
    DEL_CMDS,
    DEMONS,
    DEV_USERS,
    DRAGONS,
    SUPPORT_CHAT,
    TIGERS,
    WOLVES,
    dispatcher,
    is_bot_owner,
)
from FallenRobot.modules.sql.approve_sql import is_approved

# ==============================================================================
# BỘ NHỚ ĐỆM API TELEGRAM (TTL CACHE GIỚI HẠN CỨNG CHỐNG TRÀN RAM)
# ==============================================================================
# Lưu danh sách ID quản trị viên vào bộ nhớ tạm trong 10 phút.
ADMIN_CACHE = TTLCache(maxsize=512, ttl=60 * 10, timer=perf_counter)
# Lưu đối tượng ChatMember của từng (chat_id, user_id) trong 2 phút để tránh gọi get_member lặp lại.
MEMBER_CACHE = TTLCache(maxsize=2048, ttl=120, timer=perf_counter)
# Lưu danh sách ChatMember của get_chat_administrators trong 3 phút.
ADMIN_OBJ_CACHE = TTLCache(maxsize=512, ttl=180, timer=perf_counter)

THREAD_LOCK = RLock()

_orig_chat_get_member = Chat.get_member
_orig_bot_get_chat_administrators = Bot.get_chat_administrators


def _cached_chat_get_member(self, user_id, *args, **kwargs):
    if args or kwargs or not isinstance(self.id, int) or self.id >= 0:
        return _orig_chat_get_member(self, user_id, *args, **kwargs)

    key = (self.id, int(user_id))
    with THREAD_LOCK:
        cached = MEMBER_CACHE.get(key)
        if cached is not None:
            return cached

    member = _orig_chat_get_member(self, user_id)
    with THREAD_LOCK:
        MEMBER_CACHE[key] = member
    return member


def _cached_bot_get_chat_administrators(self, chat_id, *args, **kwargs):
    if args or kwargs or not isinstance(chat_id, int) or chat_id >= 0:
        return _orig_bot_get_chat_administrators(self, chat_id, *args, **kwargs)

    with THREAD_LOCK:
        cached = ADMIN_OBJ_CACHE.get(chat_id)
        if cached is not None:
            return cached

    admins = _orig_bot_get_chat_administrators(self, chat_id)
    with THREAD_LOCK:
        ADMIN_OBJ_CACHE[chat_id] = admins
        ADMIN_CACHE[chat_id] = [x.user.id for x in admins if x.user]
        for adm in admins:
            if adm.user:
                MEMBER_CACHE[(chat_id, adm.user.id)] = adm
    return admins


def invalidate_chat_member_cache(chat_id: int, user_id: int = None):
    """Xóa cache khi quyền hạn thành viên trong nhóm vừa thay đổi (promote/demote/ban/kick)."""
    with THREAD_LOCK:
        if user_id is not None:
            MEMBER_CACHE.pop((chat_id, int(user_id)), None)
        ADMIN_CACHE.pop(chat_id, None)
        ADMIN_OBJ_CACHE.pop(chat_id, None)


Chat.get_member = _cached_chat_get_member
Bot.get_chat_administrators = _cached_bot_get_chat_administrators


def is_whitelist_plus(chat: Chat, user_id: int, member: ChatMember = None) -> bool:
    if is_bot_owner(user_id):
        return True
    if any(user_id in user for user in [WOLVES, TIGERS, DEMONS, DRAGONS, DEV_USERS]):
        return True
    if chat and getattr(chat, "id", None) and chat.type != "private":
        return bool(is_approved(chat.id, user_id))
    return False


def is_support_plus(chat: Chat, user_id: int, member: ChatMember = None) -> bool:
    return is_bot_owner(user_id) or user_id in DEMONS or user_id in DRAGONS or user_id in DEV_USERS


def is_sudo_plus(chat: Chat, user_id: int, member: ChatMember = None) -> bool:
    return is_bot_owner(user_id) or user_id in DRAGONS or user_id in DEV_USERS


def is_user_admin(chat: Chat, user_id: int, member: ChatMember = None) -> bool:
    if (
        chat.type in ("private", "channel")
        or is_bot_owner(user_id)
        or user_id in DRAGONS
        or user_id in DEV_USERS
        or chat.all_members_are_administrators
        or user_id in [777000, 1087968824]
    ):  # Tính Telegram và Quản trị viên ẩn danh là Admin
        return True
    if not member:
        with THREAD_LOCK:
            try:
                return user_id in ADMIN_CACHE[chat.id]
            except KeyError:
                pass

        chat_admins = dispatcher.bot.get_chat_administrators(chat.id)
        admin_list = [x.user.id for x in chat_admins if x.user]
        with THREAD_LOCK:
            ADMIN_CACHE[chat.id] = admin_list
        return user_id in admin_list
    else:
        return member.status in ("administrator", "creator")


def is_bot_admin(chat: Chat, bot_id: int, bot_member: ChatMember = None) -> bool:
    if chat.type == "private" or chat.all_members_are_administrators:
        return True

    if not bot_member:
        bot_member = chat.get_member(bot_id)

    return bot_member.status in ("administrator", "creator")


def can_delete(chat: Chat, bot_id: int) -> bool:
    return bool(chat.get_member(bot_id).can_delete_messages)


def is_user_ban_protected(chat: Chat, user_id: int, member: ChatMember = None) -> bool:
    if (
        chat.type == "private"
        or is_bot_owner(user_id)
        or user_id in DRAGONS
        or user_id in DEV_USERS
        or user_id in WOLVES
        or user_id in TIGERS
        or chat.all_members_are_administrators
        or user_id in [777000, 1087968824]
        or is_approved(chat.id, user_id)
    ):
        return True

    if not member:
        member = chat.get_member(user_id)

    return member.status in ("administrator", "creator")


def is_user_in_chat(chat: Chat, user_id: int) -> bool:
    member = chat.get_member(user_id)
    return member.status not in ("left", "kicked")


def owner_plus(func):
    """Chỉ cho phép Owner chính hoặc Co-Owner sử dụng."""
    @wraps(func)
    def is_owner_plus_func(update: Update, context: CallbackContext, *args, **kwargs):
        user = update.effective_user

        if user and is_bot_owner(user.id):
            return func(update, context, *args, **kwargs)
        elif not user:
            pass
        elif DEL_CMDS and update.effective_message and update.effective_message.text and " " not in update.effective_message.text:
            try:
                update.effective_message.delete()
            except Exception:
                pass
        else:
            update.effective_message.reply_text(
                "Đây là lệnh dành riêng cho Chủ sở hữu bot. Bạn không có quyền sử dụng."
            )

    return is_owner_plus_func


def dev_plus(func):
    @wraps(func)
    def is_dev_plus_func(update: Update, context: CallbackContext, *args, **kwargs):
        user = update.effective_user

        if user and (is_bot_owner(user.id) or user.id in DEV_USERS):
            return func(update, context, *args, **kwargs)
        elif not user:
            pass
        elif DEL_CMDS and " " not in update.effective_message.text:
            try:
                update.effective_message.delete()
            except Exception:
                pass
        else:
            update.effective_message.reply_text(
                "Đây là lệnh dành riêng cho nhà phát triển. Bạn không có quyền sử dụng."
            )

    return is_dev_plus_func


def sudo_plus(func):
    @wraps(func)
    def is_sudo_plus_func(update: Update, context: CallbackContext, *args, **kwargs):
        user = update.effective_user
        chat = update.effective_chat

        if user and is_sudo_plus(chat, user.id):
            return func(update, context, *args, **kwargs)
        elif not user:
            pass
        elif DEL_CMDS and " " not in update.effective_message.text:
            try:
                update.effective_message.delete()
            except Exception:
                pass
        else:
            update.effective_message.reply_text(
                "Bạn không có quyền quản trị hệ thống để sử dụng lệnh này."
            )

    return is_sudo_plus_func


def support_plus(func):
    @wraps(func)
    def is_support_plus_func(update: Update, context: CallbackContext, *args, **kwargs):
        user = update.effective_user
        chat = update.effective_chat

        if user and is_support_plus(chat, user.id):
            return func(update, context, *args, **kwargs)
        elif DEL_CMDS and " " not in update.effective_message.text:
            try:
                update.effective_message.delete()
            except Exception:
                pass

    return is_support_plus_func


def whitelist_plus(func):
    @wraps(func)
    def is_whitelist_plus_func(
        update: Update, context: CallbackContext, *args, **kwargs
    ):
        user = update.effective_user
        chat = update.effective_chat

        if user and is_whitelist_plus(chat, user.id):
            return func(update, context, *args, **kwargs)
        else:
            update.effective_message.reply_text(
                f"Bạn không có quyền truy cập tính năng này.\nLiên hệ @{SUPPORT_CHAT}"
            )

    return is_whitelist_plus_func


def user_admin(func):
    @wraps(func)
    def is_admin(update: Update, context: CallbackContext, *args, **kwargs):
        user = update.effective_user
        chat = update.effective_chat

        if chat and chat.type == "channel":
            return func(update, context, *args, **kwargs)
        if user and is_user_admin(chat, user.id):
            return func(update, context, *args, **kwargs)
        elif not user:
            pass
        else:
            update.effective_message.reply_text(
                "Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày"
            )
            if chat.type != "private":
                try:
                    update.effective_message.delete()
                except Exception:
                    pass

    return is_admin


def user_admin_no_reply(func):
    @wraps(func)
    def is_not_admin_no_reply(
        update: Update, context: CallbackContext, *args, **kwargs
    ):
        user = update.effective_user
        chat = update.effective_chat

        if chat and chat.type == "channel":
            return func(update, context, *args, **kwargs)
        if user and is_user_admin(chat, user.id):
            return func(update, context, *args, **kwargs)
        elif not user:
            pass
        elif DEL_CMDS and " " not in update.effective_message.text:
            try:
                update.effective_message.delete()
            except Exception:
                pass

    return is_not_admin_no_reply


def user_not_admin(func):
    @wraps(func)
    def is_not_admin(update: Update, context: CallbackContext, *args, **kwargs):
        user = update.effective_user
        chat = update.effective_chat

        if user and not is_user_admin(chat, user.id):
            return func(update, context, *args, **kwargs)
        elif not user:
            pass

    return is_not_admin


def bot_admin(func):
    @wraps(func)
    def is_admin(update: Update, context: CallbackContext, *args, **kwargs):
        bot = context.bot
        chat = update.effective_chat
        update_chat_title = chat.title
        message_chat_title = update.effective_message.chat.title

        if update_chat_title == message_chat_title:
            not_admin = "Tôi chưa được cấp quyền Quản trị viên trong nhóm này!"
        else:
            not_admin = f"Tôi chưa được cấp quyền Quản trị viên trong nhóm <b>{update_chat_title}</b>!"

        if is_bot_admin(chat, bot.id):
            return func(update, context, *args, **kwargs)
        else:
            update.effective_message.reply_text(not_admin, parse_mode=ParseMode.HTML)

    return is_admin


def bot_can_delete(func):
    @wraps(func)
    def delete_rights(update: Update, context: CallbackContext, *args, **kwargs):
        bot = context.bot
        chat = update.effective_chat
        update_chat_title = chat.title
        message_chat_title = update.effective_message.chat.title

        if update_chat_title == message_chat_title:
            cant_delete = "Tôi không thể xóa tin nhắn tại đây!\nHãy cấp cho tôi quyền Quản trị viên và bật quyền xóa tin nhắn."
        else:
            cant_delete = f"Tôi không thể xóa tin nhắn trong <b>{update_chat_title}</b>!\nHãy cấp cho tôi quyền Quản trị viên và bật quyền xóa tin nhắn."

        if can_delete(chat, bot.id):
            return func(update, context, *args, **kwargs)
        else:
            update.effective_message.reply_text(cant_delete, parse_mode=ParseMode.HTML)

    return delete_rights


def can_pin(func):
    @wraps(func)
    def pin_rights(update: Update, context: CallbackContext, *args, **kwargs):
        bot = context.bot
        chat = update.effective_chat
        update_chat_title = chat.title
        message_chat_title = update.effective_message.chat.title

        if update_chat_title == message_chat_title:
            cant_pin = (
                "Tôi không thể ghim tin nhắn tại đây!\nHãy cấp cho tôi quyền Quản trị viên và bật quyền ghim tin nhắn."
            )
        else:
            cant_pin = f"Tôi không thể ghim tin nhắn trong <b>{update_chat_title}</b>!\nHãy cấp cho tôi quyền Quản trị viên và bật quyền ghim tin nhắn."

        if chat.get_member(bot.id).can_pin_messages:
            return func(update, context, *args, **kwargs)
        else:
            update.effective_message.reply_text(cant_pin, parse_mode=ParseMode.HTML)

    return pin_rights


def can_promote(func):
    @wraps(func)
    def promote_rights(update: Update, context: CallbackContext, *args, **kwargs):
        bot = context.bot
        chat = update.effective_chat
        update_chat_title = chat.title
        message_chat_title = update.effective_message.chat.title

        if update_chat_title == message_chat_title:
            cant_promote = "Tôi không thể bổ nhiệm hoặc bãi nhiệm Quản trị viên tại đây!\nHãy bật quyền thêm quản trị viên mới cho tôi."
        else:
            cant_promote = (
                f"Tôi không thể bổ nhiệm hoặc bãi nhiệm Quản trị viên trong <b>{update_chat_title}</b>!\n"
                f"Hãy bật quyền thêm quản trị viên mới cho tôi."
            )

        if chat.get_member(bot.id).can_promote_members:
            return func(update, context, *args, **kwargs)
        else:
            update.effective_message.reply_text(cant_promote, parse_mode=ParseMode.HTML)

    return promote_rights


def can_restrict(func):
    @wraps(func)
    def restrict_rights(update: Update, context: CallbackContext, *args, **kwargs):
        bot = context.bot
        chat = update.effective_chat
        update_chat_title = chat.title
        message_chat_title = update.effective_message.chat.title

        if update_chat_title == message_chat_title:
            cant_restrict = "Tôi không thể hạn chế thành viên tại đây!\nHãy cấp cho tôi quyền Quản trị viên và bật quyền chặn người dùng."
        else:
            cant_restrict = f"Tôi không thể hạn chế thành viên trong <b>{update_chat_title}</b>!\nHãy cấp cho tôi quyền Quản trị viên và bật quyền chặn người dùng."

        if chat.get_member(bot.id).can_restrict_members:
            return func(update, context, *args, **kwargs)
        else:
            update.effective_message.reply_text(
                cant_restrict, parse_mode=ParseMode.HTML
            )

    return restrict_rights


def user_can_ban(func):
    @wraps(func)
    def user_is_banhammer(update: Update, context: CallbackContext, *args, **kwargs):
        user = update.effective_user.id
        member = update.effective_chat.get_member(user)
        if (
            not (member.can_restrict_members or member.status == "creator")
            and not is_bot_owner(user)
            and user not in DRAGONS
            and user not in [777000, 1087968824]
        ):
            update.effective_message.reply_text(
                "Bạn cần donate 500k để trải nghiệm quyền Admin 1 ngày"
            )
            return ""
        return func(update, context, *args, **kwargs)

    return user_is_banhammer


def connection_status(func):
    @wraps(func)
    def connected_status(update: Update, context: CallbackContext, *args, **kwargs):
        conn = connected(
            context.bot,
            update,
            update.effective_chat,
            update.effective_user.id,
            need_admin=False,
        )

        if conn:
            chat = dispatcher.bot.getChat(conn)
            update.__setattr__("_effective_chat", chat)
            return func(update, context, *args, **kwargs)
        else:
            if update.effective_message.chat.type == "private":
                update.effective_message.reply_text(
                    "Vui lòng gửi lệnh /connect trong nhóm mà bạn và tôi cùng tham gia trước."
                )
                return connected_status

            return func(update, context, *args, **kwargs)

    return connected_status


# Workaround for circular import with connection.py
from FallenRobot.modules import connection

connected = connection.connected
