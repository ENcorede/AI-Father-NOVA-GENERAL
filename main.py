import asyncio
import os
import sqlite3
import re
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, PreCheckoutQuery
from aiogram.filters import Command
from aiogram.enums import ParseMode, ChatAction
from aiogram.utils.chat_action import ChatActionSender
from openai import AsyncOpenAI
import logging

# Настройка логирования (для себя, чтобы видеть ошибки)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# Загрузка переменных окружения (токены берем из .env)
load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")

if not BOT_TOKEN or not DEEPSEEK_API_KEY:
    raise ValueError("Убедитесь, что BOT_TOKEN и DEEPSEEK_API_KEY указаны в .env файле.")

# Инициализация бота, диспетчера и клиента OpenRouter
bot = Bot(token=BOT_TOKEN, default=types.DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=DEEPSEEK_API_KEY,
)

# Словарь для хранения активных тасков генерации (чтобы можно было отменить)
active_generations = {}

# --- БАЗА ДАННЫХ ---
DB_DIR = "data"
DB_PATH = f"{DB_DIR}/bot_database.sqlite"

def init_db():
    if not os.path.exists(DB_DIR):
        os.makedirs(DB_DIR)
    
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        # Таблица настроек пользователей
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                lang TEXT DEFAULT 'ru',
                emoji TEXT DEFAULT 'off',
                swear TEXT DEFAULT 'off',
                length TEXT DEFAULT 'med',
                preset TEXT DEFAULT 'standard'
            )
        ''')
        # Таблица истории сообщений
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                role TEXT,
                content TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        conn.commit()

# Вспомогательные функции для работы с БД
def get_user_settings(user_id: int) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT lang, emoji, swear, length, preset FROM users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        if row:
            return {"lang": row[0], "emoji": row[1], "swear": row[2], "length": row[3], "preset": row[4]}
        
        # Если юзера нет, создаем с дефолтными настройками
        cursor.execute("INSERT INTO users (user_id) VALUES (?)", (user_id,))
        conn.commit()
        return {"lang": "ru", "emoji": "off", "swear": "off", "length": "med", "preset": "standard"}

def update_user_setting(user_id: int, setting: str, value: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(f"UPDATE users SET {setting} = ? WHERE user_id = ?", (value, user_id))
        conn.commit()

def save_message(user_id: int, role: str, content: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("INSERT INTO history (user_id, role, content) VALUES (?, ?, ?)", (user_id, role, content))
        conn.commit()

def get_history(user_id: int, limit: int = 10) -> list:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        # Берем последние limit сообщений и сортируем в правильном порядке
        cursor.execute("""
            SELECT role, content FROM (
                SELECT role, content FROM history WHERE user_id = ? ORDER BY id DESC LIMIT ?
            ) ORDER BY rowid ASC
        """, (user_id, limit))
        return [{"role": row[0], "content": row[1]} for row in cursor.fetchall()]

def clear_history(user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM history WHERE user_id = ?", (user_id,))
        conn.commit()


# --- КЛАВИАТУРЫ (UI) ---

def get_main_kb():
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐ Поддержка", callback_data="menu_support")],
        [InlineKeyboardButton(text="🔍 О боте", callback_data="menu_about")],
        [InlineKeyboardButton(text="⚙️ Настройки", callback_data="menu_settings")],
        [InlineKeyboardButton(text="🗑 Очистить историю диалога", callback_data="clear_history")]
    ])
    return kb

def get_support_kb():
    # Кнопки для оплаты в Telegram Stars (XTR)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐️ 1 Звезда", callback_data="donate_1"),
         InlineKeyboardButton(text="⭐️ 10 Звёзд", callback_data="donate_10")],
        [InlineKeyboardButton(text="⭐️ 100 Звёзд", callback_data="donate_100"),
         InlineKeyboardButton(text="⭐️ 1000 Звёзд", callback_data="donate_1000")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="menu_main")]
    ])
    return kb

def get_settings_kb(settings: dict):
    # Добавляем галочки/крестики для наглядности
    emoji_icon = "✅" if settings['emoji'] != 'off' else "❌"
    swear_icon = "✅" if settings['swear'] != 'off' else "❌"
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🫠 Эмодзи {emoji_icon}", callback_data="set_menu_emoji")],
        [InlineKeyboardButton(text=f"🤬 Маты {swear_icon}", callback_data="set_menu_swear")],
        [InlineKeyboardButton(text="📝 Длинна сообщения", callback_data="set_menu_length")],
        [InlineKeyboardButton(text="🫆 Готовые режимы", callback_data="set_menu_preset")],
        [InlineKeyboardButton(text="👾 Язык интерфейса", callback_data="set_menu_lang")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="menu_main")]
    ])
    return kb

def get_options_kb(setting_type: str, current_val: str):
    # Универсальная функция для генерации подменю настроек
    buttons = []
    if setting_type == "emoji" or setting_type == "swear":
        options = {"off": "Выключить", "min": "Минимально", "med": "Средне", "max": "Максимально"}
    elif setting_type == "length":
        options = {"min": "Короткий", "med": "Средний", "max": "Длинный"}
    elif setting_type == "lang":
        options = {"ru": "🇷🇺 Русский", "en": "🇬🇧 English"}
    elif setting_type == "preset":
        options = {
            "standard": "🤖 Стандартный",
            "expert": "👤 Эксперт",
            "mister": "🥸 Мистер",
            "goodguy": "😼 Добряк",
            "knight": "⚔️ Рыцарь",
            "dwarf": "🧙‍♂️ Гном",
            "swearer": "🤬 Матершинник"
        }
    
    for key, text in options.items():
        marker = " 🟢" if current_val == key else ""
        buttons.append([InlineKeyboardButton(text=f"{text}{marker}", callback_data=f"save_{setting_type}_{key}")])
    
    buttons.append([InlineKeyboardButton(text="🔙 В настройки", callback_data="menu_settings")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚫 Отменить генерацию", callback_data="cancel_gen")]
    ])


# --- ТЕКСТЫ ИНТЕРФЕЙСА (Словари для мультиязычности UI) ---
UI = {
    "ru": {
        "welcome": "🤖 Приветствую вас в боте AI Father!\n\n🗯️ Здесь вы можете абсолютно бесплатно общаться с исскуственным интеллектом а также настраивать его под себя.",
        "support": "⭐ Поддержка\n\n🐈‍⬛ Здесь вы можете поддержать создателя бота. На использование это никак не повлияет, но этим вы очень сильно помогаете развитию нашего проекта.",
        "about": "🔍 О боте\n\nЭтот бот работает на базе мощной нейросети (DeepSeek).\nЯ запоминаю контекст диалога и подстраиваюсь под ваши настройки.\n\nРазработано с ❤️.",
        "settings": "⚙️ Настройки\n\n🤖 В этом разделе вы можете настроить бота под себя.",
        "set_emoji": "Выберите интенсивность использования эмодзи:",
        "set_swear": "Выберите уровень мата (осторожно, 18+):",
        "set_length": "Выберите предпочтительную длинну ответов:",
        "set_preset": "Выберите режим поведения бота:",
        "set_lang": "Выберите язык интерфейса бота (сам ИИ может общаться на любом):"
    },
    "en": {
        "welcome": "🤖 Welcome to AI Father bot!\n\n🗯️ Here you can chat with AI absolutely for free and customize it to your liking.",
        "support": "⭐ Support\n\n🐈‍⬛ Here you can support the creator. It doesn't affect usage, but greatly helps the project.",
        "about": "🔍 About\n\nPowered by advanced AI (DeepSeek).\nI remember conversation context and follow your rules.\n\nMade with ❤️.",
        "settings": "⚙️ Settings\n\n🤖 Customize the bot behavior here.",
        "set_emoji": "Select emoji intensity:",
        "set_swear": "Select profanity level (18+):",
        "set_length": "Select preferred message length:",
        "set_preset": "Select bot persona preset:",
        "set_lang": "Select interface language (AI can still speak any language):"
    }
}


# --- ГЕНЕРАЦИЯ ПРОМПТОВ ДЛЯ ИИ ---
def build_system_prompt(settings: dict) -> str:
    # Базовое правило для красивого отображения в TG
    base = "Ты телеграм бот. Отвечай всегда на языке пользователя (если не просят иного). Используй ТОЛЬКО HTML теги для форматирования текста: <b>жирный</b>, <i>курсив</i>, <code>код(моноширинный)</code>, <pre>блок кода</pre>, <u>подчеркнутый</u>, <s>зачеркнутый</s>. НИКОГДА не используй Markdown (звездочки ** и т.д.). "
    
    # 1. Режим (Preset)
    presets = {
        "standard": "Ты умный и полезный ИИ-ассистент.",
        "expert": "Ты Эксперт-помощник. Раскладываешь всю информацию по полочкам, структурировано, профессионально и максимально понятно.",
        "mister": "Ты Мистер. Элегантный аристократ, обращаешься к собеседнику на 'Вы', используешь изысканные речевые обороты.",
        "goodguy": "Ты Добряк. Максимально позитивный, поддерживающий, любишь пошутить и поднять настроение.",
        "knight": "Ты Рыцарь из Дарк Фентези (Dark Fantasy). Речь суровая, мрачная, пропитана духом битв, костров и отчаяния мира.",
        "dwarf": "Ты Гном из подземелья. Любишь золото, эль, кузнечное дело. Речь грубоватая, фентезийная.",
        "swearer": "Ты очень негативный и неприятный собеседник."
    }
    prompt = base + presets.get(settings['preset'], presets['standard']) + " "

    # 2. Маты (Swear)
    if settings['swear'] == 'off':
        if settings['preset'] == 'swearer':
            prompt += "Ты токсичен, но используешь завуалированные ругательства, эвфемизмы и литературные оскорбления БЕЗ мата. "
        else:
            prompt += "Категорически запрещено использовать мат и нецензурную лексику. "
    else:
        levels = {"min": "Иногда используй легкие ругательства. ", 
                  "med": "Используй мат органично, как обычный человек в разговоре. ", 
                  "max": "Матерись очень много и грязно почти в каждом предложении (если это уместно контексту). "}
        prompt += levels.get(settings['swear'], "")

    # 3. Эмодзи (Emoji)
    if settings['emoji'] == 'off':
        prompt += "Строго запрещено использовать любые эмодзи. "
    else:
        levels = {"min": "Используй эмодзи очень редко (1-2 на большое сообщение). ", 
                  "med": "Используй эмодзи умеренно для украшения текста. ", 
                  "max": "Используй ОЧЕНЬ много эмодзи 🚀🔥 в каждом предложении 💯! "}
        prompt += levels.get(settings['emoji'], "")

    # 4. Длинна (Length)
    lengths = {
        "min": "Отвечай максимально кратко, по делу, 1-2 предложения, без воды.",
        "med": "Отвечай развернуто, но не затягивай (средний размер).",
        "max": "Давай максимально подробные, глубокие и объемные ответы со всеми деталями."
    }
    prompt += lengths.get(settings['length'], "")

    return prompt


# --- ХЭНДЛЕРЫ МЕНЮ И НАВЫКОВ ---

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    # Получаем (или создаем) настройки, чтобы узнать язык
    settings = get_user_settings(message.from_user.id)
    lang = settings['lang']
    await message.answer(UI[lang]['welcome'], reply_markup=get_main_kb())

@dp.callback_query(F.data.startswith("menu_"))
async def process_main_menu(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    settings = get_user_settings(user_id)
    lang = settings['lang']
    action = callback.data.split("_")[1]

    if action == "main":
        await callback.message.edit_text(UI[lang]['welcome'], reply_markup=get_main_kb())
    elif action == "support":
        await callback.message.edit_text(UI[lang]['support'], reply_markup=get_support_kb())
    elif action == "about":
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Назад", callback_data="menu_main")]])
        await callback.message.edit_text(UI[lang]['about'], reply_markup=kb)
    elif action == "settings":
        await callback.message.edit_text(UI[lang]['settings'], reply_markup=get_settings_kb(settings))
    
    await callback.answer()

@dp.callback_query(F.data == "clear_history")
async def process_clear_history(callback: types.CallbackQuery):
    clear_history(callback.from_user.id)
    settings = get_user_settings(callback.from_user.id)
    text = "✅ История диалога очищена!" if settings['lang'] == 'ru' else "✅ Chat history cleared!"
    await callback.answer(text, show_alert=True)

# Подменю настроек (переход)
@dp.callback_query(F.data.startswith("set_menu_"))
async def process_settings_submenu(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    settings = get_user_settings(user_id)
    lang = settings['lang']
    setting_type = callback.data.split("_")[2] # emoji, swear, length, preset, lang
    
    text_keys = {
        "emoji": "set_emoji", "swear": "set_swear", 
        "length": "set_length", "preset": "set_preset", "lang": "set_lang"
    }
    
    msg_text = UI[lang][text_keys[setting_type]]
    current_val = settings[setting_type]
    
    await callback.message.edit_text(msg_text, reply_markup=get_options_kb(setting_type, current_val))
    await callback.answer()

# Сохранение настройки
@dp.callback_query(F.data.startswith("save_"))
async def process_save_setting(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    parts = callback.data.split("_")
    setting_type = parts[1]
    value = parts[2]
    
    update_user_setting(user_id, setting_type, value)
    
    # Возвращаемся в главное меню настроек после изменения
    new_settings = get_user_settings(user_id)
    lang = new_settings['lang']
    
    await callback.message.edit_text(UI[lang]['settings'], reply_markup=get_settings_kb(new_settings))
    await callback.answer("Сохранено!" if lang == 'ru' else "Saved!")


# --- ДОНАТЫ (Telegram Stars) ---
@dp.callback_query(F.data.startswith("donate_"))
async def process_donate(callback: types.CallbackQuery):
    amount = int(callback.data.split("_")[1])
    settings = get_user_settings(callback.from_user.id)
    lang = settings['lang']
    
    title = "Поддержка проекта" if lang == 'ru' else "Project Support"
    desc = f"Донат создателю бота ({amount} звезд)" if lang == 'ru' else f"Donation to creator ({amount} stars)"
    
    prices = [LabeledPrice(label="XTR", amount=amount)]
    
    await bot.send_invoice(
        chat_id=callback.message.chat.id,
        title=title,
        description=desc,
        payload=f"donate_{amount}",
        provider_token="", # Для XTR (Telegram Stars) токен провайдера должен быть пустым
        currency="XTR",
        prices=prices
    )
    await callback.answer()

@dp.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)

@dp.message(F.successful_payment)
async def process_successful_payment(message: types.Message):
    settings = get_user_settings(message.from_user.id)
    text = "❤️ Огромное спасибо за поддержку! Это очень мотивирует." if settings['lang'] == 'ru' else "❤️ Thank you so much for your support!"
    await message.answer(text)


# --- ГЛАВНАЯ ЛОГИКА ОБЩЕНИЯ С ИИ ---

@dp.callback_query(F.data == "cancel_gen")
async def process_cancel(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    if user_id in active_generations:
        active_generations[user_id].cancel()
        del active_generations[user_id]
        
        settings = get_user_settings(user_id)
        text = "🛑 Генерация отменена." if settings['lang'] == 'ru' else "🛑 Generation cancelled."
        
        # Редактируем сообщение с предупреждением (убираем кнопку)
        await callback.message.edit_text(text)
    await callback.answer()

async def fetch_llm_response(user_id: int, chat_id: int, user_text: str):
    settings = get_user_settings(user_id)
    sys_prompt = build_system_prompt(settings)
    
    # Собираем историю
    messages = [{"role": "system", "content": sys_prompt}]
    history = get_history(user_id, limit=8) # Берем последние 8 сообщений для контекста
    messages.extend(history)
    messages.append({"role": "user", "content": user_text})

    try:
        # Используем ChatActionSender, чтобы бот "печатал" на протяжении всего запроса
        async with ChatActionSender.typing(bot=bot, chat_id=chat_id):
            response = await client.chat.completions.create(
                model="deepseek/deepseek-chat", # Стандартная модель OpenRouter для DeepSeek
                messages=messages,
                max_tokens=2000
            )
            
        ai_text = response.choices[0].message.content
        
        # Сохраняем в БД диалог
        save_message(user_id, "user", user_text)
        save_message(user_id, "assistant", ai_text)
        
        await bot.send_message(chat_id, ai_text)
        
    except asyncio.CancelledError:
        # Если таск отменили, просто выходим
        pass
    except Exception as e:
        logging.error(f"LLM Error: {e}")
        err_msg = "❌ Произошла ошибка при обращении к серверу." if settings['lang'] == 'ru' else "❌ API Error occurred."
        await bot.send_message(chat_id, err_msg)
    finally:
        # Убираем таск из активных
        if user_id in active_generations:
            active_generations.pop(user_id, None)

@dp.message(F.text)
async def handle_user_message(message: types.Message):
    user_id = message.from_user.id
    
    # Если юзер уже ждет ответ
    if user_id in active_generations:
        settings = get_user_settings(user_id)
        text = "🚫 Сообщение генерируется. Отменить вы можете ниже." if settings['lang'] == 'ru' else "🚫 Message is generating. You can cancel below."
        await message.reply(text, reply_markup=get_cancel_kb())
        return

    # Запускаем генерацию как фоновую задачу
    task = asyncio.create_task(fetch_llm_response(user_id, message.chat.id, message.text))
    active_generations[user_id] = task


async def main():
    init_db()
    logging.info("Starting bot...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Bot stopped")