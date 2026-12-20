# -*- coding: utf-8 -*-
"""
Rubika Self-Bot (Rubpy 7.x)
- بار اول: شماره و کد تایید رو از ترمینال می‌گیره و سشن ذخیره می‌کنه
- کنترل کامل از طریق پیام‌های خودت (بهتره توی Saved Messages بنویسی)
اجرا:  pip install rubpy   سپس   python selfbot.py
"""
import asyncio
import json
import os
import time
import datetime
import random
from collections import OrderedDict

from rubpy import Client, filters
from rubpy.types import Update

SESSION = "selfbot"
SETTINGS_FILE = "settings.json"

# ۱۰ حالت آماده برای وقتی آفلاینی
MODES = [
    ("غذا",      "سلام الان مشغول غذا خوردنم 🍽 بعد از غذا جواب میدم"),
    ("خواب",     "سلام الان خوابم 😴 وقتی بیدار شدم جواب میدم"),
    ("کلاس",     "سلام الان سر کلاسم 📚 بعد از کلاس جواب میدم"),
    ("کار",      "سلام الان سر کارم 💼 هر وقت فرصت کنم جواب میدم"),
    ("ورزش",     "سلام الان مشغول ورزشم 🏋️ بعد از تمرین جواب میدم"),
    ("رانندگی",  "سلام الان پشت فرمونم 🚗 بعدا جواب میدم"),
    ("حمام",     "سلام الان حمام هستم 🚿 بعدا جواب میدم"),
    ("بیرون",    "سلام الان بیرونم 🚶 وقتی رسیدم خونه جواب میدم"),
    ("درس",      "سلام الان دارم درس می‌خونم 📖 بعدا جواب میدم"),
    ("بازی",     "سلام الان مشغول بازیم 🎮 بعد از بازی جواب میدم"),
]

DEFAULTS = {
    "offline": False,
    "offline_text": "سلام الان آنلاین نیستم بعدا جواب میدم",
    "reply_cooldown": 600,       # ثانیه، برای هر نفر
    "anti_delete": True,
    "anti_edit": True,
    "session": {"since": None, "counts": {}},   # آمار دوران آفلاین
    "mode": 0,                   # 0 = متن دلخواه، 1..10 = حالت آماده
    "auto_seen_log": False,
    "debug": False,
    "prefix": "/",
    "blocked_echo": [],
    "keywords": {},              # {"کلمه": "پاسخ"}
    "stats": {"msgs_seen": 0, "replies_sent": 0, "deletes_caught": 0},
}


def load_settings():
    data = {}
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    merged = json.loads(json.dumps(DEFAULTS))
    merged.update(data)
    return merged


def save_settings():
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(S, f, ensure_ascii=False, indent=2)


S = load_settings()
bot = Client(name=SESSION)

MY_GUID = None
CACHE = OrderedDict()            # message_id -> dict
CACHE_MAX = 5000
LAST_REPLY = {}                  # guid -> time
START = time.time()


def g(obj, *names, default=None):
    """گرفتن امن اتریبیوت از آبجکت‌های مختلف rubpy"""
    for n in names:
        try:
            v = getattr(obj, n, None)
            if v not in (None, ""):
                return v
        except Exception:
            pass
    return default


def onoff(v):
    return "✅ روشن" if v else "❌ خاموش"


def fmt_uptime():
    s = int(time.time() - START)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h}س {m}د {s}ث"


def mode_name():
    m = S.get("mode", 0)
    return MODES[m - 1][0] if 1 <= m <= len(MODES) else "متن دلخواه"


def offline_message():
    m = S.get("mode", 0)
    return MODES[m - 1][1] if 1 <= m <= len(MODES) else S["offline_text"]


def panel_text():
    p = S["prefix"]
    return (
        "🎛 پنل کنترل سلف‌بات\n"
        "━━━━━━━━━━━━━━\n"
        f"🌙 حالت آفلاین: {onoff(S['offline'])}  ({mode_name()})\n"
        f"✏️ ضد ویرایش: {onoff(S['anti_edit'])}\n"
        f"🗑 ضد حذف: {onoff(S['anti_delete'])}\n"
        f"🐞 دیباگ: {onoff(S['debug'])}\n"
        f"💬 کلمات کلیدی: {len(S['keywords'])} مورد\n"
        f"⏱ آپتایم: {fmt_uptime()}\n"
        "━━━━━━━━━━━━━━\n"
        f"{p}offline on|off  ← حالت آفلاین\n"
        f"{p}offtext <متن>  ← متن پاسخ آفلاین دلخواه\n"
        f"{p}modes  ← لیست ۱۰ حالت آماده\n"
        f"{p}mode <۱-۱۰ یا نام>  ← انتخاب حالت و آفلاین شدن\n"
        f"{p}mode 0  ← برگشت به متن دلخواه\n"
        f"{p}antiedit on|off  ← ضد ویرایش\n"
        f"{p}cooldown <ثانیه>  ← فاصله پاسخ به هر نفر\n"
        f"{p}antidel on|off  ← ضد حذف\n"
        f"{p}kw add <کلمه> | <پاسخ>  ← پاسخ خودکار\n"
        f"{p}kw del <کلمه>  /  {p}kw list\n"
        f"{p}ping  {p}time  {p}id  {p}info  {p}stats\n"
        f"{p}echo <متن>  ← تکرار متن\n"
        f"{p}spam <تعداد> <متن>  ← حداکثر ۱۰\n"
        f"{p}del  ← (ریپلای) حذف پیام خودت\n"
        f"{p}save  ← (ریپلای) ذخیره در Saved\n"
        f"{p}fwd  ← (ریپلای) فوروارد به Saved\n"
        f"{p}calc <عبارت>  ← ماشین‌حساب\n"
        f"{p}coin  {p}dice  {p}rand <a> <b>\n"
        f"{p}prefix <نماد>  ← تغییر پیشوند\n"
        f"{p}debug on|off  ← چاپ آپدیت‌ها در ترمینال\n"
        f"{p}panel  ← همین منو"
    )


async def notify(text):
    """ارسال هشدار به Saved Messages"""
    try:
        await bot.send_message(MY_GUID, text)
    except Exception as e:
        print("notify error:", e)


def is_pv(guid):
    """فقط چت خصوصی (guid کاربران با u0 شروع می‌شه). گروه و کانال = False"""
    return bool(guid) and str(guid).startswith("u0")


def ckey(chat, mid):
    return f"{chat}:{mid}"


def remember(update: Update):
    chat = g(update, "object_guid")
    mid = str(g(update, "message_id", default=""))
    # فقط پیام‌هایی که فرستنده‌شان خود طرف همین پیوی است (author == chat)
    if not mid or not is_pv(chat) or g(update, "author_guid") != chat:
        return
    CACHE[ckey(chat, mid)] = {
        "chat": chat,
        "author": g(update, "author_guid"),
        "text": g(update, "text", default="[بدون متن / رسانه]"),
        "time": time.time(),
    }
    while len(CACHE) > CACHE_MAX:
        CACHE.popitem(last=False)


async def handle_deleted(ids, chat_guid=None):
    """فقط اگه آپدیت حذف صراحتاً مال یک پیوی باشه عمل می‌کنه؛ بدون guid چت = نادیده"""
    if not is_pv(chat_guid):
        return
    for mid in ids:
        m = CACHE.pop(ckey(chat_guid, mid), None)
        if not m or m["author"] == MY_GUID or m["author"] != chat_guid or not is_pv(m["chat"]):
            continue
        S["stats"]["deletes_caught"] += 1
        save_settings()
        try:
            await bot.send_message(
                m["chat"],
                "👀 دیدم پیام پاک کردی!\n\n📝 متن پیامی که پاک کردی:\n" + str(m["text"]),
            )
        except Exception as e:
            print("delete notice error:", e)


async def handle_edited(update: Update):
    chat = g(update, "object_guid")
    if not is_pv(chat):
        return
    mid = str(g(update, "message_id", default=""))
    m = CACHE.get(ckey(chat, mid))
    new_text = g(update, "text", default="") or ""
    # فقط اگه این پیام قبلاً از خود طرف همین پیوی دیده و کش شده باشه
    if m is None or m["author"] != chat or m["author"] == MY_GUID:
        return
    old = m["text"]
    m["text"] = new_text
    if not S["anti_edit"] or old == new_text:
        return
    try:
        await bot.send_message(
            chat,
            "👀 دیدم پیامت رو ویرایش کردی!\n\n📝 متن قبلی:\n" + str(old)
            + "\n\n🆕 متن جدید:\n" + str(new_text),
        )
    except Exception as e:
        print("edit notice error:", e)


# ───── آمار دوران آفلاین ─────
NAMES = {}


async def name_of(guid):
    if guid in NAMES:
        return NAMES[guid]
    name = str(guid)[:10]
    try:
        info = await bot.get_user_info(guid)
        u = info.user
        full = f"{g(u, 'first_name', default='')} {g(u, 'last_name', default='')}".strip()
        if full:
            name = full
    except Exception:
        pass
    NAMES[guid] = name
    return name


def begin_session():
    if S["session"].get("since") is None:
        S["session"] = {"since": time.time(), "counts": {}}


async def end_session():
    ss = S["session"]
    since = ss.get("since")
    counts = ss.get("counts", {})
    S["session"] = {"since": None, "counts": {}}
    if since is None:
        return "ℹ️ آماری ثبت نشده بود."
    minutes = max(1, round((time.time() - since) / 60))
    total = sum(counts.values())
    text = (
        "📊 گزارش دوران آفلاین\n━━━━━━━━━━━━━━\n"
        f"⏱ مدت آفلاین: {minutes} دقیقه\n"
        f"👥 تعداد افراد: {len(counts)}\n"
        f"💬 کل پیام‌ها: {total}\n"
    )
    if counts:
        text += "━━━━━━━━━━━━━━\n"
        for i, (guid, n) in enumerate(sorted(counts.items(), key=lambda x: -x[1]), 1):
            text += f"{i}. {await name_of(guid)}: {n} پیام\n"
    else:
        text += "هیچکس پیام نداد."
    return text


# ───────────────────────── دستورات ─────────────────────────
async def run_command(update: Update, text: str):
    p = S["prefix"]
    body = text[len(p):].strip()
    parts = body.split(maxsplit=1)
    cmd = parts[0].lower() if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in ("panel", "help", "menu", "پنل"):
        return await update.reply(panel_text())

    if cmd == "ping":
        t = time.time()
        msg = await update.reply("🏓 ...")
        return await update.reply(f"🏓 پونگ! {int((time.time() - t) * 1000)}ms")

    if cmd == "time":
        n = datetime.datetime.now()
        return await update.reply(f"🕒 {n:%Y-%m-%d %H:%M:%S}")

    if cmd == "id":
        return await update.reply(
            f"🆔 چت: {g(update, 'object_guid')}\n👤 شما: {MY_GUID}\n💬 پیام: {g(update, 'message_id')}"
        )

    if cmd == "info":
        try:
            me = await bot.get_me()
            u = me.user
            return await update.reply(
                f"👤 {g(u, 'first_name', default='')} {g(u, 'last_name', default='')}\n"
                f"🔗 @{g(u, 'username', default='-')}\n"
                f"📞 {g(u, 'phone', default='-')}\n"
                f"🆔 {g(u, 'user_guid', default='-')}"
            )
        except Exception as e:
            return await update.reply(f"خطا: {e}")

    if cmd == "stats":
        st = S["stats"]
        return await update.reply(
            f"📊 پیام‌های دیده‌شده: {st['msgs_seen']}\n"
            f"💬 پاسخ‌های ارسالی: {st['replies_sent']}\n"
            f"🗑 حذف‌های شکار شده: {st['deletes_caught']}\n"
            f"⏱ آپتایم: {fmt_uptime()}"
        )

    if cmd == "offline":
        if arg.lower() in ("on", "روشن", "1"):
            S["offline"] = True
            begin_session()
            save_settings()
            return await update.reply(f"🌙 حالت آفلاین: {onoff(True)}  ({mode_name()})")
        was_on = S["offline"]
        S["offline"] = False
        report = await end_session()
        save_settings()
        return await update.reply("🌙 حالت آفلاین: ❌ خاموش\n\n" + (report if was_on else "ℹ️ آفلاین روشن نبود."))

    if cmd == "modes":
        lines = [f"{i}. {n} ← {t}" for i, (n, t) in enumerate(MODES, 1)]
        return await update.reply("🎭 حالت‌های آماده:\n\n" + "\n".join(lines)
                                  + f"\n\nانتخاب: {p}mode 1")

    if cmd == "mode":
        idx = None
        if arg.isdigit():
            idx = int(arg)
        else:
            for i, (n, _t) in enumerate(MODES, 1):
                if arg and arg == n:
                    idx = i
        if idx is None or not (0 <= idx <= len(MODES)):
            return await update.reply(f"مثال: {p}mode 1  یا  {p}mode غذا   (لیست: {p}modes)")
        S["mode"] = idx
        if idx != 0:
            S["offline"] = True
            begin_session()
        save_settings()
        return await update.reply(f"✅ حالت «{mode_name()}» فعال شد\n\nپاسخ:\n{offline_message()}")

    if cmd == "antiedit":
        S["anti_edit"] = arg.lower() in ("on", "روشن", "1")
        save_settings()
        return await update.reply(f"✏️ ضد ویرایش: {onoff(S['anti_edit'])}")

    if cmd == "offtext":
        if not arg:
            return await update.reply(f"متن فعلی:\n{S['offline_text']}")
        S["offline_text"] = arg
        S["mode"] = 0
        save_settings()
        return await update.reply("✅ متن آفلاین ذخیره شد")

    if cmd == "cooldown":
        if arg.isdigit():
            S["reply_cooldown"] = int(arg)
            save_settings()
            return await update.reply(f"⏱ فاصله پاسخ: {arg} ثانیه")
        return await update.reply("عدد بده. مثال: /cooldown 600")

    if cmd == "antidel":
        S["anti_delete"] = arg.lower() in ("on", "روشن", "1")
        save_settings()
        return await update.reply(f"🗑 ضد حذف: {onoff(S['anti_delete'])}")

    if cmd == "debug":
        S["debug"] = arg.lower() in ("on", "روشن", "1")
        save_settings()
        return await update.reply(f"🐞 دیباگ: {onoff(S['debug'])}")

    if cmd == "prefix":
        if arg and len(arg) <= 2:
            S["prefix"] = arg
            save_settings()
            return await update.reply(f"✅ پیشوند جدید: {arg}")
        return await update.reply("یک یا دو کاراکتر بده")

    if cmd == "kw":
        sub = arg.split(maxsplit=1)
        action = sub[0].lower() if sub else ""
        rest = sub[1] if len(sub) > 1 else ""
        if action == "add" and "|" in rest:
            k, v = [x.strip() for x in rest.split("|", 1)]
            S["keywords"][k] = v
            save_settings()
            return await update.reply(f"✅ اضافه شد: {k}")
        if action == "del":
            if S["keywords"].pop(rest.strip(), None) is not None:
                save_settings()
                return await update.reply("🗑 حذف شد")
            return await update.reply("پیدا نشد")
        if action == "list":
            if not S["keywords"]:
                return await update.reply("لیست خالیه")
            return await update.reply("\n".join(f"• {k} ← {v}" for k, v in S["keywords"].items()))
        return await update.reply(f"مثال: {p}kw add سلام | سلام عزیز")

    if cmd == "echo":
        return await update.reply(arg or "متن بده")

    if cmd == "spam":
        sp = arg.split(maxsplit=1)
        if len(sp) == 2 and sp[0].isdigit():
            n = min(int(sp[0]), 10)
            for _ in range(n):
                await bot.send_message(g(update, "object_guid"), sp[1])
                await asyncio.sleep(1.2)
            return
        return await update.reply(f"مثال: {p}spam 3 سلام")

    if cmd == "calc":
        allowed = set("0123456789+-*/().% ")
        if arg and set(arg) <= allowed:
            try:
                return await update.reply(f"🧮 {arg} = {eval(arg, {'__builtins__': {}}, {})}")
            except Exception:
                return await update.reply("عبارت نامعتبر")
        return await update.reply("فقط عدد و + - * / ( ) مجازه")

    if cmd == "coin":
        return await update.reply(random.choice(["🪙 شیر", "🪙 خط"]))

    if cmd == "dice":
        return await update.reply(f"🎲 {random.randint(1, 6)}")

    if cmd == "rand":
        ab = arg.split()
        if len(ab) == 2 and all(x.lstrip("-").isdigit() for x in ab):
            a, b = sorted(map(int, ab))
            return await update.reply(f"🎯 {random.randint(a, b)}")
        return await update.reply(f"مثال: {p}rand 1 100")

    # دستورات ریپلایی
    reply_id = g(update, "reply_to_message_id")
    chat = g(update, "object_guid")

    if cmd == "del":
        ids = [str(g(update, "message_id"))]
        if reply_id:
            ids.append(str(reply_id))
        try:
            return await bot.delete_messages(chat, ids)
        except Exception as e:
            return print("del error:", e)

    if cmd in ("save", "fwd"):
        if not reply_id:
            return await update.reply("روی یک پیام ریپلای کن")
        try:
            await bot.forward_messages(chat, [str(reply_id)], MY_GUID)
            return await update.reply("✅ ذخیره شد")
        except Exception as e:
            return await update.reply(f"خطا: {e}")

    return await update.reply(f"دستور نامعتبر. {p}panel")


# ───────────────────────── هندلر اصلی ─────────────────────────
@bot.on_message_updates()
async def main_handler(update: Update):
    global MY_GUID
    try:
        # گروه و کانال: همین اول رها می‌شن، هیچ کاری روشون انجام نمی‌شه
        chat = g(update, "object_guid")
        if not is_pv(chat):
            return

        await ensure_init()
        if S["debug"]:
            print("UPDATE:", update)

        # تشخیص حذف پیام (بسته به نوع آپدیت)
        action = str(g(update, "action", "type", default="")).lower()
        if "delete" in action or "remove" in action:
            if S["anti_delete"]:
                ids = g(update, "message_ids", "removed_message_ids", default=None)
                if ids is None:
                    ids = [g(update, "message_id")]
                await handle_deleted(ids, g(update, "object_guid"))
            return

        # تشخیص ویرایش پیام
        if "edit" in action:
            await handle_edited(update)
            return

        text = g(update, "text", default="") or ""
        author = g(update, "author_guid")
        S["stats"]["msgs_seen"] += 1

        # پیام‌های خودت → دستورات
        if author == MY_GUID:
            if text.startswith(S["prefix"]):
                await run_command(update, text)
            return

        # پیام دیگران (فقط پیوی) → کش برای ضد حذف و ضد ویرایش
        remember(update)

        # آمار دوران آفلاین
        if S["offline"]:
            begin_session()
            c = S["session"]["counts"]
            c[author] = c.get(author, 0) + 1
            save_settings()

        now = time.time()
        reply = None

        # کلمات کلیدی
        for k, v in S["keywords"].items():
            if k and k in text:
                reply = v
                break

        # آفلاین
        if reply is None and S["offline"]:
            reply = offline_message()

        if reply and now - LAST_REPLY.get(chat, 0) > S["reply_cooldown"]:
            LAST_REPLY[chat] = now
            await update.reply(reply)
            S["stats"]["replies_sent"] += 1
            save_settings()
    except Exception as e:
        print("handler error:", repr(e))


INIT_DONE = False


async def ensure_init():
    """بار اول که آپدیتی میاد، شناسه خودت رو می‌گیره و پیام فعال‌شدن می‌فرسته"""
    global MY_GUID, INIT_DONE
    if INIT_DONE:
        return
    INIT_DONE = True
    me = await bot.get_me()
    MY_GUID = me.user.user_guid
    print("✅ سلف‌بات فعال شد:", MY_GUID)
    await notify("🤖 سلف‌بات فعال شد.\n" + panel_text())


if __name__ == "__main__":
    print("🚀 در حال اجرا... (برای تست یه پیام توی Saved Messages بنویس: /panel)")
    bot.run()
