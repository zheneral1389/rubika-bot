"""ورود به روبیکا از داخل مرورگر (برای ریلوی). رمز صفحه: متغیر LOGIN_KEY"""
import builtins, html, os, queue, secrets, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

KEY = os.environ.get("LOGIN_KEY", "")
answers = queue.Queue()
state = {"prompt": None, "server": None}


class Page(BaseHTTPRequestHandler):
    def show(self, msg=""):
        p = state["prompt"]
        form = (f'<p dir="ltr">{html.escape(p)}</p><form method="post">'
                'رمز صفحه:<br><input type="password" name="key"><br>'
                'جواب:<br><input name="value" dir="ltr" autocomplete="off"><br><br>'
                '<button>ارسال</button></form>') if p else "<p>الان چیزی لازم نیست. چند ثانیه بعد صفحه رو تازه کن.</p>"
        body = ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                f'<body dir="rtl" style="font-size:20px;padding:16px"><b>{msg}</b>{form}').encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.show()

    def do_POST(self):
        data = parse_qs(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 2000)).decode())
        if not secrets.compare_digest(data.get("key", [""])[0].encode(), KEY.encode()):
            return self.show("رمز صفحه اشتباهه.")
        value = data.get("value", [""])[0].strip()
        if state["prompt"] and value:
            state["prompt"] = None
            answers.put(value)
        self.show("ارسال شد. چند ثانیه بعد صفحه رو تازه کن.")

    def log_message(self, *a):
        pass


def web_input(prompt=""):
    if len(KEY) < 8:
        raise SystemExit("متغیر LOGIN_KEY رو با حداقل ۸ کاراکتر تنظیم کن.")
    if not state["server"]:
        state["server"] = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", 8080))), Page)
        threading.Thread(target=state["server"].serve_forever, daemon=True).start()
    state["prompt"] = str(prompt) or "?"
    print("برو توی صفحه‌ی ورود (آدرس سرویس):", prompt, flush=True)
    return answers.get()


builtins.input = web_input
