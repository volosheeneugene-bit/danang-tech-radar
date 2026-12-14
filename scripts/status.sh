#!/bin/zsh
# Быстрый отчёт о здоровье: launchd, покрытие опросов, последние проходы.
set -e
cd "$(dirname "$0")/.."

echo "== launchd =="
launchctl list | grep danang || echo "не установлен: ./scripts/install_launchd.sh"

echo
echo "== монитор =="
.venv/bin/python - <<'PY'
from datetime import datetime

import config
import db

s = db.stats()
d = db.poll_digest(24)


def t(ms):
    return datetime.fromtimestamp(ms / 1000).strftime("%d.%m %H:%M:%S") if ms else "—"


print(f"объявлений в базе : {s['total']} (за 24 ч {s['last_24h']})")
print(f"опросов за 24 ч   : {d['polls']} / {d['expected']}  ({d['coverage']}%)")
print(f"ошибок за 24 ч    : {d['polls'] - d['polls_ok']}")
print(f"последний опрос   : {t(s['last_poll_at'])}")
print(f"размер базы       : {d['db_size_mb']} МБ")
print(f"интервал          : {config.POLL_INTERVAL_MIN} мин")
if s["last_error"]:
    print(f"последняя ошибка  : {s['last_error']}")
if d["coverage"] < 80:
    print("ВНИМАНИЕ: меньше 80% опросов — Mac спал или сервис падал")
PY

echo
echo "== последние проходы =="
.venv/bin/python - <<'PY'
from datetime import datetime

import db

con = db.connect()
try:
    rows = con.execute(
        "SELECT at, ok, fetched, kept, new_count, duration_ms, error"
        " FROM polls ORDER BY at DESC LIMIT 8"
    ).fetchall()
finally:
    con.close()

for r in rows:
    when = datetime.fromtimestamp(r["at"] / 1000).strftime("%d.%m %H:%M")
    mark = "ok " if r["ok"] else "ERR"
    err = f"  {r['error'][:60]}" if r["error"] else ""
    print(
        f"{when}  {mark}  получено {r['fetched']:>3}  "
        f"фильтр {r['kept']:>3}  новых {r['new_count']:>2}  "
        f"{r['duration_ms']:>5} мс{err}"
    )
PY

echo
echo "== лог =="
tail -5 data/monitor.log 2>/dev/null || echo "лога пока нет"

echo
echo "дашборд: http://127.0.0.1:8090"
