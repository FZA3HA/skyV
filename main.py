# -*- coding: utf-8 -*-
"""skyV — smart media downloader & converter (Tkinter + yt-dlp).

Sections
--------
1. Imports & Windows console suppression
2. Logging
3. Helpers (paths, JS runtimes, ffmpeg, media probing)
4. Music metadata (iTunes lookup + ID3 tags)
5. Spotify link resolution (metadata -> matching public source)
6. Auto-update from GitHub releases
7. Download task model
8. Desktop application (UI + queue engine)
9. Single-instance mutex + entry point
"""

# ---------------------------------------------------------------------------
# 1. Imports & Windows console suppression
# ---------------------------------------------------------------------------
import os
import sys
import gc
import queue
import logging
import shutil
import tempfile
import re
import threading
import time
import json
import ctypes
import webbrowser
import urllib.request
import urllib.parse
import subprocess
from difflib import SequenceMatcher
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import skyv_ui as sui
import skyv_theme as theme

# Must run before `import yt_dlp`: yt_dlp.utils.Popen is a subclass of
# subprocess.Popen defined at import time. Hiding console windows prevents
# flashing CMD windows for deno/ffmpeg child processes in the windowed exe.
if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
    _BasePopen = subprocess.Popen

    class _NoConsolePopen(_BasePopen):
        """Popen that never allocates a console window for child processes."""

        def __init__(self, *args, **kwargs):
            flag = subprocess.CREATE_NO_WINDOW
            if len(args) >= 14:  # creationflags passed positionally (rare)
                positional = list(args)
                positional[13] = (positional[13] or 0) | flag
                args = tuple(positional)
            else:
                kwargs["creationflags"] = (kwargs.get("creationflags") or 0) | flag
            super().__init__(*args, **kwargs)

    subprocess.Popen = _NoConsolePopen

import yt_dlp
import imageio_ffmpeg

try:
    ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
except Exception as _ffmpeg_err:  # never crash on import
    ffmpeg_path = None
    logging.warning("ffmpeg unavailable: %s", _ffmpeg_err)


# ---------------------------------------------------------------------------
# 2. Logging
# ---------------------------------------------------------------------------
_SETTINGS_FILE = "skyV_settings.json"


def _exe_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def app_data_dir():
    """Where settings/log live.

    Frozen exe: per-user data folder (%LOCALAPPDATA%\\skyV) so the desktop
    / install folder only shows the skyV icon - no loose settings/log
    files next to the exe. Any legacy settings sitting next to the exe
    are migrated there and removed. Running from source keeps the
    project folder (portable dev behaviour). SKYV_DATA_DIR overrides.
    """
    override = os.environ.get("SKYV_DATA_DIR")
    if override:
        return override
    if not getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(__file__))
    local = os.environ.get("LOCALAPPDATA", "")
    if not local:
        return _exe_dir()
    base = os.path.join(local, "skyV")
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:
        return _exe_dir()
    legacy = os.path.join(_exe_dir(), _SETTINGS_FILE)
    target = os.path.join(base, _SETTINGS_FILE)
    if os.path.isfile(legacy) and not os.path.exists(target):
        try:
            import shutil
            shutil.copy2(legacy, target)
        except Exception:
            pass
    # Clean loose files next to the exe so only its icon remains visible.
    for name in (_SETTINGS_FILE, "skyV.log"):
        if name == _SETTINGS_FILE and not os.path.exists(target):
            continue
        stale = os.path.join(_exe_dir(), name)
        if os.path.isfile(stale) and os.path.abspath(os.path.dirname(stale)) != os.path.abspath(base):
            try:
                os.remove(stale)
            except Exception:
                pass
    return base


def _setup_logging():
    candidates = []
    try:
        candidates.append(app_data_dir())
    except Exception:
        pass
    candidates.append(_exe_dir())
    candidates.append(tempfile.gettempdir())
    for folder in candidates:
        try:
            log_path = os.path.join(folder, "skyV.log")
            # encoding="utf-8" keeps Arabic log messages readable.
            logging.basicConfig(
                filename=log_path,
                level=logging.INFO,
                encoding="utf-8",
                format="%(asctime)s [%(levelname)s] %(message)s",
            )
            logging.info(
                "skyV started | Python %s | yt-dlp %s",
                sys.version.split()[0],
                getattr(yt_dlp.version, "__version__", "?"),
            )
            return log_path
        except Exception:
            continue
    return None


LOG_PATH = _setup_logging()


class YDLLogger:
    """Route yt-dlp log output into skyV.log."""

    @staticmethod
    def _noise(msg):
        return "Deprecated Feature: Support for Python version" in str(msg)

    def debug(self, msg):
        if not self._noise(msg):
            logging.debug("%s", msg)

    def info(self, msg):
        if not self._noise(msg):
            logging.info("%s", msg)

    def warning(self, msg):
        if not self._noise(msg):
            logging.warning("%s", msg)

    def error(self, msg):
        if not self._noise(msg):
            logging.error("%s", msg)


# ---------------------------------------------------------------------------
# 3. General helpers
# ---------------------------------------------------------------------------
APP_VERSION = "2.0.0"
GITHUB_REPO = "FZA3HA/skyV"
UPDATE_ASSET = "skyV.exe"
_GITHUB_API = "https://api.github.com/repos/" + GITHUB_REPO
MAX_CONCURRENT = 5
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
_SETTINGS_FILE = "skyV_settings.json"


def _deno_candidates():
    """Common install locations for JavaScript runtimes (late PATH updates)."""
    out = []
    local = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("PROGRAMFILES", "")
    pf86 = os.environ.get("PROGRAMFILES(X86)", "")
    if local:
        out.append(os.path.join(local, "Microsoft", "WinGet", "Links"))
        out.append(os.path.join(local, "Deno"))
        out.append(os.path.join(local, "Programs", "deno"))
        packages = os.path.join(local, "Microsoft", "WinGet", "Packages")
        if os.path.isdir(packages):
            try:
                for entry in sorted(os.listdir(packages)):
                    if entry.lower().startswith("deno"):
                        out.append(os.path.join(packages, entry))
            except OSError:
                pass
    if pf:
        out.append(os.path.join(pf, "deno"))
    if pf86:
        out.append(os.path.join(pf86, "deno"))
    return out


def build_js_runtimes():
    """Enable available JavaScript runtimes to solve YouTube challenges."""
    found = {}
    for name in ("deno", "node", "bun", "quickjs"):
        path = shutil.which(name)
        if not path:
            for folder in _deno_candidates():
                exe = os.path.join(folder, f"{name}.exe")
                if os.path.isfile(exe):
                    path = exe
                    break
        if path:
            found[name] = {"path": path}
    if not found:
        found["deno"] = {"path": None}
    return found


def ydl_base_opts():
    """Common yt-dlp options shared by quality probing, search and downloads."""
    opts = {
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "cachedir": False,  # never write yt-dlp caches into the user profile
        "js_runtimes": build_js_runtimes(),
        "remote_components": ["ejs:github"],
        "logger": YDLLogger(),
        "http_headers": {"User-Agent": _UA},
        "socket_timeout": 20,
    }
    if ffmpeg_path:
        opts["ffmpeg_location"] = ffmpeg_path
    return opts


def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)


_FONTS_LOADED = False


def load_bundled_fonts():
    """Register the bundled Tajawal fonts privately (no install, no C: writes)."""
    global _FONTS_LOADED
    if _FONTS_LOADED:
        return
    _FONTS_LOADED = True
    if os.name != "nt":
        return
    for name in ("Tajawal-Regular.ttf", "Tajawal-Medium.ttf",
                 "Tajawal-Bold.ttf", "Tajawal-ExtraBold.ttf"):
        path = resource_path(os.path.join("fonts", name))
        if os.path.exists(path):
            try:
                ctypes.windll.gdi32.AddFontResourceExW(path, 0x10, 0)
            except Exception:
                pass


def probe_media(path):
    """Return (has_audio, has_video, duration_seconds) using ffmpeg -i."""
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-i", path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        text = proc.stderr.decode("utf-8", "ignore")
    except Exception as exc:
        logging.warning("probe_media failed for %s: %s", path, exc)
        return True, True, None

    has_audio = "Audio:" in text
    has_video = "Video:" in text
    duration = None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+)", text)
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    return has_audio, has_video, duration


def ffmpeg_error_message(stderr_bytes):
    lines = [l.strip() for l in stderr_bytes.decode("utf-8", "ignore").splitlines() if l.strip()]
    for line in reversed(lines):
        low = line.lower()
        if "error" in low or "no such" in low or "does not" in low or "invalid" in low:
            return line
    return lines[-1] if lines else "ffmpeg failed"


def resolve_final_path(ydl, info_dict, choice):
    """Real final media path after merging/conversion."""
    requested = info_dict.get("requested_downloads") or []
    candidate = requested[0].get("filepath") if requested else None
    if candidate and os.path.exists(candidate):
        return candidate

    base = os.path.splitext(ydl.prepare_filename(info_dict))[0]
    extensions = (".mp3",) if choice == "2" else (".mp4", ".mkv", ".webm", ".m4a", ".avi", ".mov")
    for ext in extensions:
        if os.path.exists(base + ext):
            return base + ext
    return candidate or (base + (".mp3" if choice == "2" else ".mp4"))


def fmt_clock(seconds):
    try:
        seconds = max(0, int(round(float(seconds))))
    except Exception:
        return "00:00"
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_speed(bytes_per_second):
    try:
        bps = float(bytes_per_second)
    except Exception:
        return ""
    if bps <= 0:
        return ""
    if bps >= 1024 * 1024:
        return f"{bps / (1024 * 1024):.1f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.0f} KB/s"
    return f"{bps:.0f} B/s"


def shorten(text, limit):
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


# ---------------------------------------------------------------------------
# 4. Music metadata (iTunes lookup + ID3 tags)
# ---------------------------------------------------------------------------
# Words/descriptions unrelated to the song name: [Official Video] (Lyrics) ft. ...
_DESC_NOISE = re.compile(
    r"\s*[\(\[]\s*(official(\s*(music)?)?\s*(video|audio)|music\s*video"
    r"|lyric(\s*video)?|lyrics|visuali[sz]er|video\s*clip|clip|audio"
    r"|hd|hq|4k|official)\s*[\)\]]", re.IGNORECASE)

_SEARCH_NOISE = re.compile(
    r"\b(official(\s*(music)?)?\s*(video|audio)?|music\s*video|lyric(\s*video)?"
    r"|lyrics|visuali[sz]er|remaster(ed)?|video|audio|clip|ft|feat|featuring"
    r"|hd|hq|4k)\b", re.IGNORECASE)


def clean_display(s):
    """Clean title for display (keeps e.g. (Live))."""
    if not s:
        return ""
    s = str(s).strip().strip('"“”«»')
    s = _DESC_NOISE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip(" -–—\t")


def strip_noise(s):
    """Normalized comparison text: lowercase, no brackets/punctuation/noise."""
    if not s:
        return ""
    s = str(s).lower()
    s = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", s)
    s = _SEARCH_NOISE.sub(" ", s)
    s = re.sub(r"[^0-9a-z\u0600-\u06ff\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def split_artist_song(title):
    """'Luis Fonsi - Despacito' -> ('Luis Fonsi', 'Despacito'), else (None, title)."""
    t = clean_display(title)
    for sep in (" - ", " \u2013 ", " \u2014 "):
        if sep in t:
            a, _, s = t.partition(sep)
            if a.strip() and s.strip():
                return a.strip(), s.strip()
    return None, t


def search_itunes(term, limit=10, timeout=6):
    """iTunes Search API — free and open. Never raises."""
    if not term or not str(term).strip():
        return []
    try:
        query = urllib.parse.urlencode(
            {"term": str(term).strip(), "media": "music", "limit": limit})
        req = urllib.request.Request(
            "https://itunes.apple.com/search?" + query,
            headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
        return data.get("results") or []
    except Exception as e:
        logging.debug("iTunes lookup skipped: %s", e)
        return []


_ANNOT = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")


def song_core(s):
    """Song name without featured artists — cleaner matching."""
    if not s:
        return ""
    t = clean_display(s)
    t = re.sub(r"\s*[\(\[]\s*(?:ft|feat|featuring)\.?[^\)\]]*[\)\]]", " ", t, flags=re.I)
    t = re.sub(r"\s+(?:ft|feat|featuring)\.?\s+.*$", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" -–—\t")
    return t or clean_display(s)


def annotation_penalty(track, song):
    """Penalize unlisted versions (Remix / Live / Versión X)."""
    def words(text):
        found = set()
        for group in _ANNOT.findall(text or ""):
            found |= set(strip_noise(group).split())
        return found

    extra = words(track) - words(song)
    return min(0.30, 0.08 * len(extra))


def match_score(item, song, hint):
    """iTunes match score (0..1); the artist is a hard gate."""
    n_song = strip_noise(song_core(song))
    n_track = strip_noise(item.get("trackName"))
    n_hint = strip_noise(hint)
    n_artist = strip_noise(item.get("artistName"))
    if not n_song or not n_track or not n_hint:
        return 0.0

    track_score = SequenceMatcher(None, n_song, n_track).ratio()

    if n_hint in n_artist or n_artist in n_hint:
        artist_score = 1.0
    else:
        ht, ct = set(n_hint.split()), set(n_artist.split())
        artist_score = (len(ht & ct) / min(len(ht), len(ct))) if ht and ct else 0.0

    if artist_score < 0.5 or track_score < 0.5:
        return 0.0
    return (0.55 * track_score + 0.45 * artist_score
            - annotation_penalty(item.get("trackName"), song))


def itunes_best_match(song, hint, timeout=6):
    """Best confident match, or None."""
    core = song_core(song) or song
    queries = []
    if hint and core:
        queries.append(f"{hint} {core}")
        queries.append(f"{core} {hint}")
    if core:
        queries.append(core)

    best, best_score, seen = None, 0.0, set()
    for term in queries:
        if not term or term in seen:
            continue
        seen.add(term)
        for item in search_itunes(term, timeout=timeout):
            score = match_score(item, song, hint)
            if score > best_score:
                best, best_score = item, score
        if best_score >= 0.95:
            break
    return best if best_score >= 0.60 else None


def enrich_music_metadata(title, artist_hint=None):
    """Return confirmed artist/album/title/genre/year values (never guesses)."""
    split_artist, song = split_artist_song(title)
    song_disp = song or ""
    hint = (split_artist or str(artist_hint or "")).strip() or None

    meta = ({"title": song_disp, "artist": split_artist, "album_artist": split_artist}
            if (split_artist and song_disp) else {})

    if not hint or not strip_noise(song_disp):
        return {k: v for k, v in meta.items() if v}

    best = itunes_best_match(song_disp, hint)
    if not best:
        return {k: v for k, v in meta.items() if v}

    meta.update({
        "title": best.get("trackName") or meta.get("title"),
        "artist": best.get("artistName") or meta.get("artist"),
        "album": best.get("collectionName"),
        "album_artist": best.get("artistName") or meta.get("album_artist"),
        "genre": best.get("primaryGenreName"),
        "year": (best.get("releaseDate") or "")[:4] or None,
        "track_number": best.get("trackNumber") or None,
    })
    return {k: v for k, v in meta.items() if v}


def apply_mp3_tags(path, meta):
    """Write ID3 tags with mutagen (fast, keeps cover art)."""
    if not meta or not path or not str(path).lower().endswith(".mp3"):
        return False
    if not os.path.exists(path):
        return False
    try:
        from mutagen.id3 import (ID3, ID3NoHeaderError, TIT2, TPE1, TALB,
                                 TPE2, TRCK, TCON, TDRC)
    except Exception as e:
        logging.warning("mutagen unavailable, tags skipped: %s", e)
        return False

    frames = {"title": TIT2, "artist": TPE1, "album": TALB,
              "album_artist": TPE2, "track_number": TRCK,
              "genre": TCON, "year": TDRC}
    try:
        try:
            tags = ID3(path)
        except ID3NoHeaderError:
            tags = ID3()
        written = []
        for key, cls in frames.items():
            value = meta.get(key)
            if not value:
                continue
            try:
                tags.delall(cls.__name__)
                tags.add(cls(encoding=1, text=[str(value)]))
                written.append(f"{key}={value}")
            except Exception as e:
                logging.debug("tag %s failed: %s", key, e)
        if not written:
            return False
        tags.save(path)
        logging.info("metadata written: %s", "; ".join(written))
        return True
    except Exception as e:
        logging.warning("metadata write failed: %s", e)
        return False


# ---------------------------------------------------------------------------
# 5. Spotify link resolution (metadata -> matching public source)
#    Spotify streams are DRM-protected; we read public track metadata from the
#    embed page and download the same track from a public source (YouTube /
#    SoundCloud search) as MP3. No DRM is bypassed.
# ---------------------------------------------------------------------------
_SPOTIFY_RE = re.compile(
    r"https?://open\.spotify\.com/(?:intl-[a-z]{2}/)?(track|album|playlist)/([A-Za-z0-9]+)",
    re.IGNORECASE)


def spotify_target(url):
    m = _SPOTIFY_RE.search(url or "")
    return (m.group(1).lower(), m.group(2)) if m else None


def is_spotify_url(url):
    return bool(spotify_target(url))


_MUSIC_HOSTS = (
    "soundcloud.com", "bandcamp.com", "deezer.com", "music.apple.com",
    "tidal.com", "audiomack.com", "anghami.com", "boomplay.com",
)


def is_music_url(url):
    """True for links that unambiguously point at a music service."""
    if not url:
        return False
    if is_spotify_url(url):
        return True
    try:
        parsed = urllib.parse.urlparse(str(url).strip())
    except Exception:
        return False
    host = (parsed.netloc or "").strip().lower().split("@")[-1].split(":")[0]
    if not host:
        return False
    if host.startswith("music."):
        return True
    for domain in _MUSIC_HOSTS:
        if host == domain or host.endswith("." + domain):
            return True
    return False


def info_is_music(info):
    """Read yt-dlp metadata and decide whether the media is a song/music."""
    if not isinstance(info, dict):
        return False
    entries = info.get("entries")
    if entries:
        for entry in entries:
            if entry and info_is_music(entry):
                return True
    extractor = str(info.get("extractor_key") or info.get("extractor") or "").lower()
    if any(word in extractor for word in ("music", "spotify", "soundcloud", "bandcamp")):
        return True
    for key in ("webpage_url", "original_url", "url"):
        value = info.get(key)
        if isinstance(value, str) and value.startswith("http") and is_music_url(value):
            return True
    categories = info.get("categories") or info.get("category") or []
    if isinstance(categories, str):
        categories = [categories]
    for category in categories:
        if str(category).strip().lower() == "music":
            return True
    if str(info.get("genre") or "").strip().lower() == "music":
        return True
    for key in ("channel", "uploader", "artist"):
        value = info.get(key)
        if isinstance(value, str) and re.search(r"(?:^|\s)-\s*topic$", value.strip(), re.I):
            return True
    if info.get("track") and info.get("artist"):
        return True
    return False


def _fetch_spotify_embed(kind, sid, timeout=10):
    url = f"https://open.spotify.com/embed/{kind}/{sid}"
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", "ignore")
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise RuntimeError("Spotify embed data not found")
    data = json.loads(m.group(1))
    return (data.get("props", {}).get("pageProps", {}).get("state", {})
            .get("data", {}).get("entity", {}))


def spotify_tracks(url, timeout=10):
    """Return [(title, artist), ...] for a Spotify track/album/playlist link."""
    target = spotify_target(url)
    if not target:
        return []
    kind, sid = target
    entity = _fetch_spotify_embed(kind, sid, timeout)
    if kind == "track":
        title = (entity.get("name") or "").strip()
        artists = ", ".join(a.get("name") for a in (entity.get("artists") or []) if a.get("name"))
        return [(title, artists)] if title else []
    out = []
    for item in (entity.get("trackList") or []):
        title = (item.get("title") or item.get("name") or "").strip()
        artist = (item.get("subtitle") or "").strip()
        if title:
            out.append((title, artist))
    return out


# ---------------------------------------------------------------------------
# 6. Auto-update from GitHub releases
# ---------------------------------------------------------------------------
def _version_key(version):
    return tuple(int(p) for p in version.split("."))


def _asset_epoch(asset):
    """Epoch seconds of a release asset's updated_at (0 if unparsable)."""
    raw = (asset or {}).get("updated_at") or ""
    try:
        from datetime import datetime, timezone
        return int(datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ")
                   .replace(tzinfo=timezone.utc).timestamp())
    except Exception:
        return 0


def _exe_mtime():
    try:
        return int(os.path.getmtime(sys.executable))
    except Exception:
        return 0


def check_for_update():
    """Return (latest_version, asset_url, asset_epoch) if an update is
    available for the installed build, else None.

    An update is available when the release version is newer, OR when the
    release asset was uploaded after this exe was built/installed (same
    version number, replaced asset)."""
    try:
        req = urllib.request.Request(
            _GITHUB_API + "/releases/latest",
            headers={"User-Agent": "skyV-updater/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.load(resp)
    except Exception as e:
        logging.warning("update check failed: %s", e)
        return None
    tag = data.get("tag_name") or data.get("name") or ""
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", tag)
    if not m:
        return None
    latest = m.group(1)
    for asset in data.get("assets", []):
        if asset.get("name") == UPDATE_ASSET:
            epoch = _asset_epoch(asset)
            version_newer = _version_key(latest) > _version_key(APP_VERSION)
            asset_newer = bool(getattr(sys, "frozen", False)) and epoch > _exe_mtime() > 0
            if version_newer or asset_newer:
                return (latest, asset["browser_download_url"], epoch)
            return None
    return None


def install_update(asset_url, progress=None):
    """Download the update exe and swap it in (rename while running)."""
    fd, tmp_path = tempfile.mkstemp(suffix=".exe", prefix="skyV_update_")
    os.close(fd)
    try:
        req = urllib.request.Request(asset_url, headers={"User-Agent": "skyV-updater/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
            done = 0
            last_report = 0.0
            with open(tmp_path, "wb") as f:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    now = time.time()
                    if progress and (now - last_report >= 0.15 or done == total):
                        last_report = now
                        try:
                            progress(done, total)
                        except Exception:
                            pass
        if total and done != total:
            raise IOError("incomplete update download")
        if progress:
            try:
                progress(total or done, total or done)
            except Exception:
                pass
        target = sys.executable
        backup = target + ".old"
        try:
            if os.path.exists(backup):
                os.remove(backup)
        except OSError:
            pass
        os.replace(target, backup)
        try:
            shutil.copyfile(tmp_path, target)
        except Exception:
            try:
                os.replace(backup, target)
            except OSError:
                pass
            raise
        return True
    except Exception as e:
        logging.error("update install failed: %s", e)
        return False
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def cleanup_old_update():
    if getattr(sys, "frozen", False):
        backup = sys.executable + ".old"
        if os.path.exists(backup):
            try:
                os.remove(backup)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 7. Download task model
# ---------------------------------------------------------------------------
class TaskPaused(Exception):
    """Raised cooperatively when the user pauses a task."""


class TaskCancelled(Exception):
    """Raised cooperatively when the user cancels a task."""


class TaskError(Exception):
    """Error carrying a localizable kind."""

    def __init__(self, kind, message=""):
        super().__init__(message or kind)
        self.kind = kind


class DownloadTask:
    def __init__(self, tid, input_value, kind, quality, folder,
                 title="", origin="direct", spotify_meta=None):
        self.tid = tid
        self.input_value = input_value
        self.kind = kind                  # video | audio | convert
        self.quality = quality            # height digits or ""
        self.folder = folder
        self.origin = origin              # direct | spotify
        self.spotify_meta = spotify_meta  # (title, artist)
        self.title = title
        self.state = "queued"             # queued|running|paused|done|error|cancelled
        self.stage = "queued"
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self.proc = None                  # ffmpeg process for convert mode
        self.tmpdir = None
        self.output_path = None
        self.percent = 0.0
        self.speed_text = ""
        self.eta_text = ""
        self.error_kind = None
        self.error = ""
        self.elapsed_accum = 0.0
        self.wait_pos = 0
        self.last_emit = 0.0
        self.meta = None


# ---------------------------------------------------------------------------
# 8. Desktop application (UI + queue engine)
# ---------------------------------------------------------------------------
class SkyVDownloaderApp:
    def __init__(self, root):
        self.root = root
        self.root.title("skyV")
        self.root.minsize(940, 660)
        # Frameless window: native Windows title bar is removed and its
        # controls are integrated into our own header (see _setup_window_controls).
        self._is_maximized = False
        self._pre_max_geometry = None
        self._drag_start = None
        self._resize_start = None
        try:
            self.root.overrideredirect(True)
        except Exception:
            pass

        # Restore saved dark/light choice BEFORE any widget is coloured.
        _saved = self._load_settings()
        theme.set_theme(self.root, _saved.get("theme_mode") or _saved.get("theme") or "dark")
        self._theme_mode = theme.get_theme_mode()
        self._sync_self_colors()

        load_bundled_fonts()

        self.lang = "ar"
        self.mode = "video"
        self._auto_mode_active = False
        self._ui_queue = queue.Queue()
        self._fetch_job = None
        self._fetch_seq = 0
        self._fetch_url = None
        self._pending_add = None
        self._resolutions = []
        self._tasks = {}
        self._order = []
        self._task_widgets = {}
        self._next_tid = 0
        self._resume_priority = []
        self._spotify_expanding = False
        self._form_msg_key = None
        self._form_msg_color = self.MUTED
        self._form_msg_raw = None
        self._form_msg_fmt = None
        self._closing = False
        self._normal_geometry = None
        self._update_dialog = None
        self._update_bar = None
        self._update_lbl = None
        self._poll_job = None
        self._update_check_job = None
        self._upd_seen = 0
        self._upd_blocked = False
        self._upd_info = None
        saved_settings = self._load_settings()
        try:
            self._upd_seen = int(saved_settings.get("upd_seen") or 0)
        except Exception:
            self._upd_seen = 0
        if saved_settings.get("lang") in ("ar", "en"):
            self.lang = saved_settings["lang"]
        self._open_after = bool(saved_settings.get("open_after", False))
        self._build_texts()

        self._setup_styles()
        self._setup_icon()
        self._create_widgets()
        self._apply_initial_geometry()
        self._start_bg_scene()
        self._bind_events()
        self.update_ui_language()
        self._apply_theme_options()
        self._poll_job = self.root.after(40, self._poll_ui_queue)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        if getattr(sys, "frozen", False):
            self._update_check_job = self.root.after(1200, self._start_update_check)

    # ------------------------------------------------------------------
    # Localized texts
    # ------------------------------------------------------------------
    def _build_texts(self):
        self.texts = {
            "ar": {
                "subtitle": "تحميل وتحويل الوسائط — باحترافية",
                "form_title": "تحميل جديد",
                "url_label": "رابط الفيديو / الأغنية",
                "local_label": "اختر ملف فيديو محلي",
                "paste_btn": "لصق",
                "browse_btn": "تصفح",
                "type_label": "نوع التحميل",
                "type_video": "فيديو",
                "type_audio": "صوت MP3",
                "type_convert": "تحويل ملف",
                "quality_label": "الجودة",
                "quality_best": "أعلى جودة متاحة",
                "quality_audio": "MP3 · 192 kbps",
                "folder_label": "مجلد الحفظ",
                "change_btn": "تغيير",
                "add_btn": "＋  إضافة إلى قائمة التحميل",
                "tips": ("• حتى 5 تحميلات معًا والباقي في الانتظار بالترتيب\n"
                         "• إيقاف مؤقت / استئناف / إلغاء لكل ملف على حدة\n"
                         "• روابط Spotify تُنزَّل MP3 من مصدر عام مطابق"),
                "folder_title": "اختر مجلد الحفظ",
                "file_title": "اختر ملف فيديو",
                "queue_title": "قائمة التحميل",
                "q_active": "قيد التحميل",
                "q_waiting": "في الانتظار",
                "q_paused": "متوقف",
                "queue_empty": "لا توجد تحميلات بعد\nأضف رابطًا من اليسار لتبدأ",
                "st_waiting": "في الانتظار",
                "st_downloading": "جاري التحميل",
                "st_converting": "جاري التحويل",
                "st_processing": "جاري المعالجة",
                "st_tagging": "إضافة الوسوم",
                "st_resolving": "جاري البحث عن الأغنية",
                "st_paused": "متوقف مؤقتًا — اضغط استئناف للمتابعة",
                "st_pausing": "جاري الإيقاف...",
                "st_cancelling": "جاري الإلغاء...",
                "st_done": "تم بنجاح",
                "st_error": "فشل",
                "st_cancelled": "تم الإلغاء",
                "eta_prefix": "متبقي",
                "btn_pause": "إيقاف مؤقت",
                "btn_resume": "استئناف",
                "btn_cancel": "إلغاء",
                "btn_remove": "إزالة",
                "btn_open": "فتح",
                "open_after": "فتح الملف تلقائيًا بعد التحمل",
                "auto_audio_hint": "رابط موسيقي — سيتم اختيار صوت MP3 تلقائيًا",
                "auto_audio_msg": "تم اكتشاف أنها أغنية — اخترنا صوت MP3 تلقائيًا",
                "music_pending": "جاري فحص الرابط لاختيار النوع المناسب...",
                "badge_video": "MP4",
                "badge_best": "أفضل",
                "badge_audio": "MP3 · 192k",
                "badge_spotify": "Spotify → MP3",
                "badge_convert": "فيديو → MP3",
                "err_drm": "محمي بحقوق رقمية (DRM)",
                "err_missing_file": "الملف المحلي غير موجود",
                "err_no_audio": "الملف لا يحتوي على صوت",
                "err_ffmpeg": "ffmpeg غير متاح",
                "err_spotify_nf": "لم يُعثر على الأغنية على مصدر عام",
                "err_open_missing": "الملف غير موجود",
                "err_open_failed": "تعذر فتح الملف",
                "msg_added": "تمت الإضافة إلى قائمة الانتظار",
                "msg_url_required": "أدخل رابطًا صحيحًا يبدأ بـ http/https",
                "msg_file_required": "اختر ملف فيديو موجودًا أولًا",
                "msg_clipboard_empty": "الحافظة فارغة",
                "msg_folder_error": "تعذر إنشاء مجلد الحفظ",
                "fetch_loading": "جاري اكتشاف الجودات...",
                "fetch_ready": "تم جلب الجودات المتاحة",
                "fetch_error": "تعذر جلب الجودات — تحقق من الرابط",
                "spotify_hint": "رابط Spotify: سيتم تنزيل الأغنية MP3 من مصدر عام مطابق",
                "spotify_playlist_hint": "قائمة/ألبوم Spotify: جاري قراءة الأغاني...",
                "spotify_queued": "Spotify: تمت الإضافة — سيُبحث عن الأغنية تلقائيًا",
                "spotify_added": "Spotify: تمت إضافة {n} أغنية إلى الانتظار",
                "spotify_failed": "تعذر قراءة رابط Spotify",
                "spotify_busy": "جاري قراءة قائمة Spotify حاليًا...",
                "spotify_unsupported": "استخدم رابط أغنية أو ألبوم أو قائمة من Spotify",
                "contact": "تواصل مع المطور",
                "exit_title": "تحميلات نشطة",
                "exit_ask": ("توجد {n} عملية تحميل/انتظار. هل تريد الخروج وإلغاءها؟"),
                "update_title": "تحديث skyV",
                "update_available": "يوجد إصدار جديد ({v}) متاح.\nهل تريد التحديث الآن؟",
                "update_downloading": "جاري تنزيل التحديث...",
                "update_installed": "تم تثبيت التحديث. أعد فتح skyV لاستخدام الإصدار الجديد.",
                "update_failed": "تعذر تنزيل التحديث أو تثبيته.",
                "update_blocked": "يوجد تحديث أحدث على الجهاز. التحميل والتحويل متوقفان حتى تحديث التطبيق.\nهل تريد التحديث الآن؟",
                "update_blocked_short": "التحميل والتحويل متوقفان — حدّث التطبيق أولًا (الأيقونة فوق).",
            },
            "en": {
                "subtitle": "Media downloader & converter — done right",
                "form_title": "New Download",
                "url_label": "Video / audio link",
                "local_label": "Choose a local video file",
                "paste_btn": "Paste",
                "browse_btn": "Browse",
                "type_label": "Download type",
                "type_video": "Video",
                "type_audio": "MP3 Audio",
                "type_convert": "Convert file",
                "quality_label": "Quality",
                "quality_best": "Best available",
                "quality_audio": "MP3 · 192 kbps",
                "folder_label": "Save to",
                "change_btn": "Change",
                "add_btn": "＋  Add to download list",
                "tips": ("• Up to 5 downloads at once; the rest wait in order\n"
                         "• Pause / resume / cancel each file independently\n"
                         "• Spotify links are saved as MP3 from a matching public source"),
                "folder_title": "Choose save folder",
                "file_title": "Choose a video file",
                "queue_title": "Download Queue",
                "q_active": "Active",
                "q_waiting": "Waiting",
                "q_paused": "Paused",
                "queue_empty": "No downloads yet\nAdd a link from the left to start",
                "st_waiting": "Waiting",
                "st_downloading": "Downloading",
                "st_converting": "Converting",
                "st_processing": "Processing",
                "st_tagging": "Tagging",
                "st_resolving": "Finding the track",
                "st_paused": "Paused — press Resume to continue",
                "st_pausing": "Pausing...",
                "st_cancelling": "Cancelling...",
                "st_done": "Completed",
                "st_error": "Failed",
                "st_cancelled": "Cancelled",
                "eta_prefix": "ETA",
                "btn_pause": "Pause",
                "btn_resume": "Resume",
                "btn_cancel": "Cancel",
                "btn_remove": "Remove",
                "btn_open": "Open",
                "open_after": "Open the file automatically when done",
                "auto_audio_hint": "Music link — MP3 audio will be selected automatically",
                "auto_audio_msg": "Song detected — MP3 audio selected automatically",
                "music_pending": "Checking the link to choose the right type...",
                "badge_video": "MP4",
                "badge_best": "Best",
                "badge_audio": "MP3 · 192k",
                "badge_spotify": "Spotify → MP3",
                "badge_convert": "Video → MP3",
                "err_drm": "DRM-protected content",
                "err_missing_file": "Local file not found",
                "err_no_audio": "File has no audio stream",
                "err_ffmpeg": "ffmpeg is not available",
                "err_spotify_nf": "Track not found on a public source",
                "err_open_missing": "File not found",
                "err_open_failed": "Couldn't open the file",
                "msg_added": "Added to queue",
                "msg_url_required": "Enter a valid http(s) link",
                "msg_file_required": "Choose an existing video file first",
                "msg_clipboard_empty": "Clipboard is empty",
                "msg_folder_error": "Could not create the save folder",
                "fetch_loading": "Discovering qualities...",
                "fetch_ready": "Qualities loaded",
                "fetch_error": "Could not load qualities — check the link",
                "spotify_hint": "Spotify link: the track will be saved as MP3 from a matching public source",
                "spotify_playlist_hint": "Spotify album/playlist: reading tracks...",
                "spotify_queued": "Spotify: added — the track will be matched automatically",
                "spotify_added": "Spotify: {n} tracks added to the queue",
                "spotify_failed": "Could not read the Spotify link",
                "spotify_busy": "A Spotify playlist is already being read...",
                "spotify_unsupported": "Use a Spotify track, album, or playlist link",
                "contact": "Contact the developer",
                "exit_title": "Active downloads",
                "exit_ask": "{n} download(s) are still active or waiting. Exit and cancel them?",
                "update_title": "skyV update",
                "update_available": "A new version ({v}) is available.\nUpdate now?",
                "update_downloading": "Downloading update...",
                "update_installed": "Update installed. Open skyV again to use the new version.",
                "update_failed": "Failed to download or install the update.",
                "update_blocked": "A newer update is available. Downloads and conversions are paused until you update the app.\nUpdate now?",
                "update_blocked_short": "Downloads and conversions are blocked — update the app first (icon above).",
            },
        }

    def t(self):
        return self.texts[self.lang]

    # ------------------------------------------------------------------
    # Settings (window geometry)
    # ------------------------------------------------------------------
    def _settings_path(self):
        return os.path.join(app_data_dir(), _SETTINGS_FILE)

    def _load_settings(self):
        try:
            with open(self._settings_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_settings(self):
        try:
            data = self._load_settings()
            state = self.root.state()
            geom = self.root.geometry()
            if state == "normal" and not getattr(self, "_is_maximized", False):
                self._normal_geometry = geom
            data["geometry"] = self._pre_max_geometry or self._normal_geometry or geom
            data["zoomed"] = (state == "zoomed") or bool(getattr(self, "_is_maximized", False))
            data["lang"] = self.lang
            data["theme_mode"] = getattr(self, "_theme_mode", theme.get_theme_mode())
            data["open_after"] = bool(getattr(self, "_open_after", False))
            data["upd_seen"] = int(getattr(self, "_upd_seen", 0) or 0)
            with open(self._settings_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logging.debug("settings save skipped: %s", exc)

    def _valid_geometry(self, value):
        return bool(re.fullmatch(r"\d{3,5}x\d{3,5}[+-]-?\d{1,5}[+-]-?\d{1,5}", value or ""))

    @staticmethod
    def _geometry_position(token, screen, size):
        """Resolve a Tk geometry X/Y token to absolute screen pixels."""
        if token.startswith("+-"):
            return int(token[1:])
        if token.startswith("-"):
            return screen - size - int(token[1:])
        return int(token[1:])

    def _on_root_configure(self, event):
        if event.widget is not self.root or self._closing:
            return
        try:
            if self.root.state() == "normal" and not getattr(self, "_is_maximized", False):
                self._normal_geometry = self.root.geometry()
        except Exception:
            pass

    def _apply_initial_geometry(self):
        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        saved = self._load_settings()
        geom = saved.get("geometry")
        if self._valid_geometry(geom):
            m = re.fullmatch(r"(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)", geom)
            if m:
                w = max(940, int(m.group(1)))
                h = max(660, int(m.group(2)))
                x = self._geometry_position(m.group(3), sw, w)
                y = self._geometry_position(m.group(4), sh, h)
                # Keep the window reachable if monitors were disconnected.
                if x > sw - 160:
                    x = max(0, sw - w)
                if x + w < 160:
                    x = 0
                if y > sh - 120:
                    y = max(0, sh - h)
                if y + h < 120:
                    y = 0
                self.root.geometry(f"{w}x{h}+{x}+{y}")
                self._normal_geometry = f"{w}x{h}+{x}+{y}"
                if saved.get("zoomed"):
                    self._set_maximized(True)
                return
        w, h = 1080, 760
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self._normal_geometry = f"{w}x{h}+{x}+{y}"

    # ------------------------------------------------------------------
    # Icon / theme
    # ------------------------------------------------------------------
    def _setup_icon(self):
        try:
            myappid = "fza3ha.skyv.desktop.3"
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
        except Exception:
            pass
        ico = resource_path("icon.ico")
        png = resource_path("icon.png")
        self._icon_photo = None
        self._logo_photo = None
        try:
            if os.path.exists(png):
                self._icon_photo = tk.PhotoImage(file=png)
                # 256 / 4 = 64px header logo
                self._logo_photo = self._icon_photo.subsample(4, 4)
                self.root.iconphoto(True, self._icon_photo)
            if os.path.exists(ico):
                try:
                    self.root.iconbitmap(ico)
                    self.root.iconbitmap(default=ico)
                except Exception as exc_ico:
                    logging.info("iconbitmap note: %s", exc_ico)
                self.root.after(200, self._refresh_icon, ico)
            logging.info("icons | png=%s ico=%s", os.path.exists(png), os.path.exists(ico))
        except Exception as exc:
            logging.warning("icon note: %s", exc)

    def _refresh_icon(self, ico):
        try:
            self.root.iconbitmap(ico)
            self.root.iconbitmap(default=ico)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Frameless window controls (drag / resize / min / max / close)
    # ------------------------------------------------------------------
    def _work_area(self):
        """Usable screen area (excludes the Windows taskbar)."""
        try:
            class _RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            r = _RECT()
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0):
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            pass
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _set_maximized(self, value):
        value = bool(value)
        if value == self._is_maximized:
            # still refresh the glyph in case buttons were just rebuilt
            self._refresh_max_glyph()
            return
        if value:
            self._pre_max_geometry = self.root.geometry()
            x, y, w, h = self._work_area()
            self._is_maximized = True
            self.root.geometry(f"{w}x{h}+{x}+{y}")
        else:
            self._is_maximized = False
            if self._pre_max_geometry:
                self.root.geometry(self._pre_max_geometry)
            elif self._normal_geometry:
                self.root.geometry(self._normal_geometry)
        self._refresh_max_glyph()

    def _refresh_max_glyph(self):
        btn = getattr(self, "_max_btn", None)
        if btn is not None:
            try:
                btn.set_text("❐" if self._is_maximized else "▢")
            except Exception:
                pass

    def _toggle_maximize(self):
        self._set_maximized(not self._is_maximized)

    def _window_minimize(self):
        # Tk's iconify() does not minimize an override-redirect (frameless)
        # window on Windows; ask the OS directly (SW_MINIMIZE), which also
        # puts it on the taskbar like any native window.
        try:
            hwnd = self.root.winfo_id()
            try:
                hwnd = ctypes.windll.user32.GetAncestor(hwnd, 2) or hwnd
            except Exception:
                pass
            ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            return
        except Exception:
            pass
        try:
            self.root.iconify()
        except Exception:
            pass

    def _drag_begin(self, event):
        if self._is_maximized:
            return
        self._drag_start = (event.x_root, event.y_root,
                            self.root.winfo_x(), self.root.winfo_y(),
                            self.root.winfo_width(), self.root.winfo_height())

    def _drag_move(self, event):
        if not self._drag_start or self._is_maximized:
            return
        sx, sy, x0, y0, w, h = self._drag_start
        self.root.geometry(f"{w}x{h}+{x0 + event.x_root - sx}+{y0 + event.y_root - sy}")

    def _drag_end(self, event):
        self._drag_start = None

    def _bind_header_drag(self, widget):
        for child in widget.winfo_children():
            if isinstance(child, tk.Canvas):
                continue  # Button3D controls keep their own bindings
            child.bind("<ButtonPress-1>", self._drag_begin)
            child.bind("<B1-Motion>", self._drag_move)
            child.bind("<ButtonRelease-1>", self._drag_end)
            child.bind("<Double-Button-1>", lambda e: self._toggle_maximize())
            self._bind_header_drag(child)
        widget.bind("<ButtonPress-1>", self._drag_begin)
        widget.bind("<B1-Motion>", self._drag_move)
        widget.bind("<ButtonRelease-1>", self._drag_end)
        widget.bind("<Double-Button-1>", lambda e: self._toggle_maximize())

    def _setup_resize_grips(self):
        thick, corner = 6, 14
        specs = [
            ("w", dict(x=0, relheight=1, width=thick), "sb_h_double_arrow"),
            ("e", dict(relx=1, x=-thick, relheight=1, width=thick), "sb_h_double_arrow"),
            ("n", dict(relwidth=1, height=thick), "sb_v_double_arrow"),
            ("s", dict(rely=1, y=-thick, relwidth=1, height=thick), "sb_v_double_arrow"),
            ("nw", dict(width=corner, height=corner), "size_nw_se"),
            ("ne", dict(relx=1, x=-corner, width=corner, height=corner), "size_ne_sw"),
            ("sw", dict(rely=1, y=-corner, width=corner, height=corner), "size_ne_sw"),
            ("se", dict(relx=1, x=-corner, rely=1, y=-corner, width=corner, height=corner), "size_nw_se"),
        ]
        for mode, geo, cursor in specs:
            g = tk.Frame(self.root, bg=self.bg, bd=0, highlightthickness=0)
            try:
                g.place(**geo)
            except Exception:
                continue
            try:
                g.configure(cursor=cursor)
            except Exception:
                pass
            g.bind("<ButtonPress-1>", lambda e, m=mode: self._resize_begin(m, e))
            g.bind("<B1-Motion>", self._resize_move)
            g.bind("<ButtonRelease-1>", lambda e: setattr(self, "_resize_start", None))

    def _resize_begin(self, mode, event):
        if self._is_maximized:
            return
        self._resize_start = (mode, event.x_root, event.y_root,
                              self.root.winfo_width(), self.root.winfo_height(),
                              self.root.winfo_x(), self.root.winfo_y())

    def _resize_move(self, event):
        if not getattr(self, "_resize_start", None) or self._is_maximized:
            return
        mode, sx, sy, sw, sh, x0, y0 = self._resize_start
        dx, dy = event.x_root - sx, event.y_root - sy
        x, y, w, h = x0, y0, sw, sh
        if "e" in mode:
            w = sw + dx
        if "s" in mode:
            h = sh + dy
        if "w" in mode:
            w = sw - dx; x = x0 + dx
        if "n" in mode:
            h = sh - dy; y = y0 + dy
        if w < 940:
            if "w" in mode:
                x -= (940 - w)
            w = 940
        if h < 660:
            if "n" in mode:
                y -= (660 - h)
            h = 660
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _setup_styles(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Dark.TCombobox",
            fieldbackground=self.input_bg,
            background=self.FIELD,
            foreground=self.TEXT,
            arrowcolor=self.TEXT,
            bordercolor=self.input_border,
            lightcolor=self.input_border,
            darkcolor=self.input_border,
            selectbackground=self.input_bg,
            selectforeground=self.TEXT,
            padding=5,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", self.input_bg), ("disabled", self.input_bg)],
            foreground=[("readonly", self.TEXT), ("disabled", self.MUTED)],
            selectbackground=[("readonly", self.input_bg), ("!readonly", self.input_bg)],
            selectforeground=[("readonly", self.TEXT), ("!readonly", self.TEXT)],
            background=[("readonly", self.FIELD), ("active", self.FIELD_hover)],
            arrowcolor=[("readonly", self.TEXT), ("disabled", self.MUTED)],
        )
        style.configure(
            "Sky.Vertical.TScrollbar",
            background=self.LINE,
            troughcolor=self.PANEL,
            bordercolor=self.PANEL,
            darkcolor=self.LINE,
            lightcolor=self.LINE,
            arrowcolor=self.MUTED,
            gripcount=0,
        )
        style.map("Sky.Vertical.TScrollbar", background=[("active", self.FIELD_hover)])

        def bar_style(name, color):
            style.configure(
                name,
                troughcolor=self.trough,
                background=color,
                bordercolor=self.trough,
                darkcolor=color,
                lightcolor=color,
                thickness=6,
            )

        bar_style("Sky.Horizontal.TProgressbar", self.accent)
        bar_style("SkyPaused.Horizontal.TProgressbar", self.warning)
        bar_style("SkyDone.Horizontal.TProgressbar", self.success)
        bar_style("SkyError.Horizontal.TProgressbar", self.danger)
        bar_style("SkyIdle.Horizontal.TProgressbar", self.LINE)
        self.bar_style = {
            "accent": "Sky.Horizontal.TProgressbar",
            "paused": "SkyPaused.Horizontal.TProgressbar",
            "done": "SkyDone.Horizontal.TProgressbar",
            "error": "SkyError.Horizontal.TProgressbar",
            "idle": "SkyIdle.Horizontal.TProgressbar",
        }

    def _apply_theme_options(self):
        self.root.option_add("*TCombobox*Listbox.background", self.input_bg)
        self.root.option_add("*TCombobox*Listbox.foreground", self.TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", self.accent)
        self.root.option_add("*TCombobox*Listbox.selectForeground", theme.ON_ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 10))

    _THEME_KEYS = ("BG", "PANEL", "FIELD", "LINE", "TEXT", "MUTED", "ACCENT",
                   "ON_ACCENT", "BTN", "GREEN", "RED", "DANGER_BG")

    def _sync_self_colors(self):
        self.bg_top = self.bg_mid = self.bg_bottom = theme.BG
        self.bg = theme.BG
        self.header_bg = theme.BG
        self.PANEL = theme.PANEL
        self.FIELD = theme.FIELD
        self.FIELD_hover = theme.BTN
        self.LINE = theme.LINE
        self.TEXT = theme.TEXT
        self.MUTED = theme.MUTED
        self.input_bg = theme.FIELD
        self.input_border = theme.LINE
        self.accent = theme.ACCENT
        self.accent_hover = theme.ACCENT
        self.accent_soft = theme.ACCENT
        self.BTN = theme.BTN
        self.ON_ACCENT = theme.ON_ACCENT
        self.chip_bg = theme.PANEL
        self.success = theme.GREEN
        self.warning = theme.GREEN
        self.danger = theme.RED
        self.danger_bg = theme.DANGER_BG
        self.trough = theme.LINE

    def _recolor_tree(self, mapping):
        if not mapping:
            return

        def walk(w):
            if isinstance(w, theme.Button3D):
                mapped = mapping.get(str(getattr(w, "color", "")).upper())
                if mapped:
                    w.color = mapped
            kwargs = {}
            for opt in ("bg", "fg", "activebackground", "activeforeground",
                        "disabledforeground", "insertbackground",
                        "highlightbackground", "selectcolor", "readonlybackground"):
                try:
                    val = w.cget(opt)
                except Exception:
                    continue
                new = mapping.get(str(val).upper())
                if new:
                    kwargs[opt] = new
            if kwargs:
                try:
                    w.configure(**kwargs)
                except Exception:
                    pass
            if isinstance(w, theme.Button3D):
                try:
                    w.draw()
                except Exception:
                    pass
            for child in w.winfo_children():
                walk(child)

        walk(self.root)

    def set_theme_mode(self, mode):
        old = {k: getattr(theme, k) for k in self._THEME_KEYS}
        theme.set_theme(self.root, mode)
        self._theme_mode = theme.get_theme_mode()
        mapping = {old[k].upper(): getattr(theme, k) for k in self._THEME_KEYS
                   if old[k].upper() != getattr(theme, k).upper()}
        if getattr(self, "_form_msg_color", None) and self._form_msg_color.upper() in mapping:
            self._form_msg_color = mapping[self._form_msg_color.upper()]
        self._sync_self_colors()
        self.root.configure(bg=theme.BG)
        self._recolor_tree(mapping)
        self._setup_styles()
        self._apply_theme_options()
        if hasattr(self, "lang_btns"):
            self._style_lang_buttons()
        if hasattr(self, "mode_btns"):
            self._style_mode_buttons()
        if hasattr(self, "theme_btn"):
            self.theme_btn.set_text("☾" if self._theme_mode == "light" else "☀")
        if hasattr(self, "_bg_scene"):
            self._bg_scene.draw_backdrop()
        for task in list(getattr(self, "_tasks", {}).values()):
            self._render_task(task)
        self._save_settings()

    # Back-compat alias
    set_theme = set_theme_mode

    def toggle_theme(self):
        self.set_theme_mode("light" if theme.get_theme_mode() == "dark" else "dark")

    def _start_bg_scene(self):
        # Flat theme.BG only: no animation, gradient or shapes.
        try:
            w = max(self.root.winfo_width(), 1080)
            h = max(self.root.winfo_height(), 760)
        except Exception:
            w, h = 1080, 760
        try:
            self.bg_canvas.place(x=0, y=0, width=w, height=h)
            self.bg_canvas.configure(bg=theme.BG)
        except Exception:
            pass
        self._bg_scene = sui.BackgroundScene(self.bg_canvas)
        self._bg_scene.draw_backdrop(w, h)

    # ------------------------------------------------------------------
    # Widget construction
    # ------------------------------------------------------------------
    def _create_widgets(self):
        self.root.configure(bg=self.bg)
        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_columnconfigure(0, weight=1)
        # Background canvas (flat theme.BG). Placed later in _start_bg_scene().
        self.bg_canvas = tk.Canvas(self.root, bg=self.bg, highlightthickness=0, bd=0)

        # Language direction for the whole UI: Arabic mirrors everything
        # (starts from the right), English is the exact opposite (from left).
        _ar = self.lang == "ar"
        _start = "right" if _ar else "left"
        _end = "left" if _ar else "right"
        _a_start = "e" if _ar else "w"
        _a_end = "w" if _ar else "e"
        _pad_after = (10, 0) if _ar else (0, 10)

        # ---------------- Header ----------------
        header = tk.Frame(self.root, bg=self.header_bg)
        header.grid(row=0, column=0, sticky="ew")
        header_inner = tk.Frame(header, bg=self.header_bg)
        header_inner.pack(fill="x", padx=18, pady=10)

        if self._logo_photo is not None:
            tk.Label(header_inner, image=self._logo_photo, bg=self.header_bg).pack(side=_start, padx=_pad_after)
        brand = tk.Frame(header_inner, bg=self.header_bg)
        brand.pack(side=_start)
        tk.Label(brand, text="skyV", font=("Segoe UI", 16, "bold"),
                 bg=self.header_bg, fg=self.TEXT).pack(anchor=_a_start)
        self.brand_sub = tk.Label(brand, font=("Segoe UI", 8),
                                  bg=self.header_bg, fg=self.MUTED)
        self.brand_sub.pack(anchor=_a_start)

        # Window controls integrated into the header (frameless window):
        # close is packed first so it sits at the extreme end side, then
        # maximize/restore, then minimize — like native Windows buttons.
        self._win_close_btn = theme.Button3D(
            header_inner, text="✕", command=self.on_close,
            color=self.MUTED, width=46, height=32,
            bg=self.header_bg, font=("Segoe UI", 11, "bold"), flat=True)
        self._win_close_btn.pack(side=_end)
        self._win_close_btn.bind(
            "<Enter>", lambda e: self._win_close_btn.set_color(theme.RED))
        self._win_close_btn.bind(
            "<Leave>", lambda e: self._win_close_btn.set_color(self.MUTED))
        self._max_btn = theme.Button3D(
            header_inner, text="❐" if self._is_maximized else "▢",
            command=self._toggle_maximize,
            color=self.MUTED, width=46, height=32,
            bg=self.header_bg, font=("Segoe UI", 11, "bold"), flat=True)
        self._max_btn.pack(side=_end, padx=2)
        self._min_btn = theme.Button3D(
            header_inner, text="–", command=self._window_minimize,
            color=self.MUTED, width=46, height=32,
            bg=self.header_bg, font=("Segoe UI", 11, "bold"), flat=True)
        self._min_btn.pack(side=_end, padx=2)

        self.theme_btn = theme.Button3D(
            header_inner, text="☾" if self._theme_mode == "light" else "☀",
            command=self.toggle_theme, color=self.MUTED, width=40, height=32,
            bg=self.header_bg, font=("Segoe UI", 11, "bold"), flat=True)
        self.theme_btn.pack(side=_end, padx=(0, 8) if _ar else (8, 0))

        self.lang_btns = {}
        lang_box = tk.Frame(header_inner, bg=self.header_bg)
        lang_box.pack(side=_end, padx=(10, 0) if _ar else (0, 10))
        for code, label in (("ar", "عربي"), ("en", "EN")):
            b = theme.Button3D(
                lang_box, text=label, command=lambda c=code: self.set_language(c),
                color=self.MUTED, width=50, height=32,
                bg=self.header_bg, font=("Segoe UI", 9, "bold"), flat=True)
            b.pack(side=_start, padx=(4, 0) if _ar else (0, 4))
            self.lang_btns[code] = b
        self._style_lang_buttons()

        # Update icon next to the language buttons: only packed when an
        # update is available (see _show_update_icon). Not packed here.
        self.update_btn = theme.Button3D(
            header_inner, text="⬇", command=self._on_update_icon,
            color=self.accent, width=40, height=32,
            bg=self.header_bg, font=("Segoe UI", 11, "bold"))
        if getattr(self, "_upd_info", None):
            self._show_update_icon()

        # ---------------- Main area ----------------
        main = tk.Frame(self.root, bg=self.bg)
        main.grid(row=1, column=0, sticky="nsew", padx=16, pady=14)
        main.grid_rowconfigure(0, weight=1)
        main.grid_columnconfigure(0, weight=5, uniform="cols")
        main.grid_columnconfigure(1, weight=7, uniform="cols")

        # ----- New-download form (start side) + queue (end side) -----
        _form_col = 1 if _ar else 0
        _queue_col = 0 if _ar else 1
        self.form_panel = tk.Frame(main, bg=self.PANEL, highlightbackground=self.LINE,
                                   highlightthickness=1)
        self.form_panel.grid(row=0, column=_form_col, sticky="nsew", padx=(8, 0) if _ar else (0, 8))
        body = tk.Frame(self.form_panel, bg=self.PANEL)
        body.pack(fill="both", expand=True, padx=16, pady=14)

        self.form_title_lbl = tk.Label(body, font=("Segoe UI", 13, "bold"),
                                       bg=self.PANEL, fg=self.TEXT)
        self.form_title_lbl.pack(anchor=_a_start)

        self.url_title_lbl = tk.Label(body, font=("Segoe UI", 9, "bold"),
                                      bg=self.PANEL, fg=self.MUTED)
        self.url_title_lbl.pack(anchor=_a_start, pady=(14, 4))

        self.input_box = tk.Frame(body, bg=self.input_bg, highlightbackground=self.input_border,
                                  highlightthickness=1)
        self.input_box.pack(fill="x")
        self.url_var = tk.StringVar()
        self.url_var.trace_add("write", self.on_url_change)
        self.url_entry = tk.Entry(self.input_box, textvariable=self.url_var,
                                  font=("Segoe UI", 10), bg=self.input_bg, fg=self.TEXT,
                                  insertbackground=self.TEXT, relief="flat", bd=0)
        self.url_entry.pack(side=_start, fill="x", expand=True, padx=10, pady=8)
        self.url_entry.bind("<Control-v>", self.paste_from_keyboard)
        self.url_entry.bind("<Control-V>", self.paste_from_keyboard)
        self.action_btn = theme.Button3D(
            self.input_box, text=self.texts[self.lang].get("paste_btn", "Paste"),
            command=self.perform_input_action,
            color=self.accent, width=100, height=32,
            bg=self.chip_bg, font=("Segoe UI", 8, "bold"))
        self.action_btn.pack(side=_end, padx=6, pady=5)

        self.type_title_lbl = tk.Label(body, font=("Segoe UI", 9, "bold"),
                                       bg=self.PANEL, fg=self.MUTED)
        self.type_title_lbl.pack(anchor=_a_start, pady=(14, 4))

        mode_row = tk.Frame(body, bg=self.PANEL)
        mode_row.pack(fill="x")
        for i in range(3):
            mode_row.grid_columnconfigure(i, weight=1, uniform="modes")
        self.mode_btns = {}
        for i, mode in enumerate(("video", "audio", "convert")):
            b = theme.Button3D(
                mode_row, text=self.texts[self.lang].get("type_" + mode, mode),
                command=lambda m=mode: self.set_mode(m),
                color=self.accent, width=0, height=32,
                bg=self.PANEL, font=("Segoe UI", 9, "bold"))
            _col = (2 - i) if _ar else i
            b.grid(row=0, column=_col, sticky="ew", padx=(4, 0) if _col > 0 else (0, 0))
            self.mode_btns[mode] = b
        # Set initial selection to video mode
        self.mode_btns["video"].set_color(self.accent)
        self._style_mode_buttons()

        qrow = tk.Frame(body, bg=self.PANEL)
        qrow.pack(fill="x", pady=(12, 0))
        self.quality_lbl = tk.Label(qrow, font=("Segoe UI", 9, "bold"),
                                    bg=self.PANEL, fg=self.MUTED)
        self.quality_lbl.pack(side=_start)
        self.quality_combo = ttk.Combobox(qrow, state="readonly", width=18,
                                          font=("Segoe UI", 9), style="Dark.TCombobox")
        self.quality_combo.pack(side=_end)

        self.folder_lbl = tk.Label(body, font=("Segoe UI", 9, "bold"),
                                   bg=self.PANEL, fg=self.MUTED)
        self.folder_lbl.pack(anchor=_a_start, pady=(12, 4))
        folder_row = tk.Frame(body, bg=self.input_bg, highlightbackground=self.input_border,
                              highlightthickness=1)
        folder_row.pack(fill="x")
        self.folder_var = tk.StringVar()
        try:
            default_dl = os.path.join(os.path.expanduser("~"), "Downloads")
            if not os.path.isdir(default_dl):
                default_dl = os.path.expanduser("~")
        except Exception:
            default_dl = "."
        self.folder_var.set(default_dl)
        self.folder_entry = tk.Entry(folder_row, textvariable=self.folder_var,
                                     font=("Segoe UI", 9), bg=self.input_bg, fg=self.TEXT,
                                     readonlybackground=self.input_bg, relief="flat",
                                     bd=0, state="readonly")
        self.folder_entry.pack(side=_start, fill="x", expand=True, padx=10, pady=8)
        self.change_folder_btn = theme.Button3D(
            folder_row, text=self.texts[self.lang].get("change_btn", "Change"),
            command=self.choose_folder,
            color=self.MUTED, width=80, height=32,
            bg=self.chip_bg, font=("Segoe UI", 8, "bold"))
        self.change_folder_btn.pack(side=_end, padx=6, pady=5)

        self.open_after_var = tk.BooleanVar(value=self._open_after)
        self.open_after_cb = tk.Checkbutton(
            body, variable=self.open_after_var,
            text=self.texts[self.lang].get("open_after", ""),
            command=lambda: self._set_open_after(),
            bg=self.PANEL, fg=self.TEXT, selectcolor=self.FIELD,
            font=("Segoe UI", 9), relief="flat", bd=0, cursor="hand2",
            highlightthickness=0)
        self.open_after_cb.pack(anchor=_a_start, pady=(6, 0))

        self.add_btn = theme.Button3D(
            body, text=self.texts[self.lang].get("add_btn", "＋  إضافة إلى قائمة الانتظار"),
            command=self.add_to_queue,
            color=self.accent, width=0, height=56,
            bg=self.PANEL, font=("Segoe UI", 11, "bold"))
        self.add_btn.pack(fill="x", pady=(16, 0), ipady=0)

        self.form_msg_lbl = tk.Label(body, font=("Segoe UI", 9), bg=self.PANEL,
                                     fg=self.MUTED, anchor=_a_start,
                                     justify="right" if _ar else "left",
                                     wraplength=360)
        self.form_msg_lbl.pack(fill="x", pady=(8, 0))

        self.tips_lbl = tk.Label(body, font=("Segoe UI", 8), bg=self.PANEL,
                                 fg=self.MUTED, anchor=("se" if _ar else "sw"),
                                 justify="right" if _ar else "left",
                                 wraplength=360)
        self.tips_lbl.pack(side="bottom", fill="x", pady=(10, 0))

        # ----- Download queue (end side) -----
        self.queue_panel = tk.Frame(main, bg=self.PANEL, highlightbackground=self.LINE,
                                    highlightthickness=1)
        self.queue_panel.grid(row=0, column=_queue_col, sticky="nsew", padx=(0, 8) if _ar else (8, 0))
        qhead = tk.Frame(self.queue_panel, bg=self.PANEL)
        qhead.pack(fill="x", padx=16, pady=(14, 8))
        self.queue_title_lbl = tk.Label(qhead, font=("Segoe UI", 13, "bold"),
                                        bg=self.PANEL, fg=self.TEXT)
        self.queue_title_lbl.pack(side=_start)
        self.queue_counts_lbl = tk.Label(qhead, font=("Segoe UI", 8),
                                         bg=self.PANEL, fg=self.MUTED)
        self.queue_counts_lbl.pack(side=_end)

        qwrap = tk.Frame(self.queue_panel, bg=self.PANEL)
        qwrap.pack(fill="both", expand=True, padx=(8, 4), pady=(0, 10))
        self.queue_canvas = tk.Canvas(qwrap, bg=self.PANEL, highlightthickness=0, bd=0)
        self.queue_scroll = ttk.Scrollbar(qwrap, orient="vertical",
                                          command=self.queue_canvas.yview,
                                          style="Sky.Vertical.TScrollbar")
        self.queue_canvas.configure(yscrollcommand=self.queue_scroll.set)
        self.queue_scroll.pack(side=_end, fill="y")
        self.queue_canvas.pack(side=_start, fill="both", expand=True)
        self.queue_list = tk.Frame(self.queue_canvas, bg=self.PANEL)
        self.queue_window = self.queue_canvas.create_window((0, 0), window=self.queue_list,
                                                             anchor="nw")
        self.queue_list.bind("<Configure>", lambda e: self.queue_canvas.configure(
            scrollregion=self.queue_canvas.bbox("all")))
        self.queue_canvas.bind("<Configure>", lambda e: self.queue_canvas.itemconfigure(
            self.queue_window, width=e.width))
        self.empty_lbl = tk.Label(self.queue_list, font=("Segoe UI", 10),
                                  bg=self.PANEL, fg=self.MUTED, justify="center")

        # ---------------- Footer ----------------
        footer = tk.Frame(self.root, bg=self.header_bg)
        footer.grid(row=2, column=0, sticky="ew")
        footer_inner = tk.Frame(footer, bg=self.header_bg)
        footer_inner.pack(fill="x", padx=18, pady=6)
        # Footer in three zones: version at the start side, the contact pill
        # centered, and "Created by FZA3HA" at the end side.
        self.footer_brand = tk.Label(
            footer_inner, text=f"skyV v{APP_VERSION}",
            font=("Segoe UI", 8), bg=self.header_bg, fg=self.MUTED)
        self.footer_brand.pack(side=_start)
        self.footer_created = tk.Label(
            footer_inner, text="Created by FZA3HA",
            font=("Segoe UI", 8), bg=self.header_bg, fg=self.MUTED)
        self.footer_created.pack(side=_end)
        _footer_center = tk.Frame(footer_inner, bg=self.header_bg)
        _footer_center.pack(side=_start, fill="x", expand=True)
        # Luxurious gold pill link: thin accent border, BTN fill, accent text.
        # Hover fills it with the accent (white-on-gold/brown text), no underline.
        self.contact_lbl = tk.Label(
            _footer_center, font=("Segoe UI", 9, "bold"), bg=self.BTN,
            fg=self.accent, highlightbackground=self.accent, highlightthickness=1,
            padx=14, pady=3, cursor="hand2")
        self.contact_lbl.pack(anchor="center")
        self.contact_lbl.bind("<Button-1>", lambda e: self.open_contact_link())
        self.contact_lbl.bind("<Enter>", lambda e: self.contact_lbl.configure(
            bg=self.accent, fg=theme.ON_ACCENT, highlightbackground=self.accent))
        self.contact_lbl.bind("<Leave>", lambda e: self.contact_lbl.configure(
            bg=self.BTN, fg=self.accent, highlightbackground=self.accent))

        # Frameless window: drag by the header, resize from the edges.
        self._bind_header_drag(header)
        self._setup_resize_grips()

    # ------------------------------------------------------------------
    # UI helpers
    # ------------------------------------------------------------------
    def ui(self, fn, *args):
        self._ui_queue.put((fn, args))

    def _poll_ui_queue(self):
        self._poll_job = None
        if self._closing:
            return
        try:
            for _ in range(80):
                fn, args = self._ui_queue.get_nowait()
                try:
                    fn(*args)
                except Exception:
                    logging.exception("UI callback failed: %r", fn)
        except queue.Empty:
            pass
        if not self._closing:
            self._poll_job = self.root.after(40, self._poll_ui_queue)

    def set_form_msg(self, key=None, color=None, fmt=None, raw=None):
        self._form_msg_key = key
        self._form_msg_color = color or self.MUTED
        self._form_msg_raw = raw
        self._form_msg_fmt = fmt
        self._render_form_msg()

    def _render_form_msg(self):
        text = ""
        if self._form_msg_raw is not None:
            text = self._form_msg_raw
        elif self._form_msg_key:
            text = self.t().get(self._form_msg_key, self._form_msg_key)
            if self._form_msg_fmt:
                try:
                    text = text.format(**self._form_msg_fmt)
                except Exception:
                    pass
        self.form_msg_lbl.config(text=text, fg=self._form_msg_color)

    def _set_open_after(self):
        self._open_after = bool(self.open_after_var.get())
        self._save_settings()

    def _style_lang_buttons(self):
        for code, btn in self.lang_btns.items():
            active = code == self.lang
            btn.set_color(self.accent if active else self.MUTED)

    def _style_mode_buttons(self):
        for mode, btn in self.mode_btns.items():
            active = mode == self.mode
            btn.set_color(self.accent if active else self.LINE)

    def _on_mousewheel(self, event):
        try:
            widget = self.root.winfo_containing(event.x_root, event.y_root)
        except Exception:
            widget = None
        inside = False
        w = widget
        while w is not None:
            if w in (self.queue_canvas, self.queue_list):
                inside = True
                break
            w = getattr(w, "master", None)
        if inside:
            step = -1 if event.delta > 0 else 1
            self.queue_canvas.yview_scroll(step * max(1, abs(event.delta) // 120), "units")

    def _bind_events(self):
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

    def choose_folder(self):
        chosen = filedialog.askdirectory(title=self.t()["folder_title"],
                                         initialdir=self.folder_var.get() or None)
        if chosen:
            self.folder_var.set(chosen)

    def open_contact_link(self):
        try:
            webbrowser.open("https://fza3ha.github.io/")
        except Exception as exc:
            logging.warning("could not open contact link: %s", exc)

    # ------------------------------------------------------------------
    # Language / mode / input handling
    # ------------------------------------------------------------------
    def set_language(self, code):
        if code not in self.texts or code == self.lang:
            return
        # Preserve typed values across the rebuild (StringVars are recreated).
        _url_text = self.url_var.get() if hasattr(self, "url_var") else ""
        _folder_text = self.folder_var.get() if hasattr(self, "folder_var") else ""
        self.lang = code
        # Rebuild the whole UI so layout direction mirrors correctly:
        # Arabic = RTL (form/counts start from the right), English = LTR.
        for _child in list(self.root.winfo_children()):
            _child.destroy()
        self._task_widgets.clear()
        self._create_widgets()
        self._start_bg_scene()
        try:
            self.url_var.set(_url_text)
        except Exception:
            pass
        try:
            self.folder_var.set(_folder_text)
        except Exception:
            pass
        for _tid in self._ordered_task_ids():
            _task = self._tasks[_tid]
            self._create_task_card(_task)
            self._render_task(_task)
        self._style_lang_buttons()
        self.update_ui_language()
        self._save_settings()

    def update_ui_language(self):
        t = self.t()
        self.brand_sub.config(text=t["subtitle"])
        self.form_title_lbl.config(text=t["form_title"])
        self.type_title_lbl.config(text=t["type_label"])
        self.mode_btns["video"].set_text(t["type_video"])
        self.mode_btns["audio"].set_text(t["type_audio"])
        self.mode_btns["convert"].set_text(t["type_convert"])
        self.quality_lbl.config(text=t["quality_label"])
        self.folder_lbl.config(text=t["folder_label"])
        self.change_folder_btn.set_text(t["change_btn"])
        self.add_btn.set_text(t["add_btn"])
        if hasattr(self, "open_after_cb"):
            self.open_after_cb.config(text=t["open_after"])
        self.tips_lbl.config(text=t["tips"])
        self.queue_title_lbl.config(text=t["queue_title"])
        self.empty_lbl.config(text=t["queue_empty"])
        self.contact_lbl.config(text=t["contact"])
        self._render_form_msg()
        self._apply_mode_texts()
        self._apply_quality_values()
        for task in self._tasks.values():
            self._render_task(task)
        self._update_queue_header()

    def _apply_mode_texts(self):
        t = self.t()
        if self.mode == "convert":
            self.url_title_lbl.config(text=t["local_label"])
            self.action_btn.set_text(t["browse_btn"])
        else:
            self.url_title_lbl.config(text=t["url_label"])
            self.action_btn.set_text(t["paste_btn"])

    def set_mode(self, mode):
        if mode not in ("video", "audio", "convert"):
            return
        self.mode = mode
        self._auto_mode_active = False
        if mode != "video":
            self._fetch_seq += 1
        self._style_mode_buttons()
        self._apply_mode_texts()
        self._apply_quality_values()
        if mode == "video":
            url = self.url_var.get().strip()
            if url.startswith(("http://", "https://")):
                if is_spotify_url(url):
                    self.set_form_msg("spotify_hint", color=self.accent_soft)
                else:
                    self._schedule_fetch(url)

    def _apply_quality_values(self):
        t = self.t()
        if self.mode in ("audio", "convert"):
            self.quality_combo.config(state="disabled", values=[t["quality_audio"]])
            self.quality_combo.current(0)
            return
        self.quality_combo.config(state="readonly")
        values = [t["quality_best"]] + [f"{h}p" for h in self._resolutions]
        self.quality_combo.config(values=values)
        self.quality_combo.current(0)

    def _selected_quality(self):
        if self.mode != "video":
            return ""
        value = (self.quality_combo.get() or "").strip()
        m = re.fullmatch(r"(\d{3,4})p", value)
        return m.group(1) if m else ""

    def perform_input_action(self):
        if self.mode == "convert":
            path = filedialog.askopenfilename(
                title=self.t()["file_title"],
                filetypes=[("Video Files", "*.mp4 *.mkv *.avi *.mov *.webm *.m4v"),
                           ("All Files", "*.*")])
            if path:
                self.url_var.set(path)
            return
        try:
            text = self.root.clipboard_get()
        except Exception:
            self.set_form_msg("msg_clipboard_empty", color=self.warning)
            return
        if text:
            self.url_var.set(text.strip())

    def paste_from_keyboard(self, event):
        if self.mode == "convert":
            return None
        text = None
        try:
            text = self.root.clipboard_get()
        except Exception:
            pass
        if text:
            self.url_var.set(text.strip())
        return "break"

    def on_url_change(self, *args):
        url = self.url_var.get().strip()
        if self._fetch_job is not None:
            try:
                self.root.after_cancel(self._fetch_job)
            except Exception:
                pass
            self._fetch_job = None
        if self.mode != "video" and not self._auto_mode_active:
            self._fetch_seq += 1  # invalidate any in-flight quality probe
            return
        if not url.startswith(("http://", "https://")):
            self._fetch_seq += 1
            return
        if self._auto_mode_active and not is_music_url(url):
            self.set_mode("video")
            self._auto_mode_active = False
        if is_music_url(url):
            if self.mode != "audio":
                self.set_mode("audio")
                self._auto_mode_active = True
            if is_spotify_url(url):
                self._fetch_seq += 1
                self._resolutions = []
                self._apply_quality_values()
                self.set_form_msg("spotify_hint", color=self.accent_soft)
            else:
                self.set_form_msg("auto_audio_hint", color=self.accent_soft)
            return
        if is_spotify_url(url):
            self._fetch_seq += 1
            self._resolutions = []
            self._apply_quality_values()
            self.set_form_msg("spotify_hint", color=self.accent_soft)
            return
        self._schedule_fetch(url)

    def _schedule_fetch(self, url):
        self._fetch_job = self.root.after(650, self._start_fetch, url)

    def _start_fetch(self, url):
        self._fetch_job = None
        self._fetch_seq += 1
        seq = self._fetch_seq
        self._fetch_url = url
        self.set_form_msg("fetch_loading", color=self.MUTED)
        threading.Thread(target=self._fetch_worker, args=(url, seq), daemon=True).start()

    def _fetch_worker(self, url, seq):
        heights = []
        ok = False
        is_music = False
        try:
            opts = ydl_base_opts()
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
            if info and "entries" in info:
                entries = [e for e in (info.get("entries") or []) if e]
                info = entries[0] if entries else {}
            formats = (info or {}).get("formats") or []
            heights = sorted({
                f.get("height") for f in formats
                if f.get("height") and f.get("vcodec") != "none"
            }, reverse=True)
            ok = True
            is_music = info_is_music(info)
        except Exception as e:
            logging.warning("quality fetch failed: %s", e)
            is_music = False
        self.ui(self._finish_fetch, seq, heights, ok, is_music)

    def _finish_fetch(self, seq, heights, ok, is_music=False):
        if seq != self._fetch_seq:
            return
        if is_music and self.mode == "video":
            self.set_mode("audio")
            self._auto_mode_active = True
            self.set_form_msg("auto_audio_hint", color=self.accent_soft)
        if ok:
            self._resolutions = heights
            if self.mode == "video":
                self._apply_quality_values()
            if is_music:
                self.set_form_msg("auto_audio_msg", color=self.accent_soft)
            else:
                self.set_form_msg("fetch_ready", color=self.success)
        else:
            self._resolutions = []
            if self.mode == "video":
                self._apply_quality_values()
            self.set_form_msg("fetch_error", color=self.warning)
        # If the user tried to add while the probe was running, add now.
        if self._pending_add is not None:
            pending = self._pending_add
            self._pending_add = None
            if pending.get("url") == self._fetch_url:
                self.add_to_queue()

    # ------------------------------------------------------------------
    # Adding tasks
    # ------------------------------------------------------------------
    def add_to_queue(self):
        if getattr(self, "_upd_blocked", False):
            self.set_form_msg("update_blocked_short", color=self.danger)
            self._show_update_icon()
            return
        text = self.url_var.get().strip()
        if (self._fetch_job is not None and text.startswith(("http://", "https://"))
                and self._fetch_url == text):
            self._pending_add = {"url": text}
            self.set_form_msg("music_pending", color=self.MUTED)
            return
        if self.mode == "convert":
            if not text:
                self.set_form_msg("msg_file_required", color=self.warning)
                return
            if not os.path.isfile(text):
                self.set_form_msg("msg_file_required", color=self.warning)
                return
            folder = self.folder_var.get().strip() or "."
            task = DownloadTask(self._next_id(), text, "convert", "", folder,
                                title=os.path.basename(text))
            self._add_task(task)
            self.url_var.set("")
            self.set_form_msg("msg_added", color=self.success)
            return

        if not re.match(r"^https?://", text, re.I):
            self.set_form_msg("msg_url_required", color=self.warning)
            return
        folder = self.folder_var.get().strip() or "."
        try:
            os.makedirs(folder, exist_ok=True)
        except Exception:
            self.set_form_msg("msg_folder_error", color=self.danger)
            return

        if is_spotify_url(text):
            target = spotify_target(text)
            if not target:
                self.set_form_msg("spotify_unsupported", color=self.warning)
                return
            kind, sid = target
            if kind == "track":
                task = DownloadTask(self._next_id(), text, "audio", "", folder,
                                    title=f"Spotify · {sid}", origin="spotify")
                self._add_task(task)
                self.url_var.set("")
                self.set_form_msg("spotify_queued", color=self.accent_soft)
                return
            if self._spotify_expanding:
                self.set_form_msg("spotify_busy", color=self.warning)
                return
            self._spotify_expanding = True
            self.url_var.set("")
            self.set_form_msg("spotify_playlist_hint", color=self.accent_soft)
            threading.Thread(target=self._spotify_expand_worker,
                             args=(text, folder), daemon=True).start()
            return

        kind = "audio" if self.mode == "audio" else "video"
        quality = self._selected_quality()
        fallback = urllib.parse.urlparse(text).netloc or text
        task = DownloadTask(self._next_id(), text, kind, quality, folder, title=fallback)
        self._add_task(task)
        self.url_var.set("")
        self.set_form_msg("msg_added", color=self.success)

    def _spotify_expand_worker(self, url, folder):
        try:
            tracks = spotify_tracks(url)
            err = None
        except Exception as exc:
            logging.warning("Spotify expand failed: %s", exc)
            tracks, err = [], str(exc)
        self.ui(self._spotify_expand_done, tracks, folder, err)

    def _spotify_expand_done(self, tracks, folder, err):
        self._spotify_expanding = False
        if not tracks:
            self.set_form_msg("spotify_failed", color=self.danger)
            return
        tasks = []
        for title, artist in tracks[:100]:
            display = f"{title} — {artist}" if artist else title
            tasks.append(DownloadTask(self._next_id(), "", "audio", "", folder,
                                      title=display, origin="spotify",
                                      spotify_meta=(title, artist)))
        self._add_tasks(tasks)
        self.set_form_msg("spotify_added", color=self.success, fmt={"n": len(tasks)})

    def _next_id(self):
        self._next_tid += 1
        return self._next_tid

    def _add_task(self, task):
        self._add_tasks([task])

    def _add_tasks(self, tasks):
        if not tasks:
            return
        for task in tasks:
            self._tasks[task.tid] = task
            self._order.append(task.tid)
            self._create_task_card(task)
        self._trim_finished()
        self._repack_queue()
        self._schedule()

    def _trim_finished(self):
        finished = [tid for tid in self._order
                    if tid in self._tasks and self._tasks[tid].state in ("done", "error", "cancelled")]
        for tid in finished[:-20]:
            self._destroy_task(tid)

    def _destroy_task(self, tid):
        task = self._tasks.pop(tid, None)
        if tid in self._order:
            self._order.remove(tid)
        if tid in self._resume_priority:
            self._resume_priority.remove(tid)
        w = self._task_widgets.pop(tid, None)
        if w:
            try:
                w["card"].destroy()
            except Exception:
                pass
        if task and task.tmpdir:
            self._remove_dir_async(task.tmpdir)

    @staticmethod
    def _remove_dir_async(path):
        if not path:
            return
        threading.Thread(target=SkyVDownloaderApp._rmtree_retry,
                         args=(path,), daemon=True).start()

    @staticmethod
    def _rmtree_retry(path, tries=12, delay=0.25):
        """Delete a temp dir even if yt-dlp threads still hold files open."""
        if not path:
            return
        for _ in range(max(1, tries)):
            shutil.rmtree(path, ignore_errors=True)
            if not os.path.exists(path):
                break
            time.sleep(delay)
        try:
            parent = os.path.dirname(path)
            if (os.path.basename(parent) == ".skyv_tmp" and os.path.isdir(parent)
                    and not os.listdir(parent)):
                os.rmdir(parent)
        except OSError:
            pass

    def _cleanup_task_files_async(self, task):
        threading.Thread(target=self._cleanup_task_files, args=(task,),
                         kwargs={"remove_tmp": True, "remove_output": True},
                         daemon=True).start()

    # ------------------------------------------------------------------
    # Queue scheduling & controls
    # ------------------------------------------------------------------
    def _running_count(self):
        return sum(1 for task in self._tasks.values() if task.state == "running")

    def _schedule(self):
        started = False
        while self._running_count() < MAX_CONCURRENT:
            candidate = None
            for tid in list(self._resume_priority):
                task = self._tasks.get(tid)
                if task and task.state == "queued":
                    candidate = task
                    self._resume_priority.remove(tid)
                    break
            if candidate is None:
                for tid in self._order:
                    task = self._tasks.get(tid)
                    if task and task.state == "queued":
                        candidate = task
                        break
            if candidate is None:
                break
            candidate.state = "running"
            candidate.stage = "starting"
            candidate.pause_event.clear()
            candidate.cancel_event.clear()
            candidate.percent = 0.0
            candidate.speed_text = ""
            candidate.eta_text = ""
            self._render_task(candidate)
            started = True
            threading.Thread(target=self._worker_main, args=(candidate.tid,),
                             daemon=True).start()
        if started:
            self._repack_queue()

    def _on_task_action(self, tid):
        task = self._tasks.get(tid)
        if not task:
            return
        if task.state == "running":
            self.pause_task(tid)
        elif task.state == "paused":
            self.resume_task(tid)
        elif task.state in ("done", "error", "cancelled"):
            self.remove_task(tid)

    def pause_task(self, tid):
        task = self._tasks.get(tid)
        if not task or task.state != "running" or task.cancel_event.is_set():
            return
        task.pause_event.set()
        proc = task.proc
        if task.kind == "convert" and proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        self._render_task(task)

    def resume_task(self, tid):
        task = self._tasks.get(tid)
        if not task or task.state != "paused":
            return
        task.pause_event.clear()
        task.cancel_event.clear()
        task.state = "queued"
        task.stage = "queued"
        task.percent = 0.0
        if tid not in self._resume_priority:
            self._resume_priority.append(tid)
        self._repack_queue()
        self._schedule()

    def cancel_task(self, tid):
        task = self._tasks.get(tid)
        if not task:
            return
        if task.state == "queued":
            task.state = "cancelled"
            task.stage = "cancelled"
            if tid in self._resume_priority:
                self._resume_priority.remove(tid)
            self._repack_queue()
        elif task.state == "paused":
            task.cancel_event.set()
            self._cleanup_task_files_async(task)
            task.state = "cancelled"
            task.stage = "cancelled"
            self._repack_queue()
        elif task.state == "running":
            task.cancel_event.set()
            proc = task.proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            self._render_task(task)

    def remove_task(self, tid):
        task = self._tasks.get(tid)
        if not task or task.state in ("running", "paused"):
            return
        self._destroy_task(tid)
        self._repack_queue()

    def _worker_main(self, tid):
        task = self._tasks.get(tid)
        if not task:
            return
        run_start = time.time()
        outcome = None
        error = None
        try:
            self._execute_task(task)
            task.elapsed_accum += time.time() - run_start
            if task.cancel_event.is_set():
                raise TaskCancelled()
            if task.pause_event.is_set():
                raise TaskPaused()
        except TaskPaused:
            task.elapsed_accum += time.time() - run_start
            outcome = "cancelled" if task.cancel_event.is_set() else "paused"
        except (TaskCancelled, yt_dlp.utils.DownloadCancelled):
            task.elapsed_accum += time.time() - run_start
            outcome = "cancelled"
        except TaskError as e:
            task.elapsed_accum += time.time() - run_start
            logging.error("task %s failed: %s", tid, e)
            outcome = "error"
            error = (e.kind, str(e))
        except Exception as e:
            task.elapsed_accum += time.time() - run_start
            if task.cancel_event.is_set():
                outcome = "cancelled"
            elif task.pause_event.is_set():
                outcome = "paused"
            else:
                logging.exception("task %s failed", tid)
                msg = str(e)
                logging.error("TASK_ERROR %s", msg)
                outcome = "error"
                error = ("drm" if "DRM" in msg.upper() else "generic", msg)

        # Cleanup runs *after* the except blocks above: leaving them drops the
        # raised exception, and gc.collect() breaks yt-dlp's traceback
        # reference cycles that would otherwise keep its .part file handle
        # open (Windows then refuses to delete or cleanly resume the file).
        if outcome is not None:
            gc.collect()
        if outcome is None:
            if task.tmpdir and os.path.isdir(task.tmpdir):
                self._rmtree_retry(task.tmpdir)
                task.tmpdir = None
            self.ui(self._on_task_done, tid, task.output_path,
                    task.elapsed_accum, task.meta)
        elif outcome == "cancelled":
            self._cleanup_task_files(task, remove_tmp=True, remove_output=True)
            self.ui(self._on_task_cancelled, tid)
        elif outcome == "paused":
            if task.kind == "convert":
                self._cleanup_task_files(task, remove_tmp=True, remove_output=True)
            self.ui(self._on_task_paused, tid)
        else:
            self._cleanup_task_files(task, remove_tmp=True,
                                     remove_output=(task.kind == "convert"))
            self.ui(self._on_task_error, tid, error[0], error[1])

    # ------------------------------------------------------------------
    # Worker callbacks (main thread)
    # ------------------------------------------------------------------
    def _on_task_done(self, tid, output_path, elapsed, meta):
        task = self._tasks.get(tid)
        if not task:
            return
        task.state = "done"
        task.stage = "done"
        task.percent = 100.0
        task.output_path = output_path
        task.elapsed_accum = elapsed
        task.meta = meta
        if self._open_after and output_path and os.path.isfile(output_path):
            self._open_path(output_path)
        self._repack_queue()
        self._schedule()

    def _open_path(self, path):
        try:
            if hasattr(os, "startfile"):
                os.startfile(path)
            else:
                subprocess.Popen([path], shell=True)
        except Exception as exc:
            logging.warning("could not open %s: %s", path, exc)

    def _open_task_file(self, tid, silent=False):
        task = self._tasks.get(tid)
        if not task:
            return False
        path = task.output_path
        if not path or not os.path.isfile(path):
            if not silent:
                self.set_form_msg("err_open_missing", color=self.danger)
            return False
        self._open_path(path)
        return True

    def _on_task_paused(self, tid):
        task = self._tasks.get(tid)
        if not task:
            return
        task.state = "paused"
        task.stage = "paused"
        self._repack_queue()
        self._schedule()

    def _on_task_error(self, tid, kind, message):
        task = self._tasks.get(tid)
        if not task:
            return
        task.state = "error"
        task.stage = "error"
        task.error_kind = kind
        task.error = message
        self._repack_queue()
        self._schedule()

    def _on_task_cancelled(self, tid):
        task = self._tasks.get(tid)
        if not task:
            return
        task.state = "cancelled"
        task.stage = "cancelled"
        self._repack_queue()
        self._schedule()

    def _apply_update(self, tid, kw):
        task = self._tasks.get(tid)
        if not task:
            return
        if kw.get("title"):
            task.title = kw["title"]
        if kw.get("percent") is not None:
            try:
                task.percent = max(0.0, min(100.0, float(kw["percent"])))
            except Exception:
                pass
        if "speed" in kw:
            task.speed_text = fmt_speed(kw["speed"]) if kw.get("speed") else ""
        if "eta" in kw:
            eta = kw.get("eta")
            task.eta_text = fmt_clock(eta) if isinstance(eta, (int, float)) and eta > 0 else ""
        if kw.get("stage"):
            task.stage = kw["stage"]
        if task.state == "running" or task.state == "queued":
            self._render_task(task)

    # ------------------------------------------------------------------
    # Task execution (worker thread)
    # ------------------------------------------------------------------
    def _emit_update(self, task, **kw):
        now = time.time()
        stage = kw.get("stage")
        urgent = kw.get("urgent") or (stage is not None and stage != task.stage)
        if not urgent and now - task.last_emit < 0.2:
            return
        task.last_emit = now
        self.ui(self._apply_update, task.tid, kw)

    def _check_control(self, task):
        if task.cancel_event.is_set():
            raise TaskCancelled()
        if task.pause_event.is_set():
            raise TaskPaused()

    def _cleanup_task_files(self, task, remove_tmp=True, remove_output=False):
        if remove_tmp or remove_output:
            gc.collect()
        if task.tmpdir and remove_tmp:
            self._rmtree_retry(task.tmpdir)
        if remove_output and task.output_path:
            for attempt in range(8):
                try:
                    if os.path.exists(task.output_path):
                        os.remove(task.output_path)
                    break
                except OSError as exc:
                    if attempt == 7:
                        logging.warning("could not remove partial output: %s", exc)
                    else:
                        time.sleep(0.2)

    def _execute_task(self, task):
        self._check_control(task)
        if task.kind == "convert":
            self._execute_convert(task)
            return
        if task.origin == "spotify" or is_spotify_url(task.input_value):
            task.stage = "resolving"
            self._emit_update(task, stage="resolving", urgent=True)
            title, artist = task.spotify_meta or (None, None)
            if not title:
                try:
                    tracks = spotify_tracks(task.input_value)
                except Exception as exc:
                    logging.warning("Spotify metadata failed: %s", exc)
                    tracks = []
                if not tracks:
                    raise TaskError("spotify_not_found")
                title, artist = tracks[0]
                task.spotify_meta = (title, artist)
            display = f"{title} — {artist}" if artist else title
            self._emit_update(task, title=display, urgent=True)
            self._check_control(task)
            last_error = None
            for candidate_url in self._iter_public_matches(task, title, artist):
                self._check_control(task)
                task.stage = "downloading"
                try:
                    self._execute_ytdlp(task, candidate_url, "audio",
                                        spotify_title=title, spotify_artist=artist)
                    return
                except (TaskPaused, TaskCancelled, TaskError):
                    raise
                except Exception as exc:
                    last_error = exc
                    logging.warning("Spotify candidate failed (%s): %s",
                                    candidate_url, exc)
                    self._cleanup_task_files(task, remove_tmp=True, remove_output=True)
                    task.tmpdir = None
                    task.output_path = None
                    task.percent = 0.0
                    self._check_control(task)
                    self._emit_update(task, stage="resolving", urgent=True)
            if last_error is not None:
                raise last_error
            raise TaskError("spotify_not_found")
        self._execute_ytdlp(task, task.input_value, task.kind)

    def _iter_public_matches(self, task, title, artist):
        main_artist = (artist or "").split(",")[0].strip()
        query = f"{title} {main_artist}".strip()
        self._emit_update(task, stage="resolving", urgent=True)
        for prefix in ("ytsearch1:", "scsearch1:"):
            self._check_control(task)
            try:
                opts = ydl_base_opts()
                opts["noplaylist"] = True
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(prefix + query, download=False)
                entries = [e for e in (info.get("entries") or []) if e] if info else []
                if entries:
                    e = entries[0]
                    url = e.get("webpage_url") or e.get("url")
                    if url:
                        logging.info("Spotify match (%s): %s -> %s", prefix, query, url)
                        yield url
            except (TaskPaused, TaskCancelled):
                raise
            except Exception as exc:
                logging.warning("search failed (%s): %s", prefix, exc)
            self._check_control(task)

    def _execute_ytdlp(self, task, url, effective_kind, spotify_title=None, spotify_artist=None):
        if ffmpeg_path is None:
            raise TaskError("ffmpeg_missing")
        folder = task.folder
        os.makedirs(folder, exist_ok=True)
        if not task.tmpdir:
            task.tmpdir = os.path.join(folder, ".skyv_tmp", f"task_{task.tid}")
        os.makedirs(task.tmpdir, exist_ok=True)

        opts = ydl_base_opts()
        opts.update({
            "outtmpl": "%(title).120s.%(ext)s",
            "paths": {"home": folder, "temp": task.tmpdir},
            "windowsfilenames": True,
            "continuedl": True,
            "retries": 3,
            "fragment_retries": 3,
            "progress_hooks": [],
            "postprocessor_hooks": [],
        })

        title_set = [bool(task.origin == "spotify" or effective_kind == "audio" and spotify_title)]
        if spotify_title:
            title_set[0] = True

        def hook(d):
            if task.cancel_event.is_set():
                raise TaskCancelled()
            status = d.get("status")
            if status == "downloading" and task.pause_event.is_set():
                raise TaskPaused()
            info = d.get("info_dict") or {}
            if not title_set[0] and info.get("title"):
                title_set[0] = True
                clean = clean_display(info.get("title")) or info.get("title")
                self._emit_update(task, title=clean, urgent=True)
            if status == "downloading":
                downloaded = d.get("downloaded_bytes") or 0
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                percent = None
                if total:
                    percent = downloaded / total * 100.0
                else:
                    fi, fc = d.get("fragment_index"), d.get("fragment_count")
                    if fi and fc:
                        percent = fi / fc * 100.0
                self._emit_update(task, stage="downloading", percent=percent,
                                   speed=d.get("speed"), eta=d.get("eta"))
            elif status == "finished":
                self._emit_update(task, stage="processing", percent=100.0,
                                  speed=None, eta=None, urgent=True)

        def pp_hook(d):
            if d.get("status") in ("started", "processing"):
                self._emit_update(task, stage="processing", urgent=False)

        opts["progress_hooks"] = [hook]
        opts["postprocessor_hooks"] = [pp_hook]

        if effective_kind == "audio":
            opts.update({
                "format": "bestaudio/best",
                "writethumbnail": True,
                "postprocessors": [
                    {"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                     "preferredquality": "192"},
                    {"key": "EmbedThumbnail"},
                    {"key": "FFmpegMetadata"},
                ],
                "postprocessor_args": {"ffmpeg": ["-id3v2_version", "3"]},
            })
        else:
            q = (task.quality or "").strip()
            if q.isdigit():
                fmt = (f"bestvideo[height<={q}][vcodec^=avc]+bestaudio[ext=m4a]"
                       f"/bestvideo[height<={q}]+bestaudio/best[height<={q}]/best")
            else:
                fmt = "bestvideo+bestaudio/best"
            opts.update({
                "format": fmt,
                "merge_output_format": "mp4",
            })

        self._check_control(task)
        task.stage = "downloading"
        self._emit_update(task, stage="downloading", urgent=True)
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            output = resolve_final_path(ydl, info, "2" if effective_kind == "audio" else "1")
        task.output_path = output
        self._check_control(task)

        if effective_kind == "audio":
            self._emit_update(task, stage="tagging", urgent=True)
            if task.origin == "spotify":
                hint = spotify_artist
                meta_title = spotify_title or info.get("title")
            else:
                hint = (info.get("artist") or info.get("uploader")
                        or info.get("channel") or info.get("creator"))
                meta_title = info.get("title")
                if not title_set[0] and info.get("title"):
                    clean = clean_display(info.get("title")) or info.get("title")
                    self._emit_update(task, title=clean, urgent=True)
            meta = enrich_music_metadata(meta_title, hint)
            if meta:
                apply_mp3_tags(output, meta)
            task.meta = meta

    def _execute_convert(self, task):
        if ffmpeg_path is None:
            raise TaskError("ffmpeg_missing")
        input_val = task.input_value
        if not os.path.isfile(input_val):
            raise TaskError("missing_file")
        self._check_control(task)
        has_audio, has_video, duration = probe_media(input_val)
        if not has_audio:
            raise TaskError("no_audio")
        base_name = os.path.splitext(os.path.basename(input_val))[0]
        output_audio = os.path.join(task.folder, f"{base_name}.mp3")
        if os.path.abspath(input_val) == os.path.abspath(output_audio):
            output_audio = os.path.join(task.folder, f"{base_name}_audio.mp3")
        task.output_path = output_audio
        self._emit_update(task, stage="converting", percent=0.0, urgent=True)

        if has_video:
            # One embedded cover image; seeking 1s unless the clip is short.
            # Never add -frames:v 1 here (truncates output to ~0.05s).
            seek = "00:00:01" if (duration is None or duration > 1) else "00:00:00"
            cmd = [ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error",
                   "-progress", "pipe:1", "-nostats",
                   "-ss", seek, "-i", input_val,
                   "-i", input_val,
                   "-map", "0:a", "-map", "1:v:0",
                   "-acodec", "libmp3lame", "-ab", "192k",
                   "-id3v2_version", "3",
                   "-disposition:v:0", "attached_pic",
                   output_audio]
        else:
            cmd = [ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error",
                   "-progress", "pipe:1", "-nostats",
                   "-i", input_val,
                   "-map", "0:a",
                   "-acodec", "libmp3lame", "-ab", "192k",
                   "-id3v2_version", "3",
                   output_audio]

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        task.proc = proc
        err_lines = []

        def read_err():
            try:
                for raw_line in iter(proc.stderr.readline, b""):
                    s = raw_line.decode("utf-8", "ignore").strip()
                    if s:
                        err_lines.append(s)
                        if len(err_lines) > 40:
                            del err_lines[:10]
            except Exception:
                pass

        err_thread = threading.Thread(target=read_err, daemon=True)
        err_thread.start()
        try:
            for raw_line in iter(proc.stdout.readline, b""):
                if task.cancel_event.is_set():
                    proc.terminate()
                    raise TaskCancelled()
                if task.pause_event.is_set():
                    proc.terminate()
                    raise TaskPaused()
                line = raw_line.decode("utf-8", "ignore").strip()
                if line.startswith("out_time_us="):
                    try:
                        us = int(line.split("=", 1)[1])
                        if duration and duration > 0:
                            pct = min(99.0, max(0.0, (us / 1_000_000.0) / duration * 100.0))
                            self._emit_update(task, stage="converting", percent=pct)
                    except ValueError:
                        pass
            proc.wait()
        finally:
            task.proc = None
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            try:
                err_thread.join(timeout=1.5)
            except Exception:
                pass
            for stream in (proc.stdout, proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass

        if task.cancel_event.is_set():
            raise TaskCancelled()
        if task.pause_event.is_set():
            raise TaskPaused()
        if proc.returncode != 0:
            msg = ("\n".join(err_lines) or "ffmpeg failed").encode("utf-8", "ignore")
            raise RuntimeError(ffmpeg_error_message(msg))

        self._check_control(task)
        self._emit_update(task, stage="tagging", percent=100.0, urgent=True)
        source_meta = enrich_music_metadata(base_name)
        if source_meta:
            apply_mp3_tags(output_audio, source_meta)
            task.meta = source_meta

    # ------------------------------------------------------------------
    # Task card rendering
    # ------------------------------------------------------------------
    def _create_task_card(self, task):
        card = tk.Frame(self.queue_list, bg=self.FIELD, highlightbackground=self.LINE,
                        highlightthickness=1)
        top = tk.Frame(card, bg=self.FIELD)
        top.pack(fill="x", padx=12, pady=(9, 2))
        _ar = self.lang == "ar"
        _tc = 3 if _ar else 0   # title column (start side)
        _bc = 2 if _ar else 1   # badge
        _ac = 1 if _ar else 2   # action
        _cc = 0 if _ar else 3   # cancel (end side)
        top.grid_columnconfigure(_tc, weight=1)
        title = tk.Label(top, bg=self.FIELD, fg=self.TEXT, font=("Segoe UI", 10, "bold"),
                         anchor="e" if _ar else "w")
        title.grid(row=0, column=_tc, sticky="e" if _ar else "w")
        badge = tk.Label(top, bg=self.chip_bg, fg=self.accent_soft,
                         font=("Segoe UI", 8, "bold"), padx=7, pady=2)
        badge.grid(row=0, column=_bc, padx=(8, 8))
        action_btn = tk.Button(
            top, font=("Segoe UI", 8, "bold"), relief="flat", bd=0, cursor="hand2",
            bg=self.chip_bg, fg=self.TEXT, activebackground=self.FIELD_hover,
            activeforeground=self.TEXT, disabledforeground=self.MUTED, padx=10, pady=2,
            command=lambda tid=task.tid: self._on_task_action(tid))
        action_btn.grid(row=0, column=_ac, padx=(4, 0) if _ar else (0, 4))
        cancel_btn = tk.Button(
            top, font=("Segoe UI", 8, "bold"), relief="flat", bd=0, cursor="hand2",
            bg=self.danger_bg, fg=theme.TEXT, activebackground=theme.RED,
            activeforeground=theme.ON_ACCENT, disabledforeground=self.MUTED,
            padx=10, pady=2, command=lambda tid=task.tid: self.cancel_task(tid))
        cancel_btn.grid(row=0, column=_cc)
        mid = tk.Frame(card, bg=self.FIELD)
        mid.pack(fill="x", padx=12, pady=(2, 4))
        status = tk.Label(mid, bg=self.FIELD, fg=self.MUTED, font=("Segoe UI", 8),
                          anchor="e" if _ar else "w")
        status.pack(side="right" if _ar else "left", fill="x", expand=True)
        pct = tk.Label(mid, bg=self.FIELD, fg=self.TEXT, font=("Segoe UI", 8, "bold"),
                       anchor="w" if _ar else "e", width=5)
        pct.pack(side="left" if _ar else "right")
        bar = ttk.Progressbar(card, mode="determinate", maximum=100,
                              style=self.bar_style["idle"])
        bar.pack(fill="x", padx=12, pady=(0, 10))
        self._task_widgets[task.tid] = {
            "card": card, "title": title, "badge": badge, "status": status,
            "pct": pct, "bar": bar, "action": action_btn, "cancel": cancel_btn,
        }

    def _task_error_text(self, task, t):
        kind = task.error_kind
        if kind == "drm":
            return t["err_drm"]
        if kind == "missing_file":
            return t["err_missing_file"]
        if kind == "no_audio":
            return t["err_no_audio"]
        if kind == "ffmpeg_missing":
            return t["err_ffmpeg"]
        if kind == "spotify_not_found":
            return t["err_spotify_nf"]
        return shorten(task.error or "error", 85)

    def _render_task(self, task):
        w = self._task_widgets.get(task.tid)
        if not w:
            return
        t = self.t()
        title = task.title or (
            os.path.basename(task.input_value) if task.kind == "convert"
            else (urllib.parse.urlparse(task.input_value).netloc or "skyV"))
        w["title"].config(text=shorten(title, 42))

        if task.origin == "spotify":
            badge = t["badge_spotify"]
        elif task.kind == "video":
            q = f"{task.quality}p" if task.quality else t["badge_best"]
            badge = f"{t['badge_video']} · {q}"
        elif task.kind == "audio":
            badge = t["badge_audio"]
        else:
            badge = t["badge_convert"]
        w["badge"].config(text=badge)

        state = task.state
        pct_value = 0.0
        pct_text = ""
        style = self.bar_style["idle"]
        border = self.LINE
        action_text, action_enabled, action_visible = "", True, True
        cancel_text, cancel_enabled, cancel_visible = t["btn_cancel"], True, True
        status_color = self.MUTED

        if state == "queued":
            pos = task.wait_pos
            status = f"{t['st_waiting']} · #{pos}" if pos else t["st_waiting"]
            pct_text = "0%"
            pct_value = 0.0
            action_visible = False
        elif state == "running":
            border = self.accent
            status_color = self.accent_soft
            style = self.bar_style["accent"]
            pct_value = task.percent
            pct_text = f"{int(round(task.percent))}%"
            if task.cancel_event.is_set():
                status = t["st_cancelling"]
                status_color = self.warning
                action_enabled = False
                cancel_text = t["st_cancelling"]
                cancel_enabled = False
            elif task.stage in ("processing", "tagging"):
                status = t["st_processing"] if task.stage == "processing" else t["st_tagging"]
                pct_text = "100%"
                pct_value = 100.0
            elif task.stage in ("resolving", "searching", "starting"):
                status = t["st_resolving"]
                pct_text = ""
            elif task.stage == "converting":
                status = t["st_converting"]
                if task.pause_event.is_set():
                    status = t["st_pausing"]
                    action_enabled = False
                parts = [status]
                if task.percent > 0:
                    parts.append(f"{task.percent:.0f}%")
                status = " · ".join(parts)
            else:
                status = t["st_pausing"] if task.pause_event.is_set() else t["st_downloading"]
                if task.pause_event.is_set():
                    action_enabled = False
                parts = [status]
                if task.percent > 0:
                    parts.append(f"{task.percent:.1f}%")
                if task.speed_text:
                    parts.append(task.speed_text)
                if task.eta_text:
                    parts.append(f"{t['eta_prefix']} {task.eta_text}")
                status = " · ".join(parts)
            action_text = t["btn_pause"]
        elif state == "paused":
            border = self.warning
            style = self.bar_style["paused"]
            status = t["st_paused"]
            status_color = self.warning
            pct_value = task.percent
            pct_text = f"{int(round(task.percent))}%" if task.percent > 0 else ""
            action_text = t["btn_resume"]
        elif state == "done":
            border = self.success
            style = self.bar_style["done"]
            status = f"{t['st_done']} · {fmt_clock(task.elapsed_accum)}"
            status_color = self.success
            pct_value = 100.0
            pct_text = "100%"
            if task.output_path and os.path.isfile(task.output_path):
                action_text = t["btn_open"]
            else:
                action_text = t["btn_remove"]
            cancel_visible = False
        elif state == "error":
            style = self.bar_style["error"]
            status = f"{t['st_error']} · {self._task_error_text(task, t)}"
            status_color = self.danger
            pct_value = task.percent
            pct_text = "—" if task.percent <= 0 else f"{int(round(task.percent))}%"
            action_text = t["btn_remove"]
            cancel_visible = False
        else:  # cancelled
            status = t["st_cancelled"]
            status_color = self.MUTED
            pct_text = "—"
            action_text = t["btn_remove"]
            cancel_visible = False

        w["card"].config(highlightbackground=border)
        w["status"].config(text=shorten(status, 78), fg=status_color)
        w["pct"].config(text=pct_text)
        w["bar"].config(style=style, value=pct_value)
        w["action"].config(text=action_text, state=tk.NORMAL if action_enabled else tk.DISABLED)
        if state == "done" and task.output_path and os.path.isfile(task.output_path):
            w["action"].config(
                command=lambda tid=task.tid, task=task: self._open_task_file(tid))
        else:
            w["action"].config(
                command=lambda tid=task.tid: self._on_task_action(tid))
        if action_visible:
            w["action"].grid()
        else:
            w["action"].grid_remove()
        w["cancel"].config(text=cancel_text,
                           state=tk.NORMAL if cancel_enabled else tk.DISABLED)
        if cancel_visible:
            w["cancel"].grid()
        else:
            w["cancel"].grid_remove()

    def _ordered_task_ids(self):
        order = [tid for tid in self._order if tid in self._tasks]
        running = [tid for tid in order if self._tasks[tid].state == "running"]
        paused = [tid for tid in order if self._tasks[tid].state == "paused"]
        # Resumed tasks jump ahead of regular waiting tasks in _schedule(), so
        # show them first (and number them) to keep the UI order truthful.
        queued = [tid for tid in self._resume_priority
                  if tid in self._tasks and self._tasks[tid].state == "queued"]
        priority_set = set(queued)
        queued.extend(tid for tid in order
                      if self._tasks[tid].state == "queued" and tid not in priority_set)
        finished = [tid for tid in order
                    if self._tasks[tid].state in ("done", "error", "cancelled")]
        return running + paused + queued + finished

    def _update_queue_header(self):
        t = self.t()
        tasks = list(self._tasks.values())
        running = sum(1 for x in tasks if x.state == "running")
        paused = sum(1 for x in tasks if x.state == "paused")
        waiting = sum(1 for x in tasks if x.state == "queued")
        parts = [f"{t['q_active']} {running}/{MAX_CONCURRENT}"]
        if paused:
            parts.append(f"{t['q_paused']} {paused}")
        if waiting:
            parts.append(f"{t['q_waiting']} {waiting}")
        self.queue_counts_lbl.config(text="  ·  ".join(parts))

    def _repack_queue(self):
        ordered = self._ordered_task_ids()
        wait_pos = 0
        for tid in ordered:
            task = self._tasks[tid]
            if task.state == "queued":
                wait_pos += 1
                task.wait_pos = wait_pos
            else:
                task.wait_pos = 0
        if not ordered:
            self.empty_lbl.pack(pady=80)
        else:
            self.empty_lbl.pack_forget()
            for tid in ordered:
                w = self._task_widgets.get(tid)
                if w:
                    w["card"].pack_forget()
            for tid in ordered:
                w = self._task_widgets.get(tid)
                if w:
                    w["card"].pack(fill="x", padx=8, pady=4)
        for tid in ordered:
            self._render_task(self._tasks[tid])
        self._update_queue_header()
        try:
            self.queue_list.update_idletasks()
            self.queue_canvas.configure(scrollregion=self.queue_canvas.bbox("all"))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Auto-update (background — never blocks the UI)
    # ------------------------------------------------------------------
    def _start_update_check(self):
        self._update_check_job = None
        if self._closing:
            return
        threading.Thread(target=self._update_check_worker, daemon=True).start()

    def _update_check_worker(self):
        info = check_for_update()
        self.ui(self._on_update_info, info)

    def _show_update_icon(self):
        btn = getattr(self, "update_btn", None)
        if btn is None:
            return
        try:
            if not btn.winfo_manager():
                _ar = self.lang == "ar"
                btn.pack(side="left" if _ar else "right",
                         padx=(10, 0) if _ar else (0, 10))
        except Exception:
            pass

    def _on_update_icon(self):
        if self._closing or not getattr(self, "_upd_info", None):
            return
        self._ask_update()

    def _ask_update(self):
        info = self._upd_info
        if not info:
            return
        latest, asset_url = info[0], info[1]
        epoch = info[2] if len(info) > 2 else 0
        t = self.t()
        blocked = bool(getattr(self, "_upd_blocked", False))
        msg = t["update_blocked"] if blocked else t["update_available"].format(v=latest)
        if not messagebox.askyesno(t["update_title"], msg, parent=self.root):
            if not blocked and epoch:
                # Remember this generation was declined; a NEWER asset later
                # re-prompts and then blocks until updated.
                self._upd_seen = epoch
                self._save_settings()
            return
        if epoch:
            self._upd_seen = epoch
        self._show_update_dialog(t)
        threading.Thread(target=self._update_install_worker,
                         args=(asset_url,), daemon=True).start()

    def _on_update_info(self, info):
        if not info or self._closing:
            return
        self._upd_info = info
        epoch = info[2] if len(info) > 2 else 0
        # Blocked only when a newer asset exists beyond the one already
        # declined (seen > 0 and current asset is newer than it).
        self._upd_blocked = bool(epoch and self._upd_seen and epoch > self._upd_seen)
        self._show_update_icon()
        self._ask_update()

    def _show_update_dialog(self, t):
        try:
            dlg = tk.Toplevel(self.root)
            dlg.title(t["update_title"])
            dlg.configure(bg=self.PANEL)
            dlg.resizable(False, False)
            dlg.transient(self.root)
            tk.Label(dlg, text=t["update_downloading"], font=("Segoe UI", 10),
                     bg=self.PANEL, fg=self.TEXT).pack(padx=22, pady=(16, 8))
            bar = ttk.Progressbar(dlg, mode="indeterminate", length=340, maximum=100)
            bar.pack(padx=22, pady=(0, 10))
            bar.start(12)
            lbl = tk.Label(dlg, text="", font=("Segoe UI", 8),
                           bg=self.PANEL, fg=self.MUTED)
            lbl.pack(padx=22, pady=(0, 14))
            dlg.update_idletasks()
            try:
                x = self.root.winfo_rootx() + (self.root.winfo_width() - dlg.winfo_reqwidth()) // 2
                y = self.root.winfo_rooty() + (self.root.winfo_height() - dlg.winfo_reqheight()) // 3
                dlg.geometry(f"+{max(0, x)}+{max(0, y)}")
            except Exception:
                pass
            self._update_dialog = dlg
            self._update_bar = bar
            self._update_lbl = lbl
        except Exception as exc:
            logging.warning("update dialog failed: %s", exc)

    def _on_update_progress(self, done, total):
        bar = self._update_bar
        if bar is None:
            return
        try:
            if total:
                pct = max(0.0, min(100.0, done / total * 100.0))
                if str(bar.cget("mode")) != "determinate":
                    bar.stop()
                    bar.configure(mode="determinate")
                bar.configure(value=pct)
                self._update_lbl.config(
                    text=f"{done / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB")
            else:
                self._update_lbl.config(text=f"{done / (1024 * 1024):.1f} MB")
        except Exception:
            pass

    def _update_install_worker(self, asset_url):
        ok = install_update(asset_url,
                            progress=lambda d, tot: self.ui(self._on_update_progress, d, tot))
        self.ui(self._on_update_result, ok)

    def _destroy_update_dialog(self):
        dlg = self._update_dialog
        self._update_dialog = None
        self._update_bar = None
        self._update_lbl = None
        if dlg is not None:
            try:
                dlg.destroy()
            except Exception:
                pass

    def _on_update_result(self, ok):
        self._destroy_update_dialog()
        if self._closing:
            return
        t = self.t()
        if ok:
            messagebox.showinfo(t["update_title"], t["update_installed"],
                                parent=self.root)
            self._save_settings()
            self._shutdown_ui()
        else:
            messagebox.showerror(t["update_title"], t["update_failed"],
                                 parent=self.root)

    # ------------------------------------------------------------------
    # Closing
    # ------------------------------------------------------------------
    def _shutdown_ui(self):
        self._closing = True
        for attr in ("_poll_job", "_update_check_job"):
            job = getattr(self, attr, None)
            setattr(self, attr, None)
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def on_close(self):
        if self._closing:
            return
        if self._update_dialog is not None:
            t = self.t()
            messagebox.showinfo(t["update_title"], t["update_downloading"],
                                parent=self.root)
            return
        active = [x for x in self._tasks.values()
                  if x.state in ("running", "queued", "paused")]
        if active:
            t = self.t()
            if not messagebox.askyesno(t["exit_title"],
                                       t["exit_ask"].format(n=len(active))):
                return
            for task in active:
                task.cancel_event.set()
                proc = task.proc
                if proc is not None and proc.poll() is None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
        self._save_settings()
        self._shutdown_ui()


# ---------------------------------------------------------------------------
# 9. Single-instance mutex + entry point
# ---------------------------------------------------------------------------
_SINGLE_INSTANCE_MUTEX = None
_WINDOW_TITLE = "skyV"
_ERROR_ALREADY_EXISTS = 183


def ensure_single_instance():
    """Allow only one skyV instance; focus the existing window instead."""
    global _SINGLE_INSTANCE_MUTEX
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        _SINGLE_INSTANCE_MUTEX = kernel32.CreateMutexW(
            None, False, r"Local\skyV_single_instance_v3")
        if ctypes.get_last_error() != _ERROR_ALREADY_EXISTS:
            return True

        logging.info("second instance refused — skyV is already open")
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.IsIconic.argtypes = (ctypes.c_void_p,)
        user32.ShowWindow.argtypes = (ctypes.c_void_p, ctypes.c_int)
        user32.SetForegroundWindow.argtypes = (ctypes.c_void_p,)
        user32.FlashWindow.argtypes = (ctypes.c_void_p, ctypes.c_int)
        hwnd = user32.FindWindowW(None, _WINDOW_TITLE)
        if hwnd:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)
            if not user32.SetForegroundWindow(hwnd):
                user32.FlashWindow(hwnd, True)
        return False
    except Exception as e:
        logging.warning("single-instance check failed: %s", e)
        return True


if __name__ == "__main__":
    cleanup_old_update()
    if not ensure_single_instance():
        sys.exit(0)
    root = tk.Tk()
    app = SkyVDownloaderApp(root)
    root.mainloop()
