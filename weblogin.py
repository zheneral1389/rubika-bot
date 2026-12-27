"""ورود به روبیکا از مرورگر، برای چند اسلات جدا.
هر اسلات: /data/slot<N>/music.rp -- پورت و رمز هر اسلات جداست.
"""
import builtins, html, os, queue, secrets, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

_state = {}   # slot -> {"key":.., "prompt":.., "answers": Queue, "server":..}


def _get(slot):
    return _state.setdefault(slot, {"key": "", "prompt": None, "answers": queue.Queue(), "server": None})


class Page(BaseHTTPRequestHandler):
    def _slot(self):
        return self.path.strip("/").split("?")[0] or "1"

    def show(self, msg=""):
        s = _get(self._slot())
        p = s["prompt"]
        form = (f'<p dir="ltr">{html.escape(p)}</p><form method="post">'
                'رمز صفحه:<br><input type="password" name="key"><br>'
                'جواب:<br><input name="value" dir="ltr" autocomplete="off"><br><br>'
                '<button>ارسال</button></form>') if p else "<p>الان چیزی لازم نیست. صفحه خودش تازه می‌شه.</p>"
        fresh = '' if p else '<meta http-equiv="refresh" content="4;url=?">'
        body = ('<!doctype html><meta charset="utf-8">' + fresh +
                '<meta name="viewport" content="width=device-width">'
                f'<body dir="rtl" style="font-size:20px;padding:16px"><b>{msg}</b>{form}').encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.show()

    def do_POST(self):
        slot = self._slot()
        s = _get(slot)
        data = parse_qs(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 2000)).decode())
        if not secrets.compare_digest(data.get("key", [""])[0].encode(), s["key"].encode()):
            return self.show("رمز صفحه اشتباهه.")
        value = data.get("value", [""])[0].strip()
        if s["prompt"] and value:
            s["prompt"] = None
            s["answers"].put(value)
        self.send_response(303)
        self.send_header("Location", "?")
        self.end_headers()

    def log_message(self, *a):
        pass


def start_server(port):
    srv = ThreadingHTTPServer(("0.0.0.0", port), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def make_input(slot, key):
    """برای این اسلات یه تابع input() جایگزین برمی‌گردونه که از مرورگر جواب می‌گیره."""
    s = _get(slot)
    s["key"] = key

    def web_input(prompt=""):
        s["prompt"] = str(prompt) or "?"
        print(f"[slot {slot}] در انتظار ورود مرورگر:", prompt, flush=True)
        return s["answers"].get()

    return web_input
