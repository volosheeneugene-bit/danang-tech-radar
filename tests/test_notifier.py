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


if __name__ == "__main__":
    unittest.main()
