"""مدیر چند اکانت (تا ۳ اسلات هم‌زمان). هر اسلات = یه اکانت کامل جدا با ورود جدا.
شماره‌ی اسلات رو با انتهای آدرس مشخص کن: .../1  یا  .../2  یا  .../3
رمز هر اسلات: متغیر SLOT1_KEY, SLOT2_KEY, SLOT3_KEY
"""
import asyncio, builtins, os
from pathlib import Path

import weblogin
from bot_core import AccountBot
from rubpy import Client

N = int(os.environ.get("MAX_SLOTS", "3"))
PORT = int(os.environ.get("PORT", "8080"))
DATA = Path(os.environ.get("DATA_DIR", "/data"))


async def run_slot(n: int):
    key = os.environ.get(f"SLOT{n}_KEY", "")
    if not key:
        print(f"[slot {n}] غیرفعال: SLOT{n}_KEY تنظیم نشده.")
        return
    base = DATA / f"slot{n}"
    base.mkdir(parents=True, exist_ok=True)
    web_input = weblogin.make_input(str(n), key)
    orig_input = builtins.input
    builtins.input = web_input          # فقط تا پایان ورود لازمه؛ رشته‌ای صداش می‌زنیم
    app = Client(name=str(base / "music"))
    bot = AccountBot(app, base)

    @app.on_message_updates()
    async def _(update):
        await bot.handle(update)

    try:
        async with app:
            builtins.input = orig_input   # بعد از ورود، ورودی عادی برگرده
            print(f"[slot {n}] وصل شد و منتظر پیامه.")
            await asyncio.Event().wait()
    except Exception as e:
        print(f"[slot {n}] قطع شد: {repr(e)}")


async def main():
    weblogin.start_server(PORT)
    print("صفحه‌ی ورود هر اسلات: آدرس سرویس + /1  یا  /2  یا  /3")
    await asyncio.gather(*(run_slot(i) for i in range(1, N + 1)))


if __name__ == "__main__":
    asyncio.run(main())
