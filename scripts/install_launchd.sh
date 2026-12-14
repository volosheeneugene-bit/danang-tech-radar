#!/bin/zsh
# Автозапуск монитора и суточной сводки на macOS через launchd.
#
# Важно: macOS-путь проекта содержит кириллицу, а launchd не умеет запускать
# скрипты по такому пути. Поэтому обёртки кладём в ASCII-каталог ~/.danang-radar,
# а они сами переходят в проект.
#
# Использование: ./scripts/install_launchd.sh
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
WRAP_DIR="$HOME/.danang-radar"
LABEL="com.danang.radar"
DIGEST_LABEL="com.danang.radar.digest"
BACKUP_LABEL="com.danang.radar.backup"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DIGEST_PLIST="$HOME/Library/LaunchAgents/$DIGEST_LABEL.plist"
BACKUP_PLIST="$HOME/Library/LaunchAgents/$BACKUP_LABEL.plist"

mkdir -p "$HOME/Library/LaunchAgents" "$DIR/data" "$WRAP_DIR"

if [ ! -x "$DIR/.venv/bin/python" ]; then
  echo "Сначала запусти ./run.sh — он создаст окружение." >&2
  exit 1
fi

cat > "$WRAP_DIR/run.sh" <<EOF
#!/bin/zsh
set -e
cd "$DIR"

for LOG in data/stdout.log data/stderr.log; do
  if [ -f "\$LOG" ] && [ "\$(stat -f%z "\$LOG")" -gt 10485760 ]; then
    mv -f "\$LOG" "\$LOG.1"
  fi
done

KEEP_AWAKE="\$(grep -E '^KEEP_AWAKE=' .env 2>/dev/null | tail -1 | cut -d= -f2)"
KEEP_AWAKE="\${KEEP_AWAKE:-true}"

if [ "\$KEEP_AWAKE" = "true" ]; then
  exec /usr/bin/caffeinate -is .venv/bin/python main.py --serve
fi
exec .venv/bin/python main.py --serve
EOF

cat > "$WRAP_DIR/digest.sh" <<EOF
#!/bin/zsh
set -e
cd "$DIR"
exec .venv/bin/python main.py --digest
EOF

cat > "$WRAP_DIR/backup.sh" <<EOF
#!/bin/zsh
set -e
cd "$DIR"
exec .venv/bin/python scripts/backup.py
EOF

chmod +x "$WRAP_DIR/run.sh" "$WRAP_DIR/digest.sh" "$WRAP_DIR/backup.sh"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$WRAP_DIR/run.sh</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>StandardOutPath</key><string>$DIR/data/stdout.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/stderr.log</string>
</dict>
</plist>
EOF

cat > "$DIGEST_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$DIGEST_LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$WRAP_DIR/digest.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key><integer>9</integer>
    <key>Minute</key><integer>0</integer>
  </dict>
  <key>StandardOutPath</key><string>$DIR/data/digest.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/digest.log</string>
</dict>
</plist>
EOF

cat > "$BACKUP_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$BACKUP_LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$WRAP_DIR/backup.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key><integer>3</integer>
    <key>Minute</key><integer>30</integer>
  </dict>
  <key>StandardOutPath</key><string>$DIR/data/backup.log</string>
  <key>StandardErrorPath</key><string>$DIR/data/backup.log</string>
</dict>
</plist>
EOF

launchctl unload "$PLIST" 2>/dev/null || true
launchctl unload "$DIGEST_PLIST" 2>/dev/null || true
launchctl unload "$BACKUP_PLIST" 2>/dev/null || true
launchctl load "$PLIST"
launchctl load "$DIGEST_PLIST"
launchctl load "$BACKUP_PLIST"

echo "Установлено:"
echo "  монитор: $PLIST"
echo "  сводка:  $DIGEST_PLIST (каждый день в 09:00)"
echo "  бэкап:   $BACKUP_PLIST (каждый день в 03:30)"
echo "  обёртки: $WRAP_DIR"
echo
echo "Дашборд: http://127.0.0.1:8090"
echo "Логи:    $DIR/data/stdout.log"
echo "Статус:  launchctl list | grep danang"
echo
echo "Остановить:  launchctl unload $PLIST $DIGEST_PLIST $BACKUP_PLIST"
