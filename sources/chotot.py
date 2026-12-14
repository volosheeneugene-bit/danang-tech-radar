"""Chợ Tốt: публичный JSON-эндпоинт, без браузера и авторизации.

Ключевые коды:
  region_v2=3017  — Đà Nẵng
  cg=5000         — Đồ điện tử
  5010 Điện thoại · 5020 Tivi/Âm thanh · 5030 Laptop · 5040 Máy tính bảng
  5050 Máy ảnh · 5060 Phụ kiện · 5070 Máy tính để bàn · 5080 Linh kiện
"""

from __future__ import annotations

import logging
import time

import requests

import config
import models
from .base import Listing

log = logging.getLogger(__name__)

API = "https://gateway.chotot.com/v1/public/ad-listing"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_listing(ad: dict) -> Listing:
    ad_id = str(ad.get("ad_id") or "")
    list_id = str(ad.get("list_id") or "")
    price = _int(ad.get("price"))
    if price is not None and price <= 0:
        price = None

    title = (ad.get("subject") or "").strip()
    body = (ad.get("body") or "").strip()
    shop = ad.get("shop") if isinstance(ad.get("shop"), dict) else {}
    account = (ad.get("account_name") or "").strip()
    is_shop = bool(ad.get("company_ad")) or bool(shop) or bool(ad.get("official_store"))

    images = [u for u in (ad.get("images") or []) if isinstance(u, str) and u][:12]
    model_key, storage_gb = models.parse(title, body)

    return Listing(
        source="chotot",
        external_id=ad_id,
        title=title,
        price=price,
        currency="VND",
        location=ad.get("area_name") or ad.get("region_name") or "",
        # Публичная ссылка строится по list_id, ad_id даёт 410 «не существует»
        url=f"https://www.chotot.com/{list_id or ad_id}.htm",
        posted_at=int(ad.get("list_time") or 0),
        category=ad.get("category_name") or "",
        image=ad.get("image") or "",
        body=body,
        seller=account,
        list_id=list_id,
        condition=_int(ad.get("elt_condition")),
        lock_status=_int(ad.get("elt_lock")),
        is_shop=is_shop,
        shop_name=(shop.get("name") or (account if is_shop else "")).strip(),
        seller_id=str(ad.get("account_id") or ""),
        seller_rating=_float(ad.get("average_rating_for_seller")),
        seller_rating_count=_int(ad.get("total_rating_for_seller")),
        seller_sold=_int(ad.get("sold_ads")),
        latitude=_float(ad.get("latitude")),
        longitude=_float(ad.get("longitude")),
        images=images,
        price_valid=not bool(ad.get("is_price_not_valid")),
        model_key=model_key,
        storage_gb=storage_gb,
        raw=ad,
    )


def _get(session: requests.Session, params: dict, attempts: int = 3) -> dict:
    """GET с ретраями: 5xx/429/таймаут не должны ронять весь проход."""
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = session.get(API, params=params, timeout=20)
            if resp.status_code == 429 or resp.status_code >= 500:
                last_error = RuntimeError(f"HTTP {resp.status_code}")
                time.sleep(2 ** attempt)
                continue
            resp.raise_for_status()
            return resp.json() or {}
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            time.sleep(2 ** attempt)
    raise RuntimeError(f"Chợ Tốt API недоступен: {last_error}")


def fetch_listings(
    region: int | None = None,
    cg: int | None = None,
    pages: int | None = None,
    stop_before_ms: int | None = None,
) -> list[Listing]:
    """Собирает объявления с первой страницы.

    stop_before_ms — для догона после сна: остановиться, когда выдача дошла
    до объявлений, которые уже видели (list_time <= этого времени).
    """
    region = region or config.CHOTOT_REGION
    cg = cg or config.CHOTOT_CG
    pages = pages or config.CHOTOT_PAGES

    session = requests.Session()
    session.headers.update({"User-Agent": UA, "Accept": "application/json"})

    out: list[Listing] = []
    seen: set[str] = set()

    for page in range(pages):
        params = {
            "cg": cg,
            "region_v2": region,
            "limit": config.CHOTOT_LIMIT,
            "o": page * config.CHOTOT_LIMIT,
            "st": "s,k,at,ai,p",  # subject, price, list_time, area, image (+body)
        }
        data = _get(session, params)
        ads = data.get("ads") or []
        log.debug("страница %d: %d объявлений", page + 1, len(ads))

        page_oldest = 0
        for ad in ads:
            listing = _to_listing(ad)
            if not listing.external_id or listing.external_id in seen:
                continue
            seen.add(listing.external_id)
            out.append(listing)
            if listing.posted_at and (not page_oldest or listing.posted_at < page_oldest):
                page_oldest = listing.posted_at

        if len(ads) < config.CHOTOT_LIMIT:
            break
        if stop_before_ms and page_oldest and page_oldest <= stop_before_ms:
            log.debug("догон: дошли до уже виденного на странице %d", page + 1)
            break

    return out


class ChototSource:
    name = "chotot"

    def fetch(self) -> list[Listing]:
        return fetch_listings()


def fetch_detail(list_id: str, attempts: int = 2) -> dict | None:
    """Полные данные объявления по list_id.

    None — объявление удалено/продано/истекло (404). Сетевые ошибки — исключение.
    """
    url = f"{API}/{list_id}"
    session = requests.Session()
    session.headers.update({"User-Agent": UA, "Accept": "application/json"})

    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = session.get(url, timeout=20)
            if resp.status_code == 404:
                return None
            if resp.status_code == 429 or resp.status_code >= 500:
                last_error = RuntimeError(f"HTTP {resp.status_code}")
                time.sleep(2 ** attempt)
                continue
            resp.raise_for_status()
            data = resp.json() or {}
            return data.get("ad") or {}
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            time.sleep(2 ** attempt)

    raise RuntimeError(f"Chợ Tốt detail недоступен: {last_error}")
