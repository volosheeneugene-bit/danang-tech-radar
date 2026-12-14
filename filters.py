"""Фильтрация объявлений: оставляем технику Apple в нужном ценовом диапазоне.

Логика намеренно консервативная в одну сторону: лучше пропустить спорный лот
в дашборд, чем потерять хороший. Всё, что похоже на проблему (lock, iCloud,
битый экран), не выкидывается, а помечается флагом — реселлер сам решит.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

import config

# Полные названия бренда и линейки
APPLE_BRAND = re.compile(
    r"(iphone|ipad|ipod|mac\s?book|imac|"
    r"mac\s?(?:mini|studio|pro)\b|mac\s?air\b|"
    r"apple\s?(?:watch|tv|pencil|mac)|"
    r"airpods?\b|airtag\b)",
    re.IGNORECASE,
)
# «IP 13 Pro», «Ip 12» — так сокращают в объявлениях
APPLE_SHORT = re.compile(r"\bip\s?(?:[6-9]|1[0-9]|x)\b", re.IGNORECASE)
# Голая модель без бренда: «13 Pro Max 128G». Срабатывает только если рядом
# нет чужого бренда (см. NON_APPLE), иначе «Note 13 Pro» уедет в Apple.
APPLE_BARE = re.compile(
    r"\b(?:1[0-7]|x[sr]?)\s?(?:pro\s?max|promax|pro|plus)\b", re.IGNORECASE
)
APPLE_CHIP = re.compile(r"\bm[1-4]\b", re.IGNORECASE)
APPLE_CHIP_CONTEXT = re.compile(r"(mac|air|imac)", re.IGNORECASE)

NON_APPLE = re.compile(
    r"(samsung|galaxy|xiaomi|redmi|poco|oppo|vivo|realme|honor|huawei|oneplus|"
    r"pixel|sony|nokia|asus|acer|lenovo|dell\b|msi\b|surface|tecno|infinix|"
    r"note\s?\d|reno|find\s?x|itel|garmin|amazfit)",
    re.IGNORECASE,
)

# Скупщики и «куплю» — это не продавцы, нам не нужны
BUYER = re.compile(
    r"(cần\s?mua|cần\s?tìm|tìm\s?mua|thu\s?mua|thu\s?cũ|mua\s?lại|mua\s?thanh\s?lý)",
    re.IGNORECASE,
)

# Аксессуары, которые проходят по ключевым словам Apple
ACCESSORY = re.compile(
    r"(ốp\s?lưng|ốp\b|bao\s?da|cáp\b|dây\s?sạc|củ\s?sạc|sạc\s?dự\s?phòng|"
    r"adapter|đế\s?sạc|linh\s?kiện|phụ\s?kiện|kính\s?cường\s?lực|miếng\s?dán|"
    r"bút\s?cảm\s?ứng|chuột\b|bàn\s?phím\s?rời|tai\s?nghe|loa\s?bluetooth)",
    re.IGNORECASE,
)

# Категории Chợ Tốt, которые нам не интересны целиком
SKIP_CATEGORIES = {"Phụ kiện (Màn hình, Chuột...)", "Linh kiện (RAM, Card...)"}

LOCKED = re.compile(r"(lock\b|bypass|icloud|khóa\s?mạng)", re.IGNORECASE)
PARTS = re.compile(
    r"(xác\b|không\s?nguồn|mất\s?nguồn|hỏng|hư\b|main\b|thay\s?màn|"
    r"sọc\s?màn|bể\b|nứt|face\s?id\b|loạn\s?cảm\s?ứng|thay\s?pin|phồng\s?pin)",
    re.IGNORECASE,
)
RISKY = re.compile(r"(nợ\s?xấu|trả\s?góp\s?nợ|xách\s?tay)", re.IGNORECASE)

FLAG_LABELS = {
    "locked": "⚠️ lock / iCloud",
    "parts": "🔧 битый / на запчасти",
    "no_price": "❔ цена не указана",
    "risky": "💳 рассрочка / плохой кредит",
    "shop": "🏪 магазин",
}


def normalize(title: str) -> str:
    """𝐈𝐏𝐡𝐨𝐧𝐞 → IPhone: продавцы любят «красивые» Unicode-буквы."""
    return unicodedata.normalize("NFKC", title or "")


def is_apple(title: str) -> bool:
    if APPLE_BRAND.search(title) or APPLE_SHORT.search(title):
        return True
    if APPLE_BARE.search(title) and not NON_APPLE.search(title):
        return True
    if APPLE_CHIP.search(title) and APPLE_CHIP_CONTEXT.search(title):
        return True
    return False


def classify(raw_title: str, category: str, price: int | None) -> tuple[bool, list[str]]:
    """Возвращает (оставить_ли, флаги_для_показа)."""
    title = normalize(raw_title).strip()
    if not title:
        return False, []

    if category in SKIP_CATEGORIES:
        return False, []
    if BUYER.search(title):
        return False, []
    if config.EXCLUDE_WORDS:
        low = title.lower()
        if any(word in low for word in config.EXCLUDE_WORDS):
            return False, []
    if config.APPLE_ONLY and not is_apple(title):
        return False, []
    if ACCESSORY.search(title) and not re.search(r"airpod", title, re.IGNORECASE):
        return False, []

    flags: list[str] = []
    if price is None or price <= 0:
        flags.append(FLAG_LABELS["no_price"])
    else:
        if price < config.PRICE_MIN_VND or price > config.PRICE_MAX_VND:
            return False, []

    if LOCKED.search(title):
        flags.append(FLAG_LABELS["locked"])
    if PARTS.search(title):
        flags.append(FLAG_LABELS["parts"])
    if RISKY.search(title):
        flags.append(FLAG_LABELS["risky"])

    return True, flags


def normalize_flags(flags: Iterable[str]) -> list[str]:
    return [f for f in flags if f]


def structured_flags(listing) -> list[str]:
    """Флаги из полей площадки — точнее, чем догадки по тексту."""
    flags: list[str] = []
    if getattr(listing, "condition", None) == 3:
        flags.append(FLAG_LABELS["parts"])
    if getattr(listing, "lock_status", None) == 2:
        flags.append(FLAG_LABELS["locked"])
    if getattr(listing, "is_shop", False):
        flags.append(FLAG_LABELS["shop"])
    return flags
