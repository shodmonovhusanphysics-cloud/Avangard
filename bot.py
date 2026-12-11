import asyncio
import difflib
import html
import logging
import os
import random
import re
import string
from datetime import datetime
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler
import aiosqlite

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
)

# =========================================================
# MUHIT O'ZGARUVCHILARI VA ASOSIY SOZLAMALAR:
# =========================================================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "9281594188:AAHtj2gEj9PsvEdoSHYZJo_bJlH4It9skhs")
ADMIN_ID = int(os.environ.get("ADMIN_ID", "8924131788"))
CHANNEL_ID = int(os.environ.get("CHANNEL_ID", "-1005855173486"))
# =========================================================

ADMIN_USERNAME = "@disciplin_e"
DB_NAME = "fizika_kutubxona.db"
INITIAL_FREE_BOOKS = 5   # Yangi foydalanuvchiga 1 marta beriladigan bepul kitoblar
PROMO_BONUS_BOOKS = 10   # Har bir promokod beradigan qo'shimcha kitoblar

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

USER_PROMO_BTN = "🎟 Promokod kiritish"
ADMIN_RESET_BTN = "🔄 Statistika resetchi"


class PromoState(StatesGroup):
    waiting_for_code = State()
    waiting_for_user_code = State()


def get_admin_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎟 Promo faollashtirgich")],
            [KeyboardButton(text="📊 Statistika"), KeyboardButton(text="📚 Kitoblar")],
            [KeyboardButton(text="👥 Faol foydalanuvchilar"), KeyboardButton(text=ADMIN_RESET_BTN)],
        ],
        resize_keyboard=True,
    )


def get_user_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=USER_PROMO_BTN)],
        ],
        resize_keyboard=True,
    )


def normalize_text(text: str) -> str:
    """Kirill va Lotin alifbolarini bir xil standartga keltiradi va belgilarni tozalaydi"""
    text = text.lower()
    cyr_to_lat = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
        "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
        "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
        "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "",
        "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya", "ў": "o", "қ": "q",
        "ғ": "g", "ҳ": "h",
    }
    for cyr, lat in cyr_to_lat.items():
        text = text.replace(cyr, lat)

    for ch in ["o'", "o‘", "o’", "oʻ", "oʼ", "o"]:
        text = text.replace(ch, "o")
    for ch in ["g'", "g‘", "g’", "gʻ", "gʼ", "g"]:
        text = text.replace(ch, "g")

    for ch in ["_", "-", ".", ",", "(", ")", "[", "]", "'", "‘", "’", "ʻ", "ʼ", "`", '"', ":", ";", "!", "?", "/", "\\", "+", "№"]:
        text = text.replace(ch, " ")

    text = re.sub(r"([a-z])(\d)", r"\1 \2", text)
    text = re.sub(r"(\d)([a-z])", r"\1 \2", text)

    return " ".join(text.split())


def token_similarity(q_tok: str, t_tok: str) -> float:
    """Ikki so'z orasidagi o'xshashlik ballini (0..100) difflib yordamida qaytaradi"""
    if q_tok == t_tok:
        return 100.0
    ratio = difflib.SequenceMatcher(None, q_tok, t_tok).ratio() * 100.0
    if len(q_tok) >= 3 and t_tok.startswith(q_tok):
        return max(ratio, 90.0 + 8.0 * (len(q_tok) / len(t_tok)))
    if len(t_tok) >= 3 and q_tok.startswith(t_tok):
        return max(ratio, 88.0 + 8.0 * (len(t_tok) / len(q_tok)))
    return ratio


def _score_against_target(norm_query: str, query_tokens: list[str], norm_target: str, target_tokens: list[str]) -> float:
    if not norm_target or not target_tokens:
        return 0.0
    joined_query = norm_query.replace(" ", "")
    joined_target = norm_target.replace(" ", "")
    word_scores = []
    for q_tok in query_tokens:
        best_tok = max((token_similarity(q_tok, t_tok) for t_tok in target_tokens), default=0.0)
        if len(q_tok) >= 3 and q_tok in joined_target:
            best_tok = max(best_tok, 85.0)
        if len(query_tokens) == 1 and len(target_tokens) > 1 and len(q_tok) >= 6:
            joined_tok_sim = difflib.SequenceMatcher(None, q_tok, joined_target).ratio() * 98.0
            best_tok = max(best_tok, joined_tok_sim)
        word_scores.append(best_tok)

    avg_word = sum(word_scores) / len(word_scores)
    min_word = min(word_scores)
    sorted_query = " ".join(sorted(query_tokens))
    sorted_target = " ".join(sorted(target_tokens))
    token_sort = difflib.SequenceMatcher(None, sorted_query, sorted_target).ratio() * 100.0
    full_ratio = difflib.SequenceMatcher(None, norm_query, norm_target).ratio() * 100.0
    joined_ratio = difflib.SequenceMatcher(None, joined_query, joined_target).ratio() * 98.0
    full_ratio = max(full_ratio, joined_ratio)

    score = 0.60 * avg_word + 0.20 * min_word + 0.12 * token_sort + 0.08 * full_ratio

    if norm_query == norm_target:
        score += 15.0
    elif joined_query == joined_target:
        score += 12.0
    elif norm_query in norm_target:
        score += 5.0

    return score


def compute_book_score(norm_query: str, clean_name: str, caption: str) -> float:
    """Barcha kiritilgan so'zlarni hisobga olib, difflib yordamida eng aniq moslikni topadi"""
    query_tokens = norm_query.split()
    if not query_tokens:
        return 0.0

    norm_name = normalize_text(clean_name)
    norm_caption = normalize_text(caption or "")

    name_tokens = norm_name.split()
    name_score = _score_against_target(norm_query, query_tokens, norm_name, name_tokens)

    if norm_caption:
        norm_full = f"{norm_name} {norm_caption}".strip()
        full_tokens = norm_full.split()
        full_score = _score_against_target(norm_query, query_tokens, norm_full, full_tokens) * 0.90
        return max(name_score, full_score)

    return name_score


async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_id TEXT NOT NULL,
                file_name TEXT NOT NULL,
                caption TEXT,
                search_count INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                full_name TEXT,
                username TEXT,
                last_download_date TEXT,
                extra_credits INTEGER DEFAULT 5,
                daily_count INTEGER DEFAULT 0,
                total_downloads INTEGER DEFAULT 0
            )
        """)
        for col_sql in [
            "ALTER TABLE users ADD COLUMN daily_count INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN username TEXT",
            "ALTER TABLE users ADD COLUMN total_downloads INTEGER DEFAULT 0",
        ]:
            try:
                await db.execute(col_sql)
            except Exception:
                pass

        await db.execute("""
            CREATE TABLE IF NOT EXISTS promo_codes (
                code TEXT PRIMARY KEY,
                is_used INTEGER DEFAULT 0
            )
        """)
        await db.commit()


async def upsert_user(db: aiosqlite.Connection, user):
    """Yangi foydalanuvchiga 1 martalik 5 ta kredit beradi, mavjudini yangilaydi"""
    await db.execute(
        """
        INSERT INTO users (user_id, full_name, username, extra_credits, daily_count, total_downloads)
        VALUES (?, ?, ?, ?, 0, 0)
        ON CONFLICT(user_id) DO UPDATE SET
            full_name = excluded.full_name,
            username = excluded.username
        """,
        (user.id, user.full_name, user.username, INITIAL_FREE_BOOKS),
    )


def format_user_profile(user_id: int, full_name: str, username: str | None) -> str:
    """Foydalanuvchi profiliga bosiladigan havola va @username ko'rinishini tayyorlaydi"""
    safe_name = html.escape(full_name or f"Foydalanuvchi {user_id}")
    profile_link = f'<a href="tg://user?id={user_id}">{safe_name}</a>'
    if username:
        return f"{profile_link} (@{html.escape(username)})"
    return f"{profile_link} [<code>{user_id}</code>]"


@dp.channel_post()
async def save_channel_book(message: Message):
    print(f"[KANAL XABARI] ID: {message.chat.id} | Nomi: {message.chat.title}")
    if message.document:
        file_id = message.document.file_id
        file_name = message.document.file_name or "Nomsiz_kitob.pdf"
        caption = message.caption or ""

        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute(
                "INSERT INTO books (file_id, file_name, caption) VALUES (?, ?, ?)",
                (file_id, file_name, caption),
            )
            await db.commit()
        print(f"[SAQLANDI] {file_name}")


@dp.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    full_name = message.from_user.full_name

    async with aiosqlite.connect(DB_NAME) as db:
        await upsert_user(db, message.from_user)
        cursor = await db.execute("SELECT extra_credits FROM users WHERE user_id = ?", (user_id,))
        row = await cursor.fetchone()
        remaining = row[0] if row else INITIAL_FREE_BOOKS
        await db.commit()

    text = (
        f"Assalomu alaykum, <b>{html.escape(full_name)}</b>!\n\n"
        "📚 Kitoblarni izlash botiga xush kelibsiz.\n"
        "Kerakli kitob nomini kirill yoki lotin harflarida yozib yuboring.\n\n"
        f"ℹ️ <b>Qoida:</b> Yangi foydalanuvchiga <b>{INITIAL_FREE_BOOKS} ta</b> kitobni bepul ochish imkoni beriladi.\n"
        f"🎟 Sizda hozir <b>{remaining} ta</b> kitob ochish imkoni mavjud.\n"
        f"🔑 Limit tugagach, yana <b>+{PROMO_BONUS_BOOKS} ta</b> kitob ochish uchun pastdagi "
        f"<b>«{USER_PROMO_BTN}»</b> tugmasini bosing yoki <code>/kod so'z</code> yuboring."
    )

    if user_id == ADMIN_ID:
        text += (
            "\n\n👑 <b>Admin rejimi faol (Cheksiz / No Limit):</b>\n"
            "• Pastdagi tugmalar orqali promo-kod yarating va statistikani kuzating\n"
            "• Tezkor buyruqlar: <code>/addkod uyqu</code> | <code>/stat</code> | <code>/kitoblar</code> | <code>/foydalanuvchi</code> | <code>/resetstat</code>"
        )
        await message.answer(text, parse_mode="HTML", reply_markup=get_admin_keyboard())
    else:
        await message.answer(text, parse_mode="HTML", reply_markup=get_user_keyboard())


# =========================================================
# FAQAT ADMIN UCHUN: STATISTIKA RESETCHI (TUGMA VA /resetstat)
# =========================================================
@dp.message(Command("resetstat"), F.from_user.id == ADMIN_ID)
@dp.message(F.text == ADMIN_RESET_BTN, F.from_user.id == ADMIN_ID)
async def cmd_reset_stats(message: Message, state: FSMContext):
    await state.clear()
    confirm_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Ha, statistikani nolga tushirish", callback_data="confirm_reset_stats")],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_reset_stats")],
        ]
    )
    await message.answer(
        "⚠️ <b>Statistika resetchi</b>\n\n"
        "Barcha kitoblar va foydalanuvchilarning yuklab olish hisoblagichlari <b>0</b> ga tushiriladi "
        "(kitoblar va obunachilar bazada saqlanib qoladi).\n\n"
        "Tasdiqlaysizmi?",
        parse_mode="HTML",
        reply_markup=confirm_kb,
    )


@dp.callback_query(F.data == "confirm_reset_stats", F.from_user.id == ADMIN_ID)
async def execute_reset_stats(callback: CallbackQuery):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE books SET search_count = 0")
        await db.execute("UPDATE users SET total_downloads = 0, daily_count = 0, last_download_date = NULL")
        await db.commit()

    await callback.message.edit_text(
        "✅ <b>Statistika muvaffaqiyatli nolga tushirildi!</b>\n"
        "Barcha yuklab olish hisoblagichlari yangidan boshlandi.",
        parse_mode="HTML",
    )
    await callback.answer("Statistika tozalandi!")


@dp.callback_query(F.data == "cancel_reset_stats", F.from_user.id == ADMIN_ID)
async def cancel_reset_stats(callback: CallbackQuery):
    await callback.message.edit_text("❌ Statistikani tozalash bekor qilindi.")
    await callback.answer()


# =========================================================
# FAQAT ADMIN UCHUN: PROMO FAOLLASHTIRGICH TUGMASI
# =========================================================
@dp.message(F.text == "🎟 Promo faollashtirgich", F.from_user.id == ADMIN_ID)
async def promo_activator_btn(message: Message, state: FSMContext):
    await state.set_state(PromoState.waiting_for_code)
    inline_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎲 Avtomatik kod yaratish", callback_data="gen_random_promo")],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_promo")],
        ]
    )
    await message.answer(
        "🎟 <b>Promo faollashtirgich</b>\n\n"
        f"Yangi 1 martalik promo-kod (+{PROMO_BONUS_BOOKS} ta kitob) yaratish uchun istalgan so‘z yoki raqam yozib yuboring "
        "(masalan: <code>kitob77</code>).\n\n"
        "Yoki pastdagi tugma orqali avtomatik kod yarating:",
        parse_mode="HTML",
        reply_markup=inline_kb,
    )


@dp.callback_query(F.data == "gen_random_promo", F.from_user.id == ADMIN_ID)
async def generate_random_promo(callback: CallbackQuery, state: FSMContext):
    random_code = "kod" + "".join(random.choices(string.digits, k=4))
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT OR REPLACE INTO promo_codes (code, is_used) VALUES (?, 0)", (random_code,))
        await db.commit()
        await state.clear()
    await callback.message.edit_text(
        f"✅ <b>1 martalik promo-kod yaratildi va faollashtirildi!</b>\n\n"
        f"🔑 Kod: <code>{random_code}</code> (+{PROMO_BONUS_BOOKS} ta kitob)\n"
        f"📋 Foydalanuvchiga yuborish uchun: <code>/kod {random_code}</code>",
        parse_mode="HTML",
    )
    await callback.answer("Kod yaratildi!")


@dp.callback_query(F.data == "cancel_promo", F.from_user.id == ADMIN_ID)
async def cancel_promo_creation(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Promo-kod yaratish bekor qilindi.")
    await callback.answer()


@dp.message(
    PromoState.waiting_for_code,
    F.from_user.id == ADMIN_ID,
    F.text,
    ~F.text.startswith("/"),
    ~F.text.in_(["📊 Statistika", "📚 Kitoblar", "👥 Faol foydalanuvchilar", "🎟 Promo faollashtirgich", ADMIN_RESET_BTN]),
)
async def save_typed_promo(message: Message, state: FSMContext):
    new_code = message.text.strip().lower()
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT is_used FROM promo_codes WHERE code = ?", (new_code,))
        row = await cursor.fetchone()
        if row and row[0] == 0:
            await message.answer("⚠️ Bu kod bazada allaqachon faol! Boshqa so‘z yozing:")
            return

        await db.execute("INSERT OR REPLACE INTO promo_codes (code, is_used) VALUES (?, 0)", (new_code,))
        await db.commit()

    await state.clear()
    await message.answer(
        f"✅ <b>1 martalik promo-kod yaratildi va faollashtirildi!</b>\n\n"
        f"🔑 Kod: <code>{new_code}</code> (+{PROMO_BONUS_BOOKS} ta kitob)\n"
        f"📋 Foydalanuvchiga yuborish uchun: <code>/kod {new_code}</code>",
        parse_mode="HTML",
        reply_markup=get_admin_keyboard(),
    )


@dp.message(Command("addkod"), F.from_user.id == ADMIN_ID)
async def cmd_add_code(message: Message, state: FSMContext):
    await state.clear()
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.answer(
            "❌ Kod yozilmadi. Namuna: <code>/addkod uyqu</code>",
            parse_mode="HTML",
            reply_markup=get_admin_keyboard(),
        )
        return

    new_code = parts[1].strip().lower()
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT OR REPLACE INTO promo_codes (code, is_used) VALUES (?, 0)", (new_code,))
        await db.commit()
    await message.answer(
        f"✅ Bir martalik kod yaratildi: <code>{new_code}</code> (+{PROMO_BONUS_BOOKS} ta kitob)\n"
        f"Foydalanuvchi kiritishi uchun: <code>/kod {new_code}</code>",
        parse_mode="HTML",
        reply_markup=get_admin_keyboard(),
    )


async def activate_promo_code(message: Message, code_input: str):
    code_input = code_input.strip().lower()
    user_id = message.from_user.id
    reply_kb = get_admin_keyboard() if user_id == ADMIN_ID else get_user_keyboard()

    if not code_input:
        await message.answer(
            "❌ Kod bo'sh bo'lmasligi kerak. Namuna: <code>/kod uyqu</code>",
            parse_mode="HTML",
            reply_markup=reply_kb,
        )
        return

    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("SELECT is_used FROM promo_codes WHERE code = ?", (code_input,))
        row = await cursor.fetchone()
        if not row:
            await message.answer(
                "❌ Bunday promo-kod topilmadi.",
                reply_markup=reply_kb,
            )
        elif row[0] == 1:
            await message.answer(
                "⚠️ Bu bir martalik koddan allaqachon foydalanilgan!",
                reply_markup=reply_kb,
            )
        else:
            await db.execute("UPDATE promo_codes SET is_used = 1 WHERE code = ?", (code_input,))
            await upsert_user(db, message.from_user)
            await db.execute(
                "UPDATE users SET extra_credits = COALESCE(extra_credits, 0) + ? WHERE user_id = ?",
                (PROMO_BONUS_BOOKS, user_id),
            )
            cursor = await db.execute("SELECT extra_credits FROM users WHERE user_id = ?", (user_id,))
            total_credits = (await cursor.fetchone())[0]
            await db.commit()
            await message.answer(
                f"🎉 <b>Promo-kod faollashtirildi!</b>\n"
                f"Sizga yana <b>+{PROMO_BONUS_BOOKS} ta kitob</b> ochish imkoni berildi.\n"
                f"📊 Jami qolgan imkoniyat: <b>{total_credits} ta kitob</b>.",
                parse_mode="HTML",
                reply_markup=reply_kb,
            )


# =========================================================
# FOYDALANUVCHILAR UCHUN: PROMOKOD KIRITISH TUGMASI
# =========================================================
@dp.message(F.text == USER_PROMO_BTN)
async def user_promo_btn(message: Message, state: FSMContext):
    await state.set_state(PromoState.waiting_for_user_code)
    inline_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_user_promo")],
        ]
    )
    await message.answer(
        "🎟 <b>Promokod kiritish</b>\n\n"
        "Admin tomonidan berilgan 1 martalik promo-kodni yozib yuboring "
        "(masalan: <code>kod1234</code>):",
        parse_mode="HTML",
        reply_markup=inline_kb,
    )


@dp.callback_query(F.data == "cancel_user_promo")
async def cancel_user_promo(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Promokod kiritish bekor qilindi.")
    await callback.answer()


@dp.message(PromoState.waiting_for_user_code, F.text & ~F.text.startswith("/") & (F.text != USER_PROMO_BTN))
async def process_user_promo_input(message: Message, state: FSMContext):
    await state.clear()
    await activate_promo_code(message, message.text)


@dp.message(PromoState.waiting_for_user_code, ~F.text)
async def process_user_promo_non_text(message: Message, state: FSMContext):
    await state.clear()
    reply_kb = get_admin_keyboard() if message.from_user.id == ADMIN_ID else get_user_keyboard()
    await message.answer(
        f"❌ Promo-kod matn ko'rinishida yuborilishi kerak. Qayta urinish uchun «{USER_PROMO_BTN}» tugmasini bosing.",
        reply_markup=reply_kb,
    )


@dp.message(Command("kod"))
async def cmd_use_code(message: Message, state: FSMContext):
    await state.clear()
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        reply_kb = get_admin_keyboard() if message.from_user.id == ADMIN_ID else get_user_keyboard()
        await message.answer(
            f"❌ Kodni yozing. Namuna: <code>/kod uyqu</code>\n"
            f"Yoki pastdagi <b>«{USER_PROMO_BTN}»</b> tugmasidan foydalaning.",
            parse_mode="HTML",
            reply_markup=reply_kb,
        )
        return

    await activate_promo_code(message, parts[1])


# =========================================================
# KENGAYTIRILGAN STATISTIKA (TOP KITOBLAR + TOP PROFILLAR)
# =========================================================
@dp.message(Command("stat", "foydalanuvchi", "kitoblar"), F.from_user.id == ADMIN_ID)
@dp.message(F.text.in_(["📊 Statistika", "📚 Kitoblar", "👥 Faol foydalanuvchilar"]), F.from_user.id == ADMIN_ID)
async def cmd_stats(message: Message, state: FSMContext):
    await state.clear()
    text_cmd = message.text.strip().lower()
    async with aiosqlite.connect(DB_NAME) as db:
        if text_cmd in ["/foydalanuvchi", "👥 faol foydalanuvchilar"]:
            cursor = await db.execute("SELECT COUNT(*) FROM users")
            total_users = (await cursor.fetchone())[0]
            today = datetime.now().strftime("%Y-%m-%d")
            cursor = await db.execute("SELECT COUNT(*) FROM users WHERE last_download_date = ?", (today,))
            active_today = (await cursor.fetchone())[0]

            cursor = await db.execute("""
                SELECT user_id, full_name, username, total_downloads
                FROM users
                WHERE total_downloads > 0
                ORDER BY total_downloads DESC
                LIMIT 10
            """)
            top_users = await cursor.fetchall()
            users_list = "\n".join(
                [
                    f"{i+1}. {format_user_profile(u[0], u[1], u[2])} — <b>{u[3]} ta</b>"
                    for i, u in enumerate(top_users)
                ]
            ) or "Hali kitob yuklab olinmagan"

            await message.answer(
                f"👥 <b>Foydalanuvchilar statistikasi:</b>\n"
                f"• Jami obunachilar: <b>{total_users} ta</b>\n"
                f"• Bugun yuklab olganlar: <b>{active_today} ta</b>\n\n"
                f"🏆 <b>Eng ko'p kitob yuklagan foydalanuvchilar (Top-10):</b>\n{users_list}",
                parse_mode="HTML",
                reply_markup=get_admin_keyboard(),
            )

        elif text_cmd in ["/kitoblar", "📚 kitoblar"]:
            cursor = await db.execute("SELECT COUNT(*) FROM books")
            total_books = (await cursor.fetchone())[0]
            cursor = await db.execute("""
                SELECT file_name, search_count
                FROM books
                ORDER BY search_count DESC
                LIMIT 10
            """)
            top_books = await cursor.fetchall()

            top_list = "\n".join(
                [f"{i+1}. {html.escape(b[0])} — <b>{b[1]} marta</b>" for i, b in enumerate(top_books)]
            ) or "Hali yuklanmagan"

            await message.answer(
                f"📚 <b>Kitoblar statistikasi:</b>\n"
                f"• Bazadagi jami kitoblar: <b>{total_books} ta</b>\n\n"
                f"🔥 <b>Eng ko'p yuklab olingan kitoblar (Top-10):</b>\n{top_list}",
                parse_mode="HTML",
                reply_markup=get_admin_keyboard(),
            )

        else:
            cursor = await db.execute("SELECT COUNT(*) FROM users")
            u_count = (await cursor.fetchone())[0]
            cursor = await db.execute("SELECT COUNT(*) FROM books")
            b_count = (await cursor.fetchone())[0]
            cursor = await db.execute("SELECT SUM(search_count) FROM books")
            s_count = (await cursor.fetchone())[0] or 0

            cursor = await db.execute("""
                SELECT file_name, search_count
                FROM books
                WHERE search_count > 0
                ORDER BY search_count DESC
                LIMIT 5
            """)
            top_books = await cursor.fetchall()
            books_text = "\n".join(
                [f"  {i+1}. {html.escape(b[0])} — <b>{b[1]} marta</b>" for i, b in enumerate(top_books)]
            ) or "  Hali yuklanmagan"

            cursor = await db.execute("""
                SELECT user_id, full_name, username, total_downloads
                FROM users
                WHERE total_downloads > 0
                ORDER BY total_downloads DESC
                LIMIT 5
            """)
            top_users = await cursor.fetchall()
            users_text = "\n".join(
                [
                    f"  {i+1}. {format_user_profile(u[0], u[1], u[2])} — <b>{u[3]} ta</b>"
                    for i, u in enumerate(top_users)
                ]
            ) or "  Hali yuklanmagan"

            await message.answer(
                f"📊 <b>Umumiy bot statistikasi:</b>\n"
                f"• Jami foydalanuvchilar: <b>{u_count} ta</b>\n"
                f"• Bazadagi kitoblar: <b>{b_count} ta</b>\n"
                f"• Jami yuklab olishlar: <b>{s_count} marta</b>\n\n"
                f"🔥 <b>Ko'p yuklangan kitoblar (Top-5):</b>\n{books_text}\n\n"
                f"🏆 <b>Ko'p yuklab olgan foydalanuvchilar (Top-5):</b>\n{users_text}",
                parse_mode="HTML",
                reply_markup=get_admin_keyboard(),
            )


# =========================================================
# KUCHAYTIRILGAN QIDIRUV VA BIR MARTALIK + PROMOKOD LIMITI
# =========================================================
@dp.message(F.text & ~F.text.startswith("/"))
async def search_book(message: Message, state: FSMContext):
    await state.clear()
    query = message.text.strip()
    user_id = message.from_user.id
    today = datetime.now().strftime("%Y-%m-%d")

    async with aiosqlite.connect(DB_NAME) as db:
        await upsert_user(db, message.from_user)
        cursor = await db.execute(
            "SELECT extra_credits FROM users WHERE user_id = ?",
            (user_id,),
        )
        row = await cursor.fetchone()
        remaining_credits = (row[0] if row and row[0] is not None else 0)

        can_download = (user_id == ADMIN_ID) or (remaining_credits > 0)

        if not can_download:
            await message.answer(
                f"⏳ Sizdagi <b>bepul {INITIAL_FREE_BOOKS} ta</b> (va avvalgi promokod) kitob ochish limiti tugadi.\n\n"
                f"Yana <b>+{PROMO_BONUS_BOOKS} ta</b> kitob yuklab olish uchun <b>1 martalik promo-kod</b> oling.\n"
                f"📩 Kodni {ADMIN_USERNAME} dan oling va pastdagi <b>«{USER_PROMO_BTN}»</b> tugmasi "
                f"yoki <code>/kod sizning_kodingiz</code> orqali kiriting.",
                parse_mode="HTML",
                reply_markup=get_user_keyboard(),
            )
            return

        cursor = await db.execute("SELECT id, file_id, file_name, caption FROM books")
        books = await cursor.fetchall()

        if not books:
            await message.answer("📭 Hozircha bazaga kitoblar yuklanmagan.")
            return

        norm_query = normalize_text(query)
        if not norm_query:
            await message.answer(
                f"😔 Kechirasiz, <b>«{html.escape(query)}»</b> bo'yicha aniq kitob topilmadi.",
                parse_mode="HTML",
            )
            return

        scored_books = []

        for book in books:
            b_id, file_id, file_name, caption = book
            clean_name = file_name.rsplit(".", 1)[0]
            final_score = compute_book_score(norm_query, clean_name, caption)
            scored_books.append((final_score, book))

        scored_books.sort(key=lambda x: x[0], reverse=True)
        best_score, best_match = scored_books[0]

        if best_match and best_score >= 60:
            b_id, file_id, file_name, caption = best_match
            if user_id != ADMIN_ID:
                new_credits = max(0, remaining_credits - 1)
                await db.execute(
                    """
                    UPDATE users
                    SET extra_credits = ?,
                        last_download_date = ?,
                        total_downloads = COALESCE(total_downloads, 0) + 1
                    WHERE user_id = ?
                    """,
                    (new_credits, today, user_id),
                )
            else:
                new_credits = "Cheksiz"
                await db.execute(
                    """
                    UPDATE users
                    SET last_download_date = ?,
                        total_downloads = COALESCE(total_downloads, 0) + 1
                    WHERE user_id = ?
                    """,
                    (today, user_id),
                )

            await db.execute("UPDATE books SET search_count = search_count + 1 WHERE id = ?", (b_id,))
            await db.commit()

            credit_info = f"\n🎟 Qolgan imkoniyat: <b>{new_credits} ta kitob</b>" if user_id != ADMIN_ID else ""
            await message.answer_document(
                document=file_id,
                caption=f"📖 <b>{html.escape(file_name)}</b>\n\n✅ So'rovingiz bo'yicha topildi.{credit_info}",
                parse_mode="HTML",
            )
        else:
            suggestions = "\n".join(
                [f"• <code>{html.escape(b[1][2].rsplit('.', 1)[0])}</code>" for b in scored_books[:3] if b[0] >= 30]
            )
            hint = f"\n\n🔎 <b>Balki bularni izlagandirsiz:</b>\n{suggestions}" if suggestions else ""
            await message.answer(
                f"😔 Kechirasiz, <b>«{html.escape(query)}»</b> bo'yicha aniq kitob topilmadi.{hint}",
                parse_mode="HTML",
            )


# =========================================================
# RENDER WEB SERVICE UCHUN YORDAMCHI HTTP SERVER
# =========================================================
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running!")

    def log_message(self, format, *args):
        pass


def run_health_server():
    port = int(os.environ.get("PORT", "8080"))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    server.serve_forever()


async def main():
    Thread(target=run_health_server, daemon=True).start()
    await init_db()
    print("✅ Bot muvaffaqiyatli ishga tushdi!")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(
        bot,
        allowed_updates=["message", "callback_query", "channel_post", "edited_channel_post"],
    )


if __name__ == "__main__":
    asyncio.run(main())
