"""مدیر چند اکانت (تا ۳ اسلات هم‌زمان). هر اسلات = یه پروسه‌ی کاملاً جدا با ورود جدا.
شماره‌ی اسلات رو با انتهای آدرس مشخص کن: .../1  یا  .../2  یا  .../3
رمز هر اسلات: متغیر SLOT1_KEY, SLOT2_KEY, SLOT3_KEY
"""
import asyncio, builtins, multiprocessing as mp, os, threading
from pathlib import Path

import weblogin

N = int(os.environ.get("MAX_SLOTS", "3"))
PORT = int(os.environ.get("PORT", "8080"))
DATA = Path(os.environ.get("DATA_DIR", "/data"))


async def run_slot(n: int):
    from bot_core import AccountBot
    from rubpy import Client

    base = DATA / f"slot{n}"
    base.mkdir(parents=True, exist_ok=True)
    app = Client(name=str(base / "music"))
    bot = AccountBot(app, base)

    @app.on_message_updates()
    async def _(update):
        await bot.handle(update)

    try:
        async with app:
            watcher = asyncio.create_task(bot.watch())
            print(f"[slot {n}] وصل شد و منتظر پیامه.", flush=True)
            listen = getattr(app, "run_until_disconnected", None) or getattr(app, "get_updates", None)
            print(f"[slot {n}] شنود پیام: {getattr(listen, '__name__', listen)}", flush=True)
            if listen:
                await listen()
            await asyncio.Event().wait()
    except Exception as e:
        print(f"[slot {n}] قطع شد: {repr(e)}", flush=True)


def slot_process(n, prompts, answers):
    def web_input(prompt=""):
        prompts.put(str(prompt))
        return answers.get()

    builtins.input = web_input      # فقط داخل همین پروسه
    asyncio.run(run_slot(n))


def relay(web_input, prompts, answers):
    """سؤال ورود رو از پروسه‌ی اسلات می‌گیره و جواب مرورگر رو برمی‌گردونه."""
    while True:
        answers.put(web_input(prompts.get()))


def main():
    weblogin.start_server(PORT)
    ctx = mp.get_context("spawn")
    for n in range(1, N + 1):
        key = os.environ.get(f"SLOT{n}_KEY", "")
        if not key:
            print(f"[slot {n}] غیرفعال: SLOT{n}_KEY تنظیم نشده.", flush=True)
            continue
        prompts, answers = ctx.Queue(), ctx.Queue()
        web_input = weblogin.make_input(str(n), key)
        threading.Thread(target=relay, args=(web_input, prompts, answers), daemon=True).start()
        ctx.Process(target=slot_process, args=(n, prompts, answers), daemon=True).start()
    print("صفحه‌ی ورود هر اسلات: آدرس سرویس + /1  یا  /2  یا  /3", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
