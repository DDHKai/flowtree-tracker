#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_NAME="FlowTree HUD.app"
APP_DIR="$PROJECT_DIR/$APP_NAME"
BIN_DIR="$APP_DIR/Contents/MacOS"

echo "正在编译原生 macOS 菜单栏悬浮窗: $APP_NAME ..."
mkdir -p "$BIN_DIR"

swiftc -O \
  "$SCRIPT_DIR/FlowTreeHUD.swift" \
  -framework Cocoa \
  -framework WebKit \
  -o "$BIN_DIR/FlowTreeHUD"

cat > "$APP_DIR/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>FlowTree HUD</string>
  <key>CFBundleDisplayName</key>
  <string>FlowTree HUD</string>
  <key>CFBundleIdentifier</key>
  <string>com.ddhkai.flowtree.hud</string>
  <key>CFBundleVersion</key>
  <string>2.1.0</string>
  <key>CFBundleShortVersionString</key>
  <string>2.1.0</string>
  <key>CFBundleExecutable</key>
  <string>FlowTreeHUD</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
PLIST

echo "✅ 编译完成: $APP_DIR"
