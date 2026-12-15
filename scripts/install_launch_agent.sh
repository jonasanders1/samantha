#!/usr/bin/env bash
# Start the Samantha menu bar app at login.   Remove with: scripts/install_launch_agent.sh --remove
set -euo pipefail
cd "$(dirname "$0")/.."
LABEL="local.samantha.assistant"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [[ "${1:-}" == "--remove" ]]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"; echo "Removed."; exit 0
fi

[[ -x .venv/bin/python ]] || { echo "Run scripts/setup.sh first."; exit 1; }
mkdir -p "$HOME/Library/LaunchAgents" logs
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PWD/.venv/bin/python</string><string>-m</string><string>samantha.menubar</string>
  </array>
  <key>WorkingDirectory</key><string>$PWD</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$PWD/logs/samantha.out.log</string>
  <key>StandardErrorPath</key><string>$PWD/logs/samantha.err.log</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed. Samantha now starts at login. Logs: $PWD/logs/"
echo "macOS will ask for Microphone, Accessibility/Input Monitoring and Automation for $PWD/.venv/bin/python."
