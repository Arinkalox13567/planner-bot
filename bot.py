
import logging
from datetime import datetime, timedelta, timezone
import httpx
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

# === НАСТРОЙКИ ===
import os
import os
BOT_TOKEN = os.environ.get("BOT_TOKEN")
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")
USER_TZ_OFFSET_HOURS = 3  # Москва (UTC+3)

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=representation",
}

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)

# === Состояния диалога ===
ASK_YEAR, ASK_MONTH, ASK_DAY, ASK_TIME, ASK_TITLE = range(5)


# === Supabase helpers ===
async def sb_get(path, params=None):
    async with httpx.AsyncClient() as client:
        r = await client.get(
            f"{SUPABASE_URL}/rest/v1/{path}",
            headers=HEADERS,
            params=params or [],
        )
        r.raise_for_status()
        return r.json()


async def sb_post(path, data):
    async with httpx.AsyncClient() as client:
        r = await client.post(
            f"{SUPABASE_URL}/rest/v1/{path}",
            headers=HEADERS,
            json=data,
        )
        r.raise_for_status()
        return r.json()


async def sb_patch(path, data, params):
    async with httpx.AsyncClient() as client:
        r = await client.patch(
            f"{SUPABASE_URL}/rest/v1/{path}",
            headers=HEADERS,
            json=data,
            params=params,
        )
        r.raise_for_status()
        return r.json()


async def sb_delete(path, params):
    async with httpx.AsyncClient() as client:
        r = await client.delete(
            f"{SUPABASE_URL}/rest/v1/{path}",
            headers=HEADERS,
            params=params,
        )
        r.raise_for_status()
        return r.json()


# === Время ===
def parse_datetime(s: str):
    s = s.strip()
    for fmt in ("%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.replace(
                tzinfo=timezone(timedelta(hours=USER_TZ_OFFSET_HOURS))
            )
        except ValueError:
            continue
    return None


def format_dt(dt: datetime):
    return dt.astimezone(
        timezone(timedelta(hours=USER_TZ_OFFSET_HOURS))
    ).strftime("%d.%m.%Y %H:%M")


# === Главное меню ===
def main_menu_keyboard():
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("➕ Добавить план", callback_data="add_plan")],
            [InlineKeyboardButton("📅 Мои планы", callback_data="show_list")],
            [InlineKeyboardButton("❓ Помощь", callback_data="show_help")],
        ]
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "Привет! Я бот-планировщик.\n"
        "Нажми кнопку ниже или используй команды.",
        reply_markup=main_menu_keyboard(),
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "Как добавить план:\n"
        "• Нажми «➕ Добавить план» и отвечай на вопросы по шагам.\n"
        "• Или одной строкой: /add 2026-06-20 15:00 Встреча\n"
        "• Отменить диалог: /cancel\n\n"
        "Посмотреть планы:\n"
        "• /list — на неделю\n"
        "• /list today — на сегодня\n"
        "• /list month — на месяц\n"
        "• /list all — все будущие"
    )


# === Диалог добавления плана ===
async def add_plan_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    if query is not None:
        await query.answer()
        message = query.message
    else:
        message = update.message

    # Если /add вызван с аргументами — быстрый ввод одной строкой
    if query is None and context.args and len(context.args) >= 3:
        date_str = context.args[0]
        time_str = context.args[1]
        title = " ".join(context.args[2:])

        dt = parse_datetime(f"{date_str} {time_str}")
        if not dt:
            await message.reply_text(
                "Не могу разобрать дату/время. Пример: /add 2026-06-20 15:00 Встреча"
            )
            return ConversationHandler.END

        if dt < datetime.now(timezone.utc):
            await message.reply_text("Это время уже прошло. Укажи будущее.")
            return ConversationHandler.END

        await sb_post(
            "plans",
            {
                "user_id": update.effective_user.id,
                "title": title,
                "plan_time": dt.isoformat(),
                "remind_3d": False,
                "remind_1d": False,
            },
        )
        await message.reply_text(
            f"✅ План добавлен: «{title}» на {format_dt(dt)}",
            reply_markup=main_menu_keyboard(),
        )
        return ConversationHandler.END

    # Обычный пошаговый диалог
    context.user_data["plan"] = {}
    await message.reply_text(
        "Шаг 1/5. Какой год? (например, 2026)\n"
        "Чтобы отменить — напиши /cancel"
    )
    return ASK_YEAR


async def got_year(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        year = int(text)
        if year < datetime.now().year or year > 2100:
            raise ValueError
    except ValueError:
        await update.message.reply_text(
            "Введи год числом, например 2026 (не раньше текущего)."
        )
        return ASK_YEAR

    context.user_data["plan"]["year"] = year
    await update.message.reply_text(f"Год: {year}.\nШаг 2/5. Месяц (1–12):")
    return ASK_MONTH


async def got_month(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        month = int(text)
        if month < 1 or month > 12:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Месяц — число от 1 до 12.")
        return ASK_MONTH

    context.user_data["plan"]["month"] = month
    await update.message.reply_text("Шаг 3/5. Число (1–31):")
    return ASK_DAY


async def got_day(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    try:
        day = int(text)
        year = context.user_data["plan"]["year"]
        month = context.user_data["plan"]["month"]
        datetime(year, month, day)  # проверка существования даты
    except ValueError:
        await update.message.reply_text(
            "Некорректное число для этого месяца. Введи ещё раз:"
        )
        return ASK_DAY

    context.user_data["plan"]["day"] = day
    await update.message.reply_text(
        "Шаг 4/5. Во сколько? Формат ЧЧ:ММ (например, 15:30):"
    )
    return ASK_TIME


async def got_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().replace(".", ":")
    try:
        parts = text.split(":")
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError
    except (ValueError, IndexError):
        await update.message.reply_text(
            "Формат времени: ЧЧ:ММ, например 15:30."
        )
        return ASK_TIME

    context.user_data["plan"]["hour"] = hour
    context.user_data["plan"]["minute"] = minute
    await update.message.reply_text("Шаг 5/5. Что за план? Напиши текст:")
    return ASK_TITLE


async def got_title(update: Update, context: ContextTypes.DEFAULT_TYPE):
    title = update.message.text.strip()
    if not title:
        await update.message.reply_text("Текст не может быть пустым. Напиши:")
        return ASK_TITLE

    p = context.user_data["plan"]
    try:
        dt = datetime(
            p["year"],
            p["month"],
            p["day"],
            p["hour"],
            p["minute"],
            tzinfo=timezone(timedelta(hours=USER_TZ_OFFSET_HOURS)),
        )
    except ValueError:
        await update.message.reply_text(
            "Не получилось собрать дату. Начнём заново — /add"
        )
        context.user_data.pop("plan", None)
        return ConversationHandler.END

    if dt < datetime.now(timezone.utc):
        await update.message.reply_text(
            "Это время уже прошло. Начнём заново — нажми «➕ Добавить план» или /add."
        )
        context.user_data.pop("plan", None)
        return ConversationHandler.END

    await sb_post(
        "plans",
        {
            "user_id": update.effective_user.id,
            "title": title,
            "plan_time": dt.isoformat(),
            "remind_3d": False,
            "remind_1d": False,
        },
    )
    await update.message.reply_text(
        f"✅ План добавлен: «{title}» на {format_dt(dt)}",
        reply_markup=main_menu_keyboard(),
    )
    context.user_data.pop("plan", None)
    return ConversationHandler.END


async def cancel_dialog(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("plan", None)
    await update.effective_message.reply_text(
        "Диалог отменён.",
        reply_markup=main_menu_keyboard(),
    )
    return ConversationHandler.END


# === Список планов ===
async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    period = context.args[0].lower() if context.args else "week"
    now = datetime.now(timezone.utc)

    if period == "today":
        end = now + timedelta(days=1)
    elif period == "week":
        end = now + timedelta(days=7)
    elif period == "month":
        end = now + timedelta(days=30)
    else:
        end = None

    params = [
        ("user_id", f"eq.{update.effective_user.id}"),
        ("plan_time", f"gte.{now.isoformat()}"),
        ("order", "plan_time.asc"),
    ]
    if end:
        params.append(("plan_time", f"lte.{end.isoformat()}"))

    plans = await sb_get("plans", params)
    message = update.effective_message

    if not plans:
        await message.reply_text("Планов на этот период нет.")
        return

    lines = []
    keyboard = []
    for i, p in enumerate(plans, 1):
        dt = datetime.fromisoformat(p["plan_time"].replace("Z", "+00:00"))
        lines.append(f"{i}. {format_dt(dt)} — {p['title']}")
        keyboard.append(
            [InlineKeyboardButton(f"❌ Удалить {i}", callback_data=f"del:{p['id']}")]
        )

    text = "📅 Ваши планы:\n" + "\n".join(lines)
    await message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))


async def show_list_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await cmd_list(update, context)


async def show_help_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.message.reply_text(
        "Как добавить план:\n"
        "• Нажми «➕ Добавить план» и отвечай на вопросы.\n"
        "• Или одной строкой: /add 2026-06-20 15:00 Встреча\n"
        "• Отменить диалог: /cancel\n\n"
        "Посмотреть: /list (week), /list today, /list month, /list all"
    )


async def on_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data.startswith("del:"):
        plan_id = query.data.split(":", 1)[1]
        await sb_delete("plans", [("id", f"eq.{plan_id}")])
        await query.edit_message_text("🗑 План удалён.")


# === Напоминания ===
async def check_reminders(context: ContextTypes.DEFAULT_TYPE):
    now = datetime.now(timezone.utc)
    try:
        plans = await sb_get(
            "plans",
            [
                ("plan_time", f"gt.{now.isoformat()}"),
                ("order", "plan_time.asc"),
            ],
        )
    except Exception as e:
        logging.exception("Ошибка получения планов для напоминаний: %s", e)
        return

    for p in plans:
        try:
            dt = datetime.fromisoformat(p["plan_time"].replace("Z", "+00:00"))
            time_left = dt - now

            # За 1 день (или меньше суток)
            if time_left <= timedelta(days=1) and not p.get("remind_1d"):
                await context.bot.send_message(
                    chat_id=p["user_id"],
                    text=f"🔔 Напоминание: уже завтра/скоро — {p['title']} ({format_dt(dt)})",
                )
                await sb_patch(
                    "plans",
                    {"remind_1d": True},
                    [("id", f"eq.{p['id']}")],
                )
            # За 3 дня (окно от 1 до 3 суток)
            elif (
                timedelta(days=1) < time_left <= timedelta(days=3)
                and not p.get("remind_3d")
            ):
                await context.bot.send_message(
                    chat_id=p["user_id"],
                    text=f"🔔 Напоминание: через 3 дня — {p['title']} ({format_dt(dt)})",
                )
                await sb_patch(
                    "plans",
                    {"remind_3d": True},
                    [("id", f"eq.{p['id']}")],
                )
        except Exception as e:
            logging.exception("Ошибка напоминания по плану %s: %s", p.get("id"), e)


# === Запуск ===
def main():
    app = Application.builder().token(BOT_TOKEN).build()

    conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(add_plan_start, pattern="^add_plan$"),
            CommandHandler("add", add_plan_start),
        ],
        states={
            ASK_YEAR: [MessageHandler(filters.TEXT & ~filters.COMMAND, got_year)],
            ASK_MONTH: [MessageHandler(filters.TEXT & ~filters.COMMAND, got_month)],
            ASK_DAY: [MessageHandler(filters.TEXT & ~filters.COMMAND, got_day)],
            ASK_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, got_time)],
            ASK_TITLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, got_title)],
        },
        fallbacks=[
            CommandHandler(["cancel", "start"], cancel_dialog),
        ],
        allow_reentry=True,
    )

    app.add_handler(conv)
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("list", cmd_list))
    app.add_handler(CallbackQueryHandler(show_list_callback, pattern="^show_list$"))
    app.add_handler(CallbackQueryHandler(show_help_callback, pattern="^show_help$"))
    app.add_handler(CallbackQueryHandler(on_delete, pattern="^del:"))

    app.job_queue.run_repeating(check_reminders, interval=60 * 30, first=10)
    app.run_polling()


if __name__ == "__main__":
    main()