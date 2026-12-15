"""Восстанавливает list_id у старых записей, если объявление ещё в ленте.

До исправления ссылок мы сохраняли только ad_id. Если объявление всё ещё
висит на Chợ Tốt, текущая выдача содержит и ad_id, и list_id — по ad_id
можно вернуть рабочую ссылку и включить проверку «продано».

Запуск:
    .venv/bin/python scripts/backfill_list_id.py --dry-run
    .venv/bin/python scripts/backfill_list_id.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import db  # noqa: E402
from sources.chotot import fetch_listings  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--pages", type=int, default=10, help="сколько страниц ленты просмотреть"
    )
    args = parser.parse_args()

    listings = fetch_listings(pages=max(1, args.pages))
    by_external = {x.external_id: x for x in listings if x.list_id}
    print(f"в ленте объявлений с list_id: {len(by_external)}")

    con = db.connect()
    try:
        rows = con.execute(
            "SELECT id, external_id, title FROM listings WHERE list_id = ''"
        ).fetchall()
        print(f"записей без list_id: {len(rows)}")

        fixed = 0
        for row in rows:
            found = by_external.get(row["external_id"])
            if not found:
                continue
            url = f"https://www.chotot.com/{found.list_id}.htm"
            print(f"[{'dry' if args.dry_run else 'ok'}] {row['id']}: "
                  f"{found.list_id} | {(row['title'] or '')[:60]}")
            if not args.dry_run:
                con.execute(
                    "UPDATE listings SET list_id = ?, url = ? WHERE id = ?",
                    (found.list_id, url, row["id"]),
                )
            fixed += 1

        if not args.dry_run:
            con.commit()
        print(f"восстановлено: {fixed} из {len(rows)}, "
              f"осталось без list_id: {len(rows) - fixed}")
    finally:
        con.close()


if __name__ == "__main__":
    main()
