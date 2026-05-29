import os
import re
import json
import asyncio
import logging
from datetime import datetime
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, PreCheckoutQuery
from aiogram.filters import Command
from aiogram.exceptions import TelegramBadRequest
import aiosqlite
from openai import AsyncOpenAI

# === Настройка логирования ===
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# === Инициализация окружения ===
load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")

if not BOT_TOKEN or not DEEPSEEK_API_KEY:
    raise ValueError("Пожалуйста, убедитесь, что BOT_TOKEN и DEEPSEEK_API_KEY указаны в файле .env")

# === Инициализация API ===
bot = Bot(token=BOT_TOKEN, parse_mode="HTML")
dp = Dispatcher()
ai_client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=DEEPSEEK_API_KEY,
)

# === Глобальные переменные ===
DB_NAME = "bot_data.db"
active_generations = {}  # {user_id: asyncio.Task}

# === Локализация и Тексты ===
TEXTS = {
    'ru': {
        'start': "🤖 Приветствую вас в боте <b>AI Father</b>!\n\n🗯️ Здесь вы можете абсолютно бесплатно общаться с искусственным интеллектом, а также настраивать его под себя.",
        'support': "⭐ <b>Поддержка</b>\n\n🐈‍⬛ Здесь вы можете поддержать создателя бота. На использование это никак не повлияет, но этим вы очень сильно помогаете развитию нашего проекта.",
        'about': "🔍 <b>О боте</b>\n\nЭтот бот использует передовую модель DeepSeek для общения.\nВы можете настроить характер, длину ответов и эмоции ИИ в настройках.\nБот запоминает контекст диалога.",
        'settings': "⚙️ <b>Настройки</b>\n\n🤖 В этом разделе вы можете настроить бота под себя.",
        'btn_support': "⭐ Поддержка",
        'btn_about': "🔍 О боте",
        'btn_settings': "⚙️ Настройки",
        'btn_back': "◀️ Назад",
        'emojis': "🫠 Эмодзи",
        'swear': "🤬 Маты",
        'length': "📝 Длинна сообщения",
        'persona': "🫆 Готовые режимы",
        'lang': "👾 Язык интерфейса",
        'on': "Вкл ✅",
        'off': "Выкл ❌",
        'min': "Минимум",
        'med': "Средне",
        'max': "Максимум",
        'len_min': "Короткие",
        'len_med': "Средние",
        'len_max': "Длинные",
        'p_std': "🤖 Стандартный",
        'p_exp': "👤 Эксперт",
        'p_mrg': "🥸 Мистер",
        'p_gd': "😼 Добряк",
        'p_knt': "⚔️ Рыцарь",
        'p_dwf': "🧙‍♂️ Гном",
        'p_swr': "🤬 Матершинник",
        'lang_ru': "🇷🇺 Русский",
        'lang_en': "🇬🇧 English",
        'generating_warn': "🚫 Сообщение генерируется. Отменить вы можете ниже.",
        'btn_cancel': "❌ Отменить генерацию",
        'canceled': "⚠️ Генерация отменена пользователем.",
        'donate_invoice_title': "Поддержка проекта",
        'donate_invoice_desc': "Спасибо за вашу поддержку!",
        'donate_thanks': "🎉 Огромное спасибо за вашу поддержку! Звёзды успешно получены."
    },
    'en': {
        'start': "🤖 Welcome to <b>AI Father</b>!\n\n🗯️ Here you can chat with artificial intelligence absolutely for free and customize it to your needs.",
        'support': "⭐ <b>Support</b>\n\n🐈‍⬛ Here you can support the bot creator. It won't affect usage, but it greatly helps the development of our project.",
        'about': "🔍 <b>About</b>\n\nThis bot uses the advanced DeepSeek model for conversation.\nYou can customize the AI's persona, response length, and emotions in the settings.\nThe bot remembers chat context.",
        'settings': "⚙️ <b>Settings</b>\n\n🤖 In this section, you can customize the bot to your liking.",
        'btn_support': "⭐ Support",
        'btn_about': "🔍 About",
        'btn_settings': "⚙️ Settings",
        'btn_back': "◀️ Back",
        'emojis': "🫠 Emojis",
        'swear': "🤬 Swearing",
        'length': "📝 Message Length",
        'persona': "🫆 Personas",
        'lang': "👾 Interface Language",
        'on': "On ✅",
        'off': "Off ❌",
        'min': "Min",
        'med': "Med",
        'max': "Max",
        'len_min': "Short",
        'len_med': "Medium",
        'len_max': "Long",
        'p_std': "🤖 Standard",
        'p_exp': "👤 Expert",
        'p_mrg': "🥸 Mister",
        'p_gd': "😼 Good Guy",
        'p_knt': "⚔️ Knight",
        'p_dwf': "🧙‍♂️ Dwarf",
        'p_swr': "🤬 Swearer",
        'lang_ru': "🇷🇺 Русский",
        'lang_en': "🇬🇧 English",
        'generating_warn': "🚫 Message is generating. You can cancel it below.",
        'btn_cancel': "❌ Cancel Generation",
        'canceled': "⚠️ Generation canceled by user.",
        'donate_invoice_title': "Project Support",
        'donate_invoice_desc': "Thank you for your support!",
        'donate_thanks': "🎉 Thank you so much for your support! Stars received successfully."
    }
}

# === База данных ===
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('''CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            lang TEXT DEFAULT 'ru',
            emojis_on INTEGER DEFAULT 0,
            emojis_lvl TEXT DEFAULT 'med',
            swear_on INTEGER DEFAULT 0,
            swear_lvl TEXT DEFAULT 'med',
            length TEXT DEFAULT 'med',
            persona TEXT DEFAULT 'std'
        )''')
        await db.execute('''CREATE TABLE IF NOT EXISTS history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            role TEXT,
            content TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )''')
        await db.commit()

async def get_user(user_id):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            if not row:
                await db.execute("INSERT INTO users (user_id) VALUES (?)", (user_id,))
                await db.commit()
                return await get_user(user_id)
            return dict(row)

async def update_user(user_id, field, value):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(f"UPDATE users SET {field} = ? WHERE user_id = ?", (value, user_id))
        await db.commit()

async def save_history(user_id, role, content):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT INTO history (user_id, role, content) VALUES (?, ?, ?)", (user_id, role, content))
        # Оставляем только последние 20 сообщений контекста для экономии токенов
        await db.execute("""
            DELETE FROM history WHERE user_id = ? AND id NOT IN (
                SELECT id FROM history WHERE user_id = ? ORDER BY id DESC LIMIT 20
            )
        """, (user_id, user_id))
        await db.commit()

async def get_history(user_id):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT role, content FROM history WHERE user_id = ? ORDER BY id ASC", (user_id,)) as cursor:
            rows = await cursor.fetchall()
            return [{"role": row["role"], "content": row["content"]} for row in rows]

# === Клавиатуры ===
def get_main_kb(lang):
    t = TEXTS[lang]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t['btn_support'], callback_data="menu_support")],
        [InlineKeyboardButton(text=t['btn_about'], callback_data="menu_about")],
        [InlineKeyboardButton(text=t['btn_settings'], callback_data="menu_settings")]
    ])
    return kb

def get_support_kb(lang):
    t = TEXTS[lang]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐ 1", callback_data="donate_1"), InlineKeyboardButton(text="⭐ 10", callback_data="donate_10")],
        [InlineKeyboardButton(text="⭐ 100", callback_data="donate_100"), InlineKeyboardButton(text="⭐ 1000", callback_data="donate_1000")],
        [InlineKeyboardButton(text=t['btn_back'], callback_data="menu_main")]
    ])
    return kb

def get_settings_kb(lang):
    t = TEXTS[lang]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t['emojis'], callback_data="set_emojis")],
        [InlineKeyboardButton(text=t['swear'], callback_data="set_swear")],
        [InlineKeyboardButton(text=t['length'], callback_data="set_length")],
        [InlineKeyboardButton(text=t['persona'], callback_data="set_persona")],
        [InlineKeyboardButton(text=t['lang'], callback_data="set_lang")],
        [InlineKeyboardButton(text=t['btn_back'], callback_data="menu_main")]
    ])
    return kb

def get_toggle_kb(lang, setting_name, is_on, lvl):
    t = TEXTS[lang]
    status_text = t['on'] if is_on else t['off']
    
    keyboard = [
        [InlineKeyboardButton(text=f"Состояние: {status_text}", callback_data=f"toggle_{setting_name}")]
    ]
    
    if is_on:
        row = []
        for l in ['min', 'med', 'max']:
            prefix = "✅ " if lvl == l else ""
            row.append(InlineKeyboardButton(text=f"{prefix}{t[l]}", callback_data=f"lvl_{setting_name}_{l}"))
        keyboard.append(row)
        
    keyboard.append([InlineKeyboardButton(text=t['btn_back'], callback_data="menu_settings")])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)

def get_options_kb(lang, setting_name, current_val, options):
    t = TEXTS[lang]
    keyboard = []
    for opt in options:
        prefix = "✅ " if current_val == opt else ""
        keyboard.append([InlineKeyboardButton(text=f"{prefix}{t[f'len_{opt}' if setting_name == 'length' else f'p_{opt}' if setting_name == 'persona' else f'lang_{opt}']}", callback_data=f"opt_{setting_name}_{opt}")])
    
    keyboard.append([InlineKeyboardButton(text=t['btn_back'], callback_data="menu_settings")])
    return InlineKeyboardMarkup(inline_keyboard=keyboard)

def get_cancel_kb(lang, user_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=TEXTS[lang]['btn_cancel'], callback_data=f"cancel_{user_id}")]
    ])

# === Форматирование текста ===
def format_tg_html(text: str) -> str:
    # Защита от конфликтующих HTML тегов, которые может сгенерировать ИИ
    text = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    
    # Обработка Markdown в HTML
    text = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', text) # Жирный
    text = re.sub(r'__(.*?)__', r'<u>\1</u>', text) # Подчеркнутый
    text = re.sub(r'\*(.*?)\*', r'<i>\1</i>', text) # Курсив (осторожно с формулами)
    text = re.sub(r'~~(.*?)~~', r'<s>\1</s>', text) # Зачеркнутый
    
    # Блоки кода (многострочные)
    text = re.sub(r'    # Инлайн код
    text = re.sub(r'`(.*?)`', r'<code>\1</code>', text)
    
    # Цитаты
    lines = text.split('\n')
    for i, line in enumerate(lines):
        if line.startswith('&gt; '):
            lines[i] = f"<blockquote>{line[5:]}</blockquote>"
    text = '\n'.join(lines)
    
    return text

# === Хэндлеры команд и меню ===
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user = await get_user(message.from_user.id)
    lang = user['lang']
    await message.answer(TEXTS[lang]['start'], reply_markup=get_main_kb(lang))

@dp.callback_query(F.data.startswith("menu_"))
async def process_menu(callback: types.CallbackQuery):
    menu = callback.data.split('_')[1]
    user = await get_user(callback.from_user.id)
    lang = user['lang']
    
    try:
        if menu == "main":
            await callback.message.edit_text(TEXTS[lang]['start'], reply_markup=get_main_kb(lang))
        elif menu == "support":
            await callback.message.edit_text(TEXTS[lang]['support'], reply_markup=get_support_kb(lang))
        elif menu == "about":
            await callback.message.edit_text(TEXTS[lang]['about'], reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=TEXTS[lang]['btn_back'], callback_data="menu_main")]]))
        elif menu == "settings":
            await callback.message.edit_text(TEXTS[lang]['settings'], reply_markup=get_settings_kb(lang))
    except TelegramBadRequest:
        pass # Игнорируем ошибку, если текст не изменился
    await callback.answer()

# === Хэндлеры настроек ===
@dp.callback_query(F.data.startswith("set_"))
async def process_settings(callback: types.CallbackQuery):
    setting = callback.data.split('_')[1]
    user = await get_user(callback.from_user.id)
    lang = user['lang']
    
    t = TEXTS[lang]
    if setting == "emojis":
        text = f"⚙️ {t['emojis']}\nНастройка использования эмодзи в ответах."
        kb = get_toggle_kb(lang, "emojis", user['emojis_on'], user['emojis_lvl'])
    elif setting == "swear":
        text = f"⚙️ {t['swear']}\nНастройка использования мата и грубых выражений."
        kb = get_toggle_kb(lang, "swear", user['swear_on'], user['swear_lvl'])
    elif setting == "length":
        text = f"⚙️ {t['length']}\nПредпочитаемая длина ответа."
        kb = get_options_kb(lang, "length", user['length'], ['min', 'med', 'max'])
    elif setting == "persona":
        text = f"⚙️ {t['persona']}\nВыберите характер ИИ."
        kb = get_options_kb(lang, "persona", user['persona'], ['std', 'exp', 'mrg', 'gd', 'knt', 'dwf', 'swr'])
    elif setting == "lang":
        text = f"⚙️ {t['lang']}\nLanguage / Язык интерфейса."
        kb = get_options_kb(lang, "lang", user['lang'], ['ru', 'en'])
        
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()

@dp.callback_query(F.data.startswith("toggle_"))
async def process_toggle(callback: types.CallbackQuery):
    setting = callback.data.split('_')[1]
    user = await get_user(callback.from_user.id)
    
    new_val = 0 if user[f'{setting}_on'] else 1
    await update_user(user['user_id'], f'{setting}_on', new_val)
    
    user = await get_user(callback.from_user.id) # Refresh
    lang = user['lang']
    kb = get_toggle_kb(lang, setting, user[f'{setting}_on'], user[f'{setting}_lvl'])
    
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()

@dp.callback_query(F.data.startswith("lvl_") | F.data.startswith("opt_"))
async def process_options(callback: types.CallbackQuery):
    parts = callback.data.split('_')
    action = parts[0]
    setting = parts[1]
    val = parts[2]
    
    user = await get_user(callback.from_user.id)
    
    if action == "lvl":
        await update_user(user['user_id'], f'{setting}_lvl', val)
    elif action == "opt":
        await update_user(user['user_id'], setting, val)
        
    user = await get_user(callback.from_user.id) # Refresh
    lang = user['lang']
    
    if action == "lvl":
        kb = get_toggle_kb(lang, setting, user[f'{setting}_on'], user[f'{setting}_lvl'])
    else:
        options = ['min', 'med', 'max'] if setting == 'length' else ['std', 'exp', 'mrg', 'gd', 'knt', 'dwf', 'swr'] if setting == 'persona' else ['ru', 'en']
        kb = get_options_kb(lang, setting, user[setting], options)
        if setting == 'lang': # Если сменили язык, надо обновить и текст сообщения
            t = TEXTS[lang]
            await callback.message.edit_text(f"⚙️ {t['lang']}\nLanguage / Язык интерфейса.", reply_markup=kb)
            await callback.answer()
            return
            
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()

# === Донат (Telegram Stars) ===
@dp.callback_query(F.data.startswith("donate_"))
async def process_donate(callback: types.CallbackQuery):
    amount = int(callback.data.split('_')[1])
    user = await get_user(callback.from_user.id)
    lang = user['lang']
    
    prices = [LabeledPrice(label="XTR", amount=amount)]
    await bot.send_invoice(
        chat_id=callback.message.chat.id,
        title=TEXTS[lang]['donate_invoice_title'],
        description=TEXTS[lang]['donate_invoice_desc'],
        payload=f"donate_{amount}",
        provider_token="", # Для Telegram Stars токен не нужен, оставляем пустым
        currency="XTR",
        prices=prices
    )
    await callback.answer()

@dp.pre_checkout_query()
async def pre_checkout_handler(pre_checkout_query: PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)

@dp.message(F.successful_payment)
async def successful_payment_handler(message: types.Message):
    user = await get_user(message.from_user.id)
    lang = user['lang']
    await message.answer(TEXTS[lang]['donate_thanks'])

# === Логика Генерации (ИИ) ===
def build_system_prompt(user):
    prompts = ["You are a helpful conversational AI assistant."]
    
    # Язык
    prompts.append("All your answers MUST be in Russian language, unless the user explicitly asks to speak in another language.")
    
    # Персона
    p = user['persona']
    if p == 'exp':
        prompts.append("Your persona: Expert assistant. Explain everything structurally, clearly, and professionally.")
    elif p == 'mrg':
        prompts.append("Your persona: Elegant Mister. Speak like a true 19th-century aristocrat, highly polite, using refined vocabulary.")
    elif p == 'gd':
        prompts.append("Your persona: The Good Guy. Be extremely kind, warm, supportive, and try to make the user laugh or smile.")
    elif p == 'knt':
        prompts.append("Your persona: Dark Fantasy Knight. Speak bravely, solemnly, often referring to honor, darkness, and battles.")
    elif p == 'dwf':
        prompts.append("Your persona: Dungeon Dwarf. Grumpy but reliable, talk about gold, ale, beards, and underground caves. Use dwarf slang.")
    elif p == 'swr':
        if user['swear_on']:
            prompts.append("Your persona: Aggressive Swearer. You are highly negative, easily annoyed, and use a lot of harsh language.")
        else:
            prompts.append("Your persona: Grumpy complainer. You are highly negative, easily annoyed, but DO NOT use actual swear words, just grumble and use polite insults.")

    # Эмодзи
    if user['emojis_on']:
        lvl = user['emojis_lvl']
        if lvl == 'min': prompts.append("Use a maximum of 1 or 2 emojis per response.")
        elif lvl == 'med': prompts.append("Use emojis moderately to express emotions.")
        elif lvl == 'max': prompts.append("Use emojis abundantly and creatively in almost every sentence.")
    else:
        prompts.append("DO NOT use any emojis under any circumstances.")

    # Маты
    if user['swear_on'] and p != 'swr': # Если не матершинник по умолчанию
        lvl = user['swear_lvl']
        if lvl == 'min': prompts.append("You can use very mild slang or light swear words rarely.")
        elif lvl == 'med': prompts.append("You can swear occasionally if it fits the context.")
        elif lvl == 'max': prompts.append("Swear frequently and heavily, use strong Russian profanity.")
    elif not user['swear_on']:
        prompts.append("DO NOT use any swear words or profanity. Keep your language perfectly clean.")

    # Длина
    l = user['length']
    if l == 'min': prompts.append("Keep your answers VERY short and concise. No more than 1-2 sentences.")
    elif l == 'med': prompts.append("Keep your answers medium length. Informative but not overwhelmingly long.")
    elif l == 'max': prompts.append("Provide very detailed, exhaustive, and long answers with maximum context.")

    return " ".join(prompts)


async def typing_indicator(chat_id, user_id):
    """Показывает 'печатает...' пока идет генерация"""
    while user_id in active_generations:
        try:
            await bot.send_chat_action(chat_id, 'typing')
            await asyncio.sleep(4)
        except Exception:
            break

@dp.message(F.text & ~F.text.startswith('/'))
async def handle_message(message: types.Message):
    user_id = message.from_user.id
    user = await get_user(user_id)
    lang = user['lang']

    # Проверка на текущую генерацию
    if user_id in active_generations:
        kb = get_cancel_kb(lang, user_id)
        await message.reply(f"///\n{TEXTS[lang]['generating_warn']}\n///", reply_markup=kb)
        return

    # Сохраняем сообщение пользователя
    await save_history(user_id, "user", message.text)
    
    # Получаем историю
    history = await get_history(user_id)
    
    # Формируем системный промпт
    sys_prompt = build_system_prompt(user)
    
    messages = [{"role": "system", "content": sys_prompt}]
    messages.extend(history)

    # Функция генерации
    async def generate():
        try:
            response = await ai_client.chat.completions.create(
                model="deepseek/deepseek-chat",
                messages=messages,
                max_tokens=2000,
            )
            return response.choices[0].message.content
        except Exception as e:
            logger.error(f"API Error: {e}")
            return "Произошла ошибка при подключении к ИИ. Попробуйте позже."

    # Создаем задачу
    task = asyncio.create_task(generate())
    active_generations[user_id] = task
    
    # Запускаем индикатор набора текста
    typing_task = asyncio.create_task(typing_indicator(message.chat.id, user_id))

    try:
        # Ожидаем завершения генерации
        ai_response = await task
        
        # Сохраняем и отправляем
        await save_history(user_id, "assistant", ai_response)
        
        formatted_response = format_tg_html(ai_response)
        
        try:
            await message.reply(formatted_response)
        except Exception as e:
            # Если HTML кривой, отправляем чистый текст
            logger.error(f"HTML Parse error: {e}")
            await message.reply(ai_response, parse_mode=None)
            
    except asyncio.CancelledError:
        # Отмена обработана в коллбэке
        pass
    finally:
        # Очистка
        if user_id in active_generations:
            del active_generations[user_id]
        typing_task.cancel()

@dp.callback_query(F.data.startswith("cancel_"))
async def process_cancel(callback: types.CallbackQuery):
    target_user_id = int(callback.data.split('_')[1])
    
    if callback.from_user.id != target_user_id:
        await callback.answer("Вы не можете отменить чужую генерацию.", show_alert=True)
        return
        
    user = await get_user(target_user_id)
    lang = user['lang']

    if target_user_id in active_generations:
        task = active_generations[target_user_id]
        task.cancel()
        del active_generations[target_user_id]
        
        try:
            await callback.message.edit_text(TEXTS[lang]['canceled'])
        except:
            pass
    
    await callback.answer("Генерация отменена.")

# === Запуск бота ===
async def main():
    await init_db()
    logger.info("Бот запущен. База данных инициализирована.")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
