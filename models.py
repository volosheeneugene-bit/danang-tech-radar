"""Нормализация модели Apple: «iPhone 14 Pro Max 256GB» → «iphone 14 pro max» + 256.

Нужна для аналитики: медиана считается по модели, а не по каждому заголовку.
Правила намеренно простые и предсказуемые — лучше грубее, но без сюрпризов.
"""

from __future__ import annotations

import re
import unicodedata

# Объём памяти, который вообще встречается у техники Apple
STORAGE_VALUES = {16, 32, 64, 128, 256, 512, 1024, 2048, 4096}
STORAGE_RE = re.compile(
    r"\b(\d{1,4})\s*(tb|tib|t|gb|gib|g)\b", re.IGNORECASE
)
# «Ram 16GB» — это оперативная память, а не накопитель: из объёма исключаем.
RAM_RE = re.compile(r"\bram\s*\d{1,4}\s*(?:tb|tib|t|gb|gib|g)\b", re.IGNORECASE)


def normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "").lower()
    s = re.sub(r"\bapple\s+watch\b", "watch", s)
    s = re.sub(r"\bi\s*phone\b", "iphone", s)
    s = re.sub(r"\bip\s*(?=1[0-9]\b|[6-9]\b|x[sr]?\b)", "iphone ", s)
    s = re.sub(r"\bi\s*pad\b", "ipad", s)
    s = re.sub(r"\bair\s*pods?\b", "airpods", s)
    s = re.sub(r"\bmac\s*book\b", "macbook", s)
    s = re.sub(r"\bmac\s*air\b", "macbook air", s)
    # «M3PRO», «M1Pro», «M2MAX» — слипшиеся чип и суффикс.
    s = re.sub(r"\bm([1-4])\s*(pro|max|ultra)\b", r"m\1 \2", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def parse_storage(text: str, min_gb: int = 0) -> int | None:
    """Объём накопителя. Неоднозначность («128G-512G») → None.

    Если в заголовке несколько разных объёмов, непонятно, какой у товара,
    поэтому лучше не угадывать: такой лот попадёт в общую медиану по модели.
    """
    s = RAM_RE.sub(" ", normalize(text))
    found: set[int] = set()
    for value, unit in STORAGE_RE.findall(s):
        size = int(value) * (1024 if unit.lower().startswith("t") else 1)
        if size in STORAGE_VALUES and size >= min_gb:
            found.add(size)
    return found.pop() if len(found) == 1 else None


def _suffix(value: str) -> str:
    value = re.sub(r"\s+", " ", value or "").strip()
    value = value.replace("promax", "pro max")
    return value


def _iphone(s: str) -> str:
    patterns = [
        (r"\biphone\s*air\b", lambda m: "iphone air"),
        (r"\biphone\s*(1[0-9]|16e)\s*(pro\s*max|promax|pro|plus|mini|max|air)\b",
         lambda m: f"iphone {m.group(1)} {_suffix(m.group(2))}"),
        (r"\biphone\s*(1[0-9]|16e)\b", lambda m: f"iphone {m.group(1)}"),
        (r"\biphone\s*xs\s*(max|plus)\b", lambda m: "iphone xs max"),
        (r"\biphone\s*xr\b", lambda m: "iphone xr"),
        (r"\biphone\s*x\s*(max|s)?\b", lambda m: "iphone xs" if m.group(1) == "s" else "iphone x"),
        (r"\biphone\s*se\b", lambda m: "iphone se"),
        (r"\biphone\s*([6-8])\s*p\b", lambda m: f"iphone {m.group(1)} plus"),
        (r"\biphone\s*([6-9])\s*(plus|pro|max)?\b",
         lambda m: f"iphone {m.group(1)} {m.group(2)}".strip()),
        # «14 Pro Max 128GB» без слова iPhone
        (r"\b(1[0-7])\s*(pro\s*max|promax|pro|plus)\b",
         lambda m: f"iphone {m.group(1)} {_suffix(m.group(2))}"),
    ]
    for pattern, build in patterns:
        match = re.search(pattern, s)
        if match:
            return build(match)
    return "iphone" if "iphone" in s else ""


def _ipad(s: str) -> str:
    if "ipad" not in s:
        return ""

    match = re.search(r"\bipad\s*pro\s*(1[1-3](?:[.,]9)?|12\.9|13)?\s*(m[1-4])?", s)
    if match:
        size = (match.group(1) or "").replace(",", ".")
        chip = match.group(2) or ""
        parts = ["ipad pro"]
        if size:
            parts.append(size)
        if chip:
            parts.append(chip)
        return " ".join(parts)

    match = re.search(r"\bipad\s*air\s*(m[1-4]|\d{1,2})?", s)
    if match:
        return f"ipad air {match.group(1)}".strip()

    match = re.search(r"\bipad\s*mini\s*(\d{1,2})?", s)
    if match:
        return f"ipad mini {match.group(1)}".strip()

    match = re.search(r"\bipad\s*(?:gen\s*)?(\d{1,2})\b", s)
    if match:
        return f"ipad {match.group(1)}"

    return "ipad"


def _mac(s: str) -> str:
    match = re.search(r"\bmacbook\s*(pro|air)?\b", s)
    if match:
        kind = match.group(1) or ""
        # Размер и чип ищем отдельно: «Air M2 13» и «Air 13 M2» встречаются оба.
        # «16inch» без пробела тоже размер, но «16GB» (RAM) — нет.
        size_match = re.search(r"\b(13|14|15|16)(?:inch|\b)", s)
        chip_match = re.search(r"\b(m[1-4](?:\s+(?:pro|max))?)\b", s)
        size = size_match.group(1) if size_match else ""
        chip = chip_match.group(1) if chip_match else ""
        # «MacBook 16 M3 Pro» без слова Pro после MacBook — это MacBook Pro.
        if not kind and chip.endswith(("pro", "max", "ultra")):
            kind = "pro"
        if not chip:
            # Intel-модели без чипа M-серии различаем по году: Air 2018 ≠ Air M1
            year_match = re.search(r"\b(2017|2018|2019|2020)\b", s)
            chip = year_match.group(1) if year_match else ""
        if not (kind or size or chip):
            # «MacBook» без уточнений — не тащим в отдельную модель
            return "macbook"
        return " ".join(x for x in ("macbook", kind, size, chip) if x)

    if re.search(r"\bimac\b", s):
        return "imac"
    if re.search(r"\bmac\s*mini\b", s):
        return "mac mini"
    if re.search(r"\bmac\s*studio\b", s):
        return "mac studio"
    if re.search(r"\bmac\s*pro\b", s):
        return "mac pro"
    return ""


def _watch(s: str) -> str:
    if "watch" not in s:
        return ""
    match = re.search(r"\bwatch\s*ultra\s*(\d)?", s)
    if match:
        return f"apple watch ultra {match.group(1) or ''}".strip()
    if re.search(r"\bwatch\s*se\b", s):
        return "apple watch se"
    match = re.search(r"\bwatch\s*(?:series\s*)?(\d{1,2})\b", s)
    if match and 3 <= int(match.group(1)) <= 11:
        return f"apple watch series {match.group(1)}"
    return "apple watch"


def _airpods(s: str) -> str:
    if "airpods" not in s:
        return "airtag" if "airtag" in s else ""
    match = re.search(r"\bairpods\s*pro\s*(\d)?", s)
    if match:
        return f"airpods pro {match.group(1) or ''}".strip()
    if re.search(r"\bairpods\s*max\b", s):
        return "airpods max"
    match = re.search(r"\bairpods\s*(\d)\b", s)
    if match:
        return f"airpods {match.group(1)}"
    return "airpods"


def parse(title: str, body: str = "") -> tuple[str, int | None]:
    """Возвращает (model_key, объём памяти в ГБ)."""
    s = normalize(title)

    key = ""
    for parser in (_airpods, _watch, _ipad, _mac, _iphone):
        key = parser(s)
        if key:
            break

    # У Mac 8/16/32 ГБ — это RAM, а не накопитель: такие значения не считаем.
    min_gb = 128 if key.startswith(("macbook", "imac", "mac ")) else 0
    storage = parse_storage(title, min_gb=min_gb)
    if storage is None and body:
        storage = parse_storage(body, min_gb=min_gb)

    return key, storage
