import asyncio
import glob
import logging
import os
import random
import re
from pathlib import Path
from typing import Union

import yt_dlp
from ftmgram.enums import MessageEntityType
from ftmgram.types import Message

try:
    from py_yt import Playlist, VideosSearch
except ImportError:
    from youtubesearchpython.__future__ import Playlist, VideosSearch

# ----------------- CONFIGURATION -----------------
DOWNLOAD_DIR = "downloads"
LOGGER = logging.getLogger("MahiMusic")


def time_to_seconds(time_str) -> int:
    if not time_str or str(time_str).upper() == "LIVE":
        return 0
    try:
        return sum(int(x) * (60**i) for i, x in enumerate(reversed(str(time_str).strip().split(":"))))
    except Exception:
        return 0


def get_safe_filename(title: str, default_id: str) -> str:
    if not title:
        return default_id
    return re.sub(r'[\\/*?:"<>|]', "", title).strip() or default_id


def extract_video_id(link: str) -> str:
    if not link:
        return ""
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})", link)
    if m:
        return m.group(1)
    if "youtu.be/" in link:
        return link.split("youtu.be/")[1].split("?")[0]
    if "v=" in link:
        return link.split("v=")[1].split("&")[0]
    return link


async def _async_run(func, *args, **kwargs):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, lambda: func(*args, **kwargs))


def _find_cookie_file() -> str | None:
    for folder in (Path("MahiMusic/assets"), Path("cookies")):
        if folder.is_dir():
            txts = [p for p in folder.iterdir() if p.is_file() and p.suffix == ".txt"]
            if txts:
                return str(random.choice(txts))
    if Path("cookies.txt").is_file():
        return "cookies.txt"
    return None


def _base_ydl_opts(player_clients: list[str] | None = None, use_cookies: bool = False) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "geo_bypass": True,
        "nocheckcertificate": True,
        "source_address": "0.0.0.0",
        "socket_timeout": 15,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "js_runtimes": {"deno": {}, "node": {}},
    }
    if use_cookies:
        cf = _find_cookie_file()
        if cf:
            opts["cookiefile"] = cf
    if player_clients:
        opts["extractor_args"] = {"youtube": {"player_client": player_clients}}
    return opts


def _find_downloaded_file(base: str, prepared_path: str | None = None) -> str | None:
    if prepared_path and os.path.exists(prepared_path) and os.path.getsize(prepared_path) > 30000:
        return prepared_path
    for p in glob.glob(f"{base}.*"):
        if p.endswith((".part", ".ytdl", ".temp")):
            continue
        if os.path.isfile(p) and os.path.getsize(p) > 30000:
            return p
    return None


# ----------------- NO-API DOWNLOADERS (yt-dlp + TG Channel Cache) -----------------
def _ytdlp_sync_download(video_id: str, download_type: str) -> tuple[str | None, str | None]:
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    tag = "a" if download_type == "audio" else "v"
    base = os.path.join(DOWNLOAD_DIR, f"yt_{tag}_{video_id}")

    existing = _find_downloaded_file(base)
    if existing:
        return existing, None

    if download_type == "audio":
        fmt = "bestaudio[ext=m4a]/bestaudio[acodec=opus]/bestaudio/best"
    else:
        fmt = (
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
            "best[height<=720][ext=mp4]/best[height<=720]/best"
        )
    target_url = f"https://www.youtube.com/watch?v={video_id}"

    has_cookie = bool(_find_cookie_file())
    strategies: list[tuple[list[str] | None, bool]] = []
    if has_cookie:
        strategies.append((["web", "mweb"], True))
        strategies.append((None, True))
    strategies.extend([
        (["android_vr", "tv_embedded"], False),
        (["android", "ios"], False),
        (["mweb", "web_safari"], False),
        (None, False),
    ])

    for clients, use_cookies in strategies:
        opts = {
            **_base_ydl_opts(clients, use_cookies=use_cookies),
            "format": fmt,
            "outtmpl": base + ".%(ext)s",
        }
        if download_type == "video":
            opts["merge_output_format"] = "mp4"
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target_url, download=True)
                prepared = ydl.prepare_filename(info) if info else None
                real_title = (info or {}).get("title")
            path = _find_downloaded_file(base, prepared)
            if path:
                return path, real_title
        except Exception as e:
            LOGGER.warning(
                f"yt-dlp attempt (clients={clients or 'default'}, cookies={use_cookies}) failed for {video_id}: {e}"
            )
    return None, None


async def ytdlp_download(video_id: str, download_type: str, title: str = None) -> str | None:
    from MahiMusic.utils.tg_cache import get_cached_file, save_to_cache_bg

    try:
        cached = await get_cached_file(video_id, download_type)
        if cached:
            return cached
    except Exception as e:
        LOGGER.warning(f"Cache lookup skipped for {video_id}: {e}")

    try:
        path, real_title = await _async_run(_ytdlp_sync_download, video_id, download_type)
        if path:
            song_title = title or real_title or video_id
            LOGGER.info(f"SUCCESS: Downloaded '{song_title}' via yt-dlp!")
            save_to_cache_bg(video_id, download_type, path, song_title)
        return path
    except Exception as e:
        LOGGER.warning(f"yt-dlp Download Error for '{title or video_id}': {e}")
        return None


async def download_song(link: str, title: str = None) -> str | None:
    video_id = extract_video_id(link)
    if not video_id or len(video_id) < 3:
        return None
    return await ytdlp_download(video_id, "audio", title)


async def download_video(link: str, title: str = None) -> str | None:
    video_id = extract_video_id(link)
    if not video_id or len(video_id) < 3:
        return None
    return await ytdlp_download(video_id, "video", title)


class YouTubeAPI:
    def __init__(self):
        self.base = "https://www.youtube.com/watch?v="
        self.regex = r"(?:youtube\.com|youtu\.be)"
        self.status = "https://www.youtube.com/oembed?url="
        self.listbase = "https://youtube.com/playlist?list="
        self.reg = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

    async def exists(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        return bool(re.search(self.regex, link))

    async def url(self, message_1: Message) -> Union[str, None]:
        messages = [message_1]
        if message_1.reply_to_message:
            messages.append(message_1.reply_to_message)
        for message in messages:
            if message.entities:
                for entity in message.entities:
                    if entity.type == MessageEntityType.URL:
                        text = message.text or message.caption
                        return text[entity.offset : entity.offset + entity.length]
            elif message.caption_entities:
                for entity in message.caption_entities:
                    if entity.type == MessageEntityType.TEXT_LINK:
                        return entity.url
        return None

    async def details(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]

        try:
            results = VideosSearch(link, limit=1)
            response = await results.next()
            if response and response.get("result"):
                result = response["result"][0]
                title = result["title"]
                duration_min = result["duration"]
                thumbnail = result["thumbnails"][0]["url"].split("?")[0]
                vidid = result["id"]
                duration_sec = time_to_seconds(duration_min)
                return title, duration_min, duration_sec, thumbnail, vidid
        except Exception:
            pass

        try:
            ydl_opts = {**_base_ydl_opts(["android_vr", "web"]), "extract_flat": True}
            ydl = yt_dlp.YoutubeDL(ydl_opts)
            search_query = link if ("youtube.com" in link or "youtu.be" in link) else f"ytsearch1:{link}"
            r = await _async_run(ydl.extract_info, search_query, download=False)
            entry = (r.get("entries") or [None])[0] if r and "entries" in r else r
            if entry and entry.get("id"):
                title = entry.get("title")
                vidid = entry.get("id")
                dur_sec = int(entry.get("duration") or 0)
                m, s = divmod(dur_sec, 60)
                h, m = divmod(m, 60)
                duration_min = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
                thumbnail = f"https://img.youtube.com/vi/{vidid}/hqdefault.jpg"
                return title, duration_min, dur_sec, thumbnail, vidid
        except Exception as e:
            LOGGER.error(f"yt-dlp search fallback failed in details: {e}")
        return None, None, None, None, None
    async def title(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]
        try:
            results = VideosSearch(link, limit=1)
            for result in (await results.next())["result"]:
                return result["title"]
        except Exception:
            return "Unknown Title"

    async def duration(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]
        try:
            results = VideosSearch(link, limit=1)
            for result in (await results.next())["result"]:
                return result["duration"]
        except Exception:
            return "0:00"

    async def thumbnail(self, link: str, videoid: Union[bool, str] = None):
        vid_id_str = link if videoid else extract_video_id(link)
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]
        try:
            results = VideosSearch(link, limit=1)
            for result in (await results.next())["result"]:
                return result["thumbnails"][0]["url"].split("?")[0]
        except Exception:
            if vid_id_str and len(vid_id_str) > 5:
                return f"https://img.youtube.com/vi/{vid_id_str}/hqdefault.jpg"
            return "https://telegra.ph/file/2e3d368e77c449c287430.jpg"

    async def video(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]
        try:
            downloaded_file = await download_video(link)
            if downloaded_file:
                return 1, downloaded_file
            return 0, "Video download failed"
        except Exception as e:
            return 0, f"Video download error: {e}"

    async def playlist(self, link, limit, user_id, videoid: Union[bool, str] = None):
        if videoid:
            link = self.listbase + link
        if "&" in link:
            link = link.split("&")[0]
        try:
            plist = await Playlist.get(link)
            videos = (plist or {}).get("videos") or []
            ids = [data["id"] for data in videos[:limit] if data and data.get("id")]
            if ids:
                return ids
        except Exception:
            pass

        try:
            opts = {**_base_ydl_opts(), "noplaylist": False, "extract_flat": True, "playlistend": limit}
            r = await _async_run(yt_dlp.YoutubeDL(opts).extract_info, link, download=False)
            return [e["id"] for e in (r or {}).get("entries", [])[:limit] if e and e.get("id")]
        except Exception:
            return []

    async def track(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]

        try:
            results = VideosSearch(link, limit=1)
            response = await results.next()
            if response and response.get("result"):
                result = response["result"][0]
                return {
                    "title": result["title"],
                    "link": result["link"],
                    "vidid": result["id"],
                    "duration_min": result["duration"],
                    "thumb": result["thumbnails"][0]["url"].split("?")[0],
                }, result["id"]
        except Exception:
            pass

        try:
            ydl_opts = {**_base_ydl_opts(["android_vr", "web"]), "extract_flat": True}
            ydl = yt_dlp.YoutubeDL(ydl_opts)
            search_query = link if ("youtube.com" in link or "youtu.be" in link) else f"ytsearch1:{link}"
            r = await _async_run(ydl.extract_info, search_query, download=False)
            entry = (r.get("entries") or [None])[0] if r and "entries" in r else r
            if entry and entry.get("id"):
                vidid = entry.get("id")
                dur_sec = int(entry.get("duration") or 0)
                m, s = divmod(dur_sec, 60)
                h, m = divmod(m, 60)
                return {
                    "title": entry.get("title"),
                    "link": f"https://www.youtube.com/watch?v={vidid}",
                    "vidid": vidid,
                    "duration_min": f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}",
                    "thumb": f"https://img.youtube.com/vi/{vidid}/hqdefault.jpg",
                }, vidid
        except Exception as e:
            LOGGER.error(f"yt-dlp search fallback failed in track: {e}")

        return None, None

    async def formats(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]

        ydl = yt_dlp.YoutubeDL(_base_ydl_opts(["android_vr", "web"]))
        formats_available = []
        try:
            r = await _async_run(ydl.extract_info, link, download=False)
            for fmt in (r or {}).get("formats", []):
                if "dash" not in str(fmt.get("format", "")).lower():
                    formats_available.append({
                        "format": fmt.get("format"),
                        "filesize": fmt.get("filesize"),
                        "format_id": fmt.get("format_id"),
                        "ext": fmt.get("ext"),
                        "format_note": fmt.get("format_note"),
                        "yturl": link,
                    })
        except Exception:
            pass
        return formats_available, link

    async def slider(self, link: str, query_type: int, videoid: Union[bool, str] = None):
        raw_vid_str = link if videoid else extract_video_id(link)
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]

        try:
            a = VideosSearch(link, limit=10)
            result = (await a.next()).get("result")
            return (
                result[query_type]["title"],
                result[query_type]["duration"],
                result[query_type]["thumbnails"][0]["url"].split("?")[0],
                result[query_type]["id"],
            )
        except Exception:
            fallback_thumb = (
                f"https://img.youtube.com/vi/{raw_vid_str}/hqdefault.jpg"
                if raw_vid_str and len(raw_vid_str) > 5
                else "https://telegra.ph/file/2e3d368e77c449c287430.jpg"
            )
            return "Unknown Title", "0:00", fallback_thumb, "None"

    async def download(
        self,
        link: str,
        mystic,
        video: Union[bool, str] = None,
        videoid: Union[bool, str] = None,
        songaudio: Union[bool, str] = None,
        songvideo: Union[bool, str] = None,
        format_id: Union[bool, str] = None,
        title: Union[bool, str] = None,
    ):
        if videoid:
            link = self.base + link
        try:
            file_title = title if isinstance(title, str) else None
            is_video = bool(video or songvideo)
            downloaded_file = (
                await download_video(link, title=file_title)
                if is_video
                else await download_song(link, title=file_title)
            )
            if downloaded_file:
                return downloaded_file, True
            return None, False
        except Exception as e:
            LOGGER.error(f"Error in YouTubeAPI.download: {e}")
            return None, False

    async def autoplay(self, last_vidid: str, title: str, max_duration: int = None):
        try:
            search_query = f"{title} official audio"
            valid_choices = []

            try:
                search = VideosSearch(search_query, limit=15)
                result = await search.next()
                for res in (result or {}).get("result") or []:
                    vidid = str(res.get("id") or "")
                    if not vidid or vidid == "None" or vidid == last_vidid:
                        continue
                    dur_str = str(res.get("duration", "0:00"))
                    dur_sec = time_to_seconds(dur_str)
                    if dur_sec < 30 or (max_duration and dur_sec > max_duration):
                        continue
                    valid_choices.append({
                        "vidid": vidid,
                        "title": str(res.get("title", "Unknown Title")).title(),
                        "duration_min": dur_str,
                        "duration_sec": dur_sec,
                    })
            except Exception:
                pass

            if not valid_choices:
                ydl_opts = {**_base_ydl_opts(["android_vr", "web"]), "extract_flat": True}
                r = await _async_run(
                    yt_dlp.YoutubeDL(ydl_opts).extract_info,
                    f"ytsearch10:{search_query}",
                    download=False,
                )
                for entry in (r or {}).get("entries") or []:
                    vidid = entry.get("id")
                    if not vidid or vidid == last_vidid:
                        continue
                    try:
                        dur_sec = int(float(entry.get("duration") or 0))
                    except (ValueError, TypeError):
                        dur_sec = 0
                    if dur_sec < 30 or (max_duration and dur_sec > max_duration):
                        continue
                    m, s = divmod(dur_sec, 60)
                    h, m = divmod(m, 60)
                    valid_choices.append({
                        "vidid": vidid,
                        "title": str(entry.get("title", "Unknown Title")).title(),
                        "duration_min": f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}",
                        "duration_sec": dur_sec,
                    })

            return random.choice(valid_choices) if valid_choices else None
        except Exception as e:
            LOGGER.error(f"YouTube Autoplay Function Error: {e}")
            return None


YouTube = YouTubeAPI()
