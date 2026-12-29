import asyncio
import hmac
import html
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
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
    print("voice methods:", [m for m in dir(bot) if "voice" in m or "call" in m])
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
        method = getattr(bot, "discard_group_voice_chat", None)
        if method:
            await method(chat, vid)
        else:   # بعضی نسخه‌های rubpy این متد را ندارند؛ درخواست مستقیم
            await bot.builder("discardGroupVoiceChat",
                              input={"group_guid": chat, "voice_chat_id": vid})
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
                await say("⏳ در حال دانلود", "▸ کمی صبر کنید")
                lock.release()   # دستورهای دیگر منتظر دانلود نمانند
                try:
                    data = await bot.download(f)
                except Exception as e:
                    print("download:", repr(e))
                    data = None
                finally:
                    await lock.acquire()
                if not data:
                    return await say("❌ دانلود نشد", "اتصال سرور به روبیکا قطع شد.", "دوباره امتحان کنید.")
                song = songs.get(chat)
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
        text = text.replace("ي", "ی").replace("ك", "ک")
        if text == "ادمین ها":
            text = "ادمین‌ها"
        if text == "پاکسازی ادمین ها":
            text = "پاکسازی ادمین‌ها"
        if not text:
            return
        try:
            async with lock:
                await handle(update, text)
        except Exception as e:
            print(f"account {n}:", repr(e))

    bot.run()


def login(n):
    """ورود تعاملی؛ ورودی‌ها از صفحه وب می‌رسند."""
    with Client(name=str(DATA / f"account_{n}")) as client:
        guid = client.get_me().user.user_guid
    if not (DATA / "owner.txt").exists():
        (DATA / "owner.txt").write_text(guid)
    (DATA / f"account_{n}.ok").write_text(guid)
    print("✅ ورود موفق بود.")


workers = {}                 # شماره -> پردازه ربات
pending = {"n": None, "proc": None, "out": "", "at": 0}
guard_lock = threading.RLock()


def stop_process(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


def remove_account(n):
    stop_process(workers.pop(n, None))
    ok = DATA / f"account_{n}.ok"
    owner = DATA / "owner.txt"
    was_owner = ok.exists() and owner.exists() and ok.read_text() == owner.read_text()
    for f in [*DATA.glob(f"account_{n}.*"), DATA / f"state_{n}.json"]:
        f.unlink(missing_ok=True)
    if was_owner:
        owner.unlink()
        others = sorted(DATA.glob("account_*.ok"))
        if others:
            owner.write_text(others[0].read_text())
        for k in list(workers):
            stop_process(workers.pop(k))


def read_output(proc):
    while True:
        chunk = os.read(proc.stdout.fileno(), 1024)
        if not chunk:
            break
        if pending["proc"] is proc:
            pending["out"] = (pending["out"] + chunk.decode(errors="replace"))[-3000:]


def start_login(n):
    stop_process(pending["proc"])
    remove_account(n)
    proc = subprocess.Popen([sys.executable, "-u", __file__, "login", str(n)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    pending.update(n=n, proc=proc, out="", at=time.monotonic())
    threading.Thread(target=read_output, args=(proc,), daemon=True).start()


PAGE = """<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>پنل ربات موزیک</title><style>
body{{background:#0d0d10;color:#eee;font-family:sans-serif;max-width:420px;margin:auto;padding:16px}}
h2{{color:#ff2b4a;text-shadow:0 0 8px #ff2b4a}}
div{{border:1px solid #ff2b4a55;border-radius:12px;padding:12px;margin:10px 0}}
input,button{{font-size:16px;padding:10px;border-radius:8px;border:1px solid #ff2b4a;margin:4px 0}}
input{{width:92%;background:#17171c;color:#fff}}button{{background:#ff2b4a;color:#fff}}
pre{{direction:ltr;white-space:pre-wrap;background:#000;padding:8px}}a{{color:#ff6b80}}
form{{display:inline}}</style><h2>🎧 پنل ربات موزیک</h2>{body}</html>"""

sessions = set()
failures = []


def button(action, label, n):
    return (f'<form method="post"><input type="hidden" name="action" value="{action}">'
            f'<input type="hidden" name="n" value="{n}"><button>{label}</button></form> ')


def dashboard():
    body = ""
    proc = pending["proc"]
    if proc:
        running = proc.poll() is None
        body += (f'<div>ورود حساب {pending["n"]}<pre>{html.escape(pending["out"])}</pre>')
        if running:
            body += ('<form method="post" style="display:block">'
                     '<input type="hidden" name="action" value="send">'
                     '<input name="text" autocomplete="off" placeholder="پاسخ سؤال بالا">'
                     '<button>ارسال</button></form>' + button("cancel", "لغو", 0)
                     + '<a href="/">تازه‌سازی</a></div>')
        else:
            body += button("cancel", "بستن", 0) + "</div>"
    for n in range(1, 6):
        ok = (DATA / f"account_{n}.ok").exists()
        body += f'<div>حساب {n}: {"🟢 فعال" if ok else "⚪️ خالی"}<br>'
        body += button("remove", "حذف", n) if ok else button("login", "ورود با شماره", n)
        body += "</div>"
    return body


class Panel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def authed(self):
        cookie = self.headers.get("Cookie", "")
        return any(f"sid={t}" in cookie for t in sessions)

    def reply(self, body):
        data = PAGE.format(body=body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, cookie=None):
        self.send_response(303)
        self.send_header("Location", "/")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def do_GET(self):
        if self.authed():
            return self.reply(dashboard())
        self.reply('<div><form method="post" style="display:block">'
                   '<input type="hidden" name="action" value="auth">'
                   '<input type="password" name="password" placeholder="رمز پنل">'
                   '<button>ورود</button></form></div>')

    def do_POST(self):
        size = min(int(self.headers.get("Content-Length", 0)), 4096)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(size).decode()).items()}
        action = form.get("action")
        if action == "auth":
            now = time.monotonic()
            failures[:] = [t for t in failures if now - t < 600]
            password = os.environ.get("ADMIN_PASSWORD", "")
            given = form.get("password", "")
            if (len(failures) < 10 and len(password) >= 10
                    and hmac.compare_digest(given.encode(), password.encode())):
                token = secrets.token_urlsafe(32)
                sessions.add(token)
                return self.redirect(f"sid={token}; HttpOnly; Secure; SameSite=Strict; Path=/")
            failures.append(now)
            return self.redirect()
        if not self.authed():
            return self.redirect()
        n = int(form.get("n", "0")) if form.get("n", "0").isdecimal() else 0
        with guard_lock:
            proc = pending["proc"]
            if action == "login" and 1 <= n <= 5:
                start_login(n)
            elif action == "remove" and 1 <= n <= 5:
                remove_account(n)
            elif action == "send" and proc and proc.poll() is None:
                proc.stdin.write((form.get("text", "").strip() + "\n").encode())
                proc.stdin.flush()
            elif action == "cancel":
                stop_process(proc)
                if pending["n"] and not (DATA / f'account_{pending["n"]}.ok').exists():
                    remove_account(pending["n"])
                pending.update(n=None, proc=None, out="")
        if action in ("login", "send"):
            time.sleep(4)
        self.redirect()


def launch():
    DATA.mkdir(exist_ok=True)
    if len(os.environ.get("ADMIN_PASSWORD", "")) < 10:
        print("متغیر ADMIN_PASSWORD (حداقل ۱۰ نویسه) را بسازید.")
    port = int(os.environ.get("PORT", 8080))
    server = ThreadingHTTPServer(("0.0.0.0", port), Panel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print("پنل روی پورت", port)
    while True:
        with guard_lock:
            proc = pending["proc"]
            if proc and proc.poll() is None and time.monotonic() - pending["at"] > 600:
                stop_process(proc)
            for n in range(1, 6):
                if not (DATA / f"account_{n}.ok").exists():
                    continue
                if n not in workers or workers[n].poll() is not None:
                    print("اجرای حساب", n)
                    workers[n] = subprocess.Popen(
                        [sys.executable, "-u", __file__, str(n)], stdin=subprocess.DEVNULL)
        time.sleep(10)


if __name__ == "__main__":
    if sys.argv[1:2] == ["login"]:
        login(int(sys.argv[2]))
    elif len(sys.argv) > 1:
        worker(int(sys.argv[1]))
    else:
        launch()
