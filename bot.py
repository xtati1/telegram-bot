import asyncio
import sqlite3
import re
import hashlib
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, Router
from aiogram.types import Message

TOKEN = "8573474280:AAEAo4sjdhdYi7kAB-woASfAmpUUnVprjpk"
DB_PATH = "bot.db"

MSK_OFFSET = timedelta(hours=3)
DEV_MODE = False

router = Router()

ITEMS = [
    "Варежки",
    "Грелка для рук",
    "Десертные тарелки",
    "Обеденные тарелки",
    "Носки",
    "Салфетница",
    "Сервировочная тарелка",
    "Сушилка для обуви",
    "Шарф",
    "Пряники",
    "Закладка с линейкой",
    "Закладка с таблицей умножения",
    "Закладка магнитная",
]

# ================= DB =================


def db():
    return sqlite3.connect(DB_PATH)


def init_db():
    with db() as c:
        c.execute(
            """
        CREATE TABLE IF NOT EXISTS reports_state (
            chat_id INTEGER,
            date TEXT,
            has_evening INTEGER,
            has_three INTEGER,
            last_error_hash TEXT,
            PRIMARY KEY (chat_id, date)
        )"""
        )

        c.execute(
            """
        CREATE TABLE IF NOT EXISTS three_hour_reports (
            chat_id INTEGER,
            date TEXT,
            item TEXT,
            value INTEGER
        )"""
        )

        c.execute(
            """
        CREATE TABLE IF NOT EXISTS evening_reports (
            chat_id INTEGER,
            date TEXT,
            item TEXT,
            start INTEGER,
            arrived INTEGER,
            used INTEGER,
            defect INTEGER,
            moved INTEGER,
            end INTEGER
        )"""
        )


# ================= UTILS =================


def today():
    return (datetime.utcnow() + MSK_OFFSET).strftime("%d.%m.%Y")


def normalize(s):
    return s.replace("*", "").strip()


def extract_number(line):
    if ":" not in line:
        return None
    v = line.split(":", 1)[1].strip()
    return int(v) if v.isdigit() else None


def hash_errors(errors):
    return hashlib.md5("".join(sorted(errors)).encode()).hexdigest()


# ================= RECOGNITION =================


def is_three_hour(text):
    return bool(re.search(r"\b3\s*х|\b3\s*час", text.lower()))


def is_evening(text):
    return "вечер" in text.lower() or DEV_MODE


# ================= PARSING =================


def parse_three(text):
    res = {}
    for line in text.splitlines():
        line = normalize(line)
        for item in ITEMS:
            if line.startswith(item):
                res[item] = extract_number(line)
    return res


def parse_evening(text):
    data = {}
    cur = None
    for raw in text.splitlines():
        line = normalize(raw)
        low = line.lower()
        for item in ITEMS:
            if line.startswith(item):
                cur = item
                data[item] = dict(
                    start=None,
                    arrived=None,
                    used=None,
                    defect=None,
                    moved=None,
                    end=None,
                )
        if not cur:
            continue
        if "начале" in low:
            data[cur]["start"] = extract_number(line)
        elif "привезли" in low:
            data[cur]["arrived"] = extract_number(line)
        elif "использовано" in low:
            data[cur]["used"] = extract_number(line)
        elif "брак" in low:
            data[cur]["defect"] = extract_number(line)
        elif "перемещение" in low:
            data[cur]["moved"] = extract_number(line)
        elif "остаток" in low:
            data[cur]["end"] = extract_number(line)
    return data


# ================= CHECKS =================


def run_checks(chat_id, date):
    errors = []
    with db() as c:
        three = dict(
            c.execute(
                "SELECT item,value FROM three_hour_reports WHERE chat_id=? AND date=?",
                (chat_id, date),
            ).fetchall()
        )

        evening = c.execute(
            "SELECT item,start,arrived,used,defect,moved,end FROM evening_reports WHERE chat_id=? AND date=?",
            (chat_id, date),
        ).fetchall()

    for item, s, a, u, d, m, e in evening:
        a, d, m = a or 0, d or 0, m or 0
        if s is not None and e is not None and u is None and s == e:
            u = 0
        if s is not None and e is not None and u is None:
            errors.append(
                f"{item}: указан остаток, но не указано «Сколько использовано»"
            )
        if s is not None and u is not None and e is None:
            errors.append(
                f"{item}: указано «Сколько использовано», но не указан остаток"
            )
        if None not in (s, u, e) and s + a - u - d - m != e:
            errors.append(f"{item}: математическая ошибка")
        t = three.get(item)
        if u is not None and t is None and item in three:
            errors.append(f"{item}: в 3х часовом не указано количество")
        if u is None and t is not None:
            errors.append(f"{item}: в вечернем не указано «Сколько использовано»")
        if u is not None and t is not None and u != t:
            errors.append(f"{item}: несостыковка с 3х часовым")
    return errors


# ================= HANDLER =================


@router.message()
async def handler(message: Message):
    text = message.text or ""
    chat_id = message.chat.id
    date = today()

    with db() as c:
        c.execute(
            """
        INSERT OR IGNORE INTO reports_state
        (chat_id, date, has_evening, has_three, last_error_hash)
        VALUES (?, ?, ?, ?, ?)
        """,
            (chat_id, date, 0, 0, None),
        )

    if is_three_hour(text):
        parsed = parse_three(text)
        with db() as c:
            c.execute(
                "DELETE FROM three_hour_reports WHERE chat_id=? AND date=?",
                (chat_id, date),
            )
            for i, v in parsed.items():
                c.execute(
                    "INSERT INTO three_hour_reports VALUES (?,?,?,?)",
                    (chat_id, date, i, v),
                )
            c.execute(
                "UPDATE reports_state SET has_three=1 WHERE chat_id=? AND date=?",
                (chat_id, date),
            )

    elif is_evening(text):
        parsed = parse_evening(text)
        with db() as c:
            c.execute(
                "DELETE FROM evening_reports WHERE chat_id=? AND date=?",
                (chat_id, date),
            )
            for i, v in parsed.items():
                c.execute(
                    "INSERT INTO evening_reports VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        chat_id,
                        date,
                        i,
                        v["start"],
                        v["arrived"],
                        v["used"],
                        v["defect"],
                        v["moved"],
                        v["end"],
                    ),
                )
            c.execute(
                "UPDATE reports_state SET has_evening=1 WHERE chat_id=? AND date=?",
                (chat_id, date),
            )

    with db() as c:
        st = c.execute(
            "SELECT has_evening, has_three, last_error_hash FROM reports_state WHERE chat_id=? AND date=?",
            (chat_id, date),
        ).fetchone()

    if not st or st[0] == 0 or st[1] == 0:
        return

    errors = run_checks(chat_id, date)
    if not errors:
        return

    h = hash_errors(errors)
    if st[2] == h:
        return

    with db() as c:
        c.execute(
            "UPDATE reports_state SET last_error_hash=? WHERE chat_id=? AND date=?",
            (h, chat_id, date),
        )

    msg = "🚨 Ошибки в отчетах:\n" + "\n".join(f"• {e}" for e in errors)
    await message.answer(msg)


# ================= MAIN =================


async def main():
    init_db()
    bot = Bot(TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    print("BOT STARTED")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
