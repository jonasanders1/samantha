#!/usr/bin/env bash
# Build ~/Applications/Orbit.app: a menu bar app with no Terminal and no Dock icon.
# It runs `python -m orbit.menubar` from this folder and draws its UI (SwiftUI, scripts/app/ui). Rebuilding changes the app's
# signature, so macOS may ask for its permissions again: only rebuild when needed.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
APP="$HOME/Applications/Orbit.app"
[[ -x .venv/bin/python ]] || { echo "Run scripts/setup.sh first."; exit 1; }

mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" logs
# The app itself: starts the brain (python -m orbit.menubar) and draws its UI natively (scripts/app/ui, SwiftUI).
# Which UI draws is config.yaml's ui.engine: "swift", or "python" (the old PyObjC UI; then this app only launches).
ROOT_SWIFT="$(mktemp -d)/Root.swift"
printf 'enum OrbitRoot { static let path = "%s" }\n' "$ROOT" > "$ROOT_SWIFT"
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos14" -o "$APP/Contents/MacOS/Orbit" scripts/app/ui/*.swift "$ROOT_SWIFT"
# Echo cancelling: mic + a tap of the Mac's own audio (orbit/capture.py). Inside the app so the
# permissions belong to Orbit.
swiftc -O -o "$APP/Contents/MacOS/orbit-capture" scripts/app/orbit_capture.swift
# App icon: logo "Drifting rings" (orbit/brand.py) at every size.
.venv/bin/python -c "from pathlib import Path; from orbit.brand import write_icns; write_icns(Path('$APP/Contents/Resources/Orbit.icns'))"
# Not sandboxed and no hardened runtime, so Location Services needs no entitlement: the NSLocation* texts are enough.
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Orbit</string>
  <key>CFBundleDisplayName</key><string>Orbit</string>
  <key>CFBundleIdentifier</key><string>local.orbit.assistant</string>
  <key>CFBundleExecutable</key><string>Orbit</string>
  <key>CFBundleIconFile</key><string>Orbit</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSContactsUsageDescription</key><string>Orbit learns the names in your contacts so it hears them right. Only names, and they stay on this Mac.</string>
  <key>NSMicrophoneUsageDescription</key><string>Orbit listens for your voice commands. Audio stays on this Mac.</string>
  <key>NSAudioCaptureUsageDescription</key><string>Orbit uses what your Mac is playing (videos, music) to filter it out of the microphone, so it only hears you. Nothing is recorded or sent anywhere.</string>
  <key>NSCameraUsageDescription</key><string>Hand mode and live view (only when you turn them on): Orbit sees your hands and face to move windows or draw on its camera view. Frames are read on this Mac and never kept or sent.</string>
  <key>NSLocationWhenInUseUsageDescription</key><string>Orbit tells you where your Mac is when you ask.</string>
  <key>NSLocationUsageDescription</key><string>Orbit tells you where your Mac is when you ask.</string>
  <key>NSAppleEventsUsageDescription</key><string>Orbit controls apps like Notes, Spotify and System Events when you ask it to.</string>
</dict></plist>
PL
# Sign with the local "Samantha Local Signing" certificate (login keychain) so the app's identity stays the
# same across rebuilds and macOS keeps its permissions (Accessibility, Input Monitoring, Microphone...).
# Without it, fall back to ad-hoc signing (then every rebuild asks for the permissions again).
IDENTITY="$(security find-identity -p codesigning 2>/dev/null | awk '/"Samantha Local Signing"/{print $2; exit}')"
if [[ -n "$IDENTITY" ]]; then
  codesign --force --deep -s "$IDENTITY" -i local.orbit.assistant "$APP"
else
  echo "No 'Samantha Local Signing' certificate: signing ad-hoc (permissions reset on every rebuild)."
  codesign --force --deep -s - "$APP"
fi
echo "Built $APP"
echo "Start it with:  open \"$APP\"   (or from Spotlight: type Orbit)"
