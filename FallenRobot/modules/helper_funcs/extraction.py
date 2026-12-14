from typing import List, Optional, Tuple

from telegram import Message, MessageEntity
from telegram.error import BadRequest

from FallenRobot import LOGGER
from FallenRobot.modules.users import get_user_id


def id_from_reply(message: Message) -> Tuple[Optional[int], Optional[str]]:
    prev_message = message.reply_to_message
    if not prev_message:
        return None, None
    if prev_message.from_user:
        user_id = prev_message.from_user.id
    elif prev_message.sender_chat:
        user_id = prev_message.sender_chat.id
    else:
        return None, None

    raw_text = message.text or message.caption or ""
    res = raw_text.split(None, 1)
    if len(res) < 2:
        return user_id, ""
    return user_id, res[1]


def extract_user(message: Message, args: List[str]) -> Optional[int]:
    return extract_user_and_text(message, args)[0]


def extract_user_and_text(
    message: Message, args: List[str]
) -> Tuple[Optional[int], Optional[str]]:
    prev_message = message.reply_to_message
    raw_text = message.text or message.caption or ""
    split_text = raw_text.split(None, 1)

    if len(split_text) < 2:
        return id_from_reply(message)

    text_to_parse = split_text[1]
    text = ""
    user_id = None

    entities = list(message.parse_entities([MessageEntity.TEXT_MENTION]))
    ent = entities[0] if entities else None
    if entities and ent and ent.offset == len(raw_text) - len(text_to_parse):
        user_id = ent.user.id
        text = raw_text[ent.offset + ent.length :].strip()

    elif len(args) >= 1 and args[0].startswith("@"):
        user = args[0]
        user_id = get_user_id(user)
        if not user_id:
            message.reply_text(
                "Tôi chưa có dữ liệu về @username này. Hãy reply trực tiếp tin nhắn của họ hoặc dùng ID số Telegram."
            )
            return None, None

        res = raw_text.split(None, 2)
        if len(res) >= 3:
            text = res[2]

    elif len(args) >= 1 and args[0].lstrip("-").isdigit():
        user_id = int(args[0])
        res = raw_text.split(None, 2)
        if len(res) >= 3:
            text = res[2]

    elif prev_message:
        user_id, text = id_from_reply(message)

    else:
        return None, None

    if user_id is None:
        return None, None

    try:
        message.bot.get_chat(user_id)
    except BadRequest as excp:
        if excp.message in ("User_id_invalid", "Chat not found"):
            message.reply_text(
                "Không tìm thấy người dùng này hoặc tôi chưa từng tương tác với họ."
            )
        else:
            LOGGER.exception("Exception %s on user %s", excp.message, user_id)
        return None, None

    return user_id, text


def extract_text(message: Message) -> str:
    return (
        message.text
        or message.caption
        or (message.sticker.emoji if message.sticker else "")
        or ""
    )


def extract_unt_fedban(
    message: Message, args: List[str]
) -> Tuple[Optional[int], Optional[str]]:
    return extract_user_and_text(message, args)


def extract_user_fban(message: Message, args: List[str]) -> Optional[int]:
    return extract_unt_fedban(message, args)[0]
