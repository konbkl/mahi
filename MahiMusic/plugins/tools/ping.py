import asyncio
import random
from datetime import datetime

from ftmgram import filters
from ftmgram.types import Message

from MahiMusic import app
from MahiMusic.core.call import MAHIMUSIC
from MahiMusic.utils import bot_sys_stats
from MahiMusic.utils.decorators.language import language
from MahiMusic.utils.inline import supp_markup
from config import BANNED_USERS, PING_IMG_URL


@app.on_message(
    filters.command(["ping", "alive"], prefixes=["/", "!", "#"])
    & ~BANNED_USERS
)
@language
async def ping_com(client, message: Message, _):
    start = datetime.now()

    if isinstance(PING_IMG_URL, list) and PING_IMG_URL:
        response_img = random.choice(PING_IMG_URL)
    else:
        response_img = PING_IMG_URL or "https://telegra.ph/file/2e3d368e77c449c287430.jpg"

    try:
        pytgping = await asyncio.wait_for(MAHIMUSIC.ping(), timeout=2.0)
    except Exception:
        pytgping = 0.0

    try:
        UP, CPU, RAM, DISK = await bot_sys_stats()
    except Exception:
        UP, CPU, RAM, DISK = "0s", "0%", "0%", "0%"

    resp = round((datetime.now() - start).total_seconds() * 1000, 2)
    caption = _["ping_2"].format(resp, app.mention, UP, RAM, CPU, DISK, pytgping)
    markup = supp_markup(_)

    try:
        await message.reply_photo(
            photo=response_img,
            caption=caption,
            reply_markup=markup,
        )
    except Exception:
        await message.reply_text(
            text=caption,
            reply_markup=markup,
            disable_web_page_preview=True,
        )
