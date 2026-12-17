"""Тесты фильтров: главный риск проекта — тихо перестать ловить нужные лоты."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import filters  # noqa: E402


class FilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = (
            config.PRICE_MIN_VND,
            config.PRICE_MAX_VND,
            config.APPLE_ONLY,
            config.EXCLUDE_WORDS,
        )
        config.PRICE_MIN_VND = 1_000_000
        config.PRICE_MAX_VND = 60_000_000
        config.APPLE_ONLY = True
        config.EXCLUDE_WORDS = []

    def tearDown(self) -> None:
        (
            config.PRICE_MIN_VND,
            config.PRICE_MAX_VND,
            config.APPLE_ONLY,
            config.EXCLUDE_WORDS,
        ) = self._saved

    def check(self, title: str, price: int | None = 10_000_000, category: str = "Điện thoại"):
        return filters.classify(title, category, price)

    def test_plain_iphone(self):
        keep, _ = self.check("Apple iPhone 14 Pro Max 128GB")
        self.assertTrue(keep)

    def test_bold_unicode(self):
        keep, _ = self.check("𝐈𝐏𝐡𝐨𝐧𝐞 𝟏𝟒𝐏𝐥𝐮𝐬 128G 𝐅𝐮𝐥𝐥 𝐌𝐚̀𝐮")
        self.assertTrue(keep)

    def test_short_ip(self):
        keep, _ = self.check("IP 13 Pro Max 128G Quốc tế")
        self.assertTrue(keep)

    def test_bare_model(self):
        keep, _ = self.check("13 Pro Max 256GB màu đẹp")
        self.assertTrue(keep)

    def test_bare_model_not_xiaomi(self):
        keep, _ = self.check("Xiaomi Note 13 Pro 5G 8/256")
        self.assertFalse(keep)

    def test_mac_book_with_space(self):
        keep, _ = self.check("Mac Book Air M2 8/256", price=15_000_000, category="Laptop")
        self.assertTrue(keep)

    def test_mac_air(self):
        keep, _ = self.check("Mac Air M1 2020", price=13_000_000, category="Laptop")
        self.assertTrue(keep)

    def test_ipad(self):
        keep, _ = self.check("Apple iPad Air M2 11 inch", category="Máy tính bảng")
        self.assertTrue(keep)

    def test_watch_and_airpods(self):
        self.assertTrue(self.check("Apple Watch Ultra 2", category="Thiết bị đeo thông minh")[0])
        self.assertTrue(self.check("AirPods Pro 2 like new", category="Tivi, Âm thanh")[0])

    def test_accessory_rejected(self):
        self.assertFalse(self.check("Ốp lưng iPhone 15 Pro Max")[0])
        self.assertFalse(self.check("Dây sạc iPhone", category="Phụ kiện (Màn hình, Chuột...)")[0])

    def test_buyer_rejected(self):
        self.assertFalse(self.check("Cần mua iPhone 13 Pro Max")[0])

    def test_price_bounds(self):
        self.assertFalse(self.check("iPhone 11 64GB", price=500_000)[0])
        self.assertFalse(self.check("iPhone 11 64GB", price=90_000_000)[0])
        self.assertTrue(self.check("iPhone 11 64GB", price=3_000_000)[0])

    def test_no_price_flagged(self):
        keep, flags = self.check("iPhone 12 Pro Max", price=None)
        self.assertTrue(keep)
        self.assertIn(filters.FLAG_LABELS["no_price"], flags)

    def test_lock_and_parts_flagged_not_dropped(self):
        keep, flags = self.check("iPhone 12 Pro Max lock iCloud")
        self.assertTrue(keep)
        self.assertIn(filters.FLAG_LABELS["locked"], flags)

        keep, flags = self.check("iPhone X đã thay màn hình")
        self.assertTrue(keep)
        self.assertIn(filters.FLAG_LABELS["parts"], flags)

    def test_exclude_words(self):
        config.EXCLUDE_WORDS = ["mini"]
        self.assertFalse(self.check("iPhone 13 mini 128GB")[0])

    def test_clean_listing_has_no_flags(self):
        keep, flags = self.check("Apple iPhone 14 Pro 256GB")
        self.assertTrue(keep)
        self.assertEqual(flags, [])

    def test_normalize(self):
        self.assertEqual(filters.normalize("𝐈𝐏𝐡𝐨𝐧𝐞"), "IPhone")


class DealRiskTests(unittest.TestCase):
    def test_clean_text_has_no_risk(self):
        self.assertIsNone(
            filters.deal_risk(
                "Apple iPhone 12 Pro Max 128GB",
                "Máy đẹp, pin 90%, full chức năng, không lock iCloud",
            )
        )

    def test_defect_phrases_found(self):
        cases = [
            "Mất Face ID",
            "màn linh kiện",
            "sọc màn",
            "ICloud không có",
            "bypass",
            "máy bị khóa",
            "bán xác",
            "pin phồng",
            "trả góp 0 đồng",
            "thu cũ đổi mới",
            "màn bị mực",
            "mất cam sau",
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertIsNotNone(filters.deal_risk("iPhone", text))

    def test_negatives_do_not_trigger(self):
        for text in [
            "không lock iCloud",
            "ko icloud",
            "k lock",
            "nguyên bản chưa sửa chữa",
            "mua bán tại nhà",
        ]:
            with self.subTest(text=text):
                self.assertIsNone(filters.deal_risk(text, ""))


if __name__ == "__main__":
    unittest.main()
