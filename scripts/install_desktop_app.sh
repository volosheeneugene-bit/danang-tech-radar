#!/bin/zsh
# Ставит две «приложение-подобные» точки входа для пользователя:
#   1) ~/Desktop/Da Nang Radar.app — двойной клик открывает дашборд
#      (если сервис не отвечает, сначала пробует его поднять);
#   2) иконку в меню-баре (справа сверху): статус опросов/ошибок,
#      кнопки дашборда, аналитики, ленты, перезапуска/остановки монитора.
#      Меню-приложение запускается при входе через launchd.
#
# Перезапуск после правок: ./scripts/install_desktop_app.sh

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
DESKTOP_APP="$HOME/Desktop/Da Nang Radar.app"
MENU_HOME="$HOME/.danang-radar"
MENU_APP="$MENU_HOME/DanangRadarMenu.app"
MENU_PLIST_ID="com.danang.radar.menu"
MENU_PLIST="$HOME/Library/LaunchAgents/$MENU_PLIST_ID.plist"
UID_NUM="$(id -u)"

# ---------------------------------------------------------------- иконка
ICON_TMP="$(mktemp -d)"
trap 'rm -rf "$ICON_TMP"' EXIT
python3 "$PROJECT_DIR/scripts/menubar/make_icon.py" "$ICON_TMP/icon.png"

make_icns() {
  local dest="$1"
  local set_dir="$ICON_TMP/AppIcon.iconset"
  rm -rf "$set_dir"; mkdir -p "$set_dir"
  local sz
  for sz in 16 32 128 256 512; do
    sips -z "$sz" "$sz" "$ICON_TMP/icon.png" --out "$set_dir/icon_${sz}x${sz}.png" >/dev/null
  done
  # @2x варианты (iconutil требует именно эти имена и размеры)
  sips -z 32 32     "$ICON_TMP/icon.png" --out "$set_dir/icon_16x16@2x.png"   >/dev/null
  sips -z 64 64     "$ICON_TMP/icon.png" --out "$set_dir/icon_32x32@2x.png"   >/dev/null
  sips -z 256 256   "$ICON_TMP/icon.png" --out "$set_dir/icon_128x128@2x.png" >/dev/null
  sips -z 512 512   "$ICON_TMP/icon.png" --out "$set_dir/icon_256x256@2x.png" >/dev/null
  sips -z 1024 1024 "$ICON_TMP/icon.png" --out "$set_dir/icon_512x512@2x.png" >/dev/null
  iconutil -c icns "$set_dir" -o "$dest"
}

# ------------------------------------------------- приложение на столе
rm -rf "$DESKTOP_APP"
mkdir -p "$DESKTOP_APP/Contents/MacOS" "$DESKTOP_APP/Contents/Resources"
make_icns "$DESKTOP_APP/Contents/Resources/AppIcon.icns"

cat > "$DESKTOP_APP/Contents/MacOS/launcher" <<'EOS'
#!/bin/zsh
# Если дашборд не отвечает — сервис, видимо, остановлен: пробуем поднять.
if ! curl -sf -m 2 http://127.0.0.1:8090/health >/dev/null 2>&1; then
  launchctl kickstart -k "gui/$(id -u)/com.danang.radar" >/dev/null 2>&1
  sleep 2
fi
open "http://127.0.0.1:8090"
EOS
chmod +x "$DESKTOP_APP/Contents/MacOS/launcher"

cat > "$DESKTOP_APP/Contents/Info.plist" <<'EOS'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Da Nang Radar</string>
  <key>CFBundleDisplayName</key><string>Дананг Радар</string>
  <key>CFBundleIdentifier</key><string>com.danang.radar.launcher</string>
  <key>CFBundleExecutable</key><string>launcher</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
EOS

# ------------------------------------------- приложение в меню-баре
mkdir -p "$MENU_APP/Contents/MacOS" "$MENU_APP/Contents/Resources"
make_icns "$MENU_APP/Contents/Resources/AppIcon.icns"

# Подставляем локальные пути: исходник Swift остаётся переносимым.
SWIFT_TMPDIR="$(mktemp -d)"
SWIFT_SRC="$SWIFT_TMPDIR/main.swift"
trap 'rm -rf "$ICON_TMP" "${SWIFT_TMPDIR:-}"' EXIT
sed \
  -e "s|__DANANG_PROJECT_DIR__|$PROJECT_DIR|g" \
  -e "s|__DANANG_SERVICE_PLIST__|$HOME/Library/LaunchAgents/com.danang.radar.plist|g" \
  "$PROJECT_DIR/scripts/menubar/main.swift" > "$SWIFT_SRC"

swiftc -swift-version 5 -O \
  -o "$MENU_APP/Contents/MacOS/DanangMenu" \
  "$SWIFT_SRC"

cat > "$MENU_APP/Contents/Info.plist" <<'EOS'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>DanangRadarMenu</string>
  <key>CFBundleDisplayName</key><string>Дананг Радар — меню</string>
  <key>CFBundleIdentifier</key><string>com.danang.radar.menu</string>
  <key>CFBundleExecutable</key><string>DanangMenu</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
EOS

# Автозапуск меню-приложения при входе (KeepAlive выключен: «Выйти из меню» должно работать)
cat > "$MENU_PLIST" <<EOS
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$MENU_PLIST_ID</string>
  <key>ProgramArguments</key>
  <array>
    <string>$MENU_APP/Contents/MacOS/DanangMenu</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Interactive</string>
</dict>
</plist>
EOS

plutil -lint "$DESKTOP_APP/Contents/Info.plist" "$MENU_APP/Contents/Info.plist" "$MENU_PLIST" >/dev/null
launchctl bootout "gui/$UID_NUM/$MENU_PLIST_ID" 2>/dev/null || true
sleep 1
# Если bootout не сработал (сервис уже загружен) — просто перезапускаем на месте.
launchctl bootstrap "gui/$UID_NUM" "$MENU_PLIST" 2>/dev/null \
  || launchctl kickstart -k "gui/$UID_NUM/$MENU_PLIST_ID"
sleep 2

echo "Готово:"
echo "  • На рабочем столе: «Da Nang Radar» — двойной клик открывает дашборд."
echo "    Перетащи на Dock, чтобы закрепить."
echo "  • В меню-баре (справа сверху) появилась антенна 📡 — клик покажет статус и кнопки."
echo "  • Меню-приложение само стартует при входе в Mac."
