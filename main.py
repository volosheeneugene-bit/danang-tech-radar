"""Точка входа: опрос площадок, дедупликация, уведомления, дашборд.

Примеры:
    python main.py --init        # первый запуск: наполнить базу без спама
    python main.py --once        # один проход
    python main.py --serve       # цикл опроса + дашборд
    python main.py               # только цикл опроса
    python main.py --digest      # суточная сводка в Telegram
    python main.py --test-tg     # проверить Telegram
"""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import random
import signal
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

import config
import db
import filters
from notifier import send_alert, send_catchup, send_deal, send_listing, send_message
from sources.base import Listing
from sources.chotot import fetch_detail, fetch_listings

log = logging.getLogger("monitor")

MAX_SILENT_FAILURES = 3
MAX_EMPTY_RUNS = 3

# Статусы detail API, которые означают «лот больше не продаётся».
GONE_STATUSES = {
    "sold",
    "expired",
    "removed",
    "deleted",
    "hidden",
    "closed",
    "rejected",
    "inactive",
}

_LOCK_HANDLE = None


def _deal_params() -> dict:
    return {
        "days": config.MEDIAN_WINDOW_DAYS,
        "min_samples": config.DEAL_MIN_SAMPLES,
        "deal_percent": config.DEAL_PERCENT,
        "min_discount": config.DEAL_MIN_DISCOUNT_VND,
    }


def _maybe_send_deal(deal: dict, old_price: int | None = None, con=None) -> bool:
    """Отправляет алерт об аномально дешёвом лоте и пишет его в ленту."""
    if not deal or not config.DEAL_ALERTS:
        return False
    if db.has_notification(con, deal["external_id"], "deal"):
        return False
    return send_deal(deal, old_price=old_price, con=con)


def setup_logging() -> None:
    fmt = logging.Formatter(
        "%(asctime)s  %(levelname)-7s %(message)s", datefmt="%H:%M:%S"
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    root.addHandler(stream)

    # Свой файл с ротацией: launchd-редирект растёт без предела.
    try:
        from logging.handlers import RotatingFileHandler

        log_path = Path(config.DB_PATH).parent / "monitor.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    except OSError:
        pass

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def acquire_single_instance() -> None:
    """Не даёт запустить второй экземпляр: два процесса = гонка и дубли."""
    global _LOCK_HANDLE
    lock_path = Path(config.DB_PATH).parent / "monitor.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit(
            "Уже запущен другой экземпляр монитора.\n"
            "Останови его (или сними автозапуск), потом пробуй снова."
        )
    handle.write(str(os.getpid()))
    handle.flush()
    _LOCK_HANDLE = handle


def port_is_free(host: str, port: int) -> bool:
    """Свободен ли порт для запуска сервера.

    Важно: bind с SO_REUSEADDR, как у uvicorn. Иначе сокеты в TIME_WAIT
    после обычного curl-запроса дают ложное «занято».
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("" if host == "0.0.0.0" else host, port))
        except OSError:
            return False
    return True


def _int_meta(con, key: str) -> int:
    try:
        return int(db.get_meta(con, key) or 0)
    except (TypeError, ValueError):
        return 0


def _record_error(con, exc: Exception) -> None:
    failures = _int_meta(con, "health:failures") + 1
    db.set_meta(con, "health:failures", failures)
    db.set_meta(con, "health:last_error", f"{datetime.now():%Y-%m-%d %H:%M} — {exc}")
    con.commit()
    if failures == MAX_SILENT_FAILURES:
        send_alert(
            f"{failures} опроса подряд с ошибкой.\nПоследняя: {exc}\n"
            "Проверь сеть и доступность Chợ Tốt.",
            con=con,
        )


def _record_success(con, count: int) -> None:
    failures = _int_meta(con, "health:failures")
    db.set_meta(con, "health:failures", 0)
    if failures >= MAX_SILENT_FAILURES:
        send_alert(f"Сбор восстановился после {failures} неудачных опросов.", con=con)

    if count:
        db.set_meta(con, "health:empty_runs", 0)
        return

    empties = _int_meta(con, "health:empty_runs") + 1
    db.set_meta(con, "health:empty_runs", empties)
    if empties == MAX_EMPTY_RUNS:
        send_alert(
            f"{empties} опроса подряд вернули 0 объявлений. "
            "Возможно, изменился API или неверны CHOTOT_REGION / CHOTOT_CG.",
            con=con,
        )


def is_baseline(con, args) -> bool:
    if args.init:
        return True
    return db.count_listings(con) == 0


def _heartbeat(failed: bool = False) -> None:
    """Пинг внешнего watchdog (healthchecks.io и подобные).

    Если URL не задан — тихо ничего не делает. Ошибка пинга не должна
    влиять на сбор данных.
    """
    if not config.HEARTBEAT_URL:
        return
    url = config.HEARTBEAT_URL.rstrip("/") + ("/fail" if failed else "")
    try:
        requests.get(url, timeout=5)
    except Exception:  # noqa: BLE001
        log.debug("heartbeat не отправлен", exc_info=True)


def _maybe_maintenance(con) -> None:
    """Раз в сутки: пометить зависшие лоты и сохранить снимок медиан."""
    today = datetime.now().strftime("%Y-%m-%d")

    # Функции ниже открывают собственные соединения и пишут в базу.
    # Коммитим накопленное, иначе их ждёт «database is locked».
    con.commit()

    if db.get_meta(con, "maintenance:stale_day") != today:
        stale = db.mark_stale(config.STALE_AFTER_DAYS)
        db.set_meta(con, "maintenance:stale_day", today)
        if stale:
            log.info("помечено зависшими (нет в ленте): %d", stale)
        con.commit()

    if db.get_meta(con, "daily:snapshot_day") != today:
        count = db.snapshot_daily_stats(
            day=today, days_window=config.MEDIAN_WINDOW_DAYS
        )
        db.set_meta(con, "daily:snapshot_day", today)
        con.commit()
        log.info("снимок медиан за %s: %d групп", today, count)


def check_availability(con) -> tuple[int, int]:
    """Проверяет пачку сохранённых лотов: живы ли и не изменилась ли цена.

    Возвращает (живых, снятых). Сетевую ошибку не считаем «снятым»:
    проверка просто повторится позже.
    """
    if not config.AVAILABILITY_CHECK or config.AVAILABILITY_BATCH <= 0:
        return 0, 0

    # Пачка подстраивается под размер базы: при 1000 активных лотов пяти
    # проверок за проход уже не хватит, и очередь будет расти.
    polls_per_hour = max(1, 60 // max(1, config.POLL_INTERVAL_MIN))
    per_poll = config.AVAILABILITY_RECHECK_HOURS * polls_per_hour
    active = db.count_active_checkable()
    needed = (active + per_poll - 1) // per_poll
    limit = min(
        max(config.AVAILABILITY_BATCH, needed),
        config.AVAILABILITY_MAX_BATCH,
    )

    rows = db.listings_to_check(
        limit=limit,
        recheck_hours=config.AVAILABILITY_RECHECK_HOURS,
        first_check_min=config.AVAILABILITY_FIRST_MIN,
    )
    alive = gone = 0

    for row in rows:
        try:
            detail = fetch_detail(row["list_id"], attempts=1)
        except Exception as exc:  # noqa: BLE001
            log.warning("проверка %s не удалась: %s", row["external_id"], exc)
            break  # сеть легла — не долбим остаток пачки

        if detail is None:
            db.mark_gone(con, row["id"])
            gone += 1
            log.info("снято/продано: %s %s", row["external_id"], (row["title"] or "")[:60])
            continue

        # 404 — не единственный признак: площадка может отдавать 200
        # с пометкой sold/expired/hidden.
        status = str(detail.get("status") or "").strip().lower()
        if status in GONE_STATUSES:
            db.mark_gone(con, row["id"])
            gone += 1
            log.info(
                "снято/продано (%s): %s %s",
                status,
                row["external_id"],
                (row["title"] or "")[:60],
            )
            continue
        if status and status != "active":
            log.info(
                "неизвестный статус %s у %s — считаю живым",
                status,
                row["external_id"],
            )

        price = detail.get("price")
        try:
            price = int(price) if price not in (None, "") else None
        except (TypeError, ValueError):
            price = None

        old_price = db.mark_alive(con, row["id"], price=price)
        alive += 1
        # find_deals ниже читает базу отдельным соединением — фиксируем
        # новую цену (и предыдущие снятия пачки) заранее.
        con.commit()

        if old_price and price:
            try:
                flags = json.loads(con.execute(
                    "SELECT flags FROM listings WHERE id = ?", (row["id"],)
                ).fetchone()["flags"] or "[]")
            except Exception:  # noqa: BLE001
                flags = []
            listing = Listing(
                source=row["source"],
                external_id=row["external_id"],
                title=row["title"],
                price=price,
                url=row["url"],
                location=row["location"] or "",
                posted_at=row["posted_at"] or 0,
                category=row["category"] or "",
                body=row["body"] or "",
                seller=row["seller"] or "",
                list_id=row["list_id"],
                model_key=row["model_key"] or "",
                storage_gb=row["storage_gb"],
            )
            if listing.model_key:
                medians = db.model_medians(
                    days=config.MEDIAN_WINDOW_DAYS,
                    min_samples=config.MEDIAN_MIN_SAMPLES,
                )
                median = db.model_median(
                    medians, listing.model_key, listing.storage_gb
                )
                if median:
                    listing.median_price = median
                    listing.deal_percent = round(
                        100 * (price - median) / median, 1
                    )
            verdict = None
            if config.DEAL_ALERTS and not db.has_notification(
                con, listing.external_id, "deal"
            ):
                found = db.find_deals(
                    external_ids={listing.external_id}, **_deal_params()
                )
                verdict = found[0] if found else None
                if verdict:
                    log.info(
                        "выгодный лот (цена изменилась): %s %s (%s%%)",
                        listing.external_id,
                        (listing.title or "")[:60],
                        verdict["deal_percent"],
                    )
            if verdict:
                send_deal(verdict, old_price=old_price, con=con)
            else:
                send_listing(listing, "price_changed", flags, old_price, con=con)
            log.info(
                "цена без фида: %s %s → %s",
                row["external_id"], old_price, price,
            )

        time.sleep(0.3)

    con.commit()
    if alive or gone:
        log.info("проверка лотов: живых %d, снятых %d", alive, gone)
    return alive, gone


def poll_once(args) -> int:
    """Один проход. Возвращает число отправленных уведомлений."""
    con = db.connect(config.DB_PATH)
    started = time.monotonic()
    ok = False
    fetched = kept = sent = 0
    error: str | None = None

    try:
        try:
            check_availability(con)
        except Exception:  # noqa: BLE001 — проверка не должна ломать сбор
            log.exception("проверка наличия не удалась")

        prev_poll = _int_meta(con, "last_poll_at")
        prev_max = _int_meta(con, "chotot:max_posted_at")
        gap_min = (db.now_ms() - prev_poll) / 60000 if prev_poll else 0
        catchup = bool(
            prev_max and prev_poll and gap_min > config.POLL_INTERVAL_MIN * 2
        )
        pages = config.CATCHUP_MAX_PAGES if catchup else config.CHOTOT_PAGES

        try:
            if catchup:
                log.info(
                    "догон после простоя %.0f мин: листаю до %d страниц", gap_min, pages
                )
            listings = fetch_listings(
                pages=pages,
                # запас 15 минут: объявления иногда появляются с более старым list_time
                stop_before_ms=(prev_max - 15 * 60 * 1000) if catchup else None,
            )
        except Exception as exc:
            error = str(exc)[:300]
            _record_error(con, exc)
            raise

        fetched = len(listings)
        _record_success(con, fetched)
        log.info("получено объявлений: %d", fetched)

        baseline = is_baseline(con, args)
        if baseline:
            log.info("базовая линия: сохраняю найденное без уведомлений")

        stamps = [x.posted_at for x in listings if x.posted_at]
        newest = max(stamps) if stamps else 0
        oldest = min(stamps) if stamps else 0

        if prev_max and oldest and oldest > int(prev_max) + 5 * 60 * 1000:
            send_alert(
                "Возможен пропуск объявлений: выдача начинается позже прошлого опроса. "
                f"Увеличь CHOTOT_PAGES (сейчас {config.CHOTOT_PAGES}) или уменьши интервал.",
                con=con,
            )

        if catchup and prev_max and oldest and oldest > int(prev_max) + 60_000:
            log.warning(
                "догон не дошёл до уже виденного: простой %.0f мин, старейшее %.0f мин назад",
                gap_min,
                (db.now_ms() - oldest) / 60000,
            )

        new_items: list[tuple] = []
        # Медианы считаем до сохранения пачки: иначе новые лоты сдвигают рынок,
        # с которым их же и сравниваем. Для маленьких выборок сравнение отключено.
        medians = db.model_medians(
            days=config.MEDIAN_WINDOW_DAYS,
            min_samples=config.MEDIAN_MIN_SAMPLES,
        )
        for listing in sorted(listings, key=lambda x: x.posted_at):
            if config.EXCLUDE_SHOPS and listing.is_shop:
                continue
            keep, flags = filters.classify(listing.title, listing.category, listing.price)
            if not keep:
                continue
            # Структурные флаги точнее текстовых; дубликаты убираем.
            flags = list(dict.fromkeys([*flags, *filters.structured_flags(listing)]))
            kept += 1
            median = (
                db.model_median(medians, listing.model_key, listing.storage_gb)
                if listing.model_key
                else None
            )
            if median:
                listing.median_price = median
                if listing.price:
                    listing.deal_percent = round(
                        100 * (listing.price - median) / median, 1
                    )
            # Перезалив: тот же продавец, модель, память и цена в пределах суток.
            # Сохраняем, но не уведомляем — иначе один товар приходит дважды.
            duplicate = (
                not db.listing_exists(con, listing.source, listing.external_id)
                and db.is_recent_duplicate(con, listing)
            )
            status, old_price = db.save_listing(con, listing, flags)
            if duplicate:
                log.info(
                    "повтор (перезалив), без уведомления: %s %s",
                    listing.external_id,
                    (listing.title or "")[:60],
                )
            if status == "seen" or baseline or duplicate:
                continue
            new_items.append((listing, status, old_price, flags))

        # Алерты об аномально дешёвых лотах: считаем строго по базе уже после
        # сохранения пачки, чтобы проверка дефектов и флагов была по полным данным.
        # find_deals открывает своё соединение и не видит незафиксированных
        # строк — коммитим только что сохранённые лоты до расчёта.
        con.commit()
        deal_map: dict[str, dict] = {}
        if config.DEAL_ALERTS and new_items:
            ids = {listing.external_id for listing, *_ in new_items}
            for deal in db.find_deals(external_ids=ids, **_deal_params()):
                if not db.has_notification(con, deal["external_id"], "deal"):
                    deal_map[deal["external_id"]] = deal

        deals_sent = 0
        batched = catchup and len(new_items) >= config.CATCHUP_BATCH_MIN
        if batched:
            sent += send_catchup(new_items, gap_min, fetched, con=con)
            log.info("догон: %d лотов собраны в одну сводку", len(new_items))
        else:
            for listing, status, old_price, flags in new_items:
                deal = deal_map.get(listing.external_id)
                if deal and deals_sent < config.DEAL_MAX_PER_POLL:
                    ok = _maybe_send_deal(
                        deal,
                        old_price if status == "price_changed" else None,
                        con=con,
                    )
                    deals_sent += 1
                    log.info(
                        "алерт: аномально дешево %s %s (%s%%)",
                        listing.external_id,
                        (listing.title or "")[:60],
                        deal["deal_percent"],
                    )
                else:
                    ok = send_listing(listing, status, flags, old_price, con=con)
                if ok:
                    sent += 1
                time.sleep(random.uniform(0.4, 0.9))

        # После сна выгодные лоты шлём отдельными алертами поверх сводки.
        if batched:
            for listing, status, old_price, _flags in new_items:
                deal = deal_map.get(listing.external_id)
                if not deal or deals_sent >= config.DEAL_MAX_PER_POLL:
                    continue
                _maybe_send_deal(
                    deal,
                    old_price if status == "price_changed" else None,
                    con=con,
                )
                deals_sent += 1
                log.info(
                    "алерт после догона: %s %s (%s%%)",
                    listing.external_id,
                    (listing.title or "")[:60],
                    deal["deal_percent"],
                )
                time.sleep(random.uniform(0.4, 0.9))

        if newest:
            db.set_meta(con, "chotot:max_posted_at", newest)
        db.set_meta(con, "last_poll_at", db.now_ms())
        _maybe_maintenance(con)
        con.commit()
        ok = True

        log.info("подошло по фильтру: %d, новых уведомлений: %d", kept, sent)
        return sent
    finally:
        db.record_poll(
            con,
            ok=ok,
            fetched=fetched,
            kept=kept,
            new=sent,
            duration_ms=int((time.monotonic() - started) * 1000),
            error=error,
        )
        con.commit()
        con.close()


def poll_loop(args) -> None:
    def _stop(signum, _frame):
        log.info("остановка по сигналу %s", signum)
        sys.exit(0)

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _stop)

    while True:
        started = time.monotonic()
        try:
            poll_once(args)
            _heartbeat()
        except Exception as exc:  # noqa: BLE001 — цикл не должен падать
            log.exception("ошибка опроса: %s", exc)
            _heartbeat(failed=True)

        delay = config.POLL_INTERVAL_MIN * 60 + random.uniform(
            -config.POLL_JITTER_SEC / 2, config.POLL_JITTER_SEC / 2
        )
        delay = max(30, delay - (time.monotonic() - started))
        log.info("следующий опрос через %.0f сек", delay)

        # Ждём по настенным часам: во сне time.sleep замирает, и после
        # пробуждения мы опрашиваем сразу, а не через остаток интервала.
        target = time.time() + delay
        while True:
            left = target - time.time()
            if left <= 0:
                break
            time.sleep(min(10, left))


def serve(args) -> None:
    import uvicorn

    from web.app import app

    # Опрос — в отдельном потоке: сбор данных не должен зависеть от дашборда.
    thread = threading.Thread(target=poll_loop, args=(args,), daemon=True)
    thread.start()

    # Порт может быть временно занят старым экземпляром: подождём, а не сдадимся.
    waited = 0
    while not port_is_free(config.WEB_HOST, config.WEB_PORT):
        log.warning(
            "порт %d занят — сбор идёт, дашборд поднимется, когда освободится",
            config.WEB_PORT,
        )
        time.sleep(15)
        waited += 15
        if waited >= 300:
            log.warning("дашборд отключён: порт %d так и занят", config.WEB_PORT)
            while True:
                time.sleep(3600)

    log.info("дашборд: http://%s:%d", config.WEB_HOST, config.WEB_PORT)
    uvicorn.run(app, host=config.WEB_HOST, port=config.WEB_PORT, log_level="warning")


def build_digest(hours: int = 24) -> str:
    d = db.poll_digest(hours)
    failed = d["polls"] - d["polls_ok"]
    lines = [
        f"📊 <b>Сводка за {hours} ч</b>",
        f"Опросов: {d['polls']} из {d['expected']} ({d['coverage']}%)",
        f"Просмотрено объявлений: {d['fetched']:,}".replace(",", "."),
        f"Подошло по фильтру: {d['kept']}",
        f"Новых уведомлений: {d['notified']}",
        f"Ошибок: {failed}",
        f"База: {d['db_size_mb']} МБ",
    ]
    if d["coverage"] < 80:
        lines += ["", "⚠️ Меньше 80% опросов: компьютер спал или сервис падал."]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Монитор объявлений Дананга")
    parser.add_argument("--once", action="store_true", help="один проход и выход")
    parser.add_argument("--init", action="store_true", help="наполнить базу без уведомлений")
    parser.add_argument("--serve", action="store_true", help="цикл опроса + дашборд")
    parser.add_argument("--digest", action="store_true", help="суточная сводка в Telegram")
    parser.add_argument("--test-tg", action="store_true", help="отправить тестовое сообщение")
    parser.add_argument(
        "--interval", type=int, default=None, help="переопределить интервал опроса в минутах"
    )
    args = parser.parse_args()

    setup_logging()
    if args.interval:
        config.POLL_INTERVAL_MIN = max(1, args.interval)

    db.init_db(config.DB_PATH)

    if args.test_tg:
        ok = send_message(
            "✅ <b>Монитор на связи</b>\n"
            f"Регион: {config.CHOTOT_REGION} · интервал: {config.POLL_INTERVAL_MIN} мин\n"
            f"Цена: {config.PRICE_MIN_VND:,}–{config.PRICE_MAX_VND:,} ₫".replace(",", ".")
        )
        print("отправлено" if ok else "не отправлено")
        return

    if args.digest:
        text = build_digest()
        send_message(text, disable_preview=True)
        print(text.replace("<b>", "").replace("</b>", ""))
        return

    if args.once or args.init:
        poll_once(args)
        return

    acquire_single_instance()

    if args.serve:
        serve(args)
        return

    poll_loop(args)


if __name__ == "__main__":
    main()
