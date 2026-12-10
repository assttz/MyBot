import asyncio

from telethon import events
from telethon.errors import UserNotParticipantError
from telethon.tl.functions.channels import GetParticipantRequest
from telethon.tl.types import ChannelParticipantAdmin, ChannelParticipantCreator

from FallenRobot import telethn as client

spam_chats = []


@client.on(events.NewMessage(pattern="^/tagall ?(.*)"))
@client.on(events.NewMessage(pattern="^@all ?(.*)"))
async def mentionall(event):
    chat_id = event.chat_id
    if event.is_private:
        return await event.respond(
            "Lệnh này chỉ có thể sử dụng trong nhóm chat và kênh!"
        )

    is_admin = False
    try:
        partici_ = await client(GetParticipantRequest(event.chat_id, event.sender_id))
    except UserNotParticipantError:
        is_admin = False
    else:
        if isinstance(
            partici_.participant, (ChannelParticipantAdmin, ChannelParticipantCreator)
        ):
            is_admin = True
    if not is_admin:
        return await event.respond("Nạp 500k để sử dụng")

    if event.pattern_match.group(1) and event.is_reply:
        return await event.respond("Vui lòng chỉ nhập nội dung hoặc reply một tin nhắn!")
    elif event.pattern_match.group(1):
        mode = "text_on_cmd"
        msg = event.pattern_match.group(1)
    elif event.is_reply:
        mode = "text_on_reply"
        msg = await event.get_reply_message()
        if msg is None:
            return await event.respond(
                "Tôi không thể gắn thẻ thành viên cho các tin nhắn cũ được gửi trước khi tôi vào nhóm!"
            )
    else:
        return await event.respond(
            "Vui lòng reply một tin nhắn hoặc nhập nội dung để gắn thẻ tất cả thành viên!"
        )

    spam_chats.append(chat_id)
    usrnum = 0
    usrtxt = ""
    async for usr in client.iter_participants(chat_id):
        if chat_id not in spam_chats:
            break
        if usr.bot or usr.deleted:
            continue
        usrnum += 1
        usrtxt += f"[{usr.first_name}](tg://user?id={usr.id}), "
        if usrnum == 5:
            if mode == "text_on_cmd":
                txt = f"{msg}\n{usrtxt}"
                await client.send_message(chat_id, txt)
            elif mode == "text_on_reply":
                await msg.reply(usrtxt)
            await asyncio.sleep(3)
            usrnum = 0
            usrtxt = ""

    if usrtxt and chat_id in spam_chats:
        if mode == "text_on_cmd":
            txt = f"{msg}\n{usrtxt}"
            await client.send_message(chat_id, txt)
        elif mode == "text_on_reply":
            await msg.reply(usrtxt)

    try:
        spam_chats.remove(chat_id)
    except Exception:
        pass


@client.on(events.NewMessage(pattern="^/cancel$"))
async def cancel_spam(event):
    if event.chat_id not in spam_chats:
        return await event.respond("Hiện không có tiến trình gắn thẻ nào đang chạy.")
    is_admin = False
    try:
        partici_ = await client(GetParticipantRequest(event.chat_id, event.sender_id))
    except UserNotParticipantError:
        is_admin = False
    else:
        if isinstance(
            partici_.participant, (ChannelParticipantAdmin, ChannelParticipantCreator)
        ):
            is_admin = True
    if not is_admin:
        return await event.respond("Nạp 500k để sử dụng")

    try:
        spam_chats.remove(event.chat_id)
    except Exception:
        pass
    return await event.respond("Đã dừng gắn thẻ tất cả thành viên.")


__mod_name__ = "Tag All"
__help__ = """
*Chỉ dành cho Quản trị viên:*

 ❍ /tagall hoặc @all <nội dung / reply tin nhắn>*:* Gắn thẻ (tag) toàn bộ thành viên trong nhóm.
 ❍ /cancel*:* Dừng quá trình gắn thẻ đang chạy.
"""
