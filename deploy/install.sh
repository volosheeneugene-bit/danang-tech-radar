#!/usr/bin/env bash
# Установка на чистый Ubuntu/Debian VPS.
# Предполагается, что код уже лежит в /opt/market-monitor (см. deploy/README.md).
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/market-monitor}"
APP_USER="${APP_USER:-radar}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Запусти через sudo." >&2
  exit 1
fi

if [ ! -f "$APP_DIR/main.py" ]; then
  echo "Код не найден в $APP_DIR. Сначала скопируй проект." >&2
  exit 1
fi

echo "1/5  системные пакеты"
apt-get update -y -qq
apt-get install -y -qq python3 python3-venv python3-pip curl ca-certificates

echo "2/5  пользователь $APP_USER"
if ! id -u "$APP_USER" >/dev/null 2>&1; then
  useradd --system --create-home --shell /bin/bash "$APP_USER"
fi
mkdir -p "$APP_DIR/data"
chown -R "$APP_USER:$APP_USER" "$APP_DIR"

echo "3/5  виртуальное окружение"
if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
  sudo -u "$APP_USER" python3 -m venv "$APP_DIR/.venv"
fi
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q --upgrade pip
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

echo "4/5  сервис"
install -m 644 "$APP_DIR/deploy/market-monitor.service" /etc/systemd/system/market-monitor.service
systemctl daemon-reload
systemctl enable --now market-monitor

echo "5/5  ежедневный бэкап"
install -m 644 "$APP_DIR/deploy/backup.service" /etc/systemd/system/backup.service
install -m 644 "$APP_DIR/deploy/backup.timer" /etc/systemd/system/backup.timer
systemctl daemon-reload
systemctl enable --now backup.timer

echo
echo "Готово."
echo "Статус:  systemctl status market-monitor"
echo "Логи:    journalctl -u market-monitor -f"
echo "Тест ТГ: sudo -u $APP_USER $APP_DIR/.venv/bin/python $APP_DIR/main.py --test-tg"
echo "Дашборд: http://127.0.0.1:8090 (локально) — снаружи через Tailscale или SSH-туннель"
