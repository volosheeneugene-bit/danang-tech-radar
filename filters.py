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


# ------------------------------------------------------- риск для «выгодных»
# Дешёвый лот часто дешёвый потому, что у него дефект: mất face, sọc màn,
# màn linh kiện, lock/iCloud, góp 0 đồng. В тексте объявления это пишут
# без диакритики и с сокращениями, поэтому сравниваем по «плоскому» тексту.

_DEFECT_FOLD = str.maketrans({"đ": "d", "Đ": "d"})


def _fold(text: str) -> str:
    """Нижний регистр без диакритики: «Mất Face ID» → «mat face id»."""
    text = normalize(text or "").translate(_DEFECT_FOLD).lower()
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


# «không lock», «ko icloud» — это, наоборот, хороший признак, их убираем
# перед проверкой на риск.
_NO_RISK = re.compile(
    r"\b(?:khong|ko|k)\s+(?:lock|icloud|icl|ic)\b"
    r"(?:\s+(?:icloud|icl|ic)\b)?"
)
# «chưa sửa chữa» — наоборот, хороший признак.
_NO_RISK_OK = re.compile(r"\bchua sua(?: chua)?\b")

DEAL_RISK_RE = re.compile(
    "|".join(
        [
            r"\block\b",
            r"\bicloud\b",
            r"\bicl\b",
            r"\bic\b",
            r"\bbypass\b",
            r"\bcnc\b",
            r"\bkhoa mang\b",
            r"\bbi khoa\b",
            r"\bmat nguon\b",
            r"\bkhong nguon\b",
            r"\bmat face",
            r"\bko face",
            r"\bkhong face",
            r"\bk face",
            r"\bface id (?:chap chon|bi|hong|loi|khong nhay|k nhay)\b",
            r"\bface (?:bi|hong|loi)\b",
            r"\bman linh kien\b",
            r"\bman ep kinh\b",
            r"\bsoc man\b",
            r"\bman muc\b",
            r"\bmuc man\b",
            r"\bap muc\b",
            r"\bmuc\b",
            r"\bam oc\b",
            r"\bman am\b",
            r"\bbe man\b",
            r"\bman be\b",
            r"\bnut man\b",
            r"\bthay man\b",
            r"\bman thay\b",
            r"\bman cu\b",
            r"\bman hinh (?:bi|cu|thay)\b",
            r"\bthay camera\b",
            r"\bmat cam\b",
            r"\bmat camera\b",
            r"\bcam(?:era)? (?:bi|mo|hong|loi)\b",
            r"\bcam sau bi\b",
            r"\bcam truoc bi\b",
            r"\bxac\b",
            r"\bbe lung\b",
            r"\blung be\b",
            r"\bpin phong\b",
            r"\bphong pin\b",
            r"\bcan sua\b",
            r"\bsua chua\b",
            r"\bno xau\b",
            r"\btra gop\b",
            r"\bgop 0\b",
            r"\btra truoc\b",
            r"\bthu cu\b",
        ]
    )
)


def deal_risk(*texts: str) -> str | None:
    """Возвращает найденный признак риска или None.

    Проверяет заголовок и описание: дефекты часто прячут в тексте.
    """
    folded = _NO_RISK.sub(" ", _fold(" ".join(t or "" for t in texts)))
    folded = _NO_RISK_OK.sub(" ", folded)
    match = DEAL_RISK_RE.search(folded)
    return match.group(0) if match else None
