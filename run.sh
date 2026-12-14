#!/bin/zsh
# Запуск монитора + дашборда одной командой.
set -e
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  echo "Первый запуск: создаю окружение…"
  uv venv .venv
  uv pip install --python .venv/bin/python -r requirements.txt
fi

exec .venv/bin/python main.py --serve "$@"
