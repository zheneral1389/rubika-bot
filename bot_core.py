"""منطق پخش موزیک برای یه اکانت (چون هر اکانت فقط یه کال هم‌زمان می‌تونه داشته باشه)."""
import asyncio, json, secrets, subprocess, time
from array import array
from pathlib import Path

from aiortc import MediaStreamTrack, RTCPeerConnection
from aiortc.mediastreams import MediaStreamError
from av import AudioFrame

AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".wav", ".flac", ".aac", ".opus"}
MAX_BYTES = 50 * 1024 * 1024


class VolumeTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self, source, bot, done):
        super().__init__()
        self.source, self.bot, self.done = source, bot, done

    async def recv(self):
        try:
            frame = await self.source.recv()
        except MediaStreamError:
            self.done.set()
            raise
        if self.done is self.bot.done:
            self.bot.pos += frame.samples / frame.sample_rate
        v = self.bot.cfg.get("volume", 80) / 100
        if v >= 1 or frame.format.name != "s16":
            return frame
        data = array("h", bytes(frame.planes[0]))
        data = array("h", (int(x * v) for x in data))
        out = AudioFrame(format="s16", layout=frame.layout.name, samples=frame.samples)
        out.planes[0].update(data.tobytes())
        out.sample_rate, out.pts, out.time_base = frame.sample_rate, frame.pts, frame.time_base
        return out


async def replied(app, update):
    if not update.reply_message_id:
        return None
    res = await app.get_messages_by_id(update.object_guid, [update.reply_message_id])
    return res.messages[0] if res.messages else None


HELP = """🎵 ربات موزیک
• ریپلای روی آهنگ + پخش
• توقف | شروع | بعدی
• صف | پاک کردن صف
• تکرار | تکرار خاموش
• جلو 30 | عقب 30 | صدا 50
مدیر گروه: ادمین | رفع ادمین (با ریپلای)
همگانی | همگانی خاموش"""


class AccountBot:
    """یه اکانت کامل روبیکا با پخش موزیک. فقط یه کال هم‌زمان (محدودیت خود روبیکا)."""

    def __init__(self, app, base: Path):
        self.app = app
        self.base = base
        self.files = base / "downloads"
        self.files.mkdir(exist_ok=True, parents=True)
        self.conf = base / "config.json"
        self.cfg = json.loads(self.conf.read_text("utf-8")) if self.conf.exists() else {"groups": {}, "volume": 80}
        self.cfg.setdefault("groups", {})
        self.task = self.done = self.src = self.guid = self.title = None
        self.pos, self.paused, self.loop = 0.0, None, False
        self.queue, self.peers, self.lock = [], [], asyncio.Lock()
        _init, _add = RTCPeerConnection.__init__, RTCPeerConnection.addTrack

        def new_init(pc, *a, **k):
            _init(pc, *a, **k)
            self.peers.append(pc)

        def new_add(pc, track):
            if track.kind == "audio":
                track = VolumeTrack(track, self, self.done)
            return _add(pc, track)

        RTCPeerConnection.__init__, RTCPeerConnection.addTrack = new_init, new_add

    def save(self):
        tmp = self.conf.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.conf)

    def busy(self):
        return bool(self.task and self.done and not self.done.is_set())

    async def stop(self):
        task, self.task = self.task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        while self.peers:
            await self.peers.pop().close()

    def cut(self, start):
        out = self.files / "resume.wav"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}",
                        "-i", str(self.src), "-vn", str(out)], check=True)
        return out

    async def play(self, guid, path, start=0.0):
        await self.stop()
        source = path
        if start:
            path = await asyncio.to_thread(self.cut, start)
        self.src, self.pos, self.paused, self.guid = source, start, None, guid
        try:
            await self.app.create_group_voice_chat(guid)
        except Exception as e:
            print("voice chat:", e)
        self.done = asyncio.Event()
        self.task = asyncio.create_task(self.run_player(guid, path, self.done))

    async def run_player(self, guid, path, done):
        player = asyncio.ensure_future(self.app.voice_chat_player(guid, str(path)))
        waiter = asyncio.ensure_future(done.wait())
        try:
            await asyncio.wait({player, waiter}, return_when=asyncio.FIRST_COMPLETED)
            if player.done() and not player.cancelled() and player.exception():
                print("خطای پخش:", repr(player.exception()))
                await self.app.send_message(guid, "❌ پخش نشد.")
            elif player.done() and not player.cancelled():
                await done.wait()
            if done.is_set():
                asyncio.create_task(self.advance(guid, done))
        finally:
            player.cancel()
            waiter.cancel()

    async def advance(self, guid, done):
        async with self.lock:
            if self.done is not done:
                return
            if self.loop:
                await self.play(guid, self.src)
            elif not await self.play_next(guid):
                await self.stop()

    async def play_next(self, guid):
        if not self.queue:
            return False
        path, title = self.queue.pop(0)
        self.title = title
        await self.play(guid, path)
        await self.app.send_message(guid, "▶️ " + title)
        return True

    async def add(self, update, guid, path, title):
        async with self.lock:
            if self.busy():
                if len(self.queue) >= 30:
                    return await update.reply("صف پره.")
                self.queue.append((path, title))
                return await update.reply(f"➕ رفت توی صف: {title}")
            self.title = title
            await self.play(guid, path)
            await update.reply("▶️ " + title)

    def group(self, gid):
        return self.cfg["groups"].setdefault(gid, {"admins": [], "public": False})

    async def handle(self, update):
        text = (update.text or "").strip()
        uid, gid = update.author_guid, update.object_guid
        if not text or not uid or not gid.startswith("g"):
            return
        g = self.group(gid)
        owner = not g["admins"] and not g["public"]       # هنوز هیچ ادمینی تنظیم نشده = باز برای همه
        admin = owner or g["public"] or uid in g["admins"]
        if not admin:
            return
        try:
            if text == "راهنمای موزیک":
                await update.reply(HELP)
            elif text == "پخش":
                msg = await replied(self.app, update)
                f = msg.file_inline if msg else None
                ext = Path(str(f.file_name)).suffix.lower() if f else ""
                if ext not in AUDIO_EXT:
                    return await update.reply("↩️ روی یه فایل آهنگ ریپلای کن.")
                if int(f.size) > MAX_BYTES:
                    return await update.reply("❌ فایل بزرگ‌تر از ۵۰ مگه.")
                await update.reply("⏳ دارم آماده‌اش می‌کنم...")
                path = self.files / f"file_{secrets.token_hex(6)}{ext}"
                path.write_bytes(await self.app.download(f))
                await self.add(update, gid, path, str(f.file_name))
            elif text == "توقف":
                async with self.lock:
                    playing = self.busy()
                    await self.stop()
                    if playing:
                        self.paused = (self.src, max(self.pos - 1, 0))
                await update.reply("⏸ متوقف شد. ادامه: شروع" if playing else "چیزی در حال پخش نبود.")
            elif text == "شروع":
                async with self.lock:
                    if not self.paused:
                        return await update.reply("آهنگ متوقف‌شده‌ای نیست.")
                    await self.play(gid, *self.paused)
                await update.reply("▶️ ادامه")
            elif text == "بعدی":
                async with self.lock:
                    if not await self.play_next(gid):
                        await update.reply("صف خالیه.")
            elif text in ("تکرار", "تکرار خاموش"):
                self.loop = text == "تکرار"
                await update.reply("🔁 تکرار روشن شد." if self.loop else "تکرار خاموش شد.")
            elif text == "صف":
                await update.reply("\n".join(f"{i}. {t}" for i, (_, t) in enumerate(self.queue, 1)) or "صف خالیه.")
            elif text == "پاک کردن صف":
                self.queue.clear()
                await update.reply("🗑 صف پاک شد.")
            elif text.startswith(("جلو ", "عقب ")) and text[4:].strip().isdecimal():
                step = int(text[4:]) * (1 if text.startswith("جلو") else -1)
                async with self.lock:
                    if self.busy() and self.guid == gid:
                        await self.play(gid, self.src, max(self.pos + step, 0))
            elif text.startswith("صدا ") and text[4:].strip().isdecimal():
                self.cfg["volume"] = min(int(text[4:]), 100)
                self.save()
                await update.reply(f"🔊 صدا: {self.cfg['volume']}")
            elif text in ("همگانی", "همگانی خاموش"):
                g["public"] = text == "همگانی"
                self.save()
                await update.reply("همه می‌تونن استفاده کنن." if g["public"] else "فقط ادمین‌ها.")
            elif text in ("ادمین", "رفع ادمین"):
                msg = await replied(self.app, update)
                t = msg.author_object_guid if msg else None
                if not t:
                    return await update.reply("↩️ روی پیام اون فرد ریپلای کن.")
                g["admins"] = [a for a in g["admins"] if a != t] + ([t] if text == "ادمین" else [])
                self.save()
                await update.reply("✅ انجام شد.")
        except Exception as e:
            print("error:", repr(e))
            await update.reply("❌ خطا شد.")
