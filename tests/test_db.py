"""Тесты базы: дедупликация, история цены, миграция старой схемы."""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db  # noqa: E402
from sources.base import Listing  # noqa: E402


def make_listing(**kw) -> Listing:
    data = dict(
        source="chotot",
        external_id="180000001",
        title="Apple iPhone 14 Pro 256GB",
        price=18_000_000,
        url="https://www.chotot.com/180000001.htm",
        location="Quận Hải Châu",
        posted_at=1_700_000_000_000,
        category="Điện thoại",
        body="Máy đẹp, pin 90%",
        seller="Nguyen Van A",
    )
    data.update(kw)
    return Listing(**data)


class DbTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "test.db"
        db.init_db(self.path)
        self.con = db.connect(self.path)

    def tearDown(self) -> None:
        self.con.close()
        self.tmp.cleanup()

    def test_insert_then_seen(self):
        status, _ = db.save_listing(self.con, make_listing())
        self.assertEqual(status, "new")
        self.con.commit()

        status, _ = db.save_listing(self.con, make_listing())
        self.assertEqual(status, "seen")
        self.con.commit()

        self.assertEqual(db.count_listings(self.con), 1)

    def test_price_change(self):
        db.save_listing(self.con, make_listing(price=18_000_000))
        self.con.commit()

        status, old = db.save_listing(self.con, make_listing(price=15_000_000))
        self.assertEqual(status, "price_changed")
        self.assertEqual(old, 18_000_000)
        self.con.commit()

        row = self.con.execute("SELECT price FROM listings").fetchone()
        self.assertEqual(row["price"], 15_000_000)
        history = db.price_history(
            self.con.execute("SELECT id FROM listings").fetchone()["id"], self.path
        )
        self.assertEqual([h["price"] for h in history], [15_000_000])

    def test_body_and_seller_stored(self):
        db.save_listing(self.con, make_listing())
        self.con.commit()
        row = self.con.execute("SELECT body, seller FROM listings").fetchone()
        self.assertEqual(row["body"], "Máy đẹp, pin 90%")
        self.assertEqual(row["seller"], "Nguyen Van A")

    def test_notification_reuses_open_transaction(self):
        """Уведомление не должно открывать вторую запись, пока идёт транзакция."""
        db.save_listing(self.con, make_listing())  # запись ещё не закоммичена
        db.add_notification("180000001", "new", "текст", True, con=self.con)
        self.con.commit()

        rows = db.recent_notifications(5, self.path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["external_id"], "180000001")

    def test_migration_adds_new_columns(self):
        old_path = Path(self.tmp.name) / "old.db"
        con = sqlite3.connect(old_path)
        con.execute(
            """CREATE TABLE listings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL, external_id TEXT NOT NULL,
                title TEXT NOT NULL, price INTEGER,
                currency TEXT DEFAULT 'VND', location TEXT, url TEXT NOT NULL,
                posted_at INTEGER, first_seen_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL, category TEXT, image TEXT,
                flags TEXT DEFAULT '[]', UNIQUE (source, external_id))"""
        )
        con.execute(
            "INSERT INTO listings (source, external_id, title, url, first_seen_at, last_seen_at)"
            " VALUES ('chotot', '1', 'old', 'u', 1, 1)"
        )
        con.commit()
        con.close()

        db.init_db(old_path)
        con = db.connect(old_path)
        try:
            cols = {r["name"] for r in con.execute("PRAGMA table_info(listings)")}
            self.assertIn("body", cols)
            self.assertIn("seller", cols)
            self.assertIn("list_id", cols)
            self.assertIn("model_key", cols)
            self.assertIn("status", cols)
            row = con.execute("SELECT body, seller, status FROM listings").fetchone()
            self.assertEqual(row["body"], "")
            self.assertEqual(row["status"], "active")
        finally:
            con.close()

    def test_structured_fields_and_url_fix(self):
        listing = make_listing(
            list_id="136398764",
            url="https://www.chotot.com/136398764.htm",
            condition=2,
            lock_status=1,
            is_shop=True,
            shop_name="YourPhone",
            seller_id="13344721",
            seller_rating=4.7,
            seller_rating_count=457,
            seller_sold=675,
            latitude=16.05,
            longitude=108.22,
            images=["https://cdn.a.jpg", "https://cdn.b.jpg"],
            model_key="iphone 14 pro",
            storage_gb=256,
        )
        db.save_listing(self.con, listing)
        self.con.commit()

        row = self.con.execute("SELECT * FROM listings").fetchone()
        self.assertEqual(row["list_id"], "136398764")
        self.assertEqual(row["url"], "https://www.chotot.com/136398764.htm")
        self.assertEqual(row["condition"], 2)
        self.assertEqual(row["is_shop"], 1)
        self.assertEqual(row["seller_rating"], 4.7)
        self.assertEqual(row["model_key"], "iphone 14 pro")
        self.assertEqual(row["storage_gb"], 256)
        self.assertEqual(len(__import__("json").loads(row["images"])), 2)

        # Старая запись без list_id должна получить рабочую ссылку при повторной встрече.
        db.save_listing(
            self.con,
            make_listing(
                external_id="180000002",
                list_id="777",
                url="https://www.chotot.com/777.htm",
            ),
        )
        self.con.commit()
        legacy = self.con.execute(
            "SELECT url FROM listings WHERE external_id = '180000002'"
        ).fetchone()
        self.assertEqual(legacy["url"], "https://www.chotot.com/777.htm")

    def test_availability_marks_gone_and_price_change(self):
        db.save_listing(
            self.con,
            make_listing(
                external_id="a1",
                list_id="1001",
                price=10_000_000,
                status="active",
            ),
        )
        self.con.commit()
        lid = self.con.execute(
            "SELECT id FROM listings WHERE external_id = 'a1'"
        ).fetchone()["id"]

        old = db.mark_alive(self.con, lid, price=9_000_000)
        self.assertEqual(old, 10_000_000)
        self.con.commit()
        self.assertEqual(
            self.con.execute("SELECT price FROM listings WHERE id = ?", (lid,)).fetchone()["price"],
            9_000_000,
        )
        self.assertEqual(
            len(db.price_history(lid, self.path)), 1
        )

        db.mark_gone(self.con, lid)
        self.con.commit()
        row = self.con.execute(
            "SELECT status, gone_at FROM listings WHERE id = ?", (lid,)
        ).fetchone()
        self.assertEqual(row["status"], "gone")
        self.assertIsNotNone(row["gone_at"])

    def test_model_stats_by_storage_and_fallback(self):
        now = db.now_ms()
        samples = [
            ("a", "iphone 14 pro", 128, 15_000_000, False, 2),
            ("b", "iphone 14 pro", 128, 17_000_000, False, 2),
            ("c", "iphone 14 pro", 128, 19_000_000, True, 2),
            ("d", "iphone 14 pro", 256, 21_000_000, False, 2),
            ("e", "iphone 14 pro", 256, 23_000_000, False, 2),
            ("f", "iphone 14 pro", 256, 25_000_000, True, 2),
        ]
        for ext, key, storage, price, shop, cond in samples:
            db.save_listing(
                self.con,
                make_listing(
                    external_id=ext,
                    model_key=key,
                    storage_gb=storage,
                    price=price,
                    is_shop=shop,
                    condition=cond,
                ),
            )
        self.con.commit()

        stats = db.model_stats(days=30, min_samples=2, db_path=self.path)
        # Варианты одной модели — подряд и по возрастанию памяти,
        # а не разбросаны по числу лотов.
        self.assertEqual([s["storage_gb"] for s in stats], [128, 256])
        by_storage = {(s["storage_gb"]): s for s in stats}
        self.assertEqual(by_storage[128]["median"], 17_000_000)
        self.assertEqual(by_storage[256]["median"], 23_000_000)
        self.assertEqual(by_storage[128]["n_private"], 2)

        medians = db.model_medians(days=30, min_samples=2, db_path=self.path)
        self.assertEqual(db.model_median(medians, "iphone 14 pro", 128), 17_000_000)
        self.assertEqual(db.model_median(medians, "iphone 14 pro", None), 20_000_000)
        # Неизвестный объём — общая медиана по модели.
        self.assertEqual(db.model_median(medians, "iphone 14 pro", 512), 20_000_000)

    def test_listings_to_check_priority(self):
        now = db.now_ms()
        db.save_listing(
            self.con, make_listing(external_id="never", list_id="1")
        )
        db.save_listing(
            self.con, make_listing(external_id="fresh", list_id="2")
        )
        db.save_listing(
            self.con, make_listing(external_id="first_due", list_id="3")
        )
        self.con.commit()

        # Свежая запись только что проверена — её не трогаем.
        self.con.execute(
            "UPDATE listings SET last_checked_at = ? WHERE external_id = 'fresh'",
            (now,),
        )
        # Запись, найденная 2 часа назад и ещё ни разу не проверенная.
        self.con.execute(
            "UPDATE listings SET first_seen_at = ?, last_checked_at = ?"
            " WHERE external_id = 'first_due'",
            (now - 2 * 3_600_000, now - 2 * 3_600_000),
        )
        # Запись, у которой проверка не проводилась вообще.
        self.con.execute(
            "UPDATE listings SET last_checked_at = NULL WHERE external_id = 'never'"
        )
        self.con.commit()

        rows = db.listings_to_check(
            limit=1, recheck_hours=6, first_check_min=30, db_path=self.path
        )
        self.assertEqual(rows[0]["external_id"], "never")

    def test_export_includes_lifetime(self):
        db.save_listing(
            self.con,
            make_listing(external_id="g1", model_key="iphone 12", storage_gb=64),
        )
        self.con.commit()
        lid = self.con.execute(
            "SELECT id FROM listings WHERE external_id = 'g1'"
        ).fetchone()["id"]
        db.mark_gone(self.con, lid, at=1_700_000_000_000 + 5 * 3_600_000)
        self.con.commit()

        rows = db.export_listings(days=3650, db_path=self.path)
        row = next(r for r in rows if r["external_id"] == "g1")
        self.assertEqual(row["hours_to_gone"], 5.0)
        self.assertIn("posted_iso", row)

        prices = db.export_prices(days=3650, db_path=self.path)
        self.assertIsInstance(prices, list)


if __name__ == "__main__":
    unittest.main()
