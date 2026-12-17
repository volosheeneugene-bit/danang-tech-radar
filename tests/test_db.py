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
import filters  # noqa: E402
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

    def test_gone_listings_sorted_by_gone_at(self):
        for ext in ("g1", "g2", "g3"):
            db.save_listing(self.con, make_listing(external_id=ext))
        self.con.commit()
        ids = {
            r["external_id"]: r["id"]
            for r in self.con.execute("SELECT id, external_id FROM listings")
        }
        now = db.now_ms()
        # g1 опубликован раньше g2, но снят позже — в списке он должен быть первым.
        self.con.execute(
            "UPDATE listings SET first_seen_at = ? WHERE id = ?",
            (now - 3000, ids["g1"]),
        )
        self.con.execute(
            "UPDATE listings SET first_seen_at = ? WHERE id = ?",
            (now - 2000, ids["g2"]),
        )
        self.con.execute(
            "UPDATE listings SET status = 'gone', gone_at = ? WHERE id = ?",
            (now - 1000, ids["g2"]),
        )
        self.con.execute(
            "UPDATE listings SET status = 'gone', gone_at = ? WHERE id = ?",
            (now - 500, ids["g1"]),
        )
        self.con.commit()

        rows = db.query_listings(status="gone", limit=10, db_path=self.path)
        self.assertEqual([r["external_id"] for r in rows], ["g1", "g2"])

    def test_sold_stats_use_gone_window_and_compare_active(self):
        now = db.now_ms()
        for ext, price in (("a1", 19_000_000), ("a2", 21_000_000)):
            db.save_listing(
                self.con,
                make_listing(
                    external_id=ext,
                    model_key="iphone 14 pro",
                    storage_gb=128,
                    price=price,
                ),
            )
        sold = [
            ("s1", 16_000_000, 10, 10),
            ("s2", 18_000_000, 48, 48),
            ("s3", 15_000_000, 40 * 24, 100),  # старше окна в 30 дней
        ]
        for ext, price, gone_hours, lifetime in sold:
            db.save_listing(
                self.con,
                make_listing(
                    external_id=ext,
                    model_key="iphone 14 pro",
                    storage_gb=128,
                    price=price,
                    posted_at=now - (gone_hours + lifetime) * 3_600_000,
                ),
            )
        self.con.commit()
        for ext, _price, gone_hours, _lifetime in sold:
            lid = self.con.execute(
                "SELECT id FROM listings WHERE external_id = ?", (ext,)
            ).fetchone()["id"]
            self.con.execute(
                "UPDATE listings SET status = 'gone', gone_at = ? WHERE id = ?",
                (now - gone_hours * 3_600_000, lid),
            )
        self.con.commit()

        # Активная аналитика больше не смешивается с проданным.
        active = db.model_stats(days=30, min_samples=1, db_path=self.path)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["n"], 2)
        self.assertEqual(active[0]["median"], 20_000_000)

        stats = db.sold_stats(days=30, min_samples=1, db_path=self.path)
        self.assertEqual(len(stats), 1)
        row = stats[0]
        self.assertEqual(row["n"], 2)  # старое снятие вне окна
        self.assertEqual(row["median"], 17_000_000)
        self.assertEqual(row["n_gone"], 2)
        self.assertEqual(row["fast_share"], 50)
        self.assertEqual(row["active_median"], 20_000_000)
        self.assertEqual(row["discount_percent"], -15.0)

        overview = db.sold_overview(days=30, db_path=self.path)
        self.assertEqual(overview["total"], 2)
        self.assertEqual(overview["median_price"], 17_000_000)
        self.assertEqual(overview["median_hours"], 29)

        listed = db.query_sold_listings(days=30, db_path=self.path)
        self.assertEqual([r["external_id"] for r in listed], ["s1", "s2"])
        self.assertAlmostEqual(listed[0]["hours_on_market"], 10.0)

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

    def test_price_event_stores_old_price(self):
        db.save_listing(self.con, make_listing(external_id="p1", price=20_000_000))
        self.con.commit()
        db.save_listing(self.con, make_listing(external_id="p1", price=17_000_000))
        self.con.commit()

        prices = db.export_prices(days=3650, db_path=self.path)
        self.assertEqual(len(prices), 1)
        self.assertEqual(prices[0]["old_price"], 20_000_000)
        self.assertEqual(prices[0]["price"], 17_000_000)
        self.assertEqual(prices[0]["change"], -3_000_000)
        self.assertEqual(prices[0]["change_percent"], -15.0)

    def test_recent_duplicate_detection(self):
        db.save_listing(
            self.con,
            make_listing(
                external_id="d1",
                seller="Shop A",
                model_key="iphone 15",
                storage_gb=128,
                price=12_000_000,
            ),
        )
        self.con.commit()

        same = make_listing(
            external_id="d2",
            seller="Shop A",
            model_key="iphone 15",
            storage_gb=128,
            price=12_000_000,
        )
        self.assertTrue(db.is_recent_duplicate(self.con, same))

        other_seller = make_listing(
            external_id="d3",
            seller="Shop B",
            model_key="iphone 15",
            storage_gb=128,
            price=12_000_000,
        )
        self.assertFalse(db.is_recent_duplicate(self.con, other_seller))

        no_seller = make_listing(
            external_id="d4",
            seller="",
            model_key="iphone 15",
            storage_gb=128,
            price=12_000_000,
        )
        self.assertFalse(db.is_recent_duplicate(self.con, no_seller))

    def test_mark_stale_only_old_without_list_id(self):
        now = db.now_ms()
        db.save_listing(self.con, make_listing(external_id="s1"))  # без list_id
        db.save_listing(
            self.con, make_listing(external_id="s2", list_id="123")
        )
        self.con.commit()
        self.con.execute(
            "UPDATE listings SET last_seen_at = ? WHERE external_id = 's1'",
            (now - 40 * 86_400_000,),
        )
        self.con.execute(
            "UPDATE listings SET last_seen_at = ? WHERE external_id = 's2'",
            (now - 40 * 86_400_000,),
        )
        self.con.commit()

        self.assertEqual(db.mark_stale(days=30, db_path=self.path), 1)
        rows = {
            r["external_id"]: r["status"]
            for r in self.con.execute("SELECT external_id, status FROM listings")
        }
        self.assertEqual(rows["s1"], "stale")
        self.assertEqual(rows["s2"], "active")

    def test_daily_snapshot_and_trends(self):
        db.save_listing(
            self.con,
            make_listing(
                external_id="t1",
                model_key="iphone 13",
                storage_gb=128,
                price=10_000_000,
            ),
        )
        self.con.commit()

        self.assertEqual(
            db.snapshot_daily_stats(day="2026-12-01", db_path=self.path), 1
        )
        # Второй вызов за тот же день не плодит дубли.
        db.snapshot_daily_stats(day="2026-12-01", db_path=self.path)
        self.con.execute("UPDATE listings SET price = 11_000_000")
        self.con.commit()
        db.snapshot_daily_stats(day="2026-12-08", db_path=self.path)

        daily = db.export_daily(days=3650, db_path=self.path)
        self.assertEqual(len(daily), 2)

        trends = db.model_trends(compare_days=7, db_path=self.path)
        self.assertEqual(len(trends), 1)
        self.assertEqual(trends[0]["median_before"], 10_000_000)
        self.assertEqual(trends[0]["median_now"], 11_000_000)
        self.assertEqual(trends[0]["change_percent"], 10.0)

    def test_model_confidence(self):
        db.save_listing(
            self.con,
            make_listing(
                external_id="c1",
                model_key="iphone 9",
                storage_gb=64,
                price=5_000_000,
            ),
        )
        self.con.commit()
        stats = db.model_stats(days=30, min_samples=1, db_path=self.path)
        self.assertEqual(stats[0]["confidence"], "low")


class DealTests(unittest.TestCase):
    """Алерты на аномально дешёвые лоты: правила отбора и защита от мусора."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "deals.db"
        db.init_db(self.path)
        self.con = db.connect(self.path)

    def tearDown(self) -> None:
        self.con.close()
        self.tmp.cleanup()

    def add(
        self,
        ext: str,
        price: int,
        *,
        model: str = "iphone 12 pro max",
        storage: int | None = 128,
        title: str = "Apple iPhone 12 Pro Max 128GB",
        body: str = "Máy đẹp, pin 90%, full chức năng",
        flags: list[str] | None = None,
        condition: int | None = 2,
        lock_status: int | None = None,
        is_shop: bool = False,
    ) -> None:
        db.save_listing(
            self.con,
            make_listing(
                external_id=ext,
                title=title,
                price=price,
                body=body,
                model_key=model,
                storage_gb=storage,
                condition=condition,
                lock_status=lock_status,
                is_shop=is_shop,
            ),
            flags=flags,
        )
        self.con.commit()

    def add_market(self) -> None:
        for i, price in enumerate(
            [8_000_000, 8_200_000, 8_500_000, 8_800_000, 9_000_000]
        ):
            self.add(f"n{i}", price)

    def deals(self, **kw):
        params = dict(
            days=30,
            min_samples=5,
            deal_percent=20,
            min_discount=500_000,
        )
        params.update(kw)
        return db.find_deals(db_path=self.path, **params)

    def test_clean_deal_found_and_self_excluded(self):
        self.add_market()
        self.add("cheap", 5_500_000)
        found = self.deals()
        self.assertEqual([d["external_id"] for d in found], ["cheap"])
        d = found[0]
        # Медиана считается без самого кандидата: 5 соседей → samples=5.
        self.assertEqual(d["median_price"], 8_500_000)
        self.assertEqual(d["samples"], 5)
        self.assertEqual(d["discount_vnd"], 3_000_000)
        self.assertLess(d["deal_percent"], -30)
        self.assertEqual(d["p25"], 8_200_000)

    def test_min_samples(self):
        for i, price in enumerate([8_000_000, 8_500_000, 9_000_000, 8_200_000]):
            self.add(f"n{i}", price)
        self.add("cheap", 5_500_000)
        self.assertEqual(self.deals(), [])

    def test_percent_threshold(self):
        self.add_market()
        self.add("mild", 7_200_000)  # −15,3% к медиане 8,5 млн
        self.assertEqual(self.deals(), [])

    def test_min_discount_absolute(self):
        for i, price in enumerate([1_000_000, 1_050_000, 1_100_000, 1_150_000, 1_200_000]):
            self.add(f"n{i}", price)
        self.add("cheap", 700_000)  # −36%, но экономия 400 тыс < 500 тыс
        self.assertEqual(self.deals(), [])
        self.assertEqual(len(self.deals(min_discount=300_000)), 1)

    def test_defect_and_flags_excluded(self):
        self.add_market()
        self.add("face", 5_500_000, body="Mất Face ID, màn linh kiện")
        self.add("locked", 5_500_000, flags=[filters.FLAG_LABELS["locked"]])
        self.add("parts", 5_500_000, flags=[filters.FLAG_LABELS["parts"]])
        self.add("instal", 5_500_000, body="Trả góp 0 đồng, thu cũ đổi mới")
        self.add("good", 5_600_000)
        self.assertEqual([d["external_id"] for d in self.deals()], ["good"])

    def test_other_storage_not_used(self):
        self.add_market()
        self.add(
            "cheap256",
            5_500_000,
            storage=256,
            title="Apple iPhone 12 Pro Max 256GB",
        )
        self.assertEqual(self.deals(), [])

    def test_generic_model_excluded(self):
        for i in range(5):
            self.add(
                f"n{i}",
                5_000_000 + i * 200_000,
                model="iphone",
                storage=None,
                title="iPhone",
            )
        self.add("cheap", 2_000_000, model="iphone", storage=None, title="iPhone")
        self.assertEqual(self.deals(), [])

    def test_gone_and_external_ids_filter(self):
        self.add_market()
        self.add("cheap", 5_500_000)
        self.add("cheap2", 5_400_000)
        row = self.con.execute(
            "SELECT id FROM listings WHERE external_id = 'cheap'"
        ).fetchone()
        db.mark_gone(self.con, row["id"])
        self.con.commit()
        self.assertEqual([d["external_id"] for d in self.deals()], ["cheap2"])
        self.assertEqual(
            [d["external_id"] for d in self.deals(external_ids={"cheap"})], []
        )
        self.assertEqual(
            [d["external_id"] for d in self.deals(external_ids={"cheap2"})],
            ["cheap2"],
        )

    def test_deal_notification_dedupe(self):
        self.add_market()
        self.add("cheap", 5_500_000)
        self.assertFalse(
            db.has_notification(self.con, "cheap", "deal")
        )
        db.add_notification("cheap", "deal", "текст", False, con=self.con)
        self.con.commit()
        self.assertTrue(db.has_notification(self.con, "cheap", "deal"))


if __name__ == "__main__":
    unittest.main()
