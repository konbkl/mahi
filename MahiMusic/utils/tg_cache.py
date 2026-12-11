"""
tg_cache.py — Telegram Channel + MongoDB Song Cache (Main Bot + Clone Bots)
1. First play: yt-dlp downloads -> VC starts immediately -> uploads to CACHE_CHANNEL_ID in background -> saved in MongoDB.
2. Next play (Main or Clone): Skips yt-dlp -> fetches from CACHE_CHANNEL_ID in ~0.2-0.5s.
"""

import asyncio
import logging
import os
from pathlib import Path
from typing import Optional

import config

LOGGER = logging.getLogger("MahiMusic")
DOWNLOAD_DIR = "downloads"

_uploading: set[str] = set()


def _cache_channel_id() -> int:
    try:
        return int(getattr(config, "CACHE_CHANNEL_ID", 0) or os.environ.get("CACHE_CHANNEL_ID", 0) or 0)
    except Exception:
        return 0


def _get_col():
    try:
        from MahiMusic.core.mongo import mongodb
        return mongodb.yt_cache
    except Exception as e:
        LOGGER.warning(f"Mongo yt_cache unavailable: {e}")
        return None


def _get_main_app():
    from MahiMusic import app
    return app


def _cache_key(video_id: str, kind: str) -> str:
    tag = "v" if kind == "video" else "a"
    return f"{tag}_{video_id}"


async def get_cached_file(video_id: str, kind: str = "audio") -> Optional[str]:
    """Local disk ya Telegram Cache Channel se file laata hai (~0.2-0.5s)."""
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    tag = "v" if kind == "video" else "a"
    base = os.path.join(DOWNLOAD_DIR, f"yt_{tag}_{video_id}")

    for ext in ("mp3", "m4a", "opus", "webm", "mp4", "mkv"):
        p = f"{base}.{ext}"
        if os.path.exists(p) and os.path.getsize(p) > 50000:
            return p

    channel_id = _cache_channel_id()
    if not channel_id:
        return None

    col = _get_col()
    if col is None:
        return None

    key = _cache_key(video_id, kind)
    try:
        doc = await col.find_one({"_id": key})
    except Exception as e:
        LOGGER.warning(f"Mongo find_one error for {key}: {e}")
        return None

    if not doc or not doc.get("msg_id"):
        return None

    ext = doc.get("ext") or ("mp4" if kind == "video" else "m4a")
    target_path = f"{base}.{ext}"

    try:
        app = _get_main_app()
        msg = await app.get_messages(channel_id, doc["msg_id"])
        if not msg or msg.empty or not (msg.audio or msg.video or msg.document):
            await col.delete_one({"_id": key})
            return None

        downloaded = await app.download_media(msg, file_name=target_path)
        if downloaded and os.path.exists(downloaded) and os.path.getsize(downloaded) > 50000:
            LOGGER.info(f"CACHE HIT: '{video_id}' fetched from Telegram Channel!")
            return downloaded
    except Exception as e:
        LOGGER.warning(f"Telegram cache fetch failed for {key}: {e}")

    return None


async def _upload_worker(video_id: str, kind: str, file_path: str, title: str):
    key = _cache_key(video_id, kind)
    try:
        channel_id = _cache_channel_id()
        if not channel_id or not file_path or not os.path.exists(file_path):
            return

        col = _get_col()
        if col is None:
            return

        existing = await col.find_one({"_id": key})
        if existing and existing.get("msg_id"):
            return

        app = _get_main_app()
        song_title = (title or video_id).strip()
        display_title = f"{song_title} | BetaBots"
        caption = (
            f"🎵 {display_title}\n"
            f"🆔 `{video_id}` | `{kind}`\n\n"
            f"✨ Made by @NotyAlexx"
        )
        ext = Path(file_path).suffix.lstrip(".") or ("mp4" if kind == "video" else "m4a")

        if kind == "video":
            msg = await app.send_video(
                chat_id=channel_id,
                video=file_path,
                caption=caption,
                supports_streaming=True,
            )
        else:
            msg = await app.send_audio(
                chat_id=channel_id,
                audio=file_path,
                title=display_title,
                performer="BetaBots",
                caption=caption,
            )

        if msg and msg.id:
            await col.update_one(
                {"_id": key},
                {"$set": {"msg_id": msg.id, "ext": ext, "title": song_title}},
                upsert=True,
            )
            LOGGER.info(f"CACHED TO CHANNEL: '{display_title}' (msg_id={msg.id})")
    except Exception as e:
        LOGGER.warning(f"Background cache upload failed for {key}: {e}")
    finally:
        _uploading.discard(key)


def save_to_cache_bg(video_id: str, kind: str, file_path: str, title: str = ""):
    """VC start hone ke baad background me channel par upload karega."""
    if not _cache_channel_id() or not file_path:
        return
    key = _cache_key(video_id, kind)
    if key in _uploading:
        return
    _uploading.add(key)
    asyncio.create_task(_upload_worker(video_id, kind, file_path, title))
