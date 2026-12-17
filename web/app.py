"""HTTP-слой дашборда. Читает ту же SQLite, что и опросчик."""

from __future__ import annotations

import csv
import io
import time
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

import config
import db

STATIC_DIR = Path(__file__).resolve().parent / "static"

db.init_db()

app = FastAPI(title="Da Nang Tech Radar", docs_url=None, redoc_url=None)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/listings")
def listings(
    limit: int = Query(300, ge=1, le=1000),
    q: str = "",
    since: int = 0,
    source: str = "",
    status: str = "",
) -> list[dict]:
    return db.query_listings(
        limit=limit, q=q, since_ms=since, source=source, status=status
    )


@app.get("/api/stats")
def stats() -> dict:
    return db.stats()


@app.get("/api/notifications")
def notifications(limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    return db.recent_notifications(limit=limit)


@app.get("/api/models")
def models(
    days: int = Query(30, ge=1, le=365),
    min_samples: int = Query(0, ge=0, le=50),
) -> list[dict]:
    return db.model_stats(
        days=days, min_samples=min_samples or config.MEDIAN_MIN_SAMPLES
    )


@app.get("/api/deals")
def deals(days: int = Query(30, ge=1, le=365)) -> list[dict]:
    """Активные лоты, аномально дешёвые относительно рынка."""
    return db.find_deals(
        days=days,
        min_samples=config.DEAL_MIN_SAMPLES,
        deal_percent=config.DEAL_PERCENT,
        min_discount=config.DEAL_MIN_DISCOUNT_VND,
    )


@app.get("/api/sold/models")
def sold_models(
    days: int = Query(30, ge=1, le=365),
    min_samples: int = Query(1, ge=0, le=50),
) -> list[dict]:
    return db.sold_stats(days=days, min_samples=min_samples)


@app.get("/api/sold/listings")
def sold_listings(
    days: int = Query(90, ge=1, le=365),
    limit: int = Query(300, ge=1, le=1000),
    q: str = "",
) -> list[dict]:
    return db.query_sold_listings(days=days, limit=limit, q=q)


@app.get("/api/sold/overview")
def sold_overview(days: int = Query(30, ge=1, le=365)) -> dict:
    return db.sold_overview(days=days)


@app.get("/api/sold/detail")
def sold_detail(
    model: str = Query(..., min_length=1, max_length=120),
    days: int = Query(30, ge=1, le=365),
    storage: str = "all",
    seller: str = "all",
) -> dict:
    return db.sold_detail(
        model_key=model, days=days, storage=storage, seller=seller
    )


def _csv_response(rows: list[dict], filename: str) -> Response:
    buffer = io.StringIO()
    if rows:
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/export/listings.csv")
def export_listings(days: int = Query(90, ge=1, le=365)) -> Response:
    days = min(days, config.EXPORT_DAYS_MAX)
    return _csv_response(db.export_listings(days=days), "listings.csv")


@app.get("/api/export/prices.csv")
def export_prices(days: int = Query(90, ge=1, le=365)) -> Response:
    days = min(days, config.EXPORT_DAYS_MAX)
    return _csv_response(db.export_prices(days=days), "prices.csv")


@app.get("/api/export/deals.csv")
def export_deals(days: int = Query(30, ge=1, le=365)) -> Response:
    rows = db.find_deals(
        days=min(days, config.EXPORT_DAYS_MAX),
        min_samples=config.DEAL_MIN_SAMPLES,
        deal_percent=config.DEAL_PERCENT,
        min_discount=config.DEAL_MIN_DISCOUNT_VND,
    )
    flat = []
    for r in rows:
        d = {k: v for k, v in r.items() if k not in {"flags", "images"}}
        d["flags"] = ", ".join(r.get("flags") or [])
        flat.append(d)
    return _csv_response(flat, "deals.csv")


@app.get("/api/export/sold.csv")
def export_sold(days: int = Query(90, ge=1, le=365)) -> Response:
    days = min(days, config.EXPORT_DAYS_MAX)
    return _csv_response(
        db.export_listings(days=days, status="gone"), "sold.csv"
    )


@app.get("/api/export/sold_models.csv")
def export_sold_models(days: int = Query(90, ge=1, le=365)) -> Response:
    days = min(days, config.EXPORT_DAYS_MAX)
    return _csv_response(
        db.sold_stats(days=days, min_samples=1), "sold_models.csv"
    )


@app.get("/api/export/sold_summary.json")
def export_sold_summary(days: int = Query(90, ge=1, le=365)) -> dict:
    days = min(days, config.EXPORT_DAYS_MAX)
    return {
        "generated_at": int(time.time() * 1000),
        "days": days,
        "overview": db.sold_overview(days=days),
        "models": db.sold_stats(days=days, min_samples=1),
        "listings": db.query_sold_listings(days=days, limit=1000),
    }


@app.get("/api/export/daily.csv")
def export_daily(days: int = Query(365, ge=1, le=365)) -> Response:
    days = min(days, config.EXPORT_DAYS_MAX)
    return _csv_response(db.export_daily(days=days), "daily_stats.csv")


@app.get("/api/daily")
def daily(days: int = Query(90, ge=1, le=365)) -> list[dict]:
    """Дневные снимки медиан: сырые данные для графиков тренда."""
    return db.export_daily(days=min(days, config.EXPORT_DAYS_MAX))


@app.get("/api/trends")
def trends(days: int = Query(7, ge=1, le=90)) -> list[dict]:
    """Насколько медианы изменились за N дней (последний снимок vs старый)."""
    return db.model_trends(compare_days=days)


@app.get("/api/export/summary.json")
def export_summary(days: int = Query(90, ge=1, le=365)) -> dict:
    days = min(days, config.EXPORT_DAYS_MAX)
    return {
        "generated_at": int(time.time() * 1000),
        "days": days,
        # Экспорт отдаёт все группы: у каждой есть n и confidence,
        # чтобы внешний анализ сам решал, чему доверять.
        "min_samples": 1,
        "deal_min_samples": config.MEDIAN_MIN_SAMPLES,
        "totals": db.stats(),
        "models": db.model_stats(days=days, min_samples=1),
        "deals": db.find_deals(
            days=min(days, config.EXPORT_DAYS_MAX),
            min_samples=config.DEAL_MIN_SAMPLES,
            deal_percent=config.DEAL_PERCENT,
            min_discount=config.DEAL_MIN_DISCOUNT_VND,
        ),
        "trends": db.model_trends(compare_days=7),
    }


@app.get("/analytics")
def analytics() -> FileResponse:
    return FileResponse(STATIC_DIR / "analytics.html")


@app.get("/sold")
def sold() -> FileResponse:
    return FileResponse(STATIC_DIR / "sold.html")


@app.get("/feed")
def feed() -> FileResponse:
    return FileResponse(STATIC_DIR / "feed.html")


@app.get("/health")
def health() -> dict:
    return {"ok": True}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
