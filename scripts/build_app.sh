#!/usr/bin/env bash
# Build ~/Applications/Samantha.app: a menu bar app with no Terminal and no Dock icon.
# It runs `python -m samantha.menubar` from this folder and draws her UI (SwiftUI, scripts/app/ui). Rebuilding changes the app's
# signature, so macOS may ask for its permissions again: only rebuild when needed.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
APP="$HOME/Applications/Samantha.app"
[[ -x .venv/bin/python ]] || { echo "Run scripts/setup.sh first."; exit 1; }

mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" logs
# The app itself: starts the brain (python -m samantha.menubar) and draws her UI natively (scripts/app/ui, SwiftUI).
# Which UI draws is config.yaml's ui.engine: "swift", or "python" (the old PyObjC UI; then this app only launches).
ROOT_SWIFT="$(mktemp -d)/Root.swift"
printf 'enum SamanthaRoot { static let path = "%s" }\n' "$ROOT" > "$ROOT_SWIFT"
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos14" -o "$APP/Contents/MacOS/Samantha" scripts/app/ui/*.swift "$ROOT_SWIFT"
# Echo cancelling: mic + a tap of the Mac's own audio (samantha/capture.py). Inside the app so the
# permissions belong to Samantha.
swiftc -O -o "$APP/Contents/MacOS/samantha-capture" scripts/app/samantha_capture.swift
# App icon: logo F "voice bars" (samantha/brand.py) at every size.
.venv/bin/python -c "from pathlib import Path; from samantha.brand import write_icns; write_icns(Path('$APP/Contents/Resources/Samantha.icns'))"
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Samantha</string>
  <key>CFBundleDisplayName</key><string>Samantha</string>
  <key>CFBundleIdentifier</key><string>local.samantha.assistant</string>
  <key>CFBundleExecutable</key><string>Samantha</string>
  <key>CFBundleIconFile</key><string>Samantha</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSContactsUsageDescription</key><string>Samantha learns the names in your contacts so she hears them right. Only names, and they stay on this Mac.</string>
  <key>NSMicrophoneUsageDescription</key><string>Samantha listens for your voice commands. Audio stays on this Mac.</string>
  <key>NSAudioCaptureUsageDescription</key><string>Samantha uses what your Mac is playing (videos, music) to filter it out of the microphone, so it only hears you. Nothing is recorded or sent anywhere.</string>
  <key>NSCameraUsageDescription</key><string>Hand mode (only when you turn it on): Samantha watches your hand to move windows. Frames are read on this Mac and never kept or sent.</string>
  <key>NSAppleEventsUsageDescription</key><string>Samantha controls apps like Notes, Spotify and System Events when you ask it to.</string>
</dict></plist>
PL
# Sign with the local "Samantha Local Signing" certificate (login keychain) so the app's identity stays the
# same across rebuilds and macOS keeps its permissions (Accessibility, Input Monitoring, Microphone...).
# Without it, fall back to ad-hoc signing (then every rebuild asks for the permissions again).
IDENTITY="$(security find-identity -p codesigning 2>/dev/null | awk '/"Samantha Local Signing"/{print $2; exit}')"
if [[ -n "$IDENTITY" ]]; then
  codesign --force --deep -s "$IDENTITY" -i local.samantha.assistant "$APP"
else
  echo "No 'Samantha Local Signing' certificate: signing ad-hoc (permissions reset on every rebuild)."
  codesign --force --deep -s - "$APP"
fi
echo "Built $APP"
echo "Start it with:  open \"$APP\"   (or from Spotlight: type Samantha)"
