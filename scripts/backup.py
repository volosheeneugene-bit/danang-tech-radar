"""Бэкап базы: снимок SQLite → gzip → в Telegram и локальную папку.

Запускается раз в сутки таймером systemd или вручную:
    python scripts/backup.py
"""

from __future__ import annotations

import gzip
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

import config  # noqa: E402

KEEP = 14  # сколько локальных копий хранить


def snapshot(dst: Path) -> None:
    if not Path(config.DB_PATH).exists():
        raise SystemExit(f"База не найдена: {config.DB_PATH}")
    src = sqlite3.connect(config.DB_PATH)
    out = sqlite3.connect(dst)
    try:
        with out:
            src.backup(out)
    finally:
        out.close()
        src.close()


def send_to_telegram(path: Path) -> bool:
    if not config.TG_ENABLED:
        print("Telegram отключён (TG_ENABLED=false) — копия остаётся только локально")
        return False
    if not (config.TG_BOT_TOKEN and config.TG_CHAT_ID) or config.DRY_RUN:
        print("Telegram не настроен — копия остаётся только локально")
        return False

    url = f"https://api.telegram.org/bot{config.TG_BOT_TOKEN}/sendDocument"
    caption = f"Бэкап базы · {time.strftime('%d.%m.%Y %H:%M')}"
    try:
        with path.open("rb") as fh:
            resp = requests.post(
                url,
                data={"chat_id": config.TG_CHAT_ID, "caption": caption},
                files={"document": (path.name, fh, "application/gzip")},
                timeout=120,
            )
    except requests.RequestException as exc:
        print(f"Telegram: ошибка отправки — {exc}")
        return False

    if resp.status_code != 200:
        print(f"Telegram: HTTP {resp.status_code} — {resp.text[:200]}")
        return False
    return True


def rotate(folder: Path) -> None:
    files = sorted(folder.glob("listings-*.db.gz"), key=lambda p: p.name)
    for old in files[:-KEEP]:
        old.unlink(missing_ok=True)


def main() -> None:
    folder = Path(config.DB_PATH).parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)

    stamp = time.strftime("%Y%m%d-%H%M")
    raw = folder / f"listings-{stamp}.db"
    gz = folder / f"listings-{stamp}.db.gz"

    snapshot(raw)
    with raw.open("rb") as fin, gzip.open(gz, "wb") as fout:
        shutil.copyfileobj(fin, fout)
    raw.unlink()

    sent = send_to_telegram(gz)
    rotate(folder)

    size = gz.stat().st_size
    size_str = f"{size / 1024 / 1024:.1f} МБ" if size >= 1024 * 1024 else f"{size / 1024:.0f} КБ"
    print(f"бэкап: {gz.name} ({size_str}), Telegram: {'да' if sent else 'нет'}")


if __name__ == "__main__":
    main()
