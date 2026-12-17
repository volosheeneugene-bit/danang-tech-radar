"""Конфигурация сервиса. Всё читается из .env, значения по умолчанию — для Дананга."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

try:  # python-dotenv не обязателен: без него работают значения по умолчанию
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except Exception:  # pragma: no cover
    pass


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if not raw or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if not raw or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


TG_BOT_TOKEN = os.getenv("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.getenv("TG_CHAT_ID", "").strip()

_db_env = os.getenv("DB_PATH", "").strip()
DB_PATH = Path(_db_env) if _db_env else BASE_DIR / "data" / "listings.db"

# Как часто опрашивать площадку и какой разброс добавлять (чтобы не бить в API ровно по часам)
POLL_INTERVAL_MIN = max(1, _int("POLL_INTERVAL_MIN", 5))
POLL_JITTER_SEC = max(0, _int("POLL_JITTER_SEC", 90))

# Chợ Tốt
CHOTOT_REGION = _int("CHOTOT_REGION", 3017)  # Đà Nẵng
CHOTOT_CG = _int("CHOTOT_CG", 5000)  # Đồ điện tử
CHOTOT_LIMIT = 50  # максимум, который отдаёт API за страницу
CHOTOT_PAGES = max(1, _int("CHOTOT_PAGES", 2))

# Догон после сна/простоя: сколько страниц максимум листать назад и с какого
# числа новых объявлений собирать их в одну сводку вместо пачки сообщений.
CATCHUP_MAX_PAGES = max(CHOTOT_PAGES, _int("CATCHUP_MAX_PAGES", 10))
CATCHUP_BATCH_MIN = max(2, _int("CATCHUP_BATCH_MIN", 4))

# Фильтры лотов
APPLE_ONLY = _bool("APPLE_ONLY", True)
PRICE_MIN_VND = _int("PRICE_MIN_VND", 1_000_000)
PRICE_MAX_VND = _int("PRICE_MAX_VND", 60_000_000)

# Дашборд
WEB_HOST = os.getenv("WEB_HOST", "127.0.0.1").strip()
WEB_PORT = _int("WEB_PORT", 8090)

EXCLUDE_WORDS = [
    w.strip().lower()
    for w in os.getenv("EXCLUDE_WORDS", "").split(",")
    if w.strip()
]

# Магазины: по умолчанию помечаем, но не выбрасываем.
EXCLUDE_SHOPS = _bool("EXCLUDE_SHOPS", False)

# Проверка, живо ли объявление (detail API по list_id).
AVAILABILITY_CHECK = _bool("AVAILABILITY_CHECK", True)
AVAILABILITY_BATCH = max(0, _int("AVAILABILITY_BATCH", 5))
AVAILABILITY_RECHECK_HOURS = max(1, _int("AVAILABILITY_RECHECK_HOURS", 6))
# Первую проверку «жив ли» делаем вскоре после обнаружения, а не через 6 часов:
# иначе у быстро проданных лотов время жизни завышено на несколько часов.
AVAILABILITY_FIRST_MIN = max(1, _int("AVAILABILITY_FIRST_MIN", 30))
# Потолок пачки за один опрос, чтобы при большой базе не долбить API.
AVAILABILITY_MAX_BATCH = max(1, _int("AVAILABILITY_MAX_BATCH", 20))

# Лоты без list_id нельзя проверить через detail API: если их 30 дней не видно
# в ленте, считаем «зависшими» и убираем из активных/медиан.
STALE_AFTER_DAYS = max(1, _int("STALE_AFTER_DAYS", 30))

# Аналитика цен
MEDIAN_WINDOW_DAYS = max(1, _int("MEDIAN_WINDOW_DAYS", 30))
MEDIAN_MIN_SAMPLES = max(2, _int("MEDIAN_MIN_SAMPLES", 3))
DEAL_PERCENT = max(1, _int("DEAL_PERCENT", 20))

# Алерты на аномально дешёвые лоты: цена ниже медианы той же модели и объёма
# памяти на DEAL_PERCENT%, в выборке минимум DEAL_MIN_SAMPLES объявлений,
# абсолютная экономия не меньше DEAL_MIN_DISCOUNT_VND. Лоты с дефектами,
# lock/iCloud и рассрочкой в алерты не попадают.
DEAL_ALERTS = _bool("DEAL_ALERTS", True)
DEAL_MIN_SAMPLES = max(2, _int("DEAL_MIN_SAMPLES", 5))
DEAL_MIN_DISCOUNT_VND = max(0, _int("DEAL_MIN_DISCOUNT_VND", 500_000))
DEAL_MAX_PER_POLL = max(1, _int("DEAL_MAX_PER_POLL", 3))

EXPORT_DAYS_MAX = max(1, _int("EXPORT_DAYS_MAX", 365))

TIMEZONE = os.getenv("TIMEZONE", "Asia/Ho_Chi_Minh").strip()
DRY_RUN = _bool("DRY_RUN", False)

# Внешний watchdog (например, healthchecks.io): GET-пинг после каждого опроса.
# Пусто — выключено. Если опрос упал, отправляется <url>/fail.
HEARTBEAT_URL = os.getenv("HEARTBEAT_URL", "").strip()

# Telegram-канал можно поставить на паузу, не удаляя токен:
# TG_ENABLED=false — сообщения не уходят, но пишутся в ленту и лог.
TG_ENABLED = _bool("TG_ENABLED", True)

# Пока нет Telegram-бота — показывать системные уведомления macOS.
LOCAL_NOTIFY = _bool("LOCAL_NOTIFY", True)
