"""Единая модель объявления для всех площадок."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class Listing:
    source: str
    external_id: str
    title: str
    price: int | None
    url: str
    currency: str = "VND"
    location: str = ""
    posted_at: int = 0  # epoch ms, время публикации на площадке
    category: str = ""
    image: str = ""
    body: str = ""
    seller: str = ""
    # Публичный id для ссылок и проверки статуса (у Chợ Tốt отличается от ad_id)
    list_id: str = ""
    # Структурные поля площадки
    condition: int | None = None  # 1 новое, 2 б/у, 3 битое
    lock_status: int | None = None  # 1 разлочено, 2 lock
    is_shop: bool = False
    shop_name: str = ""
    seller_id: str = ""
    seller_rating: float | None = None
    seller_rating_count: int | None = None
    seller_sold: int | None = None
    latitude: float | None = None
    longitude: float | None = None
    images: list[str] = field(default_factory=list)
    price_valid: bool = True
    # Нормализованная модель для аналитики: «iphone 14 pro max»
    model_key: str = ""
    storage_gb: int | None = None
    # Рынок на момент уведомления: медиана по модели и отклонение от неё
    median_price: int | None = None
    median_samples: int = 0
    deal_percent: float | None = None
    # Состояние объявления
    status: str = "active"  # active | gone
    gone_at: int | None = None
    last_checked_at: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def raw_json(self) -> str:
        return json.dumps(self.raw, ensure_ascii=False)


class Source(Protocol):
    name: str

    def fetch(self) -> list[Listing]: ...
