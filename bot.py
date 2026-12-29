import asyncio
import base64
import io
import json
import os
import tarfile
import subprocess
import sys
import time
import wave
from pathlib import Path

import av
import numpy as np
from rubpy import Client, filters

DATA = Path(__file__).parent / "data"

LINE = "✦━━━━━━━━━━━━━━✦"


def card(title, *rows):
    return "\n".join([LINE, f"  {title}", LINE, *rows, LINE])


def bar(ratio, size=12):
    full = round(max(0, min(1, ratio)) * size)
    return "▰" * full + "▱" * (size - full)


def clock(sec):
    return f"{int(sec) // 60:02d}:{int(sec) % 60:02d}"


HELP = card("🎛 پنل مدیریت موزیک",
    "🎵 پخش",
    "▸ پخش (ریپلای) ← آهنگ جدید",
    "▸ پخش | ادامه ← ادامه آهنگ",
    "▸ توقف | از اول",
    "▸ جلو 30 | عقب 30",
    "▸ تکرار روشن | تکرار خاموش",
    "",
    "🔊 صدا",
    "▸ صدا 0 تا 100 | بیصدا",
    "▸ صدا + | صدا -",
    "",
    "📞 کال",
    "▸ کال | قطع کال",
    "▸ محافظ روشن | محافظ خاموش",
    "",
    "📊 اطلاعات",
    "▸ وضعیت | پینگ | آیدی | پنل",
    "",
    "👑 مخصوص مالک",
    "▸ ادمین | حذف ادمین (ریپلای)",
    "▸ ادمین‌ها | پاکسازی ادمین‌ها",
    "▸ قفل | بازکردن")


def find_key(obj, key):
    """اولین مقدار کلیدی که نامش key دارد را در پاسخ روبیکا پیدا می‌کند."""
    obj = getattr(obj, "original_update", obj)
    if isinstance(obj, dict):
        for name, value in obj.items():
            if key in name and isinstance(value, str) and value:
                return value
        obj = list(obj.values())
    if isinstance(obj, list):
        for item in obj:
            found = find_key(item, key)
            if found:
                return found
    return None


def restore():
    """روی سرور، نشست‌ها را از متغیر SESSION_DATA بازسازی می‌کند."""
    packed = os.environ.get("SESSION_DATA")
    if packed and not (DATA / "owner.txt").exists():
        DATA.mkdir(exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(packed)), mode="r:gz") as tar:
            tar.extractall(DATA)


def render(src, dst, offset, volume):
    """آهنگ را از ثانیه offset و با صدای دلخواه به WAV تبدیل می‌کند؛ مدت خروجی را برمی‌گرداند."""
    rate, skip, total = 48000, int(offset * 48000), 0
    resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
    with av.open(str(src)) as box, wave.open(str(dst), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        for frame in box.decode(audio=0):
            for part in resampler.resample(frame):
                data = part.to_ndarray().reshape(-1)
                if skip >= data.size:
                    skip -= data.size
                    continue
                data, skip = data[skip:], 0
                out.writeframes((data * (volume / 100)).astype(np.int16).tobytes())
                total += data.size
    return total / rate


def worker(n):
    bot = Client(name=str(DATA / f"account_{n}"))
    master = (DATA / "owner.txt").read_text().strip()
    state_file = DATA / f"state_{n}.json"
    state = {"admins": [], "volume": 100, "repeat": False, "guard": True, "locked": False}
    if state_file.exists():
        state.update(json.loads(state_file.read_text()))
    songs = {}   # گروه -> {path, offset, started, task}
    me = []
    lock = asyncio.Lock()
    calls = {}   # گروه -> شناسه کال
    monitor_task = []

    def save():
        state_file.write_text(json.dumps(state))

    async def pause(chat):
        song = songs.get(chat)
        if not song or not song.get("task"):
            return False
        task = song.pop("task")
        if song["started"]:
            song["offset"] += time.monotonic() - song["started"]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return True

    async def call_id(chat):
        return find_key(await bot.get_group_info(chat), "voice_chat_id")

    async def open_call(chat):
        """True اگر کال باز باشد."""
        try:
            vid = await call_id(chat)
            if not vid:
                vid = find_key(await bot.create_group_voice_chat(chat), "voice_chat_id")
            calls[chat] = vid
            return True
        except Exception as e:
            print("open call:", repr(e))
            return False

    async def close_call(chat):
        vid = await call_id(chat) or calls.get(chat)
        if not vid:
            return False
        await bot.discard_group_voice_chat(chat, vid)
        calls.pop(chat, None)
        return True

    async def run(chat, song):
        out = DATA / f"play_{n}_{chat}.wav"
        try:
            while True:
                length = await asyncio.to_thread(
                    render, song["path"], out, song["offset"], state["volume"])
                if length <= 0:
                    break
                song["total"] = song["offset"] + length
                song["started"] = time.monotonic()
                await bot.voice_chat_player(chat, str(out))
                await asyncio.sleep(max(0, length - (time.monotonic() - song["started"])))
                song["offset"], song["started"] = 0, None
                if not state["repeat"]:
                    break
            song["offset"] = 0
            song.pop("task", None)
            await bot.send_message(chat, card("🏁 آهنگ تمام شد", "▸ برای پخش دوباره: پخش"))
        except Exception as e:
            song.pop("task", None)
            song["failed"] = True
            print("call:", repr(e))

    async def recover(chat, reason):
        song = songs[chat]
        now = time.monotonic()
        song["tries"] = [t for t in song.get("tries", []) if now - t < 120] + [now]
        await pause(chat)
        song.pop("failed", None)
        song.pop("task", None)
        song["offset"] = max(0, song["offset"] - 5)
        if len(song["tries"]) > 4:
            return await bot.send_message(chat, card("⚠️ پخش متوقف شد",
                "چند بار پشت هم قطع شد.", "دسترسی ربات را بررسی کنید و بنویسید: پخش"))
        await bot.send_message(chat, card("🛡 محافظ کال", reason,
            f"▸ ادامه از {clock(song['offset'])}"))
        await open_call(chat)
        await asyncio.sleep(2)
        play(chat)

    async def monitor():
        while True:
            await asyncio.sleep(5)
            for chat, song in list(songs.items()):
                try:
                    async with lock:
                        if not state["guard"]:
                            continue
                        if song.get("failed"):
                            await recover(chat, "⚠️ پخش قطع شد، دوباره وصل می‌شوم.")
                        elif song.get("task") and song.get("started"):
                            vid = await call_id(chat)
                            if vid:
                                song["seen"] = vid
                            elif song.pop("seen", None):
                                await recover(chat, "📵 کال بسته شد، دوباره می‌سازم.")
                except Exception as e:
                    print("monitor:", repr(e))

    def play(chat):
        song = songs[chat]
        song["started"] = None
        song["task"] = asyncio.create_task(run(chat, song))

    async def target(update):
        if not update.reply_message_id:
            return None
        result = await bot.get_messages_by_id(update.object_guid, [update.reply_message_id])
        return result.messages[0]

    async def handle(update, text):
        chat, user = update.object_guid, update.author_guid
        if not me:
            me.append((await bot.get_me()).user.user_guid)
        owner = user in (master, me[0])
        if not chat.startswith("g") or not (owner or user in state["admins"]):
            return
        if state["locked"] and not owner:
            return
        if not monitor_task:
            monitor_task.append(asyncio.create_task(monitor()))

        async def say(title, *rows):
            await update.reply(card(title, *rows))

        async def restart(change):
            was = await pause(chat)
            change()
            if was:
                play(chat)

        def volume(value):
            state["volume"] = max(0, min(100, value))
            save()

        words = text.split()
        song = songs.get(chat)
        toggles = {"تکرار": ("repeat", "🔁 تکرار"), "محافظ": ("guard", "🛡 محافظ کال")}

        if text in ("پخش", "ادامه"):
            msg = await target(update) if text == "پخش" else None
            if msg:
                f = getattr(msg, "file_inline", None)
                if not f or f.type not in ("Music", "Voice", "File"):
                    return await say("❌ خطا", "روی یک آهنگ ریپلای کنید.")
                data = await bot.download(f)
                await pause(chat)
                path = DATA / f"song_{n}_{chat}"
                path.write_bytes(data)
                song = songs[chat] = {"path": path, "offset": 0,
                                      "name": getattr(f, "file_name", "آهنگ")}
            elif not song:
                return await say("📭 خالی", "اول روی یک آهنگ ریپلای بزنید.")
            elif song.get("task"):
                return await say("🎶 در حال پخش است")
            song["tries"] = []
            song.pop("failed", None)
            await open_call(chat)
            play(chat)
            await say("▶️ در حال پخش", f"🎵 {song['name']}",
                      f"🔊 {bar(state['volume'] / 100)} {state['volume']}٪")
        elif text == "توقف":
            if song:
                song.pop("failed", None)
            if await pause(chat):
                await say("⏸ متوقف شد", f"⏱ {clock(song['offset'])}", "▸ ادامه: پخش")
            else:
                await say("💤 چیزی پخش نمی‌شود")
        elif text == "از اول" or (len(words) == 2 and words[0] in ("جلو", "عقب")
                                  and words[1].isdecimal()):
            if not song:
                return await say("📭 آهنگی نیست")

            def seek():
                if text == "از اول":
                    song["offset"] = 0
                else:
                    step = int(words[1]) * (1 if words[0] == "جلو" else -1)
                    song["offset"] = max(0, song["offset"] + step)

            await restart(seek)
            await say("⏩ جابه‌جا شد", f"⏱ {clock(song['offset'])}")
        elif text == "بیصدا" or (words[0] == "صدا" and len(words) == 2):
            arg = "0" if text == "بیصدا" else words[1]
            if arg in ("+", "-"):
                value = state["volume"] + (10 if arg == "+" else -10)
            elif arg.isdecimal() and int(arg) <= 100:
                value = int(arg)
            else:
                return await say("❌ خطا", "عددی بین 0 تا 100 بنویسید.")
            await restart(lambda: volume(value))
            await say("🔊 تنظیم صدا", f"{bar(state['volume'] / 100)} {state['volume']}٪")
        elif len(words) == 2 and words[0] in toggles and words[1] in ("روشن", "خاموش"):
            key, title = toggles[words[0]]
            state[key] = words[1] == "روشن"
            save()
            await say(title, "✅ روشن شد" if state[key] else "⛔️ خاموش شد")
        elif text == "کال":
            ok = await open_call(chat)
            await say("📞 کال باز است" if ok else "❌ کال ساخته نشد",
                      *([] if ok else ["ربات باید ادمین گروه باشد."]))
        elif text == "قطع کال":
            if song:
                song.pop("failed", None)
                song.pop("seen", None)
            await pause(chat)
            closed = await close_call(chat)
            await say("📵 کال قطع شد" if closed else "💤 کالی پیدا نشد")
        elif text == "وضعیت":
            rows = ["📭 آهنگی نیست"]
            if song:
                playing = bool(song.get("task"))
                pos = song["offset"]
                if playing and song.get("started"):
                    pos += time.monotonic() - song["started"]
                total = song.get("total", 0)
                rows = [f"🎵 {song['name']}",
                        "▶️ در حال پخش" if playing else "⏸ متوقف",
                        f"{bar(pos / total if total else 0)}",
                        f"⏱ {clock(pos)} / {clock(total)}"]
            await say("📊 وضعیت ربات", *rows,
                      f"🔊 صدا: {state['volume']}٪",
                      f"🔁 تکرار: {'✅' if state['repeat'] else '⛔️'}",
                      f"🛡 محافظ: {'✅' if state['guard'] else '⛔️'}",
                      f"🔒 قفل: {'✅' if state['locked'] else '⛔️'}",
                      f"👥 ادمین‌ها: {len(state['admins'])}")
        elif text == "پینگ":
            await say("🏓 ربات آنلاین است")
        elif text == "آیدی":
            await say("🆔 شناسه شما", user)
        elif text in ("پنل", "راهنما"):
            await update.reply(HELP)
        elif text in ("ادمین", "حذف ادمین") and owner:
            msg = await target(update)
            if not msg:
                return await say("❌ خطا", "روی پیام شخص ریپلای کنید.")
            guid = msg.author_object_guid
            if guid in state["admins"]:
                state["admins"].remove(guid)
            if text == "ادمین":
                state["admins"].append(guid)
            save()
            await say("👑 ادمین اضافه شد" if text == "ادمین" else "🗑 ادمین حذف شد")
        elif text == "ادمین‌ها" and owner:
            await say("👥 ادمین‌ها", *(state["admins"] or ["ادمینی نیست."]))
        elif text == "پاکسازی ادمین‌ها" and owner:
            state["admins"] = []
            save()
            await say("🧹 همه ادمین‌ها حذف شدند")
        elif text in ("قفل", "بازکردن") and owner:
            state["locked"] = text == "قفل"
            save()
            await say("🔒 فقط مالک" if state["locked"] else "🔓 ادمین‌ها آزادند")

    @bot.on_message_updates(filters.text)
    async def on_text(update):
        text = (update.text or "").strip()
        if not text:
            return
        try:
            async with lock:
                await handle(update, text)
        except Exception as e:
            print(f"account {n}:", repr(e))

    bot.run()


def launch():
    restore()
    if not (DATA / "owner.txt").exists():
        raise SystemExit("اول login.py را اجرا و حساب ۱ را وارد کنید.")
    numbers = [n for n in range(1, 6) if list(DATA.glob(f"account_{n}.*"))]
    start = lambda n: subprocess.Popen([sys.executable, __file__, str(n)])
    procs = {n: start(n) for n in numbers}
    print("حساب‌های فعال:", numbers)
    try:
        while True:
            time.sleep(10)
            for n, p in procs.items():
                if p.poll() is not None:
                    print("اجرای دوباره حساب", n)
                    procs[n] = start(n)
    finally:
        for p in procs.values():
            p.terminate()


if __name__ == "__main__":
    worker(int(sys.argv[1])) if len(sys.argv) > 1 else launch()
