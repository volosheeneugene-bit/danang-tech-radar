#!/bin/zsh
# Обёртка для ручного/launchd-запуска: держит Mac активным, следит за логами.
set -e
cd "$(dirname "$0")/.."

for LOG in data/stdout.log data/stderr.log; do
  if [ -f "$LOG" ] && [ "$(stat -f%z "$LOG")" -gt 10485760 ]; then
    mv -f "$LOG" "$LOG.1"
  fi
done

KEEP_AWAKE="$(grep -E '^KEEP_AWAKE=' .env 2>/dev/null | tail -1 | cut -d= -f2)"
KEEP_AWAKE="${KEEP_AWAKE:-true}"

if [ "$KEEP_AWAKE" = "true" ]; then
  # -i: не засыпать от простоя, -s: не спать при питании от сети.
  exec /usr/bin/caffeinate -is .venv/bin/python main.py --serve
fi

exec .venv/bin/python main.py --serve
