"""Уведомления: Telegram, системные macOS и локальная лента.

Telegram — основной канал, но он не обязателен: пока бот не настроен,
работают системные уведомления macOS и лента в дашборде (/feed).
"""

from __future__ import annotations

import html
import logging
import re
import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

import config
import db

log = logging.getLogger(__name__)

API = "https://api.telegram.org/bot{token}/{method}"
BODY_LIMIT = 260


def telegram_enabled() -> bool:
    return bool(
        config.TG_ENABLED
        and config.TG_BOT_TOKEN
        and config.TG_CHAT_ID
        and not config.DRY_RUN
    )


def _fmt_price(price: int | None) -> str:
    if not price:
        return "цена не указана"
    return f"{price:,}".replace(",", ".") + " ₫"


def _clean(text: str, limit: int = BODY_LIMIT) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def _market_note(listing) -> str:
    median = getattr(listing, "median_price", None)
    deal = getattr(listing, "deal_percent", None)
    if not median or deal is None:
        return ""
    if deal <= -config.DEAL_PERCENT:
        head = f"🔥 ниже медианы на {abs(deal):.0f}%"
    elif deal < 0:
        head = f"📉 на {abs(deal):.0f}% ниже медианы"
    else:
        head = f"📈 на {deal:.0f}% выше медианы"
    return f"{head} (медиана {_fmt_price(median)})"


def _ago(posted_at_ms: int | None) -> str:
    if not posted_at_ms:
        return ""
    tz = ZoneInfo(config.TIMEZONE)
    dt = datetime.fromtimestamp(posted_at_ms / 1000, tz)
    now = datetime.now(tz)
    mins = int((now - dt).total_seconds() // 60)
    if mins < 1:
        return "только что"
    if mins < 60:
        return f"{mins} мин назад"
    hours = mins // 60
    if hours < 24:
        return f"{hours} ч назад"
    return f"{hours // 24} дн назад"


# --------------------------------------------------------------------- формат


def format_listing(
    listing,
    status: str = "new",
    flags: list[str] | None = None,
    old_price: int | None = None,
) -> str:
    """HTML-версия для Telegram."""
    title = html.escape(_clean(listing.title, 120), quote=False)

    if status == "price_changed":
        badge = "📉 <b>Цена изменилась</b>"
        if old_price:
            price = f"<s>{_fmt_price(old_price)}</s> → <b>{_fmt_price(listing.price)}</b>"
        else:
            price = f"<b>{_fmt_price(listing.price)}</b>"
    else:
        badge = "🆕"
        price = f"<b>{_fmt_price(listing.price)}</b>"

    lines = [f"{badge} <b>{title}</b>", "", f"💰 {price}"]

    market = _market_note(listing)
    if market:
        lines.append(html.escape(market, quote=False))

    meta = " · ".join(
        x for x in (listing.location, _ago(listing.posted_at), listing.category) if x
    )
    if meta:
        lines.append(f"📍 {html.escape(meta, quote=False)}")

    if getattr(listing, "body", ""):
        lines += ["", html.escape(_clean(listing.body), quote=False)]

    if flags:
        lines += ["", " ".join(html.escape(f, quote=False) for f in flags)]

    if getattr(listing, "seller", ""):
        lines.append(f"👤 {html.escape(listing.seller, quote=False)}")

    lines += ["", f'<a href="{listing.url}">Открыть объявление</a>']
    return "\n".join(lines)


def format_plain(
    listing,
    status: str = "new",
    flags: list[str] | None = None,
    old_price: int | None = None,
) -> str:
    """Текст для ленты и системных уведомлений."""
    head = "📉 Цена изменилась" if status == "price_changed" else "🆕 Новое объявление"

    if status == "price_changed" and old_price:
        price = f"{_fmt_price(old_price)} → {_fmt_price(listing.price)}"
    else:
        price = _fmt_price(listing.price)

    lines = [head, _clean(listing.title, 120), price]
    market = _market_note(listing)
    if market:
        lines.append(market)
    meta = " · ".join(x for x in (listing.location, _ago(listing.posted_at)) if x)
    if meta:
        lines.append(meta)
    if getattr(listing, "body", ""):
        lines.append(_clean(listing.body, 200))
    if flags:
        lines.append(" ".join(flags))
    lines.append(listing.url)
    return "\n".join(lines)


# ------------------------------------------------------------------- каналы


def send_message(text: str, *, disable_preview: bool = False) -> bool:
    if not telegram_enabled():
        log.info("Telegram отключён или не настроен — сообщение не отправлено")
        log.debug("Текст сообщения:\n%s", text)
        return False

    url = API.format(token=config.TG_BOT_TOKEN, method="sendMessage")
    payload = {
        "chat_id": config.TG_CHAT_ID,
        "text": text[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_preview,
    }

    for attempt in range(3):
        try:
            resp = requests.post(url, json=payload, timeout=15)
        except requests.RequestException as exc:
            log.warning("Telegram: сетевая ошибка (%s), попытка %d", exc, attempt + 1)
            time.sleep(2 * (attempt + 1))
            continue

        if resp.status_code == 200:
            return True

        if resp.status_code == 429:
            retry_after = 3
            try:
                retry_after = int(resp.json()["parameters"]["retry_after"])
            except Exception:
                pass
            log.warning("Telegram: rate limit, жду %d сек", retry_after)
            time.sleep(retry_after)
            continue

        log.error("Telegram: HTTP %s — %s", resp.status_code, resp.text[:300])
        return False

    return False


def _applescript_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _display(title: str, subtitle: str, body: str) -> bool:
    """Системное уведомление macOS. Тихо ничего не делает на других ОС."""
    if not config.LOCAL_NOTIFY or sys.platform != "darwin":
        return False

    script = (
        f"display notification {_applescript_quote(body)} "
        f"with title {_applescript_quote(title)} "
        f"subtitle {_applescript_quote(subtitle)} "
        'sound name "Glass"'
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", script], capture_output=True, timeout=5
        )
        if result.returncode != 0:
            log.debug("osascript: %s", result.stderr.decode(errors="ignore")[:200])
            return False
        return True
    except Exception:  # noqa: BLE001
        log.debug("системное уведомление не отправлено", exc_info=True)
        return False


def send_local(
    listing,
    status: str = "new",
    flags: list[str] | None = None,
    old_price: int | None = None,
) -> bool:
    """Системное уведомление macOS — работает без Telegram."""
    badge = "📉 " if status == "price_changed" else "🆕 "
    title = badge + _clean(listing.title, 90)

    if status == "price_changed" and old_price:
        subtitle = f"{_fmt_price(old_price)} → {_fmt_price(listing.price)}"
    else:
        subtitle = _fmt_price(listing.price)

    body = " · ".join(
        x for x in (listing.location, _ago(listing.posted_at), *(flags or [])) if x
    )
    return _display(title, subtitle, body)


def send_listing(
    listing,
    status: str = "new",
    flags: list[str] | None = None,
    old_price: int | None = None,
    con=None,
) -> bool:
    """Отправляет во все доступные каналы и пишет в ленту.

    con — соединение вызывающего, чтобы не открывать второе на запись.
    """
    delivered = send_message(format_listing(listing, status, flags, old_price))
    local = send_local(listing, status, flags, old_price)

    try:
        db.add_notification(
            external_id=listing.external_id,
            kind=status,
            text=format_plain(listing, status, flags, old_price),
            delivered=delivered,
            con=con,
        )
    except Exception:  # noqa: BLE001 — лента не должна ломать опрос
        log.exception("не удалось записать уведомление в ленту")

    return delivered or local


def format_deal(deal: dict, old_price: int | None = None) -> str:
    """HTML-версия алерта об аномально дешёвом лоте."""
    title = html.escape(_clean(deal.get("title", ""), 120), quote=False)
    price = _fmt_price(deal.get("price"))
    if old_price:
        head = "🔥🔥 <b>Цена упала — аномально дешево</b>"
        price_line = (
            f"<s>{_fmt_price(old_price)}</s> → <b>{price}</b>"
        )
    else:
        head = "🔥🔥 <b>Аномально дешево</b>"
        price_line = f"<b>{price}</b>"
    note = _market_note_from_deal(deal)

    lines = [
        head,
        f"<b>{title}</b>",
        "",
        f"💰 {price_line}",
        f"📉 {html.escape(note, quote=False)}",
        f"💸 Экономия ~{_fmt_price(deal.get('discount_vnd'))} против медианы",
        f"📊 Вилка рынка P25–P75: {_fmt_price(deal.get('p25'))} – {_fmt_price(deal.get('p75'))}",
    ]
    meta = " · ".join(
        x
        for x in (
            deal.get("location"),
            _ago(deal.get("posted_at")),
            deal.get("category"),
            f"{deal.get('model_key', '')} {deal.get('storage_gb') or ''}".strip(),
        )
        if x
    )
    if meta:
        lines += ["", f"📍 {html.escape(meta, quote=False)}"]
    if deal.get("body"):
        lines += ["", html.escape(_clean(deal["body"]), quote=False)]
    flags = deal.get("flags") or []
    if flags:
        lines += ["", " ".join(html.escape(f, quote=False) for f in flags)]
    if deal.get("seller"):
        lines.append(f"👤 {html.escape(deal['seller'], quote=False)}")
    lines += ["", f'<a href="{deal.get("url", "")}">Открыть объявление</a>']
    return "\n".join(lines)


def format_deal_plain(deal: dict, old_price: int | None = None) -> str:
    """Текст алерта для ленты и системных уведомлений."""
    head = (
        "🔥🔥 Цена упала — аномально дешево"
        if old_price
        else "🔥🔥 Аномально дешево"
    )
    price = _fmt_price(deal.get("price"))
    if old_price:
        price = f"{_fmt_price(old_price)} → {price}"
    lines = [
        head,
        _clean(deal.get("title", ""), 120),
        f"{price} · {_market_note_from_deal(deal)}",
        f"Экономия ~{_fmt_price(deal.get('discount_vnd'))} против медианы",
    ]
    meta = " · ".join(
        x for x in (deal.get("location"), _ago(deal.get("posted_at"))) if x
    )
    if meta:
        lines.append(meta)
    if deal.get("body"):
        lines.append(_clean(deal["body"], 200))
    flags = deal.get("flags") or []
    if flags:
        lines.append(" ".join(flags))
    if deal.get("seller"):
        lines.append(deal["seller"])
    lines.append(deal.get("url", ""))
    return "\n".join(lines)


def _market_note_from_deal(deal: dict) -> str:
    pct = abs(float(deal.get("deal_percent") or 0))
    return (
        f"ниже медианы на {pct:.0f}% "
        f"({_fmt_price(deal.get('median_price'))}, {deal.get('samples', 0)} лотов)"
    )


def send_deal(
    deal: dict,
    old_price: int | None = None,
    con=None,
) -> bool:
    """Алерт об аномально дешёвом лоте: Telegram, macOS, лента (kind=deal)."""
    delivered = send_message(format_deal(deal, old_price))
    local = False
    if config.LOCAL_NOTIFY and sys.platform == "darwin":
        pct = abs(float(deal.get("deal_percent") or 0))
        subtitle = (
            f"{_fmt_price(deal.get('price'))} · −{pct:.0f}% к медиане"
            f" · {deal.get('samples', 0)} лотов"
        )
        body = " · ".join(
            x
            for x in (
                deal.get("location"),
                _ago(deal.get("posted_at")),
                f"экономия ~{_fmt_price(deal.get('discount_vnd'))}",
            )
            if x
        )
        local = _display(
            "🔥 Выгодно: " + _clean(deal.get("title", ""), 80),
            subtitle,
            body,
        )
    try:
        db.add_notification(
            external_id=deal.get("external_id"),
            kind="deal",
            text=format_deal_plain(deal, old_price),
            delivered=delivered,
            con=con,
        )
    except Exception:  # noqa: BLE001 — лента не должна ломать опрос
        log.exception("не удалось записать алерт в ленту")
    return delivered or local


def send_alert(text: str, con=None) -> bool:
    log.warning("ALERT: %s", text)
    delivered = send_message(
        f"⚠️ <b>Монитор</b>\n{html.escape(text, quote=False)}", disable_preview=True
    )
    try:
        db.add_notification(
            external_id=None, kind="alert", text=f"⚠️ {text}", delivered=delivered, con=con
        )
    except Exception:  # noqa: BLE001
        pass
    return delivered


# ------------------------------------------------- догон после сна / простоя


def _fmt_gap(minutes: float) -> str:
    minutes = int(minutes or 0)
    if minutes < 60:
        return f"{minutes} мин"
    hours, rest = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} ч {rest} мин" if rest else f"{hours} ч"
    days, hours = divmod(hours, 24)
    return f"{days} дн {hours} ч" if hours else f"{days} дн"


def _catchup_pick(items, limit: int):
    """Новые лоты подешевле — их интереснее открыть первыми."""
    fresh = [x for x in items if x[1] == "new"]
    fresh.sort(key=lambda x: (x[0].price is None, x[0].price or 0))
    return fresh[:limit]


def format_catchup(
    items,
    gap_minutes: float,
    fetched: int = 0,
    limit: int = 8,
) -> str:
    """HTML-сводка за период простоя."""
    fresh = [x for x in items if x[1] == "new"]
    changed = [x for x in items if x[1] == "price_changed"]

    lines = [
        "📥 <b>Пока монитор не работал</b>",
        f"Простой: {_fmt_gap(gap_minutes)} · просмотрено {fetched}",
        f"Новых: <b>{len(fresh)}</b> · цена изменилась: {len(changed)}",
    ]

    pick = _catchup_pick(items, limit)
    if pick:
        lines += ["", "<b>Самые дешёвые:</b>"]
        for listing, *_rest in pick:
            title = html.escape(_clean(listing.title, 70), quote=False)
            lines.append(
                f'• <a href="{listing.url}">{title}</a> — {_fmt_price(listing.price)}'
            )
        rest = len(fresh) - len(pick)
        if rest > 0:
            lines.append(f"ещё {rest} — в дашборде")

    return "\n".join(lines)


def format_catchup_plain(
    items,
    gap_minutes: float,
    fetched: int = 0,
    limit: int = 8,
) -> str:
    fresh = [x for x in items if x[1] == "new"]
    changed = [x for x in items if x[1] == "price_changed"]

    lines = [
        f"📥 Пока монитор не работал ({_fmt_gap(gap_minutes)})",
        f"Новых: {len(fresh)} · цена изменилась: {len(changed)} · просмотрено {fetched}",
    ]
    for listing, *_rest in _catchup_pick(items, limit):
        lines.append(f"• {_clean(listing.title, 70)} — {_fmt_price(listing.price)}")
        lines.append(listing.url)
    rest = len(fresh) - len(_catchup_pick(items, limit))
    if rest > 0:
        lines.append(f"ещё {rest} — в дашборде")
    return "\n".join(lines)


def send_catchup(
    items,
    gap_minutes: float,
    fetched: int = 0,
    con=None,
) -> int:
    """Одна сводка вместо пачки сообщений. Возвращает число учтённых лотов."""
    fresh = sum(1 for x in items if x[1] == "new")
    changed = sum(1 for x in items if x[1] == "price_changed")

    delivered = send_message(
        format_catchup(items, gap_minutes, fetched), disable_preview=True
    )
    local = _display(
        "📥 Пока монитор не работал",
        _fmt_gap(gap_minutes),
        f"Новых: {fresh} · цена изменилась: {changed}",
    )
    try:
        db.add_notification(
            external_id=None,
            kind="catchup",
            text=format_catchup_plain(items, gap_minutes, fetched),
            delivered=delivered,
            con=con,
        )
    except Exception:  # noqa: BLE001
        log.exception("не удалось записать сводку в ленту")

    return len(items) if (delivered or local) else 0
