import time
import random
import psutil
from datetime import datetime

try:
    from ftmgram import Client, filters
    from ftmgram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
except ImportError:
    from pyrogram import Client, filters
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import SUPPORT_CHAT, PING_IMG_URL, OWNER_ID, BANNED_USERS
from MahiMusic.misc import _boot_
from MahiMusic.utils import get_readable_time
from MahiMusic.utils.database.clonedb import (
    get_owner_id_from_db,
    get_cloned_support_chat,
)
from MahiMusic.utils.database import clonebotdb


def get_random_ping_img():
    if PING_IMG_URL:
        if isinstance(PING_IMG_URL, list):
            return random.choice(PING_IMG_URL)
        return PING_IMG_URL
    return "https://telegra.ph/file/2e3d368e77c449c287430.jpg"


async def get_ping_image(bot_id: int):
    d = await clonebotdb.find_one({"bot_id": bot_id}) or {}
    return d.get("ping_image")


async def get_ping_video(bot_id: int):
    d = await clonebotdb.find_one({"bot_id": bot_id}) or {}
    return d.get("ping_video")


async def add_ping_content(bot_id, key, value):
    d = await clonebotdb.find_one({"bot_id": bot_id}) or {}
    current = d.get(key)

    if current:
        if value in current:
            return False
        final_value = f"{current}|||{value}"
    else:
        final_value = value

    await clonebotdb.update_one({"bot_id": bot_id}, {"$set": {key: final_value}}, upsert=True)
    return True


@Client.on_message(filters.command(["ping", "alive"]) & ~BANNED_USERS)
async def ping_clone(client: Client, message: Message):
    start = datetime.now()
    bot = client.me or await client.get_me()
    bot_id = bot.id

    try:
        C_BOT_SUPPORT_CHAT = await get_cloned_support_chat(bot_id)
        if C_BOT_SUPPORT_CHAT:
            C_SUPPORT_CHAT = (
                f"https://t.me/{C_BOT_SUPPORT_CHAT}"
                if "t.me" not in C_BOT_SUPPORT_CHAT
                else C_BOT_SUPPORT_CHAT
            )
        else:
            C_SUPPORT_CHAT = SUPPORT_CHAT
    except Exception:
        C_SUPPORT_CHAT = SUPPORT_CHAT

    raw_ping_video = await get_ping_video(bot_id)
    raw_ping_img = await get_ping_image(bot_id)

    ping_video = (
        random.choice(raw_ping_video.split("|||"))
        if raw_ping_video and "|||" in raw_ping_video
        else raw_ping_video
    )
    ping_img = (
        random.choice(raw_ping_img.split("|||"))
        if raw_ping_img and "|||" in raw_ping_img
        else raw_ping_img
    )

    upt = int(time.time() - _boot_)
    cpu = psutil.cpu_percent(interval=None)
    mem = psutil.virtual_memory().percent
    disk = psutil.disk_usage("/").percent
    resp = round((datetime.now() - start).total_seconds() * 1000, 2)
    uptime = get_readable_time(upt)

    stats_text = (
        f"➻ Pong: {resp}ms\n\n"
        f"{bot.mention} System Stats:\n\n"
        f"๏ Uptime: {uptime}\n"
        f"๏ Ram: {mem}%\n"
        f"๏ Cpu: {cpu}%\n"
        f"๏ Disk: {disk}%"
    )
    markup = InlineKeyboardMarkup([[InlineKeyboardButton("Support", url=C_SUPPORT_CHAT)]])

    if ping_video:
        try:
            return await message.reply_video(
                video=ping_video,
                caption=stats_text,
                reply_markup=markup,
                has_spoiler=True,
            )
        except Exception:
            pass

    if ping_img:
        try:
            return await message.reply_photo(
                photo=ping_img,
                caption=stats_text,
                reply_markup=markup,
                has_spoiler=True,
            )
        except Exception:
            pass

    try:
        return await message.reply_photo(
            photo=get_random_ping_img(),
            caption=stats_text,
            reply_markup=markup,
            has_spoiler=True,
        )
    except Exception:
        return await message.reply_text(
            text=stats_text,
            reply_markup=markup,
            disable_web_page_preview=True,
        )


@Client.on_message(filters.command(["setpingimg", "addpingimg"]) & ~BANNED_USERS)
async def set_ping_image(client: Client, message: Message):
    bot = client.me or await client.get_me()
    bot_id = bot.id

    try:
        owner_id = await get_owner_id_from_db(bot_id)
    except Exception:
        owner_id = OWNER_ID

    if message.from_user.id not in [OWNER_ID, owner_id]:
        return await message.reply_text("🚫 Only the Bot Owner can use this command.")

    if message.reply_to_message and message.reply_to_message.photo:
        file_id = message.reply_to_message.photo.file_id
        await add_ping_content(bot_id, "ping_image", file_id)
        return await message.reply_text("✅ Photo added to Random Ping List!")

    if len(message.command) == 2:
        url = message.command[1].strip()
        await add_ping_content(bot_id, "ping_image", url)
        return await message.reply_text("✅ Image URL added to Random Ping List!")

    return await message.reply_text("❗ Reply to a photo or use /addpingimg [URL]")


@Client.on_message(filters.command(["delpingimg", "resetpingimg"]) & ~BANNED_USERS)
async def del_ping_image(client: Client, message: Message):
    bot = client.me or await client.get_me()
    bot_id = bot.id

    try:
        owner_id = await get_owner_id_from_db(bot_id)
    except Exception:
        owner_id = OWNER_ID

    if message.from_user.id not in [OWNER_ID, owner_id]:
        return await message.reply_text("🚫 Only the Bot Owner can use this command.")

    await clonebotdb.update_one({"bot_id": bot_id}, {"$unset": {"ping_image": ""}})
    return await message.reply_text("🗑 All custom ping images removed! (Reset to Default)")


@Client.on_message(filters.command(["setpingvideo", "addpingvideo"]) & ~BANNED_USERS)
async def set_ping_video(client: Client, message: Message):
    bot = client.me or await client.get_me()
    bot_id = bot.id

    try:
        owner_id = await get_owner_id_from_db(bot_id)
    except Exception:
        owner_id = OWNER_ID

    if message.from_user.id not in [OWNER_ID, owner_id]:
        return await message.reply_text("🚫 Only the Bot Owner can use this command.")

    if message.reply_to_message and message.reply_to_message.video:
        file_id = message.reply_to_message.video.file_id
        await add_ping_content(bot_id, "ping_video", file_id)
        return await message.reply_text("✅ Video added to Random Ping List!")

    if message.reply_to_message and message.reply_to_message.animation:
        file_id = message.reply_to_message.animation.file_id
        await add_ping_content(bot_id, "ping_video", file_id)
        return await message.reply_text("✅ GIF added to Random Ping List!")

    if len(message.command) == 2:
        url = message.command[1].strip()
        await add_ping_content(bot_id, "ping_video", url)
        return await message.reply_text("✅ Video URL added to Random Ping List!")

    return await message.reply_text("❗ Reply to a video/GIF or use /addpingvideo [URL]")


@Client.on_message(filters.command(["delpingvideo", "resetpingvideo"]) & ~BANNED_USERS)
async def del_ping_video(client: Client, message: Message):
    bot = client.me or await client.get_me()
    bot_id = bot.id

    try:
        owner_id = await get_owner_id_from_db(bot_id)
    except Exception:
        owner_id = OWNER_ID

    if message.from_user.id not in [OWNER_ID, owner_id]:
        return await message.reply_text("🚫 Only the Bot Owner can use this command.")

    await clonebotdb.update_one({"bot_id": bot_id}, {"$unset": {"ping_video": ""}})
    return await message.reply_text("🗑 All custom ping videos removed! (Reset to Default)")
