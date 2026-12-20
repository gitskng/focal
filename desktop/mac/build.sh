#!/usr/bin/env bash
# Builds native macOS Focal.app (AppKit + WKWebView).
# Local install:   bash build.sh
# Release DMG:     bash build.sh output release
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
OUT="${1:-/Applications}"
DMG_DIR="${2:-}"
ARCH="$(uname -m)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

APP="$STAGE/Focal.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$SRC/Info.plist" "$APP/Contents/Info.plist"

ICONSET="$STAGE/Focal.iconset"
mkdir -p "$ICONSET"
for sz in 16 32 128 256 512; do
  sips -z "$sz" "$sz" "$SRC/icon_1024.png" --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
  sz2=$((sz * 2))
  sips -z "$sz2" "$sz2" "$SRC/icon_1024.png" --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/Focal.icns"

echo "Compiling Focal.app for macOS ($ARCH)..."
swiftc -swift-version 5 -O -target "$ARCH-apple-macosx13.0" \
  "$SRC/Focal.swift" -o "$APP/Contents/MacOS/Focal"

plutil -lint "$APP/Contents/Info.plist" >/dev/null
codesign --force --deep -s - "$APP"
codesign --verify --strict --deep "$APP"

if [ -n "$DMG_DIR" ]; then
  mkdir -p "$OUT" "$DMG_DIR"
  ditto "$APP" "$OUT/Focal.app"
  DMG_STAGE="$STAGE/dmg"
  mkdir -p "$DMG_STAGE"
  ditto "$APP" "$DMG_STAGE/Focal.app"
  ln -s /Applications "$DMG_STAGE/Applications"
  DMG_PATH="$DMG_DIR/Focal-macOS-$ARCH.dmg"
  hdiutil create -quiet -srcfolder "$DMG_STAGE" -volname "Focal" -format UDZO "$DMG_PATH"
  hdiutil verify -quiet "$DMG_PATH"
  echo "Built release disk image -> $DMG_PATH"
else
  DEST="$OUT/Focal.app"
  if [ ! -w "$OUT" ]; then
    mkdir -p "$HOME/Applications"
    DEST="$HOME/Applications/Focal.app"
  fi
  rm -rf "$DEST"
  ditto "$APP" "$DEST"
  echo "Installed native macOS applet -> $DEST"
fi
