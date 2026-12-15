"""Нормализация моделей: от заголовка к ключу аналитики."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import models  # noqa: E402


class ParseTests(unittest.TestCase):
    def test_iphone_full(self):
        self.assertEqual(
            models.parse("Apple iPhone 14 Pro Max 256GB quốc tế"),
            ("iphone 14 pro max", 256),
        )

    def test_iphone_bare_model(self):
        key, storage = models.parse("13 Pro Max 128G pin 90%")
        self.assertEqual(key, "iphone 13 pro max")
        self.assertEqual(storage, 128)

    def test_iphone_short_brand(self):
        self.assertEqual(models.parse("Ip 12 Pro 128gb")[0], "iphone 12 pro")
        self.assertEqual(models.parse("IP 13 Pro Max 256G")[0], "iphone 13 pro max")

    def test_iphone_xs_max(self):
        self.assertEqual(models.parse("iPhone XS Max 64GB")[0], "iphone xs max")

    def test_iphone_se(self):
        self.assertEqual(models.parse("iPhone SE 2020 64GB")[0], "iphone se")

    def test_iphone_plus_short(self):
        self.assertEqual(models.parse("iPhone 7p 128GB")[0], "iphone 7 plus")
        self.assertEqual(models.parse("iPhone 8 Plus 64GB")[0], "iphone 8 plus")

    def test_iphone_air(self):
        self.assertEqual(models.parse("iPhone Air 256GB")[0], "iphone air")

    def test_gib_storage(self):
        self.assertEqual(models.parse("iPhone 14 Pro 128GiB")[1], 128)

    def test_airpods(self):
        self.assertEqual(models.parse("AirPods Pro 2")[0], "airpods pro 2")
        self.assertEqual(models.parse("Apple AirPods 3")[0], "airpods 3")

    def test_watch(self):
        self.assertEqual(models.parse("Apple Watch Series 7 45mm")[0], "apple watch series 7")
        self.assertEqual(models.parse("Apple Watch Ultra 2")[0], "apple watch ultra 2")

    def test_ipad(self):
        self.assertEqual(models.parse("iPad Pro 11 M2 256GB")[0], "ipad pro 11 m2")
        self.assertEqual(models.parse("iPad Gen 9 64GB")[0], "ipad 9")
        self.assertEqual(models.parse("iPad Air 5")[0], "ipad air 5")

    def test_macbook(self):
        self.assertEqual(models.parse("MacBook Air M2 13 inch 256GB")[0], "macbook air 13 m2")
        self.assertEqual(models.parse("MacBook Pro 14 M3 Pro")[0], "macbook pro 14 m3 pro")
        self.assertEqual(models.parse("Mac mini M2")[0], "mac mini")

    def test_macbook_glued_inch_and_ram_not_size(self):
        # «16inch» — размер; «Ram 16GB» — не размер
        self.assertEqual(
            models.parse("MacBook Pro 16inch: M1 Pro/Ram 32GB/512GB")[0],
            "macbook pro 16 m1 pro",
        )
        self.assertEqual(
            models.parse("MacBook Air M2 Ram 16GB/ SSD 512GB")[0],
            "macbook air m2",
        )
        self.assertEqual(
            models.parse("MacBook Air M2 Ram 16GB/ SSD 512GB")[1],
            512,
        )

    def test_macbook_ram_without_word(self):
        # «16GB/512GB» у Mac: 16 — RAM, 512 — накопитель.
        self.assertEqual(models.parse("APPLE MACBOOK AIR 16GB/512GB BẠC")[1], 512)

    def test_macbook_chip_glued_to_suffix(self):
        # «M3PRO/16inch» без пробелов: это MacBook Pro 16 с чипом M3 Pro.
        self.assertEqual(
            models.parse("MACBOOK M3PRO/16inch/18GB/512GB/FULLBOX")[0],
            "macbook pro 16 m3 pro",
        )
        self.assertEqual(
            models.parse("MacBook Pro 16 inch MK183 M1Pro Ram 32GB/512GB")[0],
            "macbook pro 16 m1 pro",
        )

    def test_ambiguous_storage_not_guessed(self):
        # Два разных накопителя в заголовке: непонятно, какой у лота.
        self.assertIsNone(models.parse("iPhone 14 Pro Max 128G-512G")[1])
        self.assertIsNone(models.parse("Apple iPhone 11 64GB/128GB")[1])

    def test_macbook_intel_year(self):
        self.assertEqual(
            models.parse("APPLE MACBOOK AIR 2018 8GB/256GB")[0],
            "macbook air 2018",
        )

    def test_storage_from_body(self):
        key, storage = models.parse("iPhone 15 Pro Max", "Bản 512GB, pin 100%")
        self.assertEqual(key, "iphone 15 pro max")
        self.assertEqual(storage, 512)

    def test_terabyte(self):
        self.assertEqual(models.parse("MacBook Pro 16 M1 1TB")[1], 1024)

    def test_non_apple(self):
        self.assertEqual(models.parse("Samsung Galaxy S23 Ultra 256GB")[0], "")

    def test_garbage_storage_ignored(self):
        self.assertIsNone(models.parse("iPhone 14 Pro Max 3000GB")[1])


if __name__ == "__main__":
    unittest.main()
