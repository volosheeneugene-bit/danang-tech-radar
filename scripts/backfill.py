"""Одноразовое заполнение полей у старых записей.

Модель можно восстановить из заголовка и описания — это не требует площадки.
`list_id`, состояние и магазин восстановить нельзя: Chợ Tốt не отдаёт
соответствие `ad_id → list_id`, а старые ответы API мы не сохраняли.

Запуск: .venv/bin/python scripts/backfill.py [--dry-run] [--all]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
import models  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--all", action="store_true",
        help="перепарсить модель у всех записей, а не только у пустых",
    )
    args = parser.parse_args()

    con = db.connect()
    where = "" if args.all else "WHERE model_key = ''"
    rows = con.execute(
        f"SELECT id, title, body, model_key, storage_gb FROM listings {where}"
    ).fetchall()

    filled = 0
    for row in rows:
        key, storage = models.parse(row["title"] or "", row["body"] or "")
        if not key:
            continue
        filled += 1
        if args.dry_run:
            print(f"[dry] {row['id']}: {key} {storage or ''}")
            continue
        con.execute(
            "UPDATE listings SET model_key = ?, storage_gb = COALESCE(?, storage_gb)"
            " WHERE id = ?",
            (key, storage, row["id"]),
        )

    if not args.dry_run:
        con.commit()
    con.close()
    print(f"{'найдено' if args.dry_run else 'заполнено'}: {filled} из {len(rows)}")


if __name__ == "__main__":
    main()
