"""Тесты опросчика: алерты о выгодных лотах видят только что сохранённые данные."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import db  # noqa: E402
import main  # noqa: E402
import notifier  # noqa: E402
from sources.base import Listing  # noqa: E402


def make_listing(**kw) -> Listing:
    data = dict(
        source="chotot",
        external_id="ref",
        title="Apple iPhone 14 Pro 128GB",
        price=18_000_000,
        url="https://www.chotot.com/ref.htm",
        location="Quận Hải Châu",
        posted_at=db.now_ms(),
        category="Điện thoại",
        body="Máy đẹp",
        seller="Nguyen Van A",
        model_key="iphone 14 pro",
        storage_gb=128,
        condition=2,
    )
    data.update(kw)
    return Listing(**data)


class DealFlowTests(unittest.TestCase):
    """Сквозные проверки: новый лот и смена цены реально дают алерт «выгодно»."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "main.db"
        self._saved = {
            "DB_PATH": config.DB_PATH,
            "TG_ENABLED": config.TG_ENABLED,
            "LOCAL_NOTIFY": config.LOCAL_NOTIFY,
            "HEARTBEAT_URL": config.HEARTBEAT_URL,
            "DEAL_ALERTS": config.DEAL_ALERTS,
            "AVAILABILITY_CHECK": config.AVAILABILITY_CHECK,
            "AVAILABILITY_BATCH": config.AVAILABILITY_BATCH,
            "AVAILABILITY_MAX_BATCH": config.AVAILABILITY_MAX_BATCH,
            "AVAILABILITY_RECHECK_HOURS": config.AVAILABILITY_RECHECK_HOURS,
        }
        self._fetch_listings = main.fetch_listings
        self._fetch_detail = main.fetch_detail
        self._check_availability = main.check_availability
        self._send_message = notifier.send_message
        config.DB_PATH = self.path
        config.TG_ENABLED = False
        config.LOCAL_NOTIFY = False
        config.HEARTBEAT_URL = ""
        config.DEAL_ALERTS = True
        config.AVAILABILITY_CHECK = True
        config.AVAILABILITY_BATCH = 5
        config.AVAILABILITY_MAX_BATCH = 20
        config.AVAILABILITY_RECHECK_HOURS = 6
        notifier.send_message = lambda *a, **k: False
        db.init_db(self.path)
        self._seed_market()

    def tearDown(self) -> None:
        main.fetch_listings = self._fetch_listings
        main.fetch_detail = self._fetch_detail
        main.check_availability = self._check_availability
        notifier.send_message = self._send_message
        for key, value in self._saved.items():
            setattr(config, key, value)
        self.tmp.cleanup()

    def _seed_market(self) -> None:
        con = db.connect(self.path)
        try:
            for i, price in enumerate(
                [16_000_000, 17_000_000, 18_000_000, 19_000_000, 20_000_000]
            ):
                db.save_listing(
                    con,
                    make_listing(
                        external_id=f"ref{i}",
                        title=f"Apple iPhone 14 Pro 128GB ref {i}",
                        price=price,
                    ),
                )
            con.commit()
        finally:
            con.close()

    def _notifications(self, external_id: str) -> list[str]:
        con = db.connect(self.path)
        try:
            return [
                r["kind"]
                for r in con.execute(
                    "SELECT kind FROM notifications WHERE external_id = ?"
                    " ORDER BY id",
                    (external_id,),
                )
            ]
        finally:
            con.close()

    def test_new_cheap_lot_in_poll_gets_deal_notification(self) -> None:
        cheap = make_listing(
            external_id="cheap-new",
            title="Apple iPhone 14 Pro 128GB giá tốt",
            price=9_000_000,
        )
        main.fetch_listings = lambda **kw: [cheap]
        main.check_availability = lambda con: (0, 0)
        main.poll_once(Namespace(init=False))
        self.assertEqual(self._notifications("cheap-new"), ["deal"])

    def test_price_drop_in_availability_gets_deal_notification(self) -> None:
        con = db.connect(self.path)
        try:
            db.save_listing(
                con,
                make_listing(
                    external_id="drop-1",
                    title="Apple iPhone 14 Pro 128GB drop",
                    price=19_000_000,
                    list_id="900000001",
                ),
            )
            old = db.now_ms() - 2 * 3_600_000
            con.execute(
                "UPDATE listings SET first_seen_at = ?, last_checked_at = ?"
                " WHERE external_id = 'drop-1'",
                (old, old),
            )
            con.commit()
            main.fetch_detail = lambda list_id, attempts=1: {
                "status": "active",
                "price": 9_000_000,
            }
            alive, gone = main.check_availability(con)
        finally:
            con.close()
        self.assertEqual((alive, gone), (1, 0))
        self.assertEqual(self._notifications("drop-1"), ["deal"])


if __name__ == "__main__":
    unittest.main()
