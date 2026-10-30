# -*- coding: utf-8 -*-
"""تشخيص: هل يدعم البرنامج مواقع غير يوتيوب؟ يجرب روابط حقيقية بنفس إعدادات التطبيق."""
import sys, os, time
sys.path.insert(0, r"E:\codes\skyV")
import yt_dlp
import main as appmod

URLS = [
    ("SoundCloud (صوت)",  "https://soundcloud.com/forss/flickermood"),
    ("Internet Archive",  "https://archive.org/details/BigBuckBunny_124"),
    ("TED (فيديو)",       "https://www.ted.com/talks/ken_robinson_do_schools_kill_creativity"),
    ("X / Twitter",       "https://x.com/SpaceX/status/1784894779829223740"),
    ("Dailymotion",       "https://www.dailymotion.com/video/x8e6zlw"),
    ("يابلي (فيديو)",     "https://www.bilibili.com/video/BV1GJ411x7h7"),
]

def try_extract(url, want_formats=True):
    opts = {
        'quiet': True, 'no_warnings': True, 'skip_download': True, 'noplaylist': True,
        'js_runtimes': appmod.build_js_runtimes(),
        'remote_components': ['ejs:github'],
    }
    t = time.time()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if info.get('_type') == 'playlist':
            entries = info.get('entries') or []
            info = entries[0] if entries else {}
        title = info.get('title') or '?'
        dur = info.get('duration')
        fmts = info.get('formats') or []
        heights = sorted({f.get('height') for f in fmts if f.get('height')}, reverse=True)
        top = f"{max(heights)}p" if heights else ('صوت فقط' if any(f.get('acodec') not in (None, 'none') for f in fmts) else '؟')
        return True, f"{title[:52]} | {int(dur)}s | {len(fmts)} صيغ | أعلى: {top} | {round(time.time()-t,1)}s"
    except Exception as e:
        msg = str(e).splitlines()[-1][:90] if str(e) else type(e).__name__
        return False, f"{type(e).__name__}: {msg} | {round(time.time()-t,1)}s"

print("=" * 74)
print("تجربة مواقع غير يوتيوب — بنفس إعدادات التطبيق (js_runtimes + ejs)")
print("=" * 74)
ok = bad = 0
for name, url in URLS:
    success, detail = try_extract(url)
    mark = "✅" if success else "❌"
    print(f"{mark} {name:22} {detail}")
    ok, bad = ok + success, bad + (not success)

print("=" * 74)
print(f"النتيجة: {ok} نجح | {bad} فشل من {len(URLS)}")
