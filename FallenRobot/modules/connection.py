import html
import re
import threading
import time

from telegram import Bot, Chat, InlineKeyboardButton, InlineKeyboardMarkup, ParseMode, Update
from telegram.error import BadRequest, Unauthorized
from telegram.ext import (
    CallbackContext,
    CallbackQueryHandler,
    CommandHandler,
    DispatcherHandlerStop,
    Filters,
    MessageHandler,
)

import FallenRobot.modules.sql.connection_sql as sql
from FallenRobot import (
    BOT_USERNAME,
    DEV_USERS,
    DRAGONS,
    LOGGER,
    OWNER_IDS,
    dispatcher,
    is_bot_owner,
    updater,
)
from FallenRobot.modules.helper_funcs import chat_status
from FallenRobot.modules.helper_funcs.alternate import send_message, typing_action

user_admin = chat_status.user_admin

CONN_APPROVAL_TIMEOUT_SECONDS = 300  # 5 phút

_PENDING_CONN_LOCK = threading.Lock()
# {chat_id_int: {"requester_id": int, "chat_title": str, "owner_msgs": {owner_id: msg_id}, "created_at": float}}
PENDING_CONN_REQUESTS = {}


def _is_group_chat(chat: Chat) -> bool:
    return bool(chat and chat.type in (Chat.GROUP, Chat.SUPERGROUP))


def _is_allowed_unapproved_command(message, bot_username: str) -> bool:
    """Chỉ cho phép lệnh /connect và /allowconnect đi qua khi nhóm chưa được duyệt."""
    text = (message.text or "").strip()
    if not text.startswith("/"):
        return False
    cmd_token = text.split()[0].lower()
    if "@" in cmd_token:
        cmd_name, target_bot = cmd_token.split("@", 1)
        if bot_username and target_bot != bot_username.lstrip("@").lower():
            return False
    else:
        cmd_name = cmd_token
    return cmd_name in ("/connect", "/allowconnect")


def _block_unapproved_group_messages(update: Update, context: CallbackContext):
    """
    Chặn toàn bộ tính năng của bot trong nhóm chưa /connect và chưa được Owner phê duyệt.
    Phải chạy đồng bộ (không run_async) ở group=-100 để DispatcherHandlerStop chặn mọi module khác.
    """
    chat = update.effective_chat
    message = update.effective_message
    if not _is_group_chat(chat) or not message:
        return

    if sql.is_chat_connection_approved(chat.id):
        return

    # Nếu bot vừa được thêm vào nhóm -> nhắc người dùng gõ /connect rồi chặn các module khác (kể cả welcome)
    if message.new_chat_members:
        bot_id = context.bot.id
        if any(m.id == bot_id for m in message.new_chat_members):
            try:
                send_message(
                    message,
                    "🔒 Nhóm này chưa được kết nối với bot.\n"
                    "Quản trị viên hoặc Chủ nhóm vui lòng gõ <code>/connect</code> để kích hoạt bot!",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
            raise DispatcherHandlerStop

    bot_uname = (BOT_USERNAME or context.bot.username or "").lstrip("@").lower()
    if _is_allowed_unapproved_command(message, bot_uname):
        return

    raise DispatcherHandlerStop


def _block_unapproved_group_callbacks(update: Update, context: CallbackContext):
    """Chặn toàn bộ nút bấm (CallbackQuery) trong nhóm chưa được kết nối/phê duyệt."""
    chat = update.effective_chat
    query = update.callback_query
    if not _is_group_chat(chat) or not query:
        return

    if sql.is_chat_connection_approved(chat.id):
        return

    try:
        query.answer(
            "🔒 Nhóm chưa kết nối bot! Admin/Owner nhóm cần gõ /connect trước.",
            show_alert=True,
        )
    except Exception:
        pass
    raise DispatcherHandlerStop


def _update_all_owner_messages(bot: Bot, owner_msgs: dict, text: str, skip_owner_id: int = None):
    """Cập nhật đồng loạt tin nhắn phê duyệt cho tất cả Owner/Co-Owner."""
    for oid, msg_id in (owner_msgs or {}).items():
        if skip_owner_id is not None and oid == skip_owner_id:
            continue
        try:
            bot.edit_message_text(
                chat_id=oid,
                message_id=msg_id,
                text=text,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass


def _auto_reject_and_leave_job(context: CallbackContext):
    """Tự động từ chối và rời nhóm nếu sau 5 phút Owner/Co-Owner chưa phản hồi yêu cầu connect."""
    job_data = context.job.context or {}
    target_chat_id = job_data.get("chat_id")
    if not target_chat_id:
        return

    with _PENDING_CONN_LOCK:
        req = PENDING_CONN_REQUESTS.pop(target_chat_id, None)

    if not req:
        return

    chat_title = req.get("chat_title", str(target_chat_id))
    requester_id = req.get("requester_id")
    owner_msgs = req.get("owner_msgs", {})

    _update_all_owner_messages(
        context.bot,
        owner_msgs,
        (
            f"⏰ <b>HẾT THỜI GIAN PHÊ DUYỆT (5 PHÚT)</b>\n"
            f"• Nhóm: <b>{html.escape(chat_title)}</b> (<code>{target_chat_id}</code>)\n"
            f"• Trạng thái: Đã tự động từ chối kết nối và rời khỏi nhóm."
        ),
    )

    if requester_id:
        try:
            context.bot.send_message(
                chat_id=requester_id,
                text=(
                    f"❌ Yêu cầu kết nối với nhóm <b>{html.escape(chat_title)}</b> đã bị từ chối "
                    f"do quá thời gian phê duyệt (5 phút)."
                ),
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

    try:
        context.bot.leave_chat(target_chat_id)
    except Exception as exc:
        LOGGER.warning(f"Không thể rời khỏi nhóm {target_chat_id} khi hết hạn duyệt connect: {exc}")


def _request_owner_approval(
    context: CallbackContext,
    requester,
    target_chat_id: int,
    target_chat_title: str,
    reply_message,
):
    """Gửi yêu cầu phê duyệt connect về chat riêng của tất cả Owner & Co-Owner (5 phút timeout)."""
    with _PENDING_CONN_LOCK:
        if target_chat_id in PENDING_CONN_REQUESTS:
            send_message(
                reply_message,
                "⏳ Yêu cầu kết nối cho nhóm này đã được gửi tới chủ sở hữu bot, vui lòng chờ phê duyệt (tối đa 5 phút).",
            )
            return

    requester_name = html.escape(requester.full_name or requester.first_name or str(requester.id))
    requester_uname = f" (@{requester.username})" if requester.username else ""
    safe_title = html.escape(target_chat_title or str(target_chat_id))

    owner_text = (
        f"🔔 <b>YÊU CẦU KẾT NỐI NHÓM MỚI</b>\n\n"
        f"• Tên nhóm: <b>{safe_title}</b>\n"
        f"• ID nhóm: <code>{target_chat_id}</code>\n"
        f"• Người yêu cầu: <a href='tg://user?id={requester.id}'>{requester_name}</a>{requester_uname} (<code>{requester.id}</code>)\n\n"
        f"⏱ <i>Nếu sau 5 phút chưa phản hồi, bot sẽ tự động từ chối và rời nhóm này.</i>"
    )

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    text="✅ Phê duyệt",
                    callback_data=f"conn_approve({target_chat_id},{requester.id})",
                ),
                InlineKeyboardButton(
                    text="❌ Từ chối",
                    callback_data=f"conn_reject({target_chat_id},{requester.id})",
                ),
            ]
        ]
    )

    owner_msgs = {}
    for oid in set(OWNER_IDS):
        try:
            sent = context.bot.send_message(
                chat_id=oid,
                text=owner_text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
            owner_msgs[oid] = sent.message_id
        except Exception as exc:
            LOGGER.warning(f"Không thể gửi yêu cầu duyệt connect về Owner/Co-Owner {oid}: {exc}")

    if not owner_msgs:
        send_message(
            reply_message,
            "❌ Không thể gửi yêu cầu phê duyệt tới chủ sở hữu bot lúc này. Vui lòng thử lại sau!",
        )
        return

    with _PENDING_CONN_LOCK:
        PENDING_CONN_REQUESTS[target_chat_id] = {
            "requester_id": requester.id,
            "chat_title": target_chat_title or str(target_chat_id),
            "owner_msgs": owner_msgs,
            "created_at": time.time(),
        }

    job_queue = context.job_queue or (updater.job_queue if updater else None)
    if job_queue:
        job_queue.run_once(
            _auto_reject_and_leave_job,
            when=CONN_APPROVAL_TIMEOUT_SECONDS,
            context={"chat_id": target_chat_id},
            name=f"conn_timeout_{target_chat_id}",
        )

    send_message(
        reply_message,
        "⏳ Đã gửi yêu cầu kết nối nhóm tới chủ sở hữu bot để phê duyệt.\n"
        "Nếu không được duyệt trong vòng 5 phút, bot sẽ tự động từ chối và rời khỏi nhóm.",
    )


def _complete_user_connection(
    bot: Bot,
    user_id: int,
    target_chat_id: int,
    target_chat_title: str,
) -> bool:
    ok = sql.connect(user_id, target_chat_id)
    if ok:
        sql.add_history_conn(user_id, str(target_chat_id), target_chat_title)
    return ok


@typing_action
def allow_connections(update, context) -> str:
    chat = update.effective_chat
    user = update.effective_user
    args = context.args

    # Chỉ Owner hoặc Co-Owner mới có quyền dùng lệnh /allowconnect
    if not user or not is_bot_owner(user.id):
        send_message(
            update.effective_message,
            "⛔ Chỉ chủ sở hữu bot mới có quyền sử dụng lệnh này!",
        )
        return

    if chat.type != chat.PRIVATE:
        if len(args) >= 1:
            var = args[0].lower()
            if var == "no":
                sql.set_allow_connect_to_chat(chat.id, False)
                send_message(
                    update.effective_message,
                    "Đã tắt tính năng kết nối từ xa cho nhóm này.",
                )
            elif var == "yes":
                sql.set_allow_connect_to_chat(chat.id, True)
                send_message(
                    update.effective_message,
                    "Đã bật tính năng kết nối từ xa cho nhóm này.",
                )
            else:
                send_message(
                    update.effective_message,
                    "Vui lòng nhập <code>yes</code> hoặc <code>no</code>!",
                    parse_mode=ParseMode.HTML,
                )
        else:
            get_settings = sql.allow_connect_to_chat(chat.id)
            if get_settings:
                send_message(
                    update.effective_message,
                    "Hiện thành viên trong nhóm <b>được phép</b> kết nối từ xa!",
                    parse_mode=ParseMode.HTML,
                )
            else:
                send_message(
                    update.effective_message,
                    "Hiện thành viên trong nhóm <b>không được phép</b> kết nối từ xa!",
                    parse_mode=ParseMode.HTML,
                )
    else:
        send_message(
            update.effective_message,
            "Lệnh này chỉ sử dụng trong nhóm chat, không dùng trong tin nhắn riêng!",
        )


@typing_action
def connection_chat(update, context):
    chat = update.effective_chat
    user = update.effective_user

    conn = connected(context.bot, update, chat, user.id, need_admin=True)

    if conn:
        chat_obj = dispatcher.bot.getChat(conn)
        chat_name = chat_obj.title or str(conn)
    else:
        if update.effective_message.chat.type != "private":
            return
        chat_name = update.effective_message.chat.title or ""

    if conn:
        message = f"Bạn hiện đang kết nối với nhóm <b>{html.escape(chat_name)}</b>.\n"
    else:
        message = "Bạn hiện chưa kết nối với nhóm nào.\n"
    send_message(update.effective_message, message, parse_mode=ParseMode.HTML)


@typing_action
def connect_chat(update, context):
    chat = update.effective_chat
    user = update.effective_user
    args = context.args

    if update.effective_chat.type == "private":
        if args and len(args) >= 1:
            owner_flag = bool(user and is_bot_owner(user.id))
            try:
                try:
                    target_ref = int(args[0])
                except ValueError:
                    target_ref = str(args[0])
                conn_chat = context.bot.getChat(target_ref)
                connect_chat_id = conn_chat.id
            except BadRequest:
                send_message(update.effective_message, "ID nhóm không hợp lệ!")
                return

            if conn_chat.type == Chat.CHANNEL:
                send_message(
                    update.effective_message,
                    "⚠️ ID này là <b>Kênh (Channel)</b>, không phải Nhóm chat. Vui lòng nhập ID của nhóm chat!",
                    parse_mode=ParseMode.HTML,
                )
                return

            try:
                getstatusadmin = context.bot.get_chat_member(
                    connect_chat_id, update.effective_message.from_user.id
                )
                isadmin = getstatusadmin.status in ("administrator", "creator")
                ismember = getstatusadmin.status in ("member",)
            except BadRequest as exc:
                if owner_flag:
                    LOGGER.warning(f"[Connect] get_chat_member lỗi tại {connect_chat_id} (PM): {exc}")
                    isadmin = False
                    ismember = False
                else:
                    send_message(update.effective_message, "ID nhóm không hợp lệ!")
                    return

            isallow = sql.allow_connect_to_chat(connect_chat_id)

            if isadmin or (isallow and ismember) or (user.id in DRAGONS) or owner_flag:
                chat_title = conn_chat.title or str(connect_chat_id)
                safe_title = html.escape(chat_title)

                # Nếu Owner hoặc Co-Owner connect -> tự động duyệt luôn
                if owner_flag and not sql.is_chat_connection_approved(connect_chat_id):
                    sql.set_chat_connection_approved(connect_chat_id, True)

                # Nếu nhóm chưa được phê duyệt kết nối -> gửi yêu cầu duyệt
                if not sql.is_chat_connection_approved(connect_chat_id):
                    _request_owner_approval(
                        context,
                        user,
                        connect_chat_id,
                        chat_title,
                        update.effective_message,
                    )
                    return

                connection_status = _complete_user_connection(
                    context.bot,
                    user.id,
                    connect_chat_id,
                    chat_title,
                )
                if connection_status:
                    send_message(
                        update.effective_message,
                        f"✅ Đã kết nối thành công với <b>{safe_title}</b>.\n"
                        f"Sử dụng <code>/helpconnect</code> để xem các lệnh hỗ trợ từ xa.",
                        parse_mode=ParseMode.HTML,
                    )
                else:
                    send_message(update.effective_message, "❌ Kết nối thất bại!")
            else:
                send_message(
                    update.effective_message,
                    "Nhóm này không cho phép kết nối từ xa!",
                )
        else:
            gethistory = sql.get_history_conn(user.id)
            if gethistory:
                buttons = [
                    InlineKeyboardButton(
                        text="❎ Đóng", callback_data="connect_close"
                    ),
                    InlineKeyboardButton(
                        text="🧹 Xóa lịch sử", callback_data="connect_clear"
                    ),
                ]
            else:
                buttons = []
            conn = connected(context.bot, update, chat, user.id, need_admin=False)
            if conn:
                connectedchat = dispatcher.bot.getChat(conn)
                safe_conn_title = html.escape(connectedchat.title or str(conn))
                text = f"Bạn hiện đang kết nối với <b>{safe_conn_title}</b> (<code>{conn}</code>)"
                buttons.append(
                    InlineKeyboardButton(
                        text="🔌 Ngắt kết nối", callback_data="connect_disconnect"
                    )
                )
            else:
                text = "Vui lòng nhập ID nhóm hoặc @username nhóm để kết nối!"
            if gethistory:
                text += "\n\n<b>Lịch sử kết nối:</b>\n"
                text += "╒═══「 <b>Thông tin</b> 」\n"
                text += "│  Sắp xếp: <code>Mới nhất</code>\n"
                text += "│\n"
                buttons = [buttons]
                for x in sorted(gethistory.keys(), reverse=True):
                    htime = time.strftime("%d/%m/%Y", time.localtime(x))
                    safe_hname = html.escape(str(gethistory[x]["chat_name"]))
                    text += "╞═「 <b>{}</b> 」\n│   <code>{}</code>\n│   <code>{}</code>\n".format(
                        safe_hname, gethistory[x]["chat_id"], htime
                    )
                    text += "│\n"
                    buttons.append(
                        [
                            InlineKeyboardButton(
                                text=gethistory[x]["chat_name"],
                                callback_data="connect({})".format(
                                    gethistory[x]["chat_id"]
                                ),
                            )
                        ]
                    )
                text += "╘══「 Tổng cộng {} nhóm 」".format(
                    str(len(gethistory)) + " (tối đa)"
                    if len(gethistory) == 5
                    else str(len(gethistory))
                )
                conn_hist = InlineKeyboardMarkup(buttons)
            elif buttons:
                conn_hist = InlineKeyboardMarkup([buttons])
            else:
                conn_hist = None
            send_message(
                update.effective_message,
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=conn_hist,
            )

    else:
        try:
            # Hỗ trợ cả Admin/Owner nhóm bình thường lẫn Admin/Owner nhóm ẩn danh
            is_anon_admin = bool(
                update.effective_message.sender_chat
                and update.effective_message.sender_chat.id == chat.id
            )
            if is_anon_admin:
                isadmin = True
                ismember = False
            else:
                try:
                    getstatusadmin = context.bot.get_chat_member(
                        chat.id, update.effective_message.from_user.id
                    )
                    isadmin = getstatusadmin.status in ("administrator", "creator")
                    ismember = getstatusadmin.status in ("member",)
                except Exception as exc:
                    LOGGER.warning(f"[Connect] get_chat_member lỗi tại {chat.id}: {exc}")
                    isadmin = False
                    ismember = True

            isallow = sql.allow_connect_to_chat(chat.id)
            owner_flag = bool(user and is_bot_owner(user.id))

            if isadmin or (isallow and ismember) or (user and user.id in DRAGONS) or owner_flag:
                chat_name = chat.title or str(chat.id)
                safe_chat_name = html.escape(chat_name)

                # Nếu Owner hoặc Co-Owner connect -> tự động duyệt luôn
                if owner_flag and not sql.is_chat_connection_approved(chat.id):
                    sql.set_chat_connection_approved(chat.id, True)

                # Nếu nhóm chưa được phê duyệt kết nối -> gửi yêu cầu duyệt
                if not sql.is_chat_connection_approved(chat.id):
                    _request_owner_approval(
                        context,
                        user,
                        chat.id,
                        chat_name,
                        update.effective_message,
                    )
                    return

                connection_status = _complete_user_connection(
                    context.bot,
                    user.id,
                    chat.id,
                    chat_name,
                )
                if connection_status:
                    send_message(
                        update.effective_message,
                        f"✅ Đã kết nối thành công với <b>{safe_chat_name}</b>.",
                        parse_mode=ParseMode.HTML,
                    )
                    if not is_anon_admin:
                        try:
                            context.bot.send_message(
                                update.effective_message.from_user.id,
                                f"Bạn đã kết nối với <b>{safe_chat_name}</b>.\n"
                                f"Sử dụng <code>/helpconnect</code> để xem các lệnh hỗ trợ từ xa.",
                                parse_mode=ParseMode.HTML,
                            )
                        except (BadRequest, Unauthorized):
                            pass
                else:
                    send_message(update.effective_message, "❌ Kết nối thất bại!")
            else:
                send_message(
                    update.effective_message,
                    "Chỉ Quản trị viên hoặc Chủ nhóm mới có quyền kết nối bot với nhóm chat!",
                )
        except Exception as exc:
            LOGGER.exception(f"[Connect] Lỗi không mong muốn trong connect_chat tại {chat.id}: {exc}")
            try:
                send_message(update.effective_message, f"⚠️ Lỗi khi kết nối: {exc}")
            except Exception:
                pass


def disconnect_chat(update, context):
    if update.effective_chat.type == "private":
        disconnection_status = sql.disconnect(update.effective_message.from_user.id)
        if disconnection_status:
            sql.disconnected_chat = send_message(
                update.effective_message, "Đã ngắt kết nối khỏi nhóm!"
            )
        else:
            send_message(update.effective_message, "Bạn hiện chưa kết nối với nhóm nào!")
    else:
        send_message(
            update.effective_message,
            "Lệnh này chỉ khả dụng trong tin nhắn riêng với bot.",
        )


def connected(bot: Bot, update: Update, chat, user_id, need_admin=True):
    user = update.effective_user

    if chat.type == chat.PRIVATE and sql.get_connected_chat(user_id):
        conn_id = sql.get_connected_chat(user_id).chat_id
        if not sql.is_chat_connection_approved(conn_id):
            sql.disconnect(user_id)
            return False

        owner_flag = bool(user and is_bot_owner(user.id))
        try:
            getstatusadmin = bot.get_chat_member(
                conn_id, update.effective_message.from_user.id
            )
            isadmin = getstatusadmin.status in ("administrator", "creator")
            ismember = getstatusadmin.status in ("member",)
        except Exception:
            if owner_flag or (user and (user.id in DRAGONS or user.id in DEV_USERS)):
                return conn_id
            return False

        isallow = sql.allow_connect_to_chat(conn_id)

        if (
            isadmin
            or (isallow and ismember)
            or (user.id in DRAGONS)
            or (user.id in DEV_USERS)
            or owner_flag
        ):
            if need_admin is True:
                if (
                    isadmin
                    or user_id in DRAGONS
                    or user.id in DEV_USERS
                    or owner_flag
                ):
                    return conn_id
                else:
                    send_message(
                        update.effective_message,
                        "Bạn phải là Quản trị viên trong nhóm đang kết nối!",
                    )
            else:
                return conn_id
        else:
            send_message(
                update.effective_message,
                "Nhóm đã thay đổi quyền kết nối hoặc bạn không còn là Quản trị viên.\nTôi đã ngắt kết nối của bạn.",
            )
            disconnect_chat(update, bot)
    else:
        return False


CONN_HELP = """
<b>Các thao tác hỗ trợ khi kết nối với nhóm từ xa:</b>

 • Xem và chỉnh sửa Ghi chú (Notes).
 • Xem và chỉnh sửa Bộ lọc (Filters).
 • Lấy đường dẫn mời vào nhóm.
 • Cài đặt và quản lý Chống Spam (AntiFlood).
 • Cài đặt và quản lý Danh sách từ cấm (Blacklist).
 • Khóa và mở khóa các tính năng trong nhóm (Locks).
 • Bật và tắt các lệnh trong nhóm.
 • Xuất và nhập dữ liệu sao lưu của nhóm."""


def help_connect_chat(update, context):
    if update.effective_message.chat.type != "private":
        send_message(
            update.effective_message,
            "Vui lòng nhắn tin riêng cho tôi lệnh này để xem hướng dẫn.",
        )
        return
    else:
        send_message(update.effective_message, CONN_HELP, parse_mode=ParseMode.HTML)


def _cancel_timeout_job(context: CallbackContext, target_chat_id: int):
    job_queue = context.job_queue or (updater.job_queue if updater else None)
    if job_queue:
        for job in job_queue.get_jobs_by_name(f"conn_timeout_{target_chat_id}"):
            job.schedule_removal()


def conn_approval_button(update: Update, context: CallbackContext):
    """Xử lý nút Phê duyệt / Từ chối của Owner hoặc Co-Owner."""
    query = update.callback_query
    user = update.effective_user

    if not user or not is_bot_owner(user.id):
        query.answer("⛔ Chỉ chủ sở hữu bot mới có quyền phê duyệt!", show_alert=True)
        return

    approve_match = re.match(r"^conn_approve\((-?\d+),(\d+)\)$", query.data)
    reject_match = re.match(r"^conn_reject\((-?\d+),(\d+)\)$", query.data)

    actor_name = html.escape(user.full_name or user.first_name or str(user.id))

    if approve_match:
        target_chat_id = int(approve_match.group(1))
        requester_id = int(approve_match.group(2))

        with _PENDING_CONN_LOCK:
            req = PENDING_CONN_REQUESTS.pop(target_chat_id, None)

        _cancel_timeout_job(context, target_chat_id)
        sql.set_chat_connection_approved(target_chat_id, True)

        try:
            chat_obj = context.bot.get_chat(target_chat_id)
            chat_title = chat_obj.title or str(target_chat_id)
        except Exception:
            chat_title = req.get("chat_title", str(target_chat_id)) if req else str(target_chat_id)

        _complete_user_connection(context.bot, requester_id, target_chat_id, chat_title)

        done_text = (
            f"✅ <b>ĐÃ PHÊ DUYỆT KẾT NỐI</b>\n"
            f"• Nhóm: <b>{html.escape(chat_title)}</b> (<code>{target_chat_id}</code>)\n"
            f"• Người yêu cầu: <code>{requester_id}</code>\n"
            f"• Người duyệt: {actor_name} (<code>{user.id}</code>)"
        )

        query.answer("Đã phê duyệt kết nối!")
        query.message.edit_text(done_text, parse_mode=ParseMode.HTML)

        if req:
            _update_all_owner_messages(
                context.bot,
                req.get("owner_msgs", {}),
                done_text,
                skip_owner_id=user.id,
            )

        try:
            context.bot.send_message(
                chat_id=target_chat_id,
                text="✅ Nhóm đã được chủ sở hữu bot phê duyệt kết nối. Toàn bộ chức năng của bot đã được kích hoạt!",
            )
        except Exception:
            pass

        try:
            context.bot.send_message(
                chat_id=requester_id,
                text=(
                    f"✅ Yêu cầu kết nối với nhóm <b>{html.escape(chat_title)}</b> đã được phê duyệt!\n"
                    f"Sử dụng <code>/helpconnect</code> để xem các lệnh hỗ trợ từ xa."
                ),
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

    elif reject_match:
        target_chat_id = int(reject_match.group(1))
        requester_id = int(reject_match.group(2))

        with _PENDING_CONN_LOCK:
            req = PENDING_CONN_REQUESTS.pop(target_chat_id, None)

        _cancel_timeout_job(context, target_chat_id)
        sql.set_chat_connection_approved(target_chat_id, False)

        chat_title = req.get("chat_title", str(target_chat_id)) if req else str(target_chat_id)

        done_text = (
            f"❌ <b>ĐÃ TỪ CHỐI KẾT NỐI & RỜI NHÓM</b>\n"
            f"• Nhóm: <b>{html.escape(chat_title)}</b> (<code>{target_chat_id}</code>)\n"
            f"• Người yêu cầu: <code>{requester_id}</code>\n"
            f"• Người từ chối: {actor_name} (<code>{user.id}</code>)"
        )

        query.answer("Đã từ chối và rời khỏi nhóm!")
        query.message.edit_text(done_text, parse_mode=ParseMode.HTML)

        if req:
            _update_all_owner_messages(
                context.bot,
                req.get("owner_msgs", {}),
                done_text,
                skip_owner_id=user.id,
            )

        try:
            context.bot.send_message(
                chat_id=requester_id,
                text=(
                    f"❌ Yêu cầu kết nối với nhóm <b>{html.escape(chat_title)}</b> đã bị từ chối. "
                    f"Bot đã rời khỏi nhóm đó."
                ),
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

        try:
            context.bot.leave_chat(target_chat_id)
        except Exception as exc:
            LOGGER.warning(f"Không thể rời nhóm {target_chat_id} sau khi từ chối connect: {exc}")


def connect_button(update, context):
    query = update.callback_query
    user = update.effective_user

    connect_match = re.match(r"connect\((.+?)\)", query.data)
    disconnect_match = query.data == "connect_disconnect"
    clear_match = query.data == "connect_clear"
    connect_close = query.data == "connect_close"

    if connect_match:
        target_chat = int(connect_match.group(1))
        owner_flag = bool(user and is_bot_owner(user.id))
        try:
            getstatusadmin = context.bot.get_chat_member(target_chat, query.from_user.id)
            isadmin = getstatusadmin.status in ("administrator", "creator")
            ismember = getstatusadmin.status in ("member",)
        except Exception as exc:
            LOGGER.warning(f"[Connect] get_chat_member lỗi trong connect_button ({target_chat}): {exc}")
            isadmin = False
            ismember = False

        isallow = sql.allow_connect_to_chat(target_chat)

        if isadmin or (isallow and ismember) or (user.id in DRAGONS) or owner_flag:
            conn_chat = dispatcher.bot.getChat(target_chat)
            chat_name = conn_chat.title or str(target_chat)
            safe_chat_name = html.escape(chat_name)

            if owner_flag and not sql.is_chat_connection_approved(target_chat):
                sql.set_chat_connection_approved(target_chat, True)

            if not sql.is_chat_connection_approved(target_chat):
                query.answer("Đang gửi yêu cầu phê duyệt tới chủ sở hữu bot...")
                _request_owner_approval(
                    context,
                    query.from_user,
                    target_chat,
                    chat_name,
                    query.message,
                )
                return

            connection_status = _complete_user_connection(
                context.bot, query.from_user.id, target_chat, chat_name
            )
            if connection_status:
                query.message.edit_text(
                    f"✅ Đã kết nối thành công với <b>{safe_chat_name}</b>.\n"
                    f"Sử dụng <code>/helpconnect</code> để xem các lệnh hỗ trợ từ xa.",
                    parse_mode=ParseMode.HTML,
                )
            else:
                query.message.edit_text("❌ Kết nối thất bại!")
        else:
            context.bot.answer_callback_query(
                query.id, "Nhóm này không cho phép kết nối từ xa!", show_alert=True
            )
    elif disconnect_match:
        disconnection_status = sql.disconnect(query.from_user.id)
        if disconnection_status:
            sql.disconnected_chat = query.message.edit_text("Đã ngắt kết nối khỏi nhóm!")
        else:
            context.bot.answer_callback_query(
                query.id, "Bạn hiện chưa kết nối với nhóm nào!", show_alert=True
            )
    elif clear_match:
        sql.clear_history_conn(query.from_user.id)
        query.message.edit_text("Đã xóa toàn bộ lịch sử kết nối!")
    elif connect_close:
        query.message.edit_text("Đã đóng.\nĐể mở lại, hãy gõ /connect")
    else:
        connect_chat(update, context)


__mod_name__ = "Connect"

__help__ = """
Khi thêm bot vào nhóm mới, Quản trị viên hoặc Chủ nhóm bắt buộc phải dùng lệnh `/connect` và chờ chủ sở hữu bot phê duyệt thì các chức năng của bot mới hoạt động.

 ❍ /connect*:* Kết nối và kích hoạt bot cho nhóm (gõ `/connect` trong nhóm hoặc `/connect <ID nhóm>` trong chat riêng).
 ❍ /connection*:* Xem nhóm hiện đang kết nối.
 ❍ /disconnect*:* Ngắt kết nối khỏi nhóm hiện tại.
 ❍ /helpconnect*:* Xem danh sách các lệnh hỗ trợ điều khiển từ xa.

*Chỉ dành cho Chủ sở hữu Bot (Owner / Co-Owner):*
 ❍ /allowconnect <yes/no>*:* Cho phép hoặc cấm thành viên thường kết nối từ xa với nhóm.
"""

# Lớp chặn ở group=-100 (bắt buộc chạy đồng bộ để DispatcherHandlerStop có hiệu lực)
GROUP_MSG_GATEKEEPER_HANDLER = MessageHandler(
    Filters.chat_type.groups,
    _block_unapproved_group_messages,
)
GROUP_CB_GATEKEEPER_HANDLER = CallbackQueryHandler(
    _block_unapproved_group_callbacks,
)

CONNECT_CHAT_HANDLER = CommandHandler(
    "connect", connect_chat, pass_args=True, run_async=True
)
CONNECTION_CHAT_HANDLER = CommandHandler("connection", connection_chat, run_async=True)
DISCONNECT_CHAT_HANDLER = CommandHandler("disconnect", disconnect_chat, run_async=True)
ALLOW_CONNECTIONS_HANDLER = CommandHandler(
    "allowconnect", allow_connections, pass_args=True, run_async=True
)
HELP_CONNECT_CHAT_HANDLER = CommandHandler(
    "helpconnect", help_connect_chat, run_async=True
)
CONN_APPROVAL_BTN_HANDLER = CallbackQueryHandler(
    conn_approval_button, pattern=r"^conn_(approve|reject)\(", run_async=True
)
CONNECT_BTN_HANDLER = CallbackQueryHandler(
    connect_button, pattern=r"^connect", run_async=True
)

dispatcher.add_handler(GROUP_MSG_GATEKEEPER_HANDLER, group=-100)
dispatcher.add_handler(GROUP_CB_GATEKEEPER_HANDLER, group=-100)
dispatcher.add_handler(CONNECT_CHAT_HANDLER)
dispatcher.add_handler(CONNECTION_CHAT_HANDLER)
dispatcher.add_handler(DISCONNECT_CHAT_HANDLER)
dispatcher.add_handler(ALLOW_CONNECTIONS_HANDLER)
dispatcher.add_handler(HELP_CONNECT_CHAT_HANDLER)
dispatcher.add_handler(CONN_APPROVAL_BTN_HANDLER)
dispatcher.add_handler(CONNECT_BTN_HANDLER)
