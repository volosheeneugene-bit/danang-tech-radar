"""SQLite: объявления, история цен, служебные метаданные."""

from __future__ import annotations

import bisect
import json
import re
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median as _median
from typing import Any

import config
import filters

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    source        TEXT NOT NULL,
    external_id   TEXT NOT NULL,
    title         TEXT NOT NULL,
    price         INTEGER,
    currency      TEXT NOT NULL DEFAULT 'VND',
    location      TEXT,
    url           TEXT NOT NULL,
    posted_at     INTEGER,
    first_seen_at INTEGER NOT NULL,
    last_seen_at  INTEGER NOT NULL,
    category      TEXT,
    image         TEXT,
    body          TEXT NOT NULL DEFAULT '',
    seller        TEXT NOT NULL DEFAULT '',
    flags         TEXT NOT NULL DEFAULT '[]',
    UNIQUE (source, external_id)
);

CREATE INDEX IF NOT EXISTS idx_listings_first_seen ON listings (first_seen_at DESC);
CREATE INDEX IF NOT EXISTS idx_listings_price ON listings (price);

CREATE TABLE IF NOT EXISTS price_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER NOT NULL REFERENCES listings (id) ON DELETE CASCADE,
    price      INTEGER NOT NULL,
    old_price  INTEGER,
    at         INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_price_events_listing ON price_events (listing_id, at DESC);

-- Ежедневный снимок медиан: нужен, чтобы видеть тренд цен, а не только «сейчас».
CREATE TABLE IF NOT EXISTS daily_stats (
    day            TEXT NOT NULL,
    model_key      TEXT NOT NULL,
    storage_gb     INTEGER,
    n              INTEGER NOT NULL,
    median         INTEGER NOT NULL,
    p25            INTEGER,
    p75            INTEGER,
    n_private      INTEGER NOT NULL DEFAULT 0,
    median_private INTEGER
);

CREATE INDEX IF NOT EXISTS idx_daily_stats_day ON daily_stats (day, model_key);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS notifications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT,
    kind        TEXT NOT NULL,
    text        TEXT NOT NULL,
    delivered   INTEGER NOT NULL DEFAULT 0,
    sent_at     INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notifications_sent ON notifications (sent_at DESC);

CREATE TABLE IF NOT EXISTS polls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          INTEGER NOT NULL,
    ok          INTEGER NOT NULL,
    fetched     INTEGER NOT NULL DEFAULT 0,
    kept        INTEGER NOT NULL DEFAULT 0,
    new_count   INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error       TEXT
);

CREATE INDEX IF NOT EXISTS idx_polls_at ON polls (at DESC);
"""

# Колонки, добавленные после первого релиза: для старых баз делаем ALTER.
MIGRATIONS = {
    "body": "ALTER TABLE listings ADD COLUMN body TEXT NOT NULL DEFAULT ''",
    "seller": "ALTER TABLE listings ADD COLUMN seller TEXT NOT NULL DEFAULT ''",
    "list_id": "ALTER TABLE listings ADD COLUMN list_id TEXT NOT NULL DEFAULT ''",
    "condition": "ALTER TABLE listings ADD COLUMN condition INTEGER",
    "lock_status": "ALTER TABLE listings ADD COLUMN lock_status INTEGER",
    "is_shop": "ALTER TABLE listings ADD COLUMN is_shop INTEGER NOT NULL DEFAULT 0",
    "shop_name": "ALTER TABLE listings ADD COLUMN shop_name TEXT NOT NULL DEFAULT ''",
    "seller_id": "ALTER TABLE listings ADD COLUMN seller_id TEXT NOT NULL DEFAULT ''",
    "seller_rating": "ALTER TABLE listings ADD COLUMN seller_rating REAL",
    "seller_rating_count": "ALTER TABLE listings ADD COLUMN seller_rating_count INTEGER",
    "seller_sold": "ALTER TABLE listings ADD COLUMN seller_sold INTEGER",
    "latitude": "ALTER TABLE listings ADD COLUMN latitude REAL",
    "longitude": "ALTER TABLE listings ADD COLUMN longitude REAL",
    "images": "ALTER TABLE listings ADD COLUMN images TEXT NOT NULL DEFAULT '[]'",
    "price_valid": "ALTER TABLE listings ADD COLUMN price_valid INTEGER NOT NULL DEFAULT 1",
    "model_key": "ALTER TABLE listings ADD COLUMN model_key TEXT NOT NULL DEFAULT ''",
    "storage_gb": "ALTER TABLE listings ADD COLUMN storage_gb INTEGER",
    "status": "ALTER TABLE listings ADD COLUMN status TEXT NOT NULL DEFAULT 'active'",
    "gone_at": "ALTER TABLE listings ADD COLUMN gone_at INTEGER",
    "last_checked_at": "ALTER TABLE listings ADD COLUMN last_checked_at INTEGER",
}

# Отдельно для истории цен: старая цена нужна, чтобы считать скидку.
PRICE_EVENT_MIGRATIONS = {
    "old_price": "ALTER TABLE price_events ADD COLUMN old_price INTEGER",
}

# Индексы создаём после миграций: колонки появляются только на этом шаге.
INDEXES = """
CREATE INDEX IF NOT EXISTS idx_listings_model ON listings (model_key);
CREATE INDEX IF NOT EXISTS idx_listings_status ON listings (status, last_checked_at);
CREATE INDEX IF NOT EXISTS idx_listings_list_id ON listings (source, list_id);
CREATE INDEX IF NOT EXISTS idx_listings_gone ON listings (gone_at);
"""


def now_ms() -> int:
    return int(time.time() * 1000)


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=5000")
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init_db(db_path: Path | str | None = None) -> None:
    con = connect(db_path)
    try:
        con.executescript(SCHEMA)
        columns = {row["name"] for row in con.execute("PRAGMA table_info(listings)")}
        for name, sql in MIGRATIONS.items():
            if name not in columns:
                con.execute(sql)
        price_columns = {
            row["name"] for row in con.execute("PRAGMA table_info(price_events)")
        }
        for name, sql in PRICE_EVENT_MIGRATIONS.items():
            if name not in price_columns:
                con.execute(sql)
        con.executescript(INDEXES)
        con.commit()
    finally:
        con.close()


# --------------------------------------------------------------------------- meta


def get_meta(con: sqlite3.Connection, key: str) -> str | None:
    row = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(con: sqlite3.Connection, key: str, value: Any) -> None:
    con.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


# ----------------------------------------------------------------------- listings


def _detail_columns(listing: Any) -> dict[str, Any]:
    return {
        "list_id": listing.list_id or "",
        "condition": listing.condition,
        "lock_status": listing.lock_status,
        "is_shop": int(bool(listing.is_shop)),
        "shop_name": listing.shop_name or "",
        "seller_id": listing.seller_id or "",
        "seller_rating": listing.seller_rating,
        "seller_rating_count": listing.seller_rating_count,
        "seller_sold": listing.seller_sold,
        "latitude": listing.latitude,
        "longitude": listing.longitude,
        "images": json.dumps(listing.images or [], ensure_ascii=False),
        "price_valid": int(bool(listing.price_valid)),
        "model_key": listing.model_key or "",
        "storage_gb": listing.storage_gb,
    }


def save_listing(
    con: sqlite3.Connection,
    listing: Any,
    flags: list[str] | None = None,
) -> tuple[str, int | None]:
    """Сохраняет лот.

    Возвращает ('new' | 'price_changed' | 'seen', старая_цена_при_изменении).
    """
    ts = now_ms()
    flags_json = json.dumps(flags or [], ensure_ascii=False)

    row = con.execute(
        "SELECT id, price FROM listings WHERE source = ? AND external_id = ?",
        (listing.source, listing.external_id),
    ).fetchone()

    if row is None:
        values = {
            "source": listing.source,
            "external_id": listing.external_id,
            "title": listing.title,
            "price": listing.price,
            "currency": listing.currency,
            "location": listing.location,
            "url": listing.url,
            "posted_at": listing.posted_at,
            "first_seen_at": ts,
            "last_seen_at": ts,
            "category": listing.category,
            "image": listing.image,
            "body": listing.body or "",
            "seller": listing.seller or "",
            "flags": flags_json,
            **_detail_columns(listing),
            "last_checked_at": ts,
        }
        columns = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        con.execute(
            f"INSERT INTO listings ({columns}) VALUES ({marks})",
            tuple(values.values()),
        )
        return "new", None

    old_price = row["price"]
    detail = _detail_columns(listing)
    con.execute(
        """UPDATE listings SET last_seen_at = ?, flags = ?,
               image = COALESCE(NULLIF(?, ''), image),
               body = COALESCE(NULLIF(?, ''), body),
               seller = COALESCE(NULLIF(?, ''), seller),
               url = COALESCE(NULLIF(?, ''), url),
               list_id = COALESCE(NULLIF(?, ''), list_id),
               condition = COALESCE(?, condition),
               lock_status = COALESCE(?, lock_status),
               is_shop = ?,
               shop_name = COALESCE(NULLIF(?, ''), shop_name),
               seller_id = COALESCE(NULLIF(?, ''), seller_id),
               seller_rating = COALESCE(?, seller_rating),
               seller_rating_count = COALESCE(?, seller_rating_count),
               seller_sold = COALESCE(?, seller_sold),
               latitude = COALESCE(?, latitude),
               longitude = COALESCE(?, longitude),
               images = COALESCE(NULLIF(?, '[]'), images),
               price_valid = ?,
               model_key = COALESCE(NULLIF(?, ''), model_key),
               storage_gb = COALESCE(?, storage_gb),
               status = 'active',
               gone_at = NULL,
               last_checked_at = ?
           WHERE id = ?""",
        (
            ts,
            flags_json,
            listing.image or "",
            listing.body or "",
            listing.seller or "",
            listing.url or "",
            detail["list_id"],
            detail["condition"],
            detail["lock_status"],
            detail["is_shop"],
            detail["shop_name"],
            detail["seller_id"],
            detail["seller_rating"],
            detail["seller_rating_count"],
            detail["seller_sold"],
            detail["latitude"],
            detail["longitude"],
            detail["images"],
            detail["price_valid"],
            detail["model_key"],
            detail["storage_gb"],
            ts,
            row["id"],
        ),
    )

    new_price = listing.price
    if new_price and old_price and new_price != old_price:
        con.execute(
            "UPDATE listings SET price = ? WHERE id = ?", (new_price, row["id"])
        )
        con.execute(
            "INSERT INTO price_events (listing_id, price, old_price, at)"
            " VALUES (?, ?, ?, ?)",
            (row["id"], new_price, old_price, ts),
        )
        return "price_changed", old_price

    return "seen", None


def count_listings(con: sqlite3.Connection | None = None) -> int:
    own = con is None
    con = con or connect()
    try:
        return int(con.execute("SELECT COUNT(*) AS n FROM listings").fetchone()["n"])
    finally:
        if own:
            con.close()


def query_listings(
    limit: int = 200,
    q: str = "",
    since_ms: int = 0,
    source: str = "",
    status: str = "",
    db_path: Path | str | None = None,
) -> list[dict]:
    sql = "SELECT * FROM listings WHERE 1 = 1"
    params: list[Any] = []

    if q:
        sql += " AND (lower(title) LIKE ? OR lower(body) LIKE ?)"
        params.extend([f"%{q.lower()}%", f"%{q.lower()}%"])
    if since_ms:
        sql += " AND first_seen_at >= ?"
        params.append(int(since_ms))
    if source:
        sql += " AND source = ?"
        params.append(source)
    if status:
        sql += " AND status = ?"
        params.append(status)

    # Снятые/проданные показываем по дате снятия: «недавно проданные» —
    # это последние по времени исчезновения, а не по времени публикации.
    if status == "gone":
        sql += " ORDER BY COALESCE(gone_at, first_seen_at) DESC LIMIT ?"
    else:
        sql += " ORDER BY first_seen_at DESC LIMIT ?"
    params.append(max(1, min(int(limit), 1000)))

    con = connect(db_path)
    try:
        rows = con.execute(sql, params).fetchall()
    finally:
        con.close()

    out = []
    for r in rows:
        d = dict(r)
        try:
            d["flags"] = json.loads(d.get("flags") or "[]")
        except json.JSONDecodeError:
            d["flags"] = []
        try:
            d["images"] = json.loads(d.get("images") or "[]")
        except json.JSONDecodeError:
            d["images"] = []
        out.append(d)
    return out


def query_sold_listings(
    days: int = 90,
    limit: int = 300,
    q: str = "",
    db_path: Path | str | None = None,
) -> list[dict]:
    """Проданные лоты за период, свежие сверху (по дате снятия)."""
    since = now_ms() - days * 86_400_000
    sql = (
        "SELECT * FROM listings WHERE status = 'gone'"
        " AND COALESCE(gone_at, first_seen_at) >= ?"
    )
    params: list[Any] = [since]
    if q:
        sql += " AND (lower(title) LIKE ? OR model_key LIKE ?)"
        params.extend([f"%{q.lower()}%", f"%{q.lower()}%"])
    sql += " ORDER BY COALESCE(gone_at, first_seen_at) DESC LIMIT ?"
    params.append(max(1, min(int(limit), 1000)))

    con = connect(db_path)
    try:
        rows = con.execute(sql, params).fetchall()
    finally:
        con.close()

    out = []
    for r in rows:
        d = dict(r)
        try:
            d["flags"] = json.loads(d.get("flags") or "[]")
        except json.JSONDecodeError:
            d["flags"] = []
        try:
            d["images"] = json.loads(d.get("images") or "[]")
        except json.JSONDecodeError:
            d["images"] = []
        if d.get("gone_at") and d.get("posted_at") and d["gone_at"] > d["posted_at"]:
            d["hours_on_market"] = round(
                (d["gone_at"] - d["posted_at"]) / 3_600_000, 1
            )
        else:
            d["hours_on_market"] = None
        out.append(d)
    return out


def sold_overview(days: int = 30, db_path: Path | str | None = None) -> dict:
    """Сводка по проданному для карточек: сколько, как быстро, за сколько."""
    since = now_ms() - days * 86_400_000
    day_ago = now_ms() - 86_400_000
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT price, posted_at, first_seen_at, gone_at"
            " FROM listings WHERE status = 'gone'"
            " AND COALESCE(gone_at, first_seen_at) >= ?",
            (since,),
        ).fetchall()
    finally:
        con.close()

    lifetimes = [
        (r["gone_at"] - r["posted_at"]) / 3_600_000
        for r in rows
        if r["gone_at"] and r["posted_at"] and r["gone_at"] > r["posted_at"]
    ]
    prices = [int(r["price"]) for r in rows if r["price"] and r["price"] > 0]
    return {
        "days": days,
        "total": len(rows),
        "last_24h": sum(
            1
            for r in rows
            if (r["gone_at"] or r["first_seen_at"] or 0) >= day_ago
        ),
        "with_price": len(prices),
        "median_price": int(_median(prices)) if prices else None,
        "median_hours": int(_median(lifetimes)) if lifetimes else None,
        "fast_share": (
            round(100 * sum(1 for h in lifetimes if h <= 24) / len(lifetimes))
            if lifetimes
            else None
        ),
        "n_lifetimes": len(lifetimes),
    }


def price_history(listing_id: int, db_path: Path | str | None = None) -> list[dict]:
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT price, at FROM price_events WHERE listing_id = ? ORDER BY at",
            (listing_id,),
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


# --------------------------------------------------------- наличие и аналитика


def _iso(ms: int | None) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="seconds")


def _percentile(values: list[int], part: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = int(round((len(ordered) - 1) * part))
    return ordered[max(0, min(index, len(ordered) - 1))]


def listings_to_check(
    limit: int = 5,
    recheck_hours: int = 6,
    first_check_min: int = 30,
    db_path: Path | str | None = None,
) -> list[dict]:
    """Лоты, у которых давно не проверяли, живы ли они ещё.

    Приоритет: те, что не проверялись дольше всех. Свежие лоты получают
    первую проверку через first_check_min минут — так время до продажи
    не завышается на полный интервал перепроверки. Возраст лота не ограничен:
    старые активные объявления тоже нужно перепроверять.
    """
    now = now_ms()
    first_due = now - first_check_min * 60_000
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT id, source, external_id, list_id, title, price, url,"
            " location, posted_at, first_seen_at, model_key, storage_gb,"
            " category, body, seller, flags"
            " FROM listings"
            " WHERE status = 'active' AND list_id != ''"
            " AND (last_checked_at IS NULL"
            "      OR last_checked_at <= ?"
            "      OR (last_checked_at = first_seen_at AND first_seen_at <= ?))"
            " ORDER BY COALESCE(last_checked_at, 0) LIMIT ?",
            (
                now - recheck_hours * 3_600_000,
                first_due,
                limit,
            ),
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def mark_gone(con: sqlite3.Connection, listing_id: int, at: int | None = None) -> None:
    at = at or now_ms()
    con.execute(
        "UPDATE listings SET status = 'gone', gone_at = ?, last_checked_at = ?"
        " WHERE id = ?",
        (at, at, listing_id),
    )


def mark_alive(
    con: sqlite3.Connection,
    listing_id: int,
    price: int | None = None,
    at: int | None = None,
) -> int | None:
    """Отмечает проверку. Если цена изменилась — пишет событие и возвращает старую."""
    at = at or now_ms()
    row = con.execute(
        "SELECT price FROM listings WHERE id = ?", (listing_id,)
    ).fetchone()
    old_price = row["price"] if row else None

    con.execute(
        "UPDATE listings SET status = 'active', last_checked_at = ? WHERE id = ?",
        (at, listing_id),
    )
    if price and old_price and price != old_price:
        con.execute("UPDATE listings SET price = ? WHERE id = ?", (price, listing_id))
        con.execute(
            "INSERT INTO price_events (listing_id, price, old_price, at)"
            " VALUES (?, ?, ?, ?)",
            (listing_id, price, old_price, at),
        )
        return old_price
    return None


def count_active_checkable(db_path: Path | str | None = None) -> int:
    """Сколько активных лотов вообще можно проверить через detail API."""
    con = connect(db_path)
    try:
        row = con.execute(
            "SELECT COUNT(*) AS n FROM listings"
            " WHERE status = 'active' AND list_id != ''"
        ).fetchone()
        return int(row["n"])
    finally:
        con.close()


def mark_stale(
    days: int = 30,
    db_path: Path | str | None = None,
) -> int:
    """Помечает «зависшие» лоты, которые давно не появлялись в ленте.

    Касается только записей без list_id: их нельзя проверить через detail API,
    поэтому единственный признак жизни — появление в выдаче. Через 30 дней
    молчания лот перестаёт считаться активным и не портит медианы.
    """
    cutoff = now_ms() - days * 86_400_000
    con = connect(db_path)
    try:
        cur = con.execute(
            "UPDATE listings SET status = 'stale'"
            " WHERE status = 'active' AND list_id = '' AND last_seen_at < ?",
            (cutoff,),
        )
        con.commit()
        return cur.rowcount or 0
    finally:
        con.close()


def listing_exists(
    con: sqlite3.Connection,
    source: str,
    external_id: str,
) -> bool:
    row = con.execute(
        "SELECT 1 FROM listings WHERE source = ? AND external_id = ?",
        (source, external_id),
    ).fetchone()
    return row is not None


def is_recent_duplicate(
    con: sqlite3.Connection,
    listing: Any,
    hours: int = 24,
) -> bool:
    """Похоже ли объявление на перезалив того же товара тем же продавцом.

    Признак: тот же продавец, модель, память и цена в пределах последних
    `hours` часов, но другой external_id. Без продавца не сравниваем — слишком
    легко склеить разные лоты.
    """
    if not listing.model_key or not listing.price:
        return False
    seller_id = (listing.seller_id or "").strip()
    seller = (listing.seller or "").strip()
    if not seller_id and not seller:
        return False

    sql = (
        "SELECT 1 FROM listings"
        " WHERE source = ? AND external_id != ?"
        " AND first_seen_at >= ? AND price = ? AND model_key = ?"
        " AND status != 'stale'"
    )
    params: list[Any] = [
        listing.source,
        listing.external_id,
        now_ms() - hours * 3_600_000,
        listing.price,
        listing.model_key,
    ]
    if listing.storage_gb is not None:
        sql += " AND storage_gb = ?"
        params.append(listing.storage_gb)
    if seller_id:
        sql += " AND (seller_id = ? OR seller = ?)"
        params.extend([seller_id, seller])
    else:
        sql += " AND seller = ?"
        params.append(seller)
    sql += " LIMIT 1"
    return con.execute(sql, params).fetchone() is not None


def _model_rows(
    days: int,
    db_path: Path | str | None,
    status: str | None = "active",
) -> list[sqlite3.Row]:
    since = now_ms() - days * 86_400_000
    where = [
        "model_key != ''",
        "price > 0",
        "price_valid = 1",
        "status != 'stale'",
    ]
    params: list[Any] = []
    if status == "gone":
        # Проданное фильтруем по дате снятия: вещь могла висеть месяц,
        # а продаться сегодня — она должна попасть в отчёт за сегодня.
        where.append("status = 'gone'")
        where.append("COALESCE(gone_at, first_seen_at) >= ?")
        params.append(since)
    elif status:
        where.append("status = ?")
        params.append(status)
        where.append("first_seen_at >= ?")
        params.append(since)
    else:
        where.append("first_seen_at >= ?")
        params.append(since)

    con = connect(db_path)
    try:
        return con.execute(
            "SELECT model_key, storage_gb, price, is_shop, condition, status,"
            " posted_at, first_seen_at, gone_at"
            " FROM listings WHERE " + " AND ".join(where),
            params,
        ).fetchall()
    finally:
        con.close()


def _aggregate(
    items: list[sqlite3.Row],
    model_key: str,
    storage_gb: int | None,
    min_samples: int,
) -> dict | None:
    normal = [r for r in items if r["condition"] != 3]
    if len(normal) < min_samples:
        normal = items  # битых мало — считаем по всем
    if len(normal) < min_samples:
        return None

    prices = [int(r["price"]) for r in normal]
    private = [int(r["price"]) for r in normal if not r["is_shop"]]
    gone_lifetimes = [
        (r["gone_at"] - r["posted_at"]) / 3_600_000
        for r in normal
        if r["status"] == "gone" and r["gone_at"] and r["posted_at"]
        and r["gone_at"] > r["posted_at"]
    ]

    n = len(prices)
    return {
        "model_key": model_key,
        "storage_gb": storage_gb,
        "n": n,
        "confidence": "high" if n >= 5 else "medium" if n >= 3 else "low",
        "median": int(_median(prices)),
        "p25": _percentile(prices, 0.25),
        "p75": _percentile(prices, 0.75),
        "min": min(prices),
        "max": max(prices),
        "n_private": len(private),
        "median_private": int(_median(private)) if len(private) >= 2 else None,
        "n_gone": len(gone_lifetimes),
        "n_fast_24h": sum(1 for h in gone_lifetimes if h <= 24),
        "hours_to_gone": int(_median(gone_lifetimes)) if gone_lifetimes else None,
        "hours_p25": int(_percentile(gone_lifetimes, 0.25)) if gone_lifetimes else None,
        "hours_p75": int(_percentile(gone_lifetimes, 0.75)) if gone_lifetimes else None,
    }


def _model_sort_key(row: dict) -> tuple[str, bool, int]:
    """Порядок для аналитики: варианты одной модели идут подряд и по очереди.

    Сначала модель (естественная сортировка чисел: 9 < 11 < 13, а не
    лексикографическая), внутри модели — объём памяти по возрастанию,
    неизвестный объём — последним.
    """
    natural = " ".join(
        _pad_number(token) for token in (row["model_key"] or "").split()
    )
    return natural, row["storage_gb"] is None, row["storage_gb"] or 0


def _pad_number(token: str) -> str:
    return re.sub(r"\d+", lambda m: m.group(0).zfill(3), token)


def model_stats(
    days: int = 30,
    min_samples: int = 3,
    db_path: Path | str | None = None,
    status: str | None = "active",
) -> list[dict]:
    """Медиана и квартили по модели и объёму памяти.

    Объём памяти важен: iPhone 14 Pro Max 128 ГБ и 256 ГБ — разные рынки.
    Если по конкретному объёму мало данных, он просто не попадает в таблицу;
    для уведомлений есть общая медиана по модели (см. model_medians).

    По умолчанию считаются только активные предложения. `status=None`
    вернёт смешанную выборку, `status="gone"` — проданное (см. sold_stats).
    """
    groups: dict[tuple[str, int | None], list[sqlite3.Row]] = {}
    for row in _model_rows(days, db_path, status=status):
        groups.setdefault((row["model_key"], row["storage_gb"]), []).append(row)

    out: list[dict] = []
    for (key, storage), items in groups.items():
        stats = _aggregate(items, key, storage, min_samples)
        if stats:
            out.append(stats)

    out.sort(key=_model_sort_key)
    return out


_SPECIFIC_MODEL_RE = re.compile(r"\d|\bm[1-4]\b")


def find_deals(
    days: int = 30,
    min_samples: int = 5,
    deal_percent: float = 20,
    min_discount: int = 500_000,
    external_ids: set[str] | None = None,
    db_path: Path | str | None = None,
) -> list[dict]:
    """Аномально дешёвые активные лоты — кандидаты на алерт.

    Правила намеренно строгие, чтобы не слать алерты на мусор:
    - модель конкретная (есть поколение/чип), сравниваем строго с той же
      моделью и тем же объёмом памяти (без подмешивания других объёмов);
    - в выборке минимум `min_samples` нормальных активных объявлений;
    - цена ниже медианы на `deal_percent`% и ниже P25 — то есть дешевле
      не только среднего, но и нижней четверти рынка;
    - абсолютная экономия не меньше `min_discount` ₫;
    - нет флагов lock / битый / рассрочка и признаков дефекта в тексте
      (тело объявления проверяется наравне с заголовком).
    """
    since = now_ms() - days * 86_400_000
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT * FROM listings"
            " WHERE status = 'active' AND price > 0 AND price_valid = 1"
            " AND model_key != '' AND first_seen_at >= ?",
            (since,),
        ).fetchall()
    finally:
        con.close()

    bad_flags = {
        filters.FLAG_LABELS["locked"],
        filters.FLAG_LABELS["parts"],
        filters.FLAG_LABELS["risky"],
    }
    # «Чистый рынок»: в медиану не должны попадать битые, lock/iCloud,
    # запчасти и рассрочка — иначе они сами занижают медиану и дешёвый
    # сломанный лот перестаёт выглядеть аномалией.
    groups: dict[tuple[str, int | None], list[int]] = {}
    clean_rows: list[tuple[dict, list[str]]] = []
    for r in rows:
        if r["condition"] == 3:
            continue
        try:
            flags = json.loads(r["flags"] or "[]")
        except json.JSONDecodeError:
            flags = []
        if any(f in bad_flags for f in flags):
            continue
        if filters.deal_risk(r["title"], r["body"]):
            continue
        d = dict(r)
        d["flags"] = flags
        clean_rows.append((d, flags))
        key = (r["model_key"], r["storage_gb"])
        groups.setdefault(key, []).append(int(r["price"]))
    for prices in groups.values():
        prices.sort()

    out: list[dict] = []
    for d, flags in clean_rows:
        if not _SPECIFIC_MODEL_RE.search(d["model_key"] or ""):
            continue
        if external_ids is not None and d["external_id"] not in external_ids:
            continue
        key = (d["model_key"], d["storage_gb"])
        prices = groups.get(key) or []
        price = int(d["price"])
        # Медиану считаем по «другим» лотам: сам кандидат не должен двигать
        # рынок, с которым его сравниваем (leave-one-out).
        idx = bisect.bisect_left(prices, price)
        if idx >= len(prices) or prices[idx] != price:
            continue
        others = prices[:idx] + prices[idx + 1:]
        if len(others) < min_samples:
            continue
        med = _median(others)
        p25 = _percentile(others, 0.25)
        p75 = _percentile(others, 0.75)
        n = len(others)
        if price >= med or price > p25:
            continue
        diff = med - price
        if diff < min_discount:
            continue
        pct_raw = 100 * (price - med) / med
        if pct_raw > -deal_percent:
            continue

        try:
            d["images"] = json.loads(d.get("images") or "[]")
        except json.JSONDecodeError:
            d["images"] = []
        d["median_price"] = int(med)
        d["p25"] = int(p25)
        d["p75"] = int(p75)
        d["samples"] = n
        d["discount_vnd"] = int(diff)
        d["deal_percent"] = round(pct_raw, 1)
        out.append(d)

    out.sort(key=lambda x: (x["deal_percent"], -x["discount_vnd"]))
    return out


def has_notification(
    con: sqlite3.Connection, external_id: str, kind: str
) -> bool:
    """Было ли уже уведомление этого типа по лоту (защита от повторов)."""
    row = con.execute(
        "SELECT 1 FROM notifications WHERE external_id = ? AND kind = ? LIMIT 1",
        (external_id, kind),
    ).fetchone()
    return row is not None


def sold_stats(
    days: int = 30,
    min_samples: int = 1,
    db_path: Path | str | None = None,
) -> list[dict]:
    """Аналитика проданного: цена снятия, срок жизни и сравнение с рынком.

    Проданное фильтруется по дате снятия, а не по дате публикации: лот мог
    висеть месяц, но уйти сегодня — он относится к сегодняшнему рынку.
    `discount_percent` < 0 значит, что проданное дешевле текущих предложений.
    """
    groups: dict[tuple[str, int | None], list[sqlite3.Row]] = {}
    for row in _model_rows(days, db_path, status="gone"):
        groups.setdefault((row["model_key"], row["storage_gb"]), []).append(row)

    active = {
        (s["model_key"], s["storage_gb"]): s["median"]
        for s in model_stats(days=days, min_samples=1, db_path=db_path)
    }
    active_by_model: dict[str, int] = {}
    for (key, _storage), median in active.items():
        active_by_model.setdefault(key, median)

    out: list[dict] = []
    for (key, storage), items in groups.items():
        stats = _aggregate(items, key, storage, min_samples)
        if not stats:
            continue
        active_median = active.get((key, storage)) or active_by_model.get(key)
        stats["active_median"] = active_median
        stats["discount_percent"] = (
            round(100 * (stats["median"] - active_median) / active_median, 1)
            if active_median
            else None
        )
        stats["fast_share"] = (
            round(100 * stats["n_fast_24h"] / stats["n_gone"])
            if stats["n_gone"]
            else None
        )
        out.append(stats)

    out.sort(key=_model_sort_key)
    return out


def sold_detail(
    model_key: str,
    days: int = 30,
    storage: str | int | None = None,
    seller: str = "all",
    db_path: Path | str | None = None,
) -> dict:
    """Карточка модели в «Проданном»: выбранная память и тип продавца.

    `storage`: None / "all" — все объёмы, "none" — объём не указан,
    число — конкретный объём в ГБ. `seller`: all | private | shop.
    Сводка считается по тем же правилам, что и `sold_stats`, плюс
    фасеты (сколько лотов по каждому объёму и типу продавца) и список
    самих проданных лотов с ценами.
    """
    model_key = (model_key or "").strip().lower()
    if seller not in ("all", "private", "shop"):
        seller = "all"
    raw_storage = "all" if storage is None else str(storage).strip().lower()
    if raw_storage in ("", "all"):
        storage_filter: str | int = "all"
    elif raw_storage in ("none", "null", "unknown"):
        storage_filter = "none"
    else:
        try:
            storage_filter = int(raw_storage)
        except ValueError:
            storage_filter = "all"

    since = now_ms() - days * 86_400_000
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT * FROM listings WHERE status = 'gone'"
            " AND price > 0 AND price_valid = 1 AND model_key = ?"
            " AND COALESCE(gone_at, first_seen_at) >= ?"
            " ORDER BY COALESCE(gone_at, first_seen_at) DESC",
            (model_key, since),
        ).fetchall()
    finally:
        con.close()

    def seller_match(r: sqlite3.Row) -> bool:
        if seller == "all":
            return True
        if seller == "shop":
            return bool(r["is_shop"])
        return not r["is_shop"]

    def storage_match(r: sqlite3.Row) -> bool:
        if storage_filter == "all":
            return True
        if storage_filter == "none":
            return r["storage_gb"] is None
        return r["storage_gb"] == storage_filter

    # Фасеты: объёмы считаем с учётом выбранного продавца, продавцов —
    # с учётом выбранного объёма.
    storage_counts: dict[int | None, int] = {}
    for r in rows:
        if seller_match(r):
            storage_counts[r["storage_gb"]] = storage_counts.get(r["storage_gb"], 0) + 1
    storages = [
        {"storage_gb": gb, "n": n}
        for gb, n in sorted(
            storage_counts.items(),
            key=lambda kv: (kv[0] is None, kv[0] or 0),
        )
    ]
    sellers = {"all": 0, "private": 0, "shop": 0}
    for r in rows:
        if storage_match(r):
            sellers["all"] += 1
            sellers["shop" if r["is_shop"] else "private"] += 1

    selected = [r for r in rows if seller_match(r) and storage_match(r)]

    summary_storage = (
        storage_filter if isinstance(storage_filter, int) else None
    )
    summary = _aggregate(
        [dict(r) for r in selected], model_key, summary_storage, 1
    )
    if summary:
        active = {
            (s["model_key"], s["storage_gb"]): s["median"]
            for s in model_stats(days=days, min_samples=1, db_path=db_path)
        }
        active_by_model: dict[str, int] = {}
        for (key, _storage), median in active.items():
            active_by_model.setdefault(key, median)
        active_median = (
            active.get((model_key, summary_storage))
            if isinstance(summary_storage, int)
            else None
        ) or active_by_model.get(model_key)
        summary["active_median"] = active_median
        summary["discount_percent"] = (
            round(100 * (summary["median"] - active_median) / active_median, 1)
            if active_median
            else None
        )
        summary["fast_share"] = (
            round(100 * summary["n_fast_24h"] / summary["n_gone"])
            if summary["n_gone"]
            else None
        )

    listings: list[dict] = []
    for r in selected:
        d = dict(r)
        try:
            d["flags"] = json.loads(d.get("flags") or "[]")
        except json.JSONDecodeError:
            d["flags"] = []
        try:
            d["images"] = json.loads(d.get("images") or "[]")
        except json.JSONDecodeError:
            d["images"] = []
        if not d.get("image") and d["images"]:
            d["image"] = d["images"][0]
        hours = None
        if d.get("gone_at") and d.get("posted_at") and d["gone_at"] > d["posted_at"]:
            hours = round((d["gone_at"] - d["posted_at"]) / 3_600_000, 1)
        d["hours_on_market"] = hours
        listings.append(
            {
                "id": d["id"],
                "external_id": d["external_id"],
                "title": d["title"],
                "url": d["url"],
                "price": d["price"],
                "location": d["location"],
                "seller": d["seller"],
                "is_shop": d["is_shop"],
                "condition": d["condition"],
                "flags": d["flags"],
                "image": d.get("image") or "",
                "model_key": d["model_key"],
                "storage_gb": d["storage_gb"],
                "posted_at": d["posted_at"],
                "first_seen_at": d["first_seen_at"],
                "gone_at": d["gone_at"],
                "hours_on_market": d["hours_on_market"],
            }
        )

    return {
        "model_key": model_key,
        "days": days,
        "storage": storage_filter,
        "seller": seller,
        "summary": summary,
        "facets": {"storages": storages, "sellers": sellers},
        "listings": listings,
    }


def model_medians(
    days: int = 30,
    min_samples: int = 3,
    db_path: Path | str | None = None,
) -> dict[tuple[str, int | None], int]:
    """Медианы для уведомлений: (модель, объём) и (модель, None) как запасной.

    Ключ с объёмом точнее; если по нему мало данных, используется общая
    медиана по модели — она обычно всё равно полезнее, чем ничего.
    """
    rows = _model_rows(days, db_path)
    by_model: dict[str, list[sqlite3.Row]] = {}
    by_storage: dict[tuple[str, int | None], list[sqlite3.Row]] = {}
    for row in rows:
        by_model.setdefault(row["model_key"], []).append(row)
        by_storage.setdefault((row["model_key"], row["storage_gb"]), []).append(row)

    out: dict[tuple[str, int | None], int] = {}
    for key, items in by_storage.items():
        stats = _aggregate(items, key[0], key[1], min_samples)
        if stats:
            out[key] = stats["median"]
    for key, items in by_model.items():
        stats = _aggregate(items, key, None, min_samples)
        if stats:
            out[(key, None)] = stats["median"]
    return out


def model_median(
    medians: dict[tuple[str, int | None], int],
    model_key: str,
    storage_gb: int | None = None,
) -> int | None:
    """Точная медиана по объёму, иначе общая по модели."""
    if storage_gb is not None:
        exact = medians.get((model_key, storage_gb))
        if exact:
            return exact
    return medians.get((model_key, None))


def snapshot_daily_stats(
    day: str | None = None,
    days_window: int = 30,
    db_path: Path | str | None = None,
) -> int:
    """Сохраняет снимок медиан за сегодня (идемпотентно в пределах дня).

    Снимок хранит 30-дневное скользящее окно на дату: так можно сравнивать
    «медиана неделю назад → медиана сейчас» и видеть тренд цен.
    """
    day = day or datetime.now().strftime("%Y-%m-%d")
    stats = model_stats(days=days_window, min_samples=1, db_path=db_path)
    con = connect(db_path)
    try:
        con.execute("DELETE FROM daily_stats WHERE day = ?", (day,))
        con.executemany(
            "INSERT INTO daily_stats (day, model_key, storage_gb, n, median,"
            " p25, p75, n_private, median_private)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    day,
                    s["model_key"],
                    s["storage_gb"],
                    s["n"],
                    s["median"],
                    s["p25"],
                    s["p75"],
                    s["n_private"],
                    s["median_private"],
                )
                for s in stats
            ],
        )
        con.commit()
        return len(stats)
    finally:
        con.close()


def export_daily(days: int = 365, db_path: Path | str | None = None) -> list[dict]:
    """Все дневные снимки медиан (для CSV/анализа трендов)."""
    since = (date.today() - timedelta(days=days)).isoformat()
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT day, model_key, storage_gb, n, median, p25, p75,"
            " n_private, median_private"
            " FROM daily_stats WHERE day >= ?"
            " ORDER BY day DESC, model_key, COALESCE(storage_gb, 0)",
            (since,),
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def model_trends(
    compare_days: int = 7,
    db_path: Path | str | None = None,
) -> list[dict]:
    """Изменение медиан: последний снимок против снимка `compare_days` назад.

    Пока снимков мало (меньше двух дат), возвращает пустой список.
    """
    con = connect(db_path)
    try:
        latest_row = con.execute("SELECT MAX(day) AS d FROM daily_stats").fetchone()
        latest = latest_row["d"] if latest_row else None
        if not latest:
            return []
        target = (date.fromisoformat(latest) - timedelta(days=compare_days)).isoformat()
        before_row = con.execute(
            "SELECT MAX(day) AS d FROM daily_stats WHERE day <= ?", (target,)
        ).fetchone()
        before = before_row["d"] if before_row else None
        if not before or before == latest:
            return []

        rows = con.execute(
            "SELECT a.model_key, a.storage_gb, a.n, a.median AS median_now,"
            " b.n AS n_before, b.median AS median_before"
            " FROM daily_stats a"
            " JOIN daily_stats b"
            "   ON b.day = ? AND b.model_key = a.model_key"
            "  AND COALESCE(b.storage_gb, -1) = COALESCE(a.storage_gb, -1)"
            " WHERE a.day = ? AND b.median > 0",
            (before, latest),
        ).fetchall()
    finally:
        con.close()

    out: list[dict] = []
    for r in rows:
        d = dict(r)
        d["base_day"] = before
        d["latest_day"] = latest
        d["change_percent"] = round(
            100 * (d["median_now"] - d["median_before"]) / d["median_before"], 1
        )
        out.append(d)
    out.sort(key=lambda x: abs(x["change_percent"]), reverse=True)
    return out


def export_listings(
    days: int = 90,
    db_path: Path | str | None = None,
    status: str = "",
) -> list[dict]:
    """Плоская таблица для CSV/JSON: всё, что собрали, включая время жизни лота.

    `status="gone"` — только проданное, окно считается по дате снятия.
    """
    since = now_ms() - days * 86_400_000
    con = connect(db_path)
    try:
        if status == "gone":
            rows = con.execute(
                "SELECT * FROM listings WHERE status = 'gone'"
                " AND COALESCE(gone_at, first_seen_at) >= ?"
                " ORDER BY COALESCE(gone_at, first_seen_at) DESC",
                (since,),
            ).fetchall()
        elif status:
            rows = con.execute(
                "SELECT * FROM listings WHERE first_seen_at >= ? AND status = ?"
                " ORDER BY first_seen_at DESC",
                (since, status),
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM listings WHERE first_seen_at >= ?"
                " ORDER BY first_seen_at DESC",
                (since,),
            ).fetchall()
    finally:
        con.close()

    out = []
    for row in rows:
        d = dict(row)
        try:
            d["flags"] = ", ".join(json.loads(d.get("flags") or "[]"))
        except json.JSONDecodeError:
            d["flags"] = ""
        try:
            d["images"] = " | ".join(json.loads(d.get("images") or "[]"))
        except json.JSONDecodeError:
            d["images"] = ""
        d["posted_iso"] = _iso(d.get("posted_at"))
        d["first_seen_iso"] = _iso(d.get("first_seen_at"))
        d["last_seen_iso"] = _iso(d.get("last_seen_at"))
        d["gone_iso"] = _iso(d.get("gone_at"))
        if d.get("gone_at") and d.get("posted_at"):
            d["hours_to_gone"] = round(
                (d["gone_at"] - d["posted_at"]) / 3_600_000, 1
            )
        else:
            d["hours_to_gone"] = ""
        out.append(d)
    return out


def export_prices(days: int = 90, db_path: Path | str | None = None) -> list[dict]:
    since = now_ms() - days * 86_400_000
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT p.at, p.old_price, p.price, l.external_id, l.list_id,"
            " l.model_key, l.storage_gb, l.title"
            " FROM price_events p JOIN listings l ON l.id = p.listing_id"
            " WHERE p.at >= ? ORDER BY p.at DESC",
            (since,),
        ).fetchall()
    finally:
        con.close()

    out = []
    for r in rows:
        d = dict(r)
        d["at_iso"] = _iso(r["at"])
        old = d.get("old_price")
        new = d.get("price")
        if old and new and old > 0:
            d["change"] = new - old
            d["change_percent"] = round(100 * (new - old) / old, 1)
        else:
            d["change"] = ""
            d["change_percent"] = ""
        out.append(d)
    return out


def add_notification(
    external_id: str | None,
    kind: str,
    text: str,
    delivered: bool = False,
    db_path: Path | str | None = None,
    con: sqlite3.Connection | None = None,
) -> None:
    own = con is None
    con = con or connect(db_path)
    try:
        con.execute(
            "INSERT INTO notifications (external_id, kind, text, delivered, sent_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (external_id, kind, text, int(delivered), now_ms()),
        )
        if own:
            con.commit()
    finally:
        if own:
            con.close()


def recent_notifications(limit: int = 100, db_path: Path | str | None = None) -> list[dict]:
    con = connect(db_path)
    try:
        rows = con.execute(
            "SELECT * FROM notifications ORDER BY sent_at DESC LIMIT ?",
            (max(1, min(int(limit), 500)),),
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def record_poll(
    con: sqlite3.Connection,
    *,
    ok: bool,
    fetched: int = 0,
    kept: int = 0,
    new: int = 0,
    duration_ms: int = 0,
    error: str | None = None,
) -> None:
    con.execute(
        "INSERT INTO polls (at, ok, fetched, kept, new_count, duration_ms, error)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (now_ms(), int(ok), fetched, kept, new, duration_ms, (error or None)),
    )


def poll_digest(hours: int = 24, db_path: Path | str | None = None) -> dict:
    con = connect(db_path)
    try:
        since = now_ms() - hours * 3600 * 1000
        row = con.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(ok),0) AS ok,"
            " COALESCE(SUM(fetched),0) AS fetched, COALESCE(SUM(kept),0) AS kept,"
            " COALESCE(SUM(new_count),0) AS new"
            " FROM polls WHERE at >= ?",
            (since,),
        ).fetchone()
        last = con.execute(
            "SELECT at, ok FROM polls ORDER BY at DESC LIMIT 1"
        ).fetchone()
        last_ok = con.execute(
            "SELECT at FROM polls WHERE ok = 1 ORDER BY at DESC LIMIT 1"
        ).fetchone()
        first_any = con.execute("SELECT MIN(at) AS at FROM polls").fetchone()
        listed = con.execute(
            "SELECT COUNT(*) AS n FROM listings WHERE first_seen_at >= ?", (since,)
        ).fetchone()["n"]
        db_size = Path(db_path or config.DB_PATH).stat().st_size
    finally:
        con.close()

    # Ожидание считаем от первого опроса, а не от начала 24-часового окна:
    # иначе свежезапущенный сервис выглядит как сутки простоя.
    now = now_ms()
    window_start = since
    if first_any and first_any["at"]:
        window_start = max(since, min(int(first_any["at"]), now))
    span_min = max(1.0, (now - window_start) / 60000)
    polls = int(row["n"])
    # Не показываем больше 100%: ручные запуски не должны выглядеть как перевыполнение.
    expected = max(1, int(round(span_min / config.POLL_INTERVAL_MIN)), polls)
    return {
        "hours": hours,
        "polls": polls,
        "polls_ok": int(row["ok"]),
        "expected": expected,
        "coverage": round(100 * polls / expected, 1),
        "fetched": int(row["fetched"]),
        "kept": int(row["kept"]),
        "notified": int(row["new"]),
        "new_listings": int(listed),
        "last_poll_at": int(last["at"]) if last else None,
        "last_poll_ok": bool(last["ok"]) if last else None,
        "last_ok_at": int(last_ok["at"]) if last_ok else None,
        "db_size_mb": round(db_size / 1024 / 1024, 2),
    }


def stats() -> dict:
    con = connect()
    try:
        total = con.execute("SELECT COUNT(*) AS n FROM listings").fetchone()["n"]
        day_ago = now_ms() - 24 * 3600 * 1000
        fresh = con.execute(
            "SELECT COUNT(*) AS n FROM listings WHERE first_seen_at >= ?", (day_ago,)
        ).fetchone()["n"]
        with_price = con.execute(
            "SELECT COUNT(*) AS n FROM listings WHERE price > 0"
        ).fetchone()["n"]
        last_poll = get_meta(con, "last_poll_at")
        last_error = get_meta(con, "health:last_error")
        polls_24h = con.execute(
            "SELECT COUNT(*) AS n FROM polls WHERE at >= ?", (day_ago,)
        ).fetchone()["n"]
        polls_failed = con.execute(
            "SELECT COUNT(*) AS n FROM polls WHERE at >= ? AND ok = 0", (day_ago,)
        ).fetchone()["n"]
        first_any = con.execute("SELECT MIN(at) AS at FROM polls").fetchone()
        sources = [
            dict(r)
            for r in con.execute(
                "SELECT source, COUNT(*) AS n FROM listings GROUP BY source"
            ).fetchall()
        ]
        gone = con.execute(
            "SELECT COUNT(*) AS n FROM listings WHERE status = 'gone'"
        ).fetchone()["n"]
        shops = con.execute(
            "SELECT COUNT(*) AS n FROM listings WHERE is_shop = 1"
        ).fetchone()["n"]
        models = con.execute(
            "SELECT COUNT(DISTINCT model_key) AS n FROM listings WHERE model_key != ''"
        ).fetchone()["n"]
    finally:
        con.close()

    # Ожидание — от первого опроса, чтобы свежий запуск не показывал «2%».
    now = now_ms()
    window_start = day_ago
    if first_any and first_any["at"]:
        window_start = max(day_ago, min(int(first_any["at"]), now))
    span_min = max(1.0, (now - window_start) / 60000)
    expected = max(
        1, int(round(span_min / config.POLL_INTERVAL_MIN)), int(polls_24h)
    )

    return {
        "total": total,
        "last_24h": fresh,
        "with_price": with_price,
        "last_poll_at": int(last_poll) if last_poll else None,
        "last_error": last_error,
        "polls_24h": int(polls_24h),
        "polls_failed_24h": int(polls_failed),
        "expected_24h": expected,
        "sources": sources,
        "gone": int(gone),
        "shops": int(shops),
        "models": int(models),
        "deals": _count_deals(),
        "deal_percent": config.DEAL_PERCENT,
        "deal_min_samples": config.DEAL_MIN_SAMPLES,
    }


def _count_deals() -> int:
    try:
        return len(
            find_deals(
                days=config.MEDIAN_WINDOW_DAYS,
                min_samples=config.DEAL_MIN_SAMPLES,
                deal_percent=config.DEAL_PERCENT,
                min_discount=config.DEAL_MIN_DISCOUNT_VND,
            )
        )
    except Exception:  # noqa: BLE001 — статистика не должна падать из-за алертов
        return 0
