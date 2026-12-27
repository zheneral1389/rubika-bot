"""اشتراک‌ها، کدها و مالک کل. بین همه‌ی رباتا مشترکه (فایل /data/shared.json)."""
import fcntl, json, secrets, time
from contextlib import contextmanager
from pathlib import Path

DAY = 86400


class Store:
    def __init__(self, folder: Path):
        self.path = folder / "shared.json"
        self.lock = folder / "shared.lock"

    @contextmanager
    def edit(self):
        """قفل بین پروسه‌ها؛ تغییرات آخر بلوک ذخیره می‌شه."""
        with open(self.lock, "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            d = json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}
            d.setdefault("owner", None)
            d.setdefault("codes", {})   # code -> days
            d.setdefault("used", {})    # code -> gid
            d.setdefault("subs", {})    # slot -> {gid, expires, owner, admins, public, ended}
            yield d
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
            tmp.replace(self.path)

    def read(self):
        with self.edit() as d:
            return d


def active(sub):
    return bool(sub) and sub["expires"] > time.time()


def left(sub):
    s = int(sub["expires"] - time.time())
    return f"{s // DAY} روز و {s % DAY // 3600} ساعت"


def redeem(store, slot, gid, uid, code):
    """جواب متنی برمی‌گردونه؛ None یعنی ساکت بمون."""
    with store.edit() as d:
        if code not in d["codes"]:
            return None if d["used"].get(code) == gid else "❌ کد نامعتبره یا قبلاً استفاده شده."
        sub = d["subs"].get(slot)
        if active(sub) and sub["gid"] != gid:
            return "این ربات الان اشتراک گروه دیگه‌ای داره. کدت مصرف نشد."
        days = d["codes"].pop(code)
        d["used"][code] = gid
        if active(sub):
            sub["expires"] += days * DAY
        else:
            sub = d["subs"][slot] = {"gid": gid, "expires": time.time() + days * DAY, "owner": uid,
                                     "admins": [], "public": False, "ended": False}
        return f"✅ اشتراک فعال شد. باقی‌مونده: {left(sub)}\nراهنما: راهنمای موزیک"


PANEL = """🛠 پنل مدیریت
ساخت کد 30   (عدد = تعداد روز)
کدها
حذف کد VIP-XXXX
ربات ها
تمدید 2 30   (ربات ۲، سی روز)
لغو 2"""


def panel(store, uid, text):
    """دستورهای پیوی مالک. None یعنی ساکت بمون."""
    with store.edit() as d:
        if uid != d["owner"]:
            return None
        w = text.split()
        if text == "پنل":
            return PANEL
        if len(w) == 3 and w[:2] == ["ساخت", "کد"] and w[2].isdecimal() and int(w[2]) > 0:
            code = "VIP-" + secrets.token_hex(5).upper()
            d["codes"][code] = int(w[2])
            return code
        if text == "کدها":
            return "\n".join(f"{c}  ({n} روز)" for c, n in d["codes"].items()) or "کد استفاده‌نشده‌ای نیست."
        if len(w) == 3 and w[:2] == ["حذف", "کد"]:
            return "حذف شد." if d["codes"].pop(w[2].upper(), None) else "همچین کدی نیست."
        if text in ("ربات ها", "ربات‌ها"):
            return "\n".join(f"ربات {n}: {left(s)} | گروه {s['gid']}" if active(s) else f"ربات {n}: آزاد"
                             for n in "123" for s in [d["subs"].get(n)])
        if len(w) == 3 and w[0] == "تمدید" and w[1].isdecimal() and w[2].isdecimal():
            s = d["subs"].get(str(int(w[1])))
            if not s:
                return "این ربات هنوز مشتری نداشته."
            s["expires"] = max(s["expires"], time.time()) + int(w[2]) * DAY
            s["ended"] = False
            return f"✅ تمدید شد: {left(s)}"
        if len(w) == 2 and w[0] == "لغو" and w[1].isdecimal():
            s = d["subs"].get(str(int(w[1])))
            if not active(s):
                return "اشتراک فعالی نداره."
            s["expires"] = 0
            return "لغو شد."
        return None
