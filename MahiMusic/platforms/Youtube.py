import asyncio
import glob
import logging
import os
import random
import re
from pathlib import Path
from typing import Union

import aiohttp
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

_YT_API_KEY = "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"
_YT_SEARCH_URL = f"https://www.youtube.com/youtubei/v1/search?key={_YT_API_KEY}"
_YT_NEXT_URL = f"https://www.youtube.com/youtubei/v1/next?key={_YT_API_KEY}"
_YT_CONTEXT = {"client": {"clientName": "WEB", "clientVersion": "2.20240229.01.00", "hl": "en"}}
_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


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
    if _YT_ID_RE.match(link.strip()):
        return link.strip()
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


def _base_ydl_opts(
    player_clients: list[str] | None = None,
    use_cookies: bool = False,
    force_ipv4: bool = True,
) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "geo_bypass": True,
        "nocheckcertificate": True,
        "socket_timeout": 15,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "js_runtimes": {"deno": {}, "node": {}},
    }
    if force_ipv4:
        opts["source_address"] = "0.0.0.0"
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


# ----------------- FAST INNERTUBE SEARCH (NO LIBRARY / NO COOKIES) -----------------
def _walk_video_renderers(node, out: list):
    if isinstance(node, dict):
        if "videoRenderer" in node:
            out.append(node["videoRenderer"])
            return
        for v in node.values():
            _walk_video_renderers(v, out)
    elif isinstance(node, list):
        for item in node:
            _walk_video_renderers(item, out)


async def _innertube_search(query: str, limit: int = 10) -> list[dict]:
    payload = {"context": _YT_CONTEXT, "query": query}
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(_YT_SEARCH_URL, json=payload) as resp:
            if resp.status != 200:
                return []
            data = await resp.json(content_type=None)

    renderers = []
    _walk_video_renderers(data, renderers)
    results = []
    for r in renderers:
        vid = r.get("videoId")
        if not vid:
            continue
        title_runs = (r.get("title") or {}).get("runs") or []
        title = title_runs[0].get("text") if title_runs else (r.get("title") or {}).get("simpleText")
        if not title:
            continue
        dur = (r.get("lengthText") or {}).get("simpleText") or "0:00"
        thumbs = ((r.get("thumbnail") or {}).get("thumbnails")) or []
        thumb = thumbs[-1].get("url", "").split("?")[0] if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        results.append({
            "title": title,
            "link": f"https://www.youtube.com/watch?v={vid}",
            "vidid": vid,
            "duration_min": dur,
            "thumb": thumb,
        })
        if len(results) >= limit:
            break
    return results


async def _search_tracks(query: str, limit: int = 1) -> list[dict]:
    # If a YouTube URL or raw video ID was passed, normalize query to video ID or URL
    vid = extract_video_id(query) if ("youtube.com" in query or "youtu.be" in query or _YT_ID_RE.match(query.strip())) else None
    search_q = f"https://www.youtube.com/watch?v={vid}" if vid else query

    # 1) Direct InnerTube Search (~0.3s, works even if py_yt / httpx is broken)
    try:
        res = await _innertube_search(vid or query, limit=limit)
        if res:
            if vid:
                exact = [x for x in res if x["vidid"] == vid]
                if exact:
                    return exact[:limit]
            return res[:limit]
    except Exception as e:
        LOGGER.warning(f"InnerTube search error: {e}")

    # 2) py_yt / youtube-search-python
    try:
        response = await VideosSearch(search_q, limit=limit).next()
        raw = (response or {}).get("result") or []
        out = []
        for r in raw:
            out.append({
                "title": r["title"],
                "link": r["link"],
                "vidid": r["id"],
                "duration_min": r.get("duration") or "0:00",
                "thumb": r["thumbnails"][0]["url"].split("?")[0] if r.get("thumbnails") else f"https://i.ytimg.com/vi/{r['id']}/hqdefault.jpg",
            })
        if out:
            return out
    except Exception:
        pass

    # 3) yt-dlp flat search fallback (no player_client override on search)
    try:
        ydl_opts = {**_base_ydl_opts(force_ipv4=False), "extract_flat": True}
        ydl = yt_dlp.YoutubeDL(ydl_opts)
        target = search_q if ("youtube.com" in search_q or "youtu.be" in search_q) else f"ytsearch{limit}:{search_q}"
        r = await _async_run(ydl.extract_info, target, download=False)
        entries = (r.get("entries") or []) if r and "entries" in r else ([r] if r else [])
        out = []
        for entry in entries:
            if not entry or not entry.get("id"):
                continue
            vidid = entry["id"]
            dur_sec = int(entry.get("duration") or 0)
            m, s = divmod(dur_sec, 60)
            h, m = divmod(m, 60)
            out.append({
                "title": entry.get("title") or vidid,
                "link": f"https://www.youtube.com/watch?v={vidid}",
                "vidid": vidid,
                "duration_min": f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}",
                "thumb": f"https://img.youtube.com/vi/{vidid}/hqdefault.jpg",
            })
        if out:
            return out
    except Exception as e:
        LOGGER.error(f"yt-dlp search fallback failed: {e}")

    return []


# ----------------- NO-API DOWNLOADERS (yt-dlp + TG Channel Cache) -----------------
def _ytdlp_sync_download(
    video_id: str, download_type: str, fallback_title: str | None = None
) -> tuple[str | None, str | None]:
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
    strategies: list[tuple[list[str] | None, bool, bool]] = []
    if has_cookie:
        strategies.append((["web", "mweb"], True, True))
        strategies.append((None, True, True))
    strategies.extend([
        (["android_vr", "tv_embedded"], False, True),
        (["android", "ios"], False, True),
        (["mweb", "web_safari"], False, True),
        (None, False, True),
        (None, False, False),
    ])

    for clients, use_cookies, force_ipv4 in strategies:
        opts = {
            **_base_ydl_opts(clients, use_cookies=use_cookies, force_ipv4=force_ipv4),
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
                f"yt-dlp attempt (clients={clients or 'default'}, cookies={use_cookies}, ipv4={force_ipv4}) failed for {video_id}: {e}"
            )
    if download_type == "audio" and fallback_title:
        try:
            sc_opts = {
                **_base_ydl_opts(force_ipv4=False),
                "format": "bestaudio/best",
                "outtmpl": base + ".%(ext)s",
            }
            with yt_dlp.YoutubeDL(sc_opts) as ydl:
                info = ydl.extract_info(f"scsearch1:{fallback_title}", download=True)
                entries = (info or {}).get("entries") or []
                first = entries[0] if entries else info
                prepared = ydl.prepare_filename(first) if first else None
                real_title = (first or {}).get("title") or fallback_title
            path = _find_downloaded_file(base, prepared)
            if path:
                LOGGER.info(f"SoundCloud fallback succeeded for '{fallback_title}'")
                return path, real_title
        except Exception as e:
            LOGGER.warning(f"SoundCloud fallback failed for '{fallback_title}': {e}")

    return None, None


async def ytdlp_download(video_id: str, download_type: str, title: str = None) -> str | None:
    from MahiMusic.utils.tg_cache import get_cached_file, save_to_cache_bg

    try:
        cached = await get_cached_file(video_id, download_type)
        if cached:
            return cached
    except Exception as e:
        LOGGER.warning(f"Cache lookup skipped for {video_id}: {e}")

    fallback_title = title
    if not fallback_title and download_type == "audio":
        try:
            tracks = await _search_tracks(video_id, limit=1)
            if tracks:
                fallback_title = tracks[0].get("title")
        except Exception:
            pass

    try:
        path, real_title = await _async_run(_ytdlp_sync_download, video_id, download_type, fallback_title)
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

        tracks = await _search_tracks(link, limit=1)
        if tracks:
            t = tracks[0]
            return t["title"], t["duration_min"], time_to_seconds(t["duration_min"]), t["thumb"], t["vidid"]
        return None, None, None, None, None

    async def title(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]
        tracks = await _search_tracks(link, limit=1)
        return tracks[0]["title"] if tracks else "Unknown Title"

    async def duration(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]
        tracks = await _search_tracks(link, limit=1)
        return tracks[0]["duration_min"] if tracks else "0:00"

    async def thumbnail(self, link: str, videoid: Union[bool, str] = None):
        vid_id_str = link if videoid else extract_video_id(link)
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]
        tracks = await _search_tracks(link, limit=1)
        if tracks:
            return tracks[0]["thumb"]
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
            opts = {**_base_ydl_opts(force_ipv4=False), "noplaylist": False, "extract_flat": True, "playlistend": limit}
            r = await _async_run(yt_dlp.YoutubeDL(opts).extract_info, link, download=False)
            return [e["id"] for e in (r or {}).get("entries", [])[:limit] if e and e.get("id")]
        except Exception:
            return []

    async def track(self, link: str, videoid: Union[bool, str] = None):
        if videoid:
            link = self.base + link
        if "&" in link:
            link = link.split("&")[0]

        tracks = await _search_tracks(link, limit=1)
        if tracks:
            t = tracks[0]
            return t, t["vidid"]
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

        tracks = await _search_tracks(link, limit=10)
        if tracks and 0 <= query_type < len(tracks):
            t = tracks[query_type]
            return t["title"], t["duration_min"], t["thumb"], t["vidid"]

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
            tracks = await _search_tracks(search_query, limit=15)
            valid_choices = []
            for t in tracks:
                vidid = str(t.get("vidid") or "")
                if not vidid or vidid == "None" or vidid == last_vidid:
                    continue
                dur_str = str(t.get("duration_min") or "0:00")
                dur_sec = time_to_seconds(dur_str)
                if dur_sec < 30 or (max_duration and dur_sec > max_duration):
                    continue
                valid_choices.append({
                    "vidid": vidid,
                    "title": str(t.get("title", "Unknown Title")).title(),
                    "duration_min": dur_str,
                    "duration_sec": dur_sec,
                })
            return random.choice(valid_choices) if valid_choices else None
        except Exception as e:
            LOGGER.error(f"YouTube Autoplay Function Error: {e}")
            return None


YouTube = YouTubeAPI()
