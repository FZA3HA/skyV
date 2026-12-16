import os
import sys
import queue
import logging
import shutil
import tempfile
import re
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

# --- منع نوافذ CMD عند تشغيل العمليات الفرعية (deno/ffmpeg) -----------------
# لازم هذا الإصلاح يسبق `import yt_dlp` تماماً: صنف yt_dlp.utils.Popen يُعرَّف
# وقت الاستيراد ويُرث من subprocess.Popen — فلو عُدّل بعده ما ورث الإصلاح.
# بدونه يفتح ويندوز نافذة "سطر أوامر" لكل عملية فرعية (deno لتحديات يوتيوب،
# ffmpeg للتحويل) لأن الأب برنامج GUI بلا console — وهي "شاشة CMD" التي
# يراها المستخدم. الإطار CREATE_NO_WINDOW يمنع تخصيص نافذة أصلاً.
import subprocess

if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
    _BasePopen = subprocess.Popen

    class _NoConsolePopen(_BasePopen):
        """Popen يمنع تخصيص نافذة CMD للعمليات الفرعية."""

        def __init__(self, *args, **kwargs):
            flag = subprocess.CREATE_NO_WINDOW
            if len(args) >= 14:      # creationflags كمعامل موضعي (نادر جداً)
                positional = list(args)
                positional[13] = (positional[13] or 0) | flag
                args = tuple(positional)
            else:
                kwargs["creationflags"] = (kwargs.get("creationflags") or 0) | flag
            super().__init__(*args, **kwargs)

    subprocess.Popen = _NoConsolePopen

import yt_dlp
import imageio_ffmpeg
import webbrowser
import urllib.request
import urllib.parse
import json
from difflib import SequenceMatcher
import subprocess
import ctypes

try:
    ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
except Exception as _ffmpeg_err:  # لا نريد انهيار التطبيق عند الاستيراد
    ffmpeg_path = None
    logging.warning("ffmpeg unavailable: %s", _ffmpeg_err)


# ---------------------------------------------------------------------------
# السجل (log) — حتى تظهر الأخطاء داخل ملف عند تشغيل الـ exe بدون console
# ---------------------------------------------------------------------------
def _setup_logging():
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(os.path.dirname(sys.executable))
    candidates.append(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(tempfile.gettempdir())
    for folder in candidates:
        try:
            log_path = os.path.join(folder, "skyV.log")
            # encoding="utf-8" ضروري: بدونه يستخدم FileHandler ترميز نظام الـ ANSI
            # (cp1252) مع errors='backslashreplace' فتتحول الرسائل العربية إلى
            # escapes غير مقروءة مثل م\u0644\u0641 بدل "ملف".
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
    """توجيه رسائل yt-dlp إلى ملف السجل بدل ضياعها في الـ console."""

    def debug(self, msg):
        logging.debug("%s", msg)

    def info(self, msg):
        logging.info("%s", msg)

    def warning(self, msg):
        logging.warning("%s", msg)

    def error(self, msg):
        logging.error("%s", msg)


def _deno_candidates():
    """مسارات شائعة لتثبيت Deno (تسهّل الاختبار وإصلاحات PATH المؤجّلة)."""
    out = []
    local = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("PROGRAMFILES", "")
    pf86 = os.environ.get("PROGRAMFILES(X86)", "")
    if local:
        out.append(os.path.join(local, "Microsoft", "WinGet", "Links"))
        out.append(os.path.join(local, "Deno"))
        out.append(os.path.join(local, "Programs", "deno"))
        # WinGet يضع الحزم أحياناً داخل مجلد Packages/<id>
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
    """تفعيل كل محركات JavaScript المتاحة لحل تحديات يوتيوب (سبب الجودات المنخفضة).

    الصيغة المطلوبة في yt-dlp: {runtime: {'path': ...}} وليس {runtime: path}.
    """
    found = {}
    for name in ("deno", "node", "bun", "quickjs"):
        path = shutil.which(name)
        if not path:
            # بحث إضافي في المسارات الشائعة عند تأخر تحديث PATH
            for folder in _deno_candidates():
                exe = os.path.join(folder, f"{name}.exe")
                if os.path.isfile(exe):
                    path = exe
                    break
        if path:
            found[name] = {'path': path}
    if not found:
        # نترك yt-dlp يبحث في PATH بنفسه (سلوك افتراضي)
        found['deno'] = {'path': None}
    return found


def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        # استخدام مجلد الملف نفسه بدل المجلد الحالي (كان سبب ضياع الأيقونة)
        base_path = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base_path, relative_path)


def probe_media(path):
    """فحص مسارات الصوت/الفيديو والمدة باستخدام ffmpeg بدون ترميز."""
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
        # سلوك احتياطي = السلوك القديم (فيديو + صوت)
        return True, True, None

    has_audio = "Audio:" in text
    has_video = "Video:" in text
    duration = None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+)", text)
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    return has_audio, has_video, duration


def ffmpeg_error_message(stderr_bytes):
    """استخراج رسالة خطأ مفهومة من ffmpeg بدل 'exit status 1' فقط."""
    lines = [l.strip() for l in stderr_bytes.decode("utf-8", "ignore").splitlines() if l.strip()]
    for line in reversed(lines):
        low = line.lower()
        if "error" in low or "no such" in low or "does not" in low or "invalid" in low:
            return line
    return lines[-1] if lines else "ffmpeg failed"


def resolve_final_path(ydl, info_dict, choice):
    """المسار النهائي الحقيقي للملف بعد الدمج/التحويل (يحل مشكلة الفتح التلقائي)."""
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


# ==================== التعرّف على المغني والألبوم ====================

# كلمات/وصف لا علاقة لها باسم الأغنية: [Official Video] (Lyrics) ft. ...
_DESC_NOISE = re.compile(
    r"\s*[\(\[]\s*(official(\s*(music)?)?\s*(video|audio)|music\s*video"
    r"|lyric(\s*video)?|lyrics|visuali[sz]er|video\s*clip|clip|audio"
    r"|hd|hq|4k|official)\s*[\)\]]", re.IGNORECASE)

_SEARCH_NOISE = re.compile(
    r"\b(official(\s*(music)?)?\s*(video|audio)?|music\s*video|lyric(\s*video)?"
    r"|lyrics|visuali[sz]er|remaster(ed)?|video|audio|clip|ft|feat|featuring"
    r"|hd|hq|4k)\b", re.IGNORECASE)


def clean_display(s):
    """عنوان نظيف للعرض: يزيل الاقتباسات ووصف الفيديو فقط (يبقي مثل (Live))."""
    if not s:
        return ""
    s = str(s).strip().strip('"“”«»')
    s = _DESC_NOISE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip(" -–—\t")


def strip_noise(s):
    """نص موحّد للمقارنة: صغير، بلا أقواس/ترقيم/كلمات ضوضاء."""
    if not s:
        return ""
    s = str(s).lower()
    s = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", s)
    s = _SEARCH_NOISE.sub(" ", s)
    s = re.sub(r"[^0-9a-z\u0600-\u06ff\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def split_artist_song(title):
    """'Luis Fonsi - Despacito' -> ('Luis Fonsi', 'Despacito')، وإلا (None, العنوان)."""
    t = clean_display(title)
    for sep in (" - ", " \u2013 ", " \u2014 "):
        if sep in t:
            a, _, s = t.partition(sep)
            if a.strip() and s.strip():
                return a.strip(), s.strip()
    return None, t


def search_itunes(term, limit=10, timeout=6):
    """iTunes Search API — مجاني ومفتوح بلا مفتاح. يُفشل بأمان إلى قائمة فارغة."""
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
    except Exception as e:          # بلا شبكة / مهلة / أي خطأ -> نتجاهل بأمان
        logging.debug("iTunes lookup skipped: %s", e)
        return []


_ANNOT = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")


def song_core(s):
    """اسم الأغنية بدون الأسماء المضافة (ft./feat.) — مقارنة أنظف واستعلام أدق."""
    if not s:
        return ""
    t = clean_display(s)
    t = re.sub(r"\s*[\(\[]\s*(?:ft|feat|featuring)\.?[^\)\]]*[\)\]]", " ", t, flags=re.I)
    t = re.sub(r"\s+(?:ft|feat|featuring)\.?\s+.*$", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" -–—\t")
    return t or clean_display(s)


def annotation_penalty(track, song):
    """عقوبة الإصدارات المختلفة — (Versión X) (Remix) (Live) غير مذكورة في الأغنية.

    بدونها تحصل كل نسخة على نفس الدرجة (لأن الأقواس تُحذف عند المقارنة) فيفوز
    الأول عشوائياً ويُكتب ألبوم أغنية منفردة بدل الألبوم الأصلي.
    """
    def words(text):
        found = set()
        for group in _ANNOT.findall(text or ""):
            found |= set(strip_noise(group).split())
        return found

    extra = words(track) - words(song)
    return min(0.30, 0.08 * len(extra))


def match_score(item, song, hint):
    """درجة تطابق نتيجة iTunes (0..1).

    المغني حارس قاطع: إن لم يطابق المغني المرجو نُرجع 0 — هذا يمنع كتابة
    ألبوم نسخة غلاف/ريمكس على أغنية أصلية (حدث فعلياً مع Tame Impala).
    """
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
    """أفضل نتيجة تطابق موثوقة، أو None إن لم تكن متأكدة."""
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
    """يستخرج (المغني + الألبوم + عنوان الأغنية + النوع + السنة).

    يكتب فقط ما أُكِّد — ولا يخمّن أبداً:
      * بلا اسم مغني معلوم => لا يبحث إطلاقاً (لأن أي ألبوم قد يكون خاطئاً).
      * أي خطأ شبكة => يُتجاهَل وتعمل القيم الاحتياطية من العنوان/القناة.
    """
    split_artist, song = split_artist_song(title)
    song_disp = song or ""
    hint = (split_artist or str(artist_hint or "")).strip() or None

    # 1) من صيغة 'مغني - أغنية' في العنوان — موثوق بلا شبكة
    meta = ({"title": song_disp, "artist": split_artist, "album_artist": split_artist}
            if (split_artist and song_disp) else {})

    # 2) بلا اسم مغني لا نبحث (لا نريد ألبوماً خاطئاً)
    if not hint or not strip_noise(song_disp):
        return {k: v for k, v in meta.items() if v}

    # 3) بحث موثّق يعطي الألبوم والنوع والسنة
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
    """يكتب وسوم ID3 بـ mutagen: سريع، بلا إعادة ترميز، ويحافظ على صورة الغلاف."""
    if not meta or not path or not str(path).lower().endswith(".mp3"):
        return False
    if not os.path.exists(path):
        return False
    try:
        from mutagen.id3 import (ID3, ID3NoHeaderError, TIT2, TPE1, TALB,
                                 TPE2, TRCK, TCON, TDRC)
    except Exception as e:
        logging.warning("mutagen غير متاح، لن تُكتب الوسوم: %s", e)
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
                # encoding=1 (UTF-16) صالح في ID3v2.3 و v2.4 ويدعم العربية
                tags.add(cls(encoding=1, text=[str(value)]))
                written.append(f"{key}={value}")
            except Exception as e:
                logging.debug("تعذّر كتابة الوسم %s: %s", key, e)
        if not written:
            return False
        tags.save(path)          # لا يمسّ تدفّق الصوت ولا إطار الغلاف APIC
        logging.info("metadata written: %s", "; ".join(written))
        return True
    except Exception as e:
        logging.warning("metadata write failed: %s", e)
        return False


class SkyVDownloaderApp:
    def __init__(self, root):
        self.root = root
        self.root.title("skyV")
        self.root.geometry("640x800")
        self.root.resizable(True, True)
        self.root.minsize(580, 720)

        # طابور آمن لإجراء عمليات الواجهة من الـ threads على الـ main thread فقط
        self._ui_queue = queue.Queue()
        self._fetch_job = None
        self._fetch_seq = 0
        self._resolutions = []
        # إلغاء التحميل: Event يتشاركه الـ main thread مع thread التنزيل
        self._cancel_event = threading.Event()
        self._ffmpeg_proc = None

        try:
            icon_path = resource_path("icon.ico")
            if os.path.exists(icon_path):
                myappid = 'fza3ha.skyv.desktop.utility.1.0'
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
                self.root.iconbitmap(icon_path)
                self.root.after(200, lambda: self.refresh_window_icon(icon_path))
        except Exception as e:
            logging.info("icon note: %s", e)

        self.last_url = ""

        self.texts = {
            "عربي": {
                "title": "skyV",
                "subtitle": "نظام ذكي لتحميل وتحويل الوسائط الرقمية",
                "lang_label": "اللغة:",
                "url_label": "رابط الفيديو / الأغنية (من الإنترنت):",
                "local_label": "اختر ملف الفيديو لاستخراج الصوت:",
                "browse_btn": "تصفح 📁",
                "paste_btn": "لصق 📋",
                "type_label": "اختر نوع العملية:",
                "opt1": "فيديو",
                "opt2": "صوت",
                "opt3": "تحويل فيديو إلى صوت",
                "quality_label": "اختر جودة الفيديو:",
                "download_btn": "ابدأ التنزيل",
                "cancel_btn": "إلغاء التحميل ✖",
                "status_wait": "في انتظار الرابط أو الملف...",
                "status_cancelled": "✖ تم إلغاء التحميل.",
                "cancel_title": "تأكيد الإلغاء",
                "cancel_ask": "هل تريد إلغاء التحميل الجاري؟",
                "folder_title": "اختر مجلد الحفظ",
                "msg_no_url": "الرجاء وضع الرابط أو اختيار الملف أولاً!",
                "msg_clipboard": "الحافظة فارغة!",
                "msg_success": "تمت العملية بنجاح",
                "fetch_loading": "🔍 جاري اكتشاف كل الجودات المتاحة...",
                "fetch_ready": "✨ تم فحص الرابط وإظهار الجودات!",
                "fetch_error": "⚠️ تعذّر جلب الجودات — تحقق من الرابط أو الاتصال",
                "check_conn": "🔍 جاري التحقق من الاتصال بالإنترنت...",
                "err_title": "تنبيه انقطاع الإنترنت أو خطأ",
                "no_internet_msg": "عذراً يا صاحبي، جهازك غير متصل بالإنترنت حالياً! 🔌",
                "err_text": "حدث خطأ:\n",
                "drm_msg": (
                    "الموقع ده محمي بحقوق رقمية (DRM) ومش ممكن تحميل الصوت منه.\n\n"
                    "البدائل:\n"
                    "• دوّر على نفس الأغنية على يوتيوب أو ساوندكلاود وحط الرابط هنا.\n"
                    "• استخدم التحميل الرسمي في تطبيق الموقع نفسه."),
                "watermark_prefix": "",
                "email": "تواصل مع المطور",
                "contact_url": "https://fza3ha.github.io/",
                "help_title": "مميزات التطبيق",
                "help_text": (
                    "1. تحميل الفيديو بجودات متعددة (تُكتشف تلقائياً من الرابط).\n"
                    "2. تحميل الصوت MP3 مع دمج صورة الأغنية (الغلاف) تلقائياً.\n"
                    "3. تحويل ملف فيديو محلي إلى MP3 مع الغلاف والوقت كاملاً.\n"
                    "4. التعرّف التلقائي على اسم المغني والألبوم وكتابتهما في الوسوم.\n"
                    "5. واجهة داكنة + لغتين (عربي / English).\n"
                    "6. تسجيل الأخطاء في ملف skyV.log لسهولة التتبع.\n"
                    "7. يفتح نافذة واحدة فقط — لو حاولت تفتحه تاني يرجّعك للأولى."
                )
            },
            "English": {
                "title": "skyV",
                "subtitle": "Smart Media Downloader & Converter System",
                "lang_label": "Lang:",
                "url_label": "Video / Audio Link (from Internet):",
                "local_label": "Select local video file for audio extraction:",
                "browse_btn": "Browse 📁",
                "paste_btn": "Paste 📋",
                "type_label": "Select Operation Type:",
                "opt1": "Video",
                "opt2": "Audio",
                "opt3": "Convert Video to Audio",
                "quality_label": "Select Video Quality:",
                "download_btn": "Start Download",
                "cancel_btn": "Cancel Download ✖",
                "status_wait": "Waiting for URL or file...",
                "status_cancelled": "✖ Download cancelled.",
                "cancel_title": "Confirm Cancel",
                "cancel_ask": "Do you want to cancel the running download?",
                "folder_title": "Select Save Directory",
                "msg_no_url": "Please provide a URL or select a file first!",
                "msg_clipboard": "Clipboard is empty!",
                "msg_success": "Operation completed successfully",
                "fetch_loading": "🔍 Discovering all available qualities...",
                "fetch_ready": "✨ All qualities fetched successfully!",
                "fetch_error": "⚠️ Could not fetch qualities — check the URL or connection",
                "check_conn": "🔍 Checking internet connection...",
                "err_title": "Connection or Download Error",
                "no_internet_msg": "Oops! Your device is not connected to the internet. 🔌",
                "err_text": "An error occurred:\n",
                "drm_msg": (
                    "This site is protected by DRM, so its media cannot be downloaded.\n\n"
                    "Alternatives:\n"
                    "• Find the same track on YouTube or SoundCloud and paste that link here.\n"
                    "• Use the site's own official download feature."),
                "watermark_prefix": "",
                "email": "Contact the developer",
                "contact_url": "https://fza3ha.github.io/",
                "help_title": "App Features",
                "help_text": (
                    "1. Download videos in multiple qualities (auto-detected from the link).\n"
                    "2. Download audio as MP3 with embedded cover art.\n"
                    "3. Convert local video files to MP3 (full length + cover).\n"
                    "4. Auto-detect artist and album, embedded into the MP3 tags.\n"
                    "5. Dark UI + 3 languages (Arabic / Egyptian / English).\n"
                    "6. Errors are logged to skyV.log for easy debugging.\n"
                    "7. Opens only one window — relaunching focuses the existing one."
                )
            }
        }

        self.create_widgets()
        self.apply_theme()
        self.root.after(40, self._poll_ui_queue)
        self.update_ui_language()

    # ------------------------------------------------------------------
    # تنسيق آمن للـ threads: كل ما يمس الواجهة يمر عبر الطابور
    # ------------------------------------------------------------------
    def ui(self, fn, *args):
        self._ui_queue.put((fn, args))

    def _poll_ui_queue(self):
        try:
            while True:
                fn, args = self._ui_queue.get_nowait()
                try:
                    fn(*args)
                except Exception:
                    logging.exception("UI callback failed: %r", fn)
        except queue.Empty:
            pass
        self.root.after(40, self._poll_ui_queue)

    def _set_status(self, text):
        self.status_label.config(text=text)

    def _enable_button(self):
        self.download_btn.config(state=tk.NORMAL)
        self.cancel_btn.config(state=tk.DISABLED)

    def cancel_operation(self):
        """إلغاء التحميل الجاري: يوقف yt-dlp ويقتل عملية ffmpeg إن وجدت."""
        lang = self.lang_var.get()
        t = self.texts.get(lang, self.texts["عربي"])

        if not messagebox.askyesno(t["cancel_title"], t["cancel_ask"]):
            return

        self._cancel_event.set()
        self.cancel_btn.config(state=tk.DISABLED)
        self._set_status(t["status_cancelled"])

        proc = self._ffmpeg_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception as exc:
                logging.warning("تعذر إنهاء ffmpeg: %s", exc)

    def refresh_window_icon(self, icon_path):
        try:
            self.root.iconbitmap(icon_path)
        except Exception:
            pass

    def check_internet_connection(self):
        try:
            urllib.request.urlopen('https://www.google.com', timeout=3)
            return True
        except Exception:
            return False

    def create_widgets(self):
        self.settings_frame = tk.Frame(self.root, padx=15, pady=8)
        self.settings_frame.pack(fill="x", padx=20, pady=(10, 4))

        self.lang_label_widget = tk.Label(self.settings_frame, font=("Segoe UI", 10, "bold"))
        self.lang_label_widget.pack(side=tk.LEFT)

        self.lang_var = tk.StringVar(value="عربي")
        self.lang_combo = ttk.Combobox(
            self.settings_frame,
            textvariable=self.lang_var,
            values=["عربي", "English"],
            state="readonly",
            width=9,
            font=("Segoe UI", 10)
        )
        self.lang_combo.pack(side=tk.LEFT, padx=(8, 15))
        self.lang_combo.bind("<<ComboboxSelected>>", lambda e: self.update_ui_language())

        self.help_btn = tk.Button(
            self.settings_frame,
            text=" ❓ ",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            cursor="hand2",
            command=self.show_help_dialog
        )
        self.help_btn.pack(side=tk.RIGHT)

        self.title_label = tk.Label(self.root, font=("Segoe UI", 20, "bold"))
        self.title_label.pack(pady=(4, 2))

        self.subtitle_label = tk.Label(self.root, font=("Segoe UI", 9, "italic"))
        self.subtitle_label.pack(pady=(0, 6))

        self.url_frame = tk.Frame(self.root, padx=15, pady=8)
        self.url_frame.pack(fill="x", padx=20, pady=4)
        self.bind_hover_effects(self.url_frame)

        self.url_title_lbl = tk.Label(self.url_frame, font=("Segoe UI", 10, "bold"))
        self.url_title_lbl.pack(anchor="w", pady=(0, 4))

        input_box_frame = tk.Frame(self.url_frame)
        input_box_frame.pack(fill="x")
        self.input_box_frame = input_box_frame

        self.url_var = tk.StringVar()
        self.url_var.trace_add("write", self.on_url_change)

        self.url_entry = tk.Entry(
            input_box_frame,
            textvariable=self.url_var,
            font=("Segoe UI", 10),
            insertbackground="white",
            relief="flat"
        )
        self.url_entry.pack(side=tk.LEFT, fill="x", expand=True, ipady=5, padx=(0, 8))
        self.url_entry.bind("<Control-v>", self.paste_from_keyboard)
        self.url_entry.bind("<Control-V>", self.paste_from_keyboard)

        self.action_btn = tk.Button(
            input_box_frame,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            cursor="hand2",
            command=self.perform_input_action
        )
        self.action_btn.pack(side=tk.RIGHT, ipadx=10, ipady=3)

        self.type_frame = tk.Frame(self.root, padx=15, pady=8)
        self.type_frame.pack(fill="x", padx=20, pady=4)
        self.bind_hover_effects(self.type_frame)

        self.type_title_lbl = tk.Label(self.type_frame, font=("Segoe UI", 10, "bold"))
        self.type_title_lbl.pack(anchor="w", pady=(0, 4))

        self.download_type = tk.StringVar(value="1")
        self.rb_buttons = []

        for val in ["1", "2", "3"]:
            rb = tk.Radiobutton(
                self.type_frame,
                variable=self.download_type,
                value=val,
                font=("Segoe UI", 10, "bold"),
                cursor="hand2",
                command=self.on_type_change
            )
            rb.pack(anchor="w", pady=2)
            self.rb_buttons.append(rb)

        self.quality_frame = tk.Frame(self.root, padx=15, pady=8)
        self.quality_frame.pack(fill="x", padx=20, pady=4)
        self.bind_hover_effects(self.quality_frame)

        self.quality_lbl = tk.Label(self.quality_frame, font=("Segoe UI", 10, "bold"))
        self.quality_lbl.pack(side=tk.LEFT)

        self.quality_combo = ttk.Combobox(
            self.quality_frame,
            state="readonly",
            width=18,
            font=("Segoe UI", 10)
        )
        self.quality_combo.pack(side=tk.RIGHT)

        self.download_btn = tk.Button(
            self.root,
            font=("Segoe UI", 11, "bold"),
            relief="flat",
            cursor="hand2",
            command=self.start_process_thread
        )
        self.download_btn.pack(fill="x", padx=20, pady=(10, 5), ipady=7)

        self.cancel_btn = tk.Button(
            self.root,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            cursor="hand2",
            state=tk.DISABLED,
            command=self.cancel_operation
        )
        self.cancel_btn.pack(fill="x", padx=20, pady=(0, 10), ipady=4)

        self.status_label = tk.Label(
            self.root,
            font=("Segoe UI", 9, "italic")
        )
        self.status_label.pack(pady=2)

        self.watermark_container = tk.Frame(self.root)
        self.watermark_container.pack(side=tk.BOTTOM, pady=6)

        self.watermark_text_lbl = tk.Label(self.watermark_container, font=("Segoe UI", 8, "bold"))
        self.watermark_text_lbl.pack(anchor="center")

        email_frame = tk.Frame(self.root)
        email_frame.pack(side=tk.BOTTOM, pady=(0, 8))
        self.email_frame = email_frame

        self.watermark_email_lbl = tk.Label(email_frame, font=("Segoe UI", 8, "bold underline"),
                                            cursor="hand2")
        self.watermark_email_lbl.pack(side=tk.LEFT, padx=5)
        self.watermark_email_lbl.bind("<Button-1>", lambda e: self.open_contact_link())

    def show_help_dialog(self):
        lang = self.lang_var.get()
        t = self.texts.get(lang, self.texts["عربي"])
        messagebox.showinfo(t["help_title"], t["help_text"])

    def open_contact_link(self):
        """يفتح الرابط المذكور في الواجهة في المتصفح."""
        lang = self.lang_var.get()
        t = self.texts.get(lang, self.texts["عربي"])
        url = t.get("contact_url") or "https://fza3ha.github.io/"
        try:
            webbrowser.open(url)
        except Exception as exc:
            logging.warning("تعذر فتح الرابط: %s", exc)

    def _default_quality_label(self, lang):
        return "Best Available" if lang == "English" else "أعلى جودة متاحة"

    def _apply_quality_values(self, lang):
        """إعادة بناء قيم القائمة من الجودات المخزّنة (بدون طلب شبكة جديد)."""
        choice = self.download_type.get()

        if choice == "3":
            label = "Extract MP3" if lang == "English" else "استخراج الصوت"
            self.quality_combo.config(state="disabled", values=[label])
            self.quality_combo.current(0)
            return label

        if choice == "2":
            label = "Best Audio (MP3)" if lang == "English" else "أعلى جودة صوت (MP3)"
            self.quality_combo.config(state="disabled", values=[label])
            self.quality_combo.current(0)
            return label

        self.quality_combo.config(state="readonly")
        default_q = self._default_quality_label(lang)
        # "أعلى جودة" أول الاختيارات ومحدّدة دائماً
        values = [default_q] + [f"{h}p" for h in self._resolutions]
        self.quality_combo.config(values=values)
        self.quality_combo.current(0)
        return default_q

    def on_type_change(self, refetch=True):
        choice = self.download_type.get()
        lang = self.lang_var.get()
        t = self.texts.get(lang, self.texts["عربي"])

        if choice == "3":
            self.url_title_lbl.config(text=t["local_label"])
            self.action_btn.config(text=t["browse_btn"])
            self._apply_quality_values(lang)
            if not self.url_entry.get().startswith("http"):
                self.status_label.config(text=t["status_wait"])
        else:
            self.url_title_lbl.config(text=t["url_label"])
            self.action_btn.config(text=t["paste_btn"])
            self._apply_quality_values(lang)
            if choice == "1" and refetch:
                url = self.url_var.get().strip()
                if url.startswith("http://") or url.startswith("https://"):
                    self.last_url = url
                    self.start_fetch(url)

    def perform_input_action(self):
        choice = self.download_type.get()
        lang = self.lang_var.get()
        t = self.texts.get(lang, self.texts["عربي"])

        if choice == "3":
            file_path = filedialog.askopenfilename(
                title="اختر ملف فيديو" if lang != "English" else "Select video file",
                filetypes=[("Video Files", "*.mp4 *.mkv *.avi *.mov *.webm"), ("All Files", "*.*")]
            )
            if file_path:
                self.url_entry.delete(0, tk.END)
                self.url_entry.insert(0, file_path)
                self.status_label.config(
                    text="✨ تم اختيار الملف المحلي بنجاح!" if lang != "English" else "✨ Local file selected successfully!")
        else:
            try:
                clipboard_text = self.root.clipboard_get()
                self.url_entry.delete(0, tk.END)
                self.url_entry.insert(0, clipboard_text)
            except Exception:
                messagebox.showwarning(t["err_title"], t["msg_clipboard"])

    def apply_theme(self):
        self.bg_color = "#121212"
        self.card_color = "#1e1e1e"
        self.card_hover = "#2c2c2c"
        self.accent_color = "#f39c12"
        self.fg_color = "#ffffff"
        self.entry_bg = "#2a2a2a"
        self.entry_fg = "#ffffff"
        self.sub_fg = "#aaaaaa"
        self.btn_bg = "#27ae60"
        self.btn_fg = "#ffffff"
        self.btn_hover = "#2ecc71"
        self.action_bg = "#f39c12"
        self.action_fg = "#121212"
        self.action_hover = "#f1c40f"
        self.help_bg = "#34495e"
        self.help_hover = "#4e6d8c"
        self.cancel_bg = "#c0392b"
        self.cancel_fg = "#ffffff"
        self.cancel_hover = "#e74c3c"
        self.watermark_color = "#888888"
        self.link_color = "#3498db"

        self.root.configure(bg=self.bg_color)
        self.settings_frame.config(bg=self.bg_color)
        self.lang_label_widget.config(bg=self.bg_color, fg=self.fg_color)

        self.help_btn.config(bg=self.help_bg, fg=self.fg_color)
        self.add_button_hover(self.help_btn, self.help_bg, self.help_hover)

        self.title_label.config(bg=self.bg_color, fg=self.accent_color)
        self.subtitle_label.config(bg=self.bg_color, fg=self.sub_fg)
        self.status_label.config(bg=self.bg_color, fg=self.sub_fg)

        self.watermark_container.config(bg=self.bg_color)
        self.watermark_text_lbl.config(bg=self.bg_color, fg=self.watermark_color)
        self.email_frame.config(bg=self.bg_color)
        self.watermark_email_lbl.config(bg=self.bg_color, fg=self.link_color)

        for frame in [self.url_frame, self.type_frame, self.quality_frame]:
            frame.config(bg=self.card_color)

        self.url_title_lbl.config(bg=self.card_color, fg=self.fg_color)
        self.input_box_frame.config(bg=self.card_color)
        self.url_entry.config(bg=self.entry_bg, fg=self.entry_fg)
        self.action_btn.config(bg=self.action_bg, fg=self.action_fg)
        self.add_button_hover(self.action_btn, self.action_bg, self.action_hover)

        self.type_title_lbl.config(bg=self.card_color, fg=self.fg_color)
        for rb in self.rb_buttons:
            rb.config(bg=self.card_color, fg=self.fg_color, activebackground=self.card_color,
                      activeforeground=self.accent_color, selectcolor=self.entry_bg)

        self.quality_lbl.config(bg=self.card_color, fg=self.fg_color)
        self.download_btn.config(bg=self.btn_bg, fg=self.btn_fg)
        self.add_button_hover(self.download_btn, self.btn_bg, self.btn_hover)
        self.cancel_btn.config(bg=self.cancel_bg, fg=self.cancel_fg,
                               disabledforeground="#f2b8b2")
        self.add_button_hover(self.cancel_btn, self.cancel_bg, self.cancel_hover)

        # دمج قوائم الاختيار مع الثيم الداكن (كانت تظهر فاتحة اللون)
        try:
            style = ttk.Style(self.root)
            try:
                style.theme_use("clam")
            except Exception:
                pass
            style.configure(
                "Dark.TCombobox",
                fieldbackground=self.entry_bg,
                background=self.card_color,
                foreground=self.entry_fg,
                arrowcolor=self.fg_color,
                bordercolor=self.card_color,
                lightcolor=self.card_color,
                darkcolor=self.card_color,
                selectbackground=self.entry_bg,
                selectforeground=self.entry_fg,
                padding=4,
            )
            # بدون map بيبقى الحقل أبيض بعد الاختيار أو عند التركيز
            style.map(
                "Dark.TCombobox",
                fieldbackground=[("readonly", self.entry_bg), ("disabled", self.entry_bg)],
                foreground=[("readonly", self.entry_fg), ("disabled", self.entry_fg)],
                selectbackground=[("readonly", self.entry_bg), ("!readonly", self.entry_bg)],
                selectforeground=[("readonly", self.entry_fg), ("!readonly", self.entry_fg)],
                background=[("readonly", self.card_color), ("active", self.card_hover)],
                arrowcolor=[("readonly", self.fg_color), ("disabled", self.sub_fg)],
            )
            # قائمة الاختيارات المنسدلة
            self.root.option_add("*TCombobox*Listbox.background", self.entry_bg)
            self.root.option_add("*TCombobox*Listbox.foreground", self.entry_fg)
            self.root.option_add("*TCombobox*Listbox.selectBackground", self.action_bg)
            self.root.option_add("*TCombobox*Listbox.selectForeground", self.action_fg)
            self.root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 10))
            self.quality_combo.configure(style="Dark.TCombobox")
            self.lang_combo.configure(style="Dark.TCombobox")
        except Exception as exc:
            logging.info("combobox style note: %s", exc)

    def update_ui_language(self):
        lang = self.lang_var.get()
        t = self.texts.get(lang, self.texts["عربي"])

        self.lang_label_widget.config(text=t["lang_label"])
        self.title_label.config(text=t["title"])
        self.subtitle_label.config(text=t["subtitle"])

        self.type_title_lbl.config(text=t["type_label"])
        self.rb_buttons[0].config(text=t["opt1"])
        self.rb_buttons[1].config(text=t["opt2"])
        self.rb_buttons[2].config(text=t["opt3"])

        self.quality_lbl.config(text=t["quality_label"])
        self.download_btn.config(text=t["download_btn"])
        self.cancel_btn.config(text=t["cancel_btn"])

        self.watermark_text_lbl.config(text=t["watermark_prefix"])
        self.watermark_email_lbl.config(text=t["email"])

        # بدون refetch: تغيير اللغة لا يستدعي طلب شبكة جديد
        self.on_type_change(refetch=False)

        if not self.url_entry.get():
            self.status_label.config(text=t["status_wait"])

    def add_button_hover(self, btn, normal_color, hover_color):
        def on_enter(e): btn.config(bg=hover_color)

        def on_leave(e): btn.config(bg=normal_color)

        btn.unbind("<Enter>")
        btn.unbind("<Leave>")
        btn.bind("<Enter>", on_enter)
        btn.bind("<Leave>", on_leave)

    def bind_hover_effects(self, widget):
        def on_enter(e):
            widget.config(bg=self.card_hover)
            for child in widget.winfo_children():
                try:
                    child.config(bg=self.card_hover)
                except Exception:
                    pass

        def on_leave(e):
            widget.config(bg=self.card_color)
            for child in widget.winfo_children():
                try:
                    child.config(bg=self.card_color)
                except Exception:
                    pass

        widget.unbind("<Enter>")
        widget.unbind("<Leave>")
        widget.bind("<Enter>", on_enter)
        widget.bind("<Leave>", on_leave)

    def paste_from_keyboard(self, event):
        if self.download_type.get() == "3":
            # نترك اللصق الأصلي يعمل لمسار الملف المحلي
            return None
        self.perform_input_action()
        return "break"

    def on_url_change(self, *args):
        if self.download_type.get() != "1":
            return
        url = self.url_var.get().strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            # إعادة التعيين تسمح بإعادة لصق نفس الرابط لاحقاً
            self.last_url = ""
            # إلغاء أي جلب مجدول لرابط لم يعد موجوداً
            if self._fetch_job is not None:
                try:
                    self.root.after_cancel(self._fetch_job)
                except Exception:
                    pass
                self._fetch_job = None
            return
        if url == self.last_url:
            return
        self.last_url = url
        # تأجيل (debounce) لمنع فتح thread جديد مع كل حرف + بدون فحص شبكة يجمد الواجهة
        if self._fetch_job is not None:
            try:
                self.root.after_cancel(self._fetch_job)
            except Exception:
                pass
        self._fetch_job = self.root.after(600, lambda: self._start_fetch_job(url))

    def _start_fetch_job(self, url):
        self._fetch_job = None
        self.start_fetch(url)

    def start_fetch(self, url):
        self._fetch_seq += 1
        lang = self.lang_var.get()
        threading.Thread(
            target=self.fetch_qualities_auto,
            args=(url, lang, self._fetch_seq),
            daemon=True,
        ).start()

    def fetch_qualities_auto(self, url, lang="عربي", seq=0):
        # ملاحظة: lang يجب أن يُمرَّر من الـ main thread — لا نقرأ lang_var هنا
        # لأن هذه الدالة تعمل داخل thread (و Tk غير آمن من threads).
        t = self.texts.get(lang, self.texts["عربي"])
        self.ui(self._set_status, t["fetch_loading"])
        try:
            if ffmpeg_path:
                ydl_opts = {
                    'quiet': True,
                    'noprogress': True,
                    'ffmpeg_location': ffmpeg_path,
                    'js_runtimes': build_js_runtimes(),
                    'remote_components': ['ejs:github'],
                    'logger': YDLLogger(),
                    'http_headers': {
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36'}
                }
            else:
                ydl_opts = {
                    'quiet': True,
                    'noprogress': True,
                    'js_runtimes': build_js_runtimes(),
                    'remote_components': ['ejs:github'],
                    'logger': YDLLogger(),
                }

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)

            if 'entries' in info:
                entries = [e for e in (info.get('entries') or []) if e]
                first = entries[0] if entries else {}
            else:
                first = info or {}
            formats = first.get('formats') or []

            heights = {
                f.get('height')
                for f in formats
                if f.get('height') and f.get('vcodec') != 'none'
            }
            resolutions = sorted(heights, reverse=True)

            if seq and seq != self._fetch_seq:
                return  # طلب قديم، تم تجاوزه

            self._resolutions = resolutions
            self.ui(self._finish_fetch, lang, True, seq)
        except Exception as e:
            logging.error("خطأ جلب الجودات: %s", e)
            if seq and seq != self._fetch_seq:
                return
            self._resolutions = []
            self.ui(self._finish_fetch, lang, False, seq)

    def _finish_fetch(self, lang, ok, seq=0):
        if seq and seq != self._fetch_seq:
            return
        t = self.texts.get(lang, self.texts["عربي"])
        if self.download_type.get() == "1":
            self._apply_quality_values(lang)
            self._set_status(t["fetch_ready"] if ok else t["fetch_error"])

    def update_quality_combobox(self, values):
        # يُستدعى من الاختبارات/الاستخدام الخارجي — يحول القيم إلى ارتفاعات
        try:
            self._resolutions = sorted(
                {int(str(v).replace('p', '')) for v in values if str(v).replace('p', '').isdigit()},
                reverse=True,
            )
        except Exception:
            self._resolutions = []
        if self.download_type.get() == "1":
            self._apply_quality_values(self.lang_var.get())

    # ------------------------------------------------------------------
    # بدء العملية: التحقق والحوارات كلها على الـ main thread
    # ------------------------------------------------------------------
    def start_process_thread(self, event=None):
        lang = self.lang_var.get()
        t = self.texts.get(lang, self.texts["عربي"])
        input_val = self.url_entry.get().strip()
        choice = self.download_type.get()
        quality = self.quality_combo.get()

        if not input_val:
            messagebox.showwarning(t["err_title"], t["msg_no_url"])
            return

        if ffmpeg_path is None:
            messagebox.showerror(t["err_title"], f"{t['err_text']}ffmpeg not found (imageio-ffmpeg)")
            return

        needs_net = choice in ("1", "2") or input_val.startswith("http")
        self._cancel_event.clear()
        self.download_btn.config(state=tk.DISABLED)
        self.cancel_btn.config(state=tk.NORMAL)
        self.status_label.config(text=t["check_conn"])
        threading.Thread(
            target=self._precheck_worker,
            args=(input_val, choice, lang, quality, needs_net, t),
            daemon=True,
        ).start()

    def _precheck_worker(self, input_val, choice, lang, quality, needs_net, t):
        if self._cancel_event.is_set():
            return
        if needs_net and not self.check_internet_connection():
            self.ui(messagebox.showerror, t["err_title"], t["no_internet_msg"])
            self.ui(self._set_status, "❌ No Internet!" if lang == "English" else "❌ النت فاصل!")
            self.ui(self._enable_button)
            return
        self.ui(self._choose_folder_and_start, input_val, choice, lang, quality, t)

    def _choose_folder_and_start(self, input_val, choice, lang, quality, t):
        """يعمل على الـ main thread فقط (filedialog لا يُستدعى من thread)."""
        download_folder = filedialog.askdirectory(title=t["folder_title"])
        if not download_folder or self._cancel_event.is_set():
            self._set_status(t["status_wait"])
            self._enable_button()
            return
        threading.Thread(
            target=self.process_execution,
            args=(input_val, choice, lang, quality, download_folder, t),
            daemon=True,
        ).start()

    def process_execution(self, input_val, choice, lang, quality, download_folder, t):
        start_time = time.time()
        output_file_path = None
        music_meta = None          # المغني/الألبوم بعد التعرّف عليهم (تُعرض مع رسالة النجاح)

        try:
            common_ydl_opts = {
                'ffmpeg_location': ffmpeg_path,
                # ملاحظة مهمة: لا نضع player_client=['android','web'] هنا —
                # هذا القيد يُسقط صيغ 1080p/720p (تجربة SABR الخاصة بيوتيوب)
                # ويجبر التطبيق على تنزيل 360p فقط رغم اختيار المستخدم لجودة أعلى.
                'js_runtimes': build_js_runtimes(),
                'remote_components': ['ejs:github'],
                'logger': YDLLogger(),
                'http_headers': {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36'}
            }

            if choice in ("1", "2"):
                selected_res_str = (quality
                                    .replace('p', '')
                                    .replace('أعلى جودة متاحة', '')
                                    .replace('Best Available', '')
                                    .strip())

                def my_hook(d):
                    # زر الإلغاء: نرمي استثناء yt-dlp المخصص لوقف التنزيل cooperatively
                    if self._cancel_event.is_set():
                        raise yt_dlp.utils.DownloadCancelled("cancelled by user")
                    if d.get('status') == 'downloading':
                        elapsed = time.time() - start_time
                        mins, secs = divmod(int(elapsed), 60)
                        time_str = f"{mins:02d}:{secs:02d}"
                        downloaded = d.get('downloaded_bytes', 0) or 0
                        total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
                        if total > 0:
                            percent = (downloaded / total) * 100
                            text = (f"🔥 {percent:.1f}% | Time: {time_str}" if lang == "English"
                                    else f"🔥 التحميل: {percent:.1f}% | الوقت: {time_str}")
                        else:
                            text = (f"🔥 Downloading... | Time: {time_str}" if lang == "English"
                                    else f"🔥 جاري التحميل... | الوقت: {time_str}")
                        self.ui(self._set_status, text)

                out_pattern = os.path.join(download_folder, '%(title)s.%(ext)s')

                if choice == "2":
                    dl_opts = {
                        **common_ydl_opts,
                        'format': 'bestaudio/best',
                        'outtmpl': out_pattern,
                        'writethumbnail': True,
                        'progress_hooks': [my_hook],
                        'postprocessors': [
                            {'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '192'},
                            {'key': 'EmbedThumbnail'},
                            {'key': 'FFmpegMetadata'}
                        ],
                        'postprocessor_args': {
                            'ffmpeg': ['-id3v2_version', '3']
                        }
                    }
                else:
                    if selected_res_str.isdigit():
                        # نفضّل h264 داخل mp4 لأعلى توافق، مع بدائل احتياطية.
                        fmt = (f'bestvideo[height<={selected_res_str}][vcodec^=avc]+bestaudio[ext=m4a]'
                               f'/bestvideo[height<={selected_res_str}]+bestaudio'
                               f'/best[height<={selected_res_str}]/best')
                    else:
                        # "أعلى جودة متاحة": بدون سقف ارتفاع (قد تكون 4K)
                        fmt = 'bestvideo+bestaudio/best'

                    dl_opts = {
                        **common_ydl_opts,
                        'format': fmt,
                        'outtmpl': out_pattern,
                        'progress_hooks': [my_hook],
                        'merge_output_format': 'mp4'
                    }

                with yt_dlp.YoutubeDL(dl_opts) as ydl:
                    info_dict = ydl.extract_info(input_val, download=True)
                    output_file_path = resolve_final_path(ydl, info_dict, choice)

                # التعرّف على المغني والألبوم وتثبيتهما في وسوم MP3
                if choice == "2":
                    artist_hint = (info_dict.get("artist") or info_dict.get("uploader")
                                   or info_dict.get("channel"))
                    music_meta = enrich_music_metadata(info_dict.get("title"), artist_hint)
                    if music_meta:
                        apply_mp3_tags(output_file_path, music_meta)

            else:
                if not os.path.exists(input_val):
                    raise Exception(
                        "ملف الفيديو المحلي غير موجود على الكمبيوتر!" if lang != "English" else "Local video file not found!")

                has_audio, has_video, duration = probe_media(input_val)
                if not has_audio:
                    raise Exception(
                        "الملف لا يحتوي على أي مسار صوتي!" if lang != "English" else "This file has no audio stream!")

                base_name = os.path.splitext(os.path.basename(input_val))[0]
                output_audio = os.path.join(download_folder, f"{base_name}.mp3")

                if os.path.abspath(input_val) == os.path.abspath(output_audio):
                    output_audio = os.path.join(download_folder, f"{base_name}_audio.mp3")

                self.ui(self._set_status,
                        "🎵 Extracting Audio & Embedding Cover..." if lang == "English"
                        else "🎵 جاري استخراج الصوت ودمج الغلاف داخلياً...")

                cmd = [ffmpeg_path, '-y', '-i', input_val]
                if has_video:
                    # صورة واحدة كغلاف، ومن دون قفز زمني إذا كان الملف أقصر من ثانية
                    seek = '00:00:01' if (duration is None or duration > 1) else '00:00:00'
                    # تنبيه: لا تضِف '-frames:v 1' هنا أبداً!
                    # هذا الخيار يوقف ffmpeg فور بلوغ حدّ الإطارات فيُقطّع المخرج إلى ~0.05 ثانية
                    # (الصوت كله يضيع). محاضر MP3 يكتب إطار APIC واحداً تلقائياً للغلاف،
                    # لذا التحويل بدونه يعطي المدة كاملة + غلاف واحد فقط (تم التحقق على فيديو 60 ثانية).
                    cmd += ['-ss', seek, '-i', input_val,
                            '-map', '0:a', '-map', '1:v:0',
                            '-acodec', 'libmp3lame', '-ab', '192k',
                            '-id3v2_version', '3',
                            '-disposition:v:0', 'attached_pic']
                else:
                    cmd += ['-map', '0:a',
                            '-acodec', 'libmp3lame', '-ab', '192k',
                            '-id3v2_version', '3']
                cmd += [output_audio]

                # نعرف المسار قبل التشغيل حتى نقدر نحذف الملف الناقص لو اتلغى
                output_file_path = output_audio

                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                self._ffmpeg_proc = proc
                try:
                    while True:
                        try:
                            _, stderr = proc.communicate(timeout=0.2)
                            break
                        except subprocess.TimeoutExpired:
                            if self._cancel_event.is_set():
                                proc.terminate()
                                try:
                                    proc.communicate(timeout=5)
                                except Exception:
                                    proc.kill()
                                raise yt_dlp.utils.DownloadCancelled("cancelled by user")
                finally:
                    self._ffmpeg_proc = None

                if proc.returncode != 0:
                    raise Exception(ffmpeg_error_message(stderr))

                # التعرّف على المغني والألبوم من اسم الملف ثم تثبيتهما في الوسوم
                source_meta = enrich_music_metadata(
                    os.path.splitext(os.path.basename(input_val))[0])
                if source_meta:
                    apply_mp3_tags(output_audio, source_meta)
                    music_meta = source_meta

            total_elapsed = time.time() - start_time
            m, s = divmod(int(total_elapsed), 60)

            extra = ""
            if music_meta and music_meta.get("artist"):
                if lang == "English":
                    extra = f" | 🎤 {music_meta['artist']}"
                    if music_meta.get("album"):
                        extra += f" 💿 {music_meta['album']}"
                else:
                    extra = f" | 🎤 {music_meta['artist']}"
                    if music_meta.get("album"):
                        extra += f" 💿 {music_meta['album']}"

            self.ui(self._set_status, f"🎉 {t['msg_success']} ({m:02d}:{s:02d})!{extra}")

            if output_file_path and os.path.exists(output_file_path):
                try:
                    os.startfile(output_file_path)
                except Exception as ex:
                    logging.warning("تعذر الفتح التلقائي للملف: %s", ex)
            elif output_file_path:
                logging.warning("الملف النهائي غير موجود: %s", output_file_path)

        except yt_dlp.utils.DownloadCancelled:
            # إلغاء من المستخدم: لا نعرض رسالة خطأ، فقط تنظيف + تحديث الحالة
            logging.info("تم إلغاء العملية بناء على طلب المستخدم")
            if output_file_path and os.path.exists(output_file_path):
                try:
                    os.remove(output_file_path)
                except Exception as exc:
                    logging.warning("تعذر حذف الملف الناقص: %s", exc)
            # yt-dlp يترك ملفات .part ناقصة — ننظّفها
            try:
                for name in os.listdir(download_folder):
                    if name.endswith((".part", ".ytdl", ".temp")):
                        os.remove(os.path.join(download_folder, name))
            except Exception as exc:
                logging.warning("تعذر تنظيف الملفات الناقصة: %s", exc)
            self.ui(self._set_status, t["status_cancelled"])

        except Exception as e:
            logging.exception("عملية فشلت")
            self.ui(self._set_status, "❌ Error!" if lang == "English" else "❌ خطأ!")
            if "DRM" in str(e).upper():
                self.ui(messagebox.showwarning, t["err_title"], t["drm_msg"])
            else:
                self.ui(messagebox.showerror, t["err_title"], f"{t['err_text']}{e}")

        finally:
            self.ui(self._enable_button)


# ---------------------------------------------------------------------------
# مانع التشغيل المتعدد — نافذة واحدة فقط في كل مرة على نفس الجهاز
# ---------------------------------------------------------------------------
_SINGLE_INSTANCE_MUTEX = None
_WINDOW_TITLE = "skyV"
_ERROR_ALREADY_EXISTS = 183


def ensure_single_instance():
    """يمنع فتح البرنامج أكثر من مرة على نفس الجهاز.

    يعمل بـ mutex من نواة Windows (اسم ثابت) — فيلتقط الحالتين معاً:
    تشغيل الـ exe مرتين أو تشغيل main.py والـ exe معاً.

    عند وجود نسخة مفتوحة: يُعيد التركيز عليها (ويومض مكانها في شريط
    المهام إن تعذّر ذلك) ثم يُرجع False فيخرج بلا فتح نافذة جديدة.
    عند أي خطأ غير متوقع يُرجع True (لا نمنع المستخدم من التشغيل أبداً).
    """
    global _SINGLE_INSTANCE_MUTEX
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        _SINGLE_INSTANCE_MUTEX = kernel32.CreateMutexW(
            None, False, r"Local\skyV_single_instance_v1")
        if ctypes.get_last_error() != _ERROR_ALREADY_EXISTS:
            return True                      # نحن الأولى — افتح عادي

        logging.info("تم رفض تشغيل نسخة ثانية — البرنامج مفتوح بالفعل")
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
                user32.ShowWindow(hwnd, 9)               # SW_RESTORE من المصغر
            if not user32.SetForegroundWindow(hwnd):
                user32.FlashWindow(hwnd, True)           # يومض في شريط المهام
        else:
            logging.warning("نسخة ثانية محجوبة ولم يُعثر على نافذة سابقة")
        return False
    except Exception as e:
        logging.warning("single-instance check failed: %s", e)
        return True                        # عند أي شك: اسمح بالتشغيل


# ---------------------------------------------------------------------------
# Auto-update from GitHub releases
# ---------------------------------------------------------------------------
APP_VERSION = "2.0.0"
GITHUB_REPO = "FZA3HA/skyV"
UPDATE_ASSET = "skyV.exe"
_GITHUB_API = "https://api.github.com/repos/" + GITHUB_REPO


def _version_key(version):
    """Convert '2.0.0' -> (2, 0, 0) for comparison."""
    return tuple(int(p) for p in version.split("."))


def check_for_update():
    """Return (latest_version, asset_url) if a newer release exists, else None."""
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
    if _version_key(latest) <= _version_key(APP_VERSION):
        return None
    for asset in data.get("assets", []):
        if asset.get("name") == UPDATE_ASSET:
            return (latest, asset["browser_download_url"])
    return None


def install_update(asset_url):
    """Download the update asset and replace the running exe."""
    fd, tmp_path = tempfile.mkstemp(suffix=".exe", prefix="skyV_update_")
    os.close(fd)
    try:
        urllib.request.urlretrieve(asset_url, tmp_path)
        target = sys.executable
        shutil.copyfile(tmp_path, target)
        return True
    except Exception as e:
        logging.error("update install failed: %s", e)
        return False
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


if __name__ == '__main__':
    if not ensure_single_instance():
        sys.exit(0)
    if getattr(sys, "frozen", False):
        update_info = check_for_update()
        if update_info:
            latest_version, asset_url = update_info
            if messagebox.askyesno(
                    "skyV",
                    "A new version (" + latest_version + ") is available.\nUpdate now?"):
                if install_update(asset_url):
                    messagebox.showinfo(
                        "skyV",
                        "Update installed. The application will restart.")
                    # Exit the current process so the new version is
                    # used on the next start.
                    os._exit(0)
                else:
                    messagebox.showerror(
                        "skyV",
                        "Failed to download or install the update.")
    root = tk.Tk()
    app = SkyVDownloaderApp(root)
    root.mainloop()
