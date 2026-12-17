#!/bin/bash
# Builds "Offline Translator.app" in ~/Applications (shows up in Launchpad / Spotlight; drag it to the Dock).
# The app runs the program in this folder, so keep this folder where it is.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$HOME/Applications/Offline Translator.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/MacOS/OfflineTranslator" <<EOF
#!/bin/bash
cd "$DIR"
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"
exec "$DIR/.venv/bin/python" -m otranslate.desktop
EOF
chmod +x "$APP/Contents/MacOS/OfflineTranslator"

cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Offline Translator</string>
  <key>CFBundleDisplayName</key><string>Offline Translator</string>
  <key>CFBundleIdentifier</key><string>local.offlinetranslator.app</string>
  <key>CFBundleVersion</key><string>2.0</string>
  <key>CFBundleShortVersionString</key><string>2.0</string>
  <key>CFBundleExecutable</key><string>OfflineTranslator</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSDocumentsFolderUsageDescription</key><string>Saves your translated documents to Documents/Offline Translator.</string>
</dict>
</plist>
EOF

# Icon
if command -v iconutil >/dev/null 2>&1 && [ -f "$DIR/assets/icon.png" ]; then
  SET="$(mktemp -d)/AppIcon.iconset"; mkdir -p "$SET"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$DIR/assets/icon.png" --out "$SET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$DIR/assets/icon.png" --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$SET" -o "$APP/Contents/Resources/AppIcon.icns"
fi
touch "$APP"
echo "Created: $APP"
echo "Open it from Launchpad or Spotlight (type 'Offline Translator'), then right-click its Dock icon → Options → Keep in Dock."
