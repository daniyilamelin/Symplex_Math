import hashlib
import html
import os

from aiohttp import web
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiogram.types import (CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)

from simplex import (InputError, canon_text, format_result, get_result, init_state,
                     parse_expr, render_state, step)

load_dotenv()
router = Router()


class Form(StatesGroup):
    objective = State()
    constraints = State()
    stepping = State()


def mode_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Максимізація", callback_data="mode:max"),
        InlineKeyboardButton(text="Мінімізація", callback_data="mode:min"),
    ]])


def step_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Наступна ітерація", callback_data="step:next")],
        [InlineKeyboardButton(text="Показати розв'язок одразу", callback_data="step:all"),
         InlineKeyboardButton(text="Завершити", callback_data="step:stop")],
    ])


def table_block(title, st):
    return f"<b>{html.escape(title)}</b>\n<pre>{html.escape(render_state(st))}</pre>\n"


async def send_final(message: Message, st, state: FSMContext):
    await message.answer(html.escape(format_result(get_result(st))) + "\n\nНова задача: /new")
    await state.clear()


@router.message(CommandStart())
@router.message(Command("new"))
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Я розв'язую задачі лінійного програмування симплекс-методом.\n"
        "Підтримуються обмеження ≤, ≥ та =. Якщо є ≥ або =, автоматично "
        "застосовується метод штучного базису.\n\nОберіть тип задачі:",
        reply_markup=mode_keyboard())


@router.callback_query(F.data.startswith("mode:"))
async def choose_mode(call: CallbackQuery, state: FSMContext):
    await state.update_data(mode=call.data.split(":")[1])
    await state.set_state(Form.objective)
    await call.message.answer("Введіть цільову функцію, наприклад: 2x+5y або -2x1+x2")
    await call.answer()


@router.message(Form.objective, F.text)
async def get_objective(message: Message, state: FSMContext):
    try:
        parse_expr(message.text)
    except InputError as e:
        await message.answer(html.escape(str(e)))
        return
    await state.update_data(objective=message.text)
    await state.set_state(Form.constraints)
    await message.answer(
        "Введіть обмеження, кожне з нового рядка (одним повідомленням):\n"
        "x+2y&lt;=8\n3x+2y&gt;=12\nx-y=1\n"
        "Для ПК версій після першого обмеження комбінація клавіш Shift+Enter\n"
        "Для мобільної версії просто перехід на новий рядок\n")


@router.message(Form.constraints, F.text)
async def get_constraints(message: Message, state: FSMContext):
    data = await state.get_data()
    lines = [ln for ln in message.text.splitlines() if ln.strip()]
    try:
        st = init_state(data["objective"], lines, data["mode"])
    except InputError as e:
        await message.answer(f"{html.escape(str(e))}\nСпробуйте ще раз.")
        return
    await state.update_data(sim=st)
    await state.set_state(Form.stepping)

    canon = canon_text(st)
    if canon:                                   # метод штучного базису: спершу канонічна форма
        await message.answer(f"<pre>{html.escape(canon)}</pre>")
    title = "Початкова таблиця" + (" допоміжної задачі" if st["phase"] == 1 else "")
    await message.answer(table_block(title, st), reply_markup=step_keyboard())


@router.callback_query(Form.stepping, F.data.startswith("step:"))
async def on_step(call: CallbackQuery, state: FSMContext):
    action = call.data.split(":")[1]
    data = await state.get_data()
    st = data["sim"]
    await call.answer()
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    if action == "stop":
        await state.clear()
        await call.message.answer("Розв'язок перервано. Нова задача: /new")
        return

    if action == "next":
        title = step(st)
        if title is None:                       # метод зупинився
            await send_final(call.message, st, state)
            return
        await state.update_data(sim=st)
        await call.message.answer(table_block(title, st), reply_markup=step_keyboard())
        return

    # action == "all": решта ітерацій одразу
    chunk, guard = "", 0
    while st["status"] == "running" and guard < 100:
        title = step(st)
        guard += 1
        if title is None:
            break
        block = table_block(title, st)
        if len(chunk) + len(block) > 3500:
            await call.message.answer(chunk)
            chunk = ""
        chunk += block
    if chunk:
        await call.message.answer(chunk)
    await send_final(call.message, st, state)


@router.callback_query(F.data.startswith("step:"))
async def stale_button(call: CallbackQuery):
    await call.answer("Ця задача вже завершена або бот перезапускався. Нова: /new", show_alert=True)


WEBHOOK_PATH = "/webhook"


async def on_startup(bot: Bot, base_url: str, secret: str):
    await bot.set_webhook(f"{base_url}{WEBHOOK_PATH}", secret_token=secret)


async def health(request: web.Request) -> web.Response:
    return web.Response(text="ok")           # сюди можна пінгувати, щоб сервіс не засинав


def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Задайте токен: змінна середовища BOT_TOKEN")
    # Render сам задає RENDER_EXTERNAL_URL; WEBHOOK_URL потрібен лише для іншого хостингу
    base_url = (os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
    if not base_url:
        raise SystemExit("Задайте WEBHOOK_URL (публічна адреса сервісу, https://...)")
    secret = hashlib.sha256(token.encode()).hexdigest()[:32]   # Telegram підписує запити цим ключем

    bot = Bot(token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    dp.startup.register(on_startup)

    app = web.Application()
    app.router.add_get("/", health)
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot, base_url=base_url, secret=secret)

    web.run_app(app, host="0.0.0.0", port=int(os.getenv("PORT", "8080")))


if __name__ == "__main__":
    main()