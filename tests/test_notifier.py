"""Тесты сводки догона: порядок, экранирование, «ещё N»."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import notifier  # noqa: E402
from sources.base import Listing  # noqa: E402


def make_listing(n: int, title: str, price: int | None) -> Listing:
    return Listing(
        source="chotot",
        external_id=str(n),
        title=title,
        price=price,
        url=f"https://www.chotot.com/{n}.htm",
        location="Quận Hải Châu",
        posted_at=1_700_000_000_000,
        category="Điện thoại",
        body="",
        seller="",
    )


class CatchupFormatTests(unittest.TestCase):
    def setUp(self) -> None:
        self.items = [
            (make_listing(1, "Apple iPhone 14 Pro 256GB", 18_000_000), "new", None, []),
            (make_listing(2, "Apple iPhone 12 64GB", 6_000_000), "new", None, []),
            (make_listing(3, "Apple iPad Gen 9", 5_000_000), "new", None, []),
            (make_listing(4, "Apple Watch S7", 3_000_000), "price_changed", 4_000_000, []),
        ]

    def test_cheapest_first_and_counts(self) -> None:
        text = notifier.format_catchup(self.items, gap_minutes=492, fetched=500)
        self.assertIn("Новых: <b>3</b>", text)
        self.assertIn("цена изменилась: 1", text)
        self.assertIn("8 ч 12 мин", text)
        # самые дешёвые — первыми
        self.assertLess(text.index("iPad Gen 9"), text.index("iPhone 12"))
        self.assertLess(text.index("iPhone 12"), text.index("14 Pro"))

    def test_limit_and_rest(self) -> None:
        text = notifier.format_catchup(self.items, gap_minutes=60, limit=2)
        self.assertIn("ещё 1", text)

    def test_html_is_escaped(self) -> None:
        items = [
            (make_listing(9, "<script>alert(1)</script> iPhone", 7_000_000), "new", None, []),
        ]
        text = notifier.format_catchup(items, gap_minutes=30)
        self.assertNotIn("<script>", text)
        self.assertIn("&lt;script&gt;", text)

    def test_plain_has_url(self) -> None:
        text = notifier.format_catchup_plain(self.items, gap_minutes=90)
        self.assertIn("https://www.chotot.com/3.htm", text)
        self.assertIn("1 ч 30 мин", text)

    def test_gap_formats(self) -> None:
        self.assertEqual(notifier._fmt_gap(9), "9 мин")
        self.assertEqual(notifier._fmt_gap(60), "1 ч")
        self.assertEqual(notifier._fmt_gap(135), "2 ч 15 мин")
        self.assertEqual(notifier._fmt_gap(24 * 60), "1 дн")
        self.assertEqual(notifier._fmt_gap(24 * 60 + 60), "1 дн 1 ч")


class MarketNoteTests(unittest.TestCase):
    def test_below_median_is_hot(self) -> None:
        listing = make_listing(1, "iPhone 13 128GB", 8_000_000)
        listing.median_price = 10_000_000
        listing.deal_percent = -20.0
        text = notifier.format_plain(listing)
        self.assertIn("🔥 ниже медианы на 20%", text)
        self.assertIn("10.000.000 ₫", text)

    def test_above_median(self) -> None:
        listing = make_listing(2, "iPhone 13 128GB", 12_000_000)
        listing.median_price = 10_000_000
        listing.deal_percent = 20.0
        text = notifier.format_plain(listing)
        self.assertIn("📈 на 20% выше медианы", text)

    def test_no_median_no_line(self) -> None:
        listing = make_listing(3, "iPhone 13 128GB", 9_000_000)
        self.assertNotIn("медиан", notifier.format_plain(listing))


class DealAlertTests(unittest.TestCase):
    def setUp(self) -> None:
        self.deal = {
            "external_id": "deals1",
            "title": "Apple iPhone 12 Pro Max 128GB",
            "price": 5_700_000,
            "url": "https://www.chotot.com/1.htm",
            "location": "Quận Hải Châu",
            "posted_at": 1_700_000_000_000,
            "category": "Điện thoại",
            "model_key": "iphone 12 pro max",
            "storage_gb": 128,
            "body": "Máy đẹp, full chức năng",
            "flags": [],
            "seller": "Nguyen Van A",
            "median_price": 8_150_000,
            "p25": 6_675_000,
            "p75": 9_000_000,
            "samples": 12,
            "discount_vnd": 2_450_000,
            "deal_percent": -30.1,
        }

    def test_html_contains_market_numbers(self) -> None:
        text = notifier.format_deal(self.deal)
        self.assertIn("Аномально дешево", text)
        self.assertIn("ниже медианы на 30%", text)
        self.assertIn("12 лотов", text)
        self.assertIn("Экономия", text)
        self.assertIn("2.450.000", text)
        self.assertIn("P25–P75", text)
        self.assertIn("https://www.chotot.com/1.htm", text)

    def test_old_price_shown(self) -> None:
        text = notifier.format_deal_plain(self.deal, old_price=8_000_000)
        self.assertIn("Цена упала", text)
        self.assertIn("8.000.000", text)
        self.assertIn("5.700.000", text)

    def test_send_deal_logs_notification(self) -> None:
        import tempfile
        from pathlib import Path
        import db

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "n.db"
            db.init_db(path)
            con = db.connect(path)
            try:
                notifier.send_deal(self.deal, con=con)
                con.commit()
                rows = db.recent_notifications(5, path)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["kind"], "deal")
                self.assertEqual(rows[0]["external_id"], "deals1")
                self.assertIn("ниже медианы на 30%", rows[0]["text"])
            finally:
                con.close()


if __name__ == "__main__":
    unittest.main()
