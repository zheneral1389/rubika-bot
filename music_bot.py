# -*- coding: utf-8 -*-
"""ربات موزیک ژِنِرال (روی اکانت روبیکا)   اجرا: python music_bot.py"""
import asyncio, json, os, secrets, subprocess, time, urllib.parse, urllib.request
from array import array
from pathlib import Path

from aiortc import MediaStreamTrack, RTCPeerConnection
from aiortc.mediastreams import MediaStreamError
from av import AudioFrame
from rubpy import Client

if os.environ.get("PORT") or os.environ.get("LOGIN_KEY"):
    import weblogin                      # ورود از مرورگر

JAMENDO_ID = os.environ.get("JAMENDO_ID", "c1e9b28f")        # کلید از devportal.jamendo.com
BASE = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parent)
BASE.mkdir(parents=True, exist_ok=True)
os.chdir(BASE)                          # فایل سشن اینجا ذخیره می‌شه
CONF = BASE / "config.json"
FILES = BASE / "downloads"
FILES.mkdir(exist_ok=True)
AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".wav", ".flac", ".aac", ".opus"}
MAX_BYTES = 50 * 1024 * 1024

cfg = json.loads(CONF.read_text("utf-8")) if CONF.exists() else {"owner": "", "admins": [], "volume": 80}
CLAIM = secrets.token_hex(4)
app = Client(name="music")
now = {"task": None, "done": None, "guid": None, "src": None, "pos": 0.0, "paused": None,
       "title": "", "loop": False}
queue = []          # (guid, path, title)
lock = asyncio.Lock()
peers = []


def save():
    CONF.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), "utf-8")


# ---------------- کنترل صدا (زنده، وسط پخش هم کار می‌کنه)
class VolumeTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self, source):
        super().__init__()
        self.source, self.done = source, now["done"]

    async def recv(self):
        try:
            frame = await self.source.recv()
        except MediaStreamError:            # آهنگ تموم شد
            if self.done:
                self.done.set()
            raise
        if self.done is now["done"]:          # ثانیه‌های پخش‌شده
            now["pos"] += frame.samples / frame.sample_rate
        v = cfg["volume"] / 100
        if v >= 1 or frame.format.name != "s16":
            return frame
        data = array("h", bytes(frame.planes[0]))
        data = array("h", (int(x * v) for x in data))
        out = AudioFrame(format="s16", layout=frame.layout.name, samples=frame.samples)
        out.planes[0].update(data.tobytes())
        out.sample_rate, out.pts, out.time_base = frame.sample_rate, frame.pts, frame.time_base
        return out


_init, _add = RTCPeerConnection.__init__, RTCPeerConnection.addTrack


def _new_init(self, *a, **k):
    _init(self, *a, **k)
    peers.append(self)


def _new_add(self, track):
    if track.kind == "audio":
        track = VolumeTrack(track)
    return _add(self, track)


RTCPeerConnection.__init__, RTCPeerConnection.addTrack = _new_init, _new_add


# ---------------- پخش
async def stop():
    task, now["task"] = now["task"], None
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    while peers:
        await peers.pop().close()


async def run_player(guid, path, done):
    player = asyncio.ensure_future(app.voice_chat_player(guid, str(path)))
    waiter = asyncio.ensure_future(done.wait())
    try:
        await asyncio.wait({player, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if player.done() and not player.cancelled() and player.exception():
            print("خطای پخش:", repr(player.exception()))
            await app.send_message(guid, "❌ پخش نشد. مطمئن شو کال بازه. جزئیات خطا توی ترموکسه.")
        elif player.done() and not player.cancelled():
            await done.wait()               # بعضی نسخه‌ها زود برمی‌گردن
        if done.is_set():
            asyncio.create_task(advance(guid, done))
    finally:
        player.cancel()
        waiter.cancel()


def cut(path, start):
    """از ثانیه‌ی start به بعدِ آهنگ رو جدا می‌کنه"""
    out = FILES / "resume.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}",
                    "-i", str(path), "-vn", str(out)], check=True)
    return out


async def advance(guid, done):
    async with lock:
        if now["done"] is not done:         # توی این فاصله چیز دیگه‌ای پخش شده
            return
        try:
            if now["loop"]:
                await play(guid, now["src"])
            elif not await play_next(guid):
                await stop()
        except Exception as e:
            print("خطای آهنگ بعدی:", repr(e))


async def play_next(guid):
    for i, (g, path, title) in enumerate(queue):
        if g == guid:
            del queue[i]
            now["title"] = title
            await play(guid, path)
            await app.send_message(guid, "▶️ " + title)
            return True
    return False


def busy():
    return bool(now["task"] and now["done"] and not now["done"].is_set())


async def add(update, gid, path, title):
    async with lock:
        if busy():
            queue.append((gid, path, title))
            return await update.reply(f"➕ رفت توی صف: {title}")
        now["title"] = title
        await play(gid, path)
        await update.reply("▶️ " + title)


async def play(guid, path, start=0.0):
    await stop()
    source = path
    if start:
        path = await asyncio.to_thread(cut, path, start)
    now["src"], now["pos"], now["paused"] = source, start, None
    try:
        await app.create_group_voice_chat(guid)
    except Exception as e:                  # معمولاً یعنی کال از قبل بازه
        print("voice chat:", e)
    now["guid"], now["done"] = guid, asyncio.Event()
    now["task"] = asyncio.create_task(run_player(guid, path, now["done"]))


def fetch(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(MAX_BYTES)


def jamendo(query):
    q = urllib.parse.urlencode({"client_id": JAMENDO_ID, "format": "json", "limit": 1,
                                "search": query, "audioformat": "mp32"})
    data = json.loads(fetch("https://api.jamendo.com/v3.0/tracks/?" + q, 30))
    if data["headers"]["status"] != "success":
        raise RuntimeError(data["headers"].get("error_message"))
    if not data["results"]:
        return None
    t = data["results"][0]
    path = FILES / f"jam_{int(t['id'])}.mp3"
    if not path.exists():
        path.write_bytes(fetch(t["audio"], 90))
    return path, f"{t['name']} - {t['artist_name']}"


async def replied(update):
    if not update.reply_message_id:
        return None
    res = await app.get_messages_by_id(update.object_guid, [update.reply_message_id])
    return res.messages[0] if res.messages else None


HELP = """🎵 ربات موزیک ژِنِرال
• ریپلای روی آهنگ + پخش
• پخش اسم‌آهنگ ← از Jamendo
• توقف | شروع
• بعدی | صف | پاک کردن صف
• تکرار | تکرار خاموش
• جلو 30 | عقب 30
• صدا 0 تا 100
مالک: ریپلای + ادمین | ریپلای + رفع ادمین | لیست ادمین"""


@app.on_message_updates()
async def handler(update):
    text = (update.text or "").strip()
    uid, gid = update.author_guid, update.object_guid
    if not text or not uid:
        return

    if not cfg["owner"] and text == f"مالک {CLAIM}":
        cfg["owner"] = uid
        save()
        return await update.reply("👑 تو مالک ربات شدی.")

    owner = uid == cfg["owner"]
    if not (owner or uid in cfg["admins"]):
        return

    try:
        if text == "راهنمای موزیک":
            await update.reply(HELP)

        elif text == "پخش":
            msg = await replied(update)
            f = msg.file_inline if msg else None
            ext = Path(str(f.file_name)).suffix.lower() if f else ""
            if ext not in AUDIO_EXT:
                return await update.reply("↩️ روی یه فایل آهنگ ریپلای کن.")
            if int(f.size) > MAX_BYTES:
                return await update.reply("❌ فایل بزرگ‌تر از ۵۰ مگه.")
            await update.reply("⏳ دارم آماده‌اش می‌کنم...")
            path = FILES / f"file_{int(time.time() * 1000)}{ext}"
            path.write_bytes(await app.download(f))
            await add(update, gid, path, str(f.file_name))

        elif text.startswith("پخش "):
            if not JAMENDO_ID:
                return await update.reply("❌ کلید Jamendo تنظیم نشده.")
            try:
                found = await asyncio.to_thread(jamendo, text[4:].strip())
            except Exception as e:
                print("jamendo:", repr(e))
                return await update.reply("❌ به Jamendo وصل نشد.")
            if not found:
                return await update.reply("🔍 چیزی پیدا نشد.")
            await add(update, gid, *found)

        elif text == "توقف":
            playing = now["task"] and now["done"] and not now["done"].is_set()
            await stop()
            if playing:
                now["paused"] = (now["guid"], now["src"], max(now["pos"] - 1, 0))
                await update.reply("⏸ متوقف شد. برای ادامه بنویس: شروع")
            else:
                await update.reply("⏹ چیزی در حال پخش نبود.")

        elif text == "شروع":
            p = now["paused"]
            if not p or p[0] != gid:
                return await update.reply("آهنگ متوقف‌شده‌ای نیست.")
            await play(gid, p[1], p[2])
            await update.reply(f"▶️ ادامه از {int(p[2] // 60)}:{int(p[2] % 60):02d}")

        elif text == "بعدی":
            async with lock:
                if not await play_next(gid):
                    await update.reply("صف خالیه.")

        elif text in ("تکرار", "تکرار خاموش"):
            now["loop"] = text == "تکرار"
            await update.reply("🔁 تکرار روشن شد." if now["loop"] else "تکرار خاموش شد.")

        elif text == "صف":
            names = [t for g, _, t in queue if g == gid]
            await update.reply("\n".join(f"{i}. {t}" for i, t in enumerate(names[:20], 1)) or "صف خالیه.")

        elif text == "پاک کردن صف":
            queue[:] = [x for x in queue if x[0] != gid]
            await update.reply("🗑 صف پاک شد.")

        elif text.startswith(("جلو ", "عقب ")):
            n = text[4:].strip()
            if not n.isdecimal():
                return await update.reply("مثلاً بنویس: جلو 30")
            async with lock:
                if not busy() or now["guid"] != gid:
                    return await update.reply("چیزی در حال پخش نیست.")
                step = int(n) if text.startswith("جلو") else -int(n)
                await play(gid, now["src"], max(now["pos"] + step, 0))
            await update.reply("⏩" if step > 0 else "⏪")

        elif text.startswith("صدا "):
            n = text[4:].strip()
            if not n.isdecimal() or not 0 <= int(n) <= 100:
                return await update.reply("عدد از 0 تا 100 بنویس. مثلاً: صدا 50")
            cfg["volume"] = int(n)
            save()
            await update.reply(f"🔊 صدا: {int(n)}")

        elif text in ("ادمین", "رفع ادمین") and owner:
            msg = await replied(update)
            target = msg.author_object_guid if msg else None
            if not target:
                return await update.reply("↩️ روی پیام اون فرد ریپلای کن.")
            if text == "ادمین" and target not in cfg["admins"]:
                cfg["admins"].append(target)
            elif text == "رفع ادمین" and target in cfg["admins"]:
                cfg["admins"].remove(target)
            save()
            await update.reply("✅ ادمین شد." if text == "ادمین" else "✅ دیگه ادمین نیست.")

        elif text == "لیست ادمین" and owner:
            await update.reply(f"👮 تعداد ادمین‌ها: {len(cfg['admins'])}")
    except Exception as e:
        print("error:", repr(e))
        await update.reply("❌ خطا شد. متن خطا توی ترموکسه.")


if __name__ == "__main__":
    if not cfg["owner"]:
        print(f"\nبعد از ورود، با اکانت اصلیت توی گروه بنویس:  مالک {CLAIM}\n")
    app.run()
