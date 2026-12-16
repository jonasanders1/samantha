#!/bin/zsh
# Echo test: does Orbit stay quiet while the Mac plays people talking?
#
# PLAYS AUDIO THROUGH THE SPEAKERS (about 25 s of talk-show style speech, no "Orbit" in it).
# Run it only when that's OK:  zsh scripts/test_echo.sh
# Orbit.app must be running. Nothing is sent anywhere; results are read from Orbit's own logs.
set -e
cd "$(dirname "$0")/.."
LOG=logs/orbit.log
CAP=logs/capture.csv
TMP=$(mktemp -d)
pgrep -f orbit.menubar >/dev/null || { echo "Start Orbit first (open ~/Applications/Orbit.app)."; exit 1; }

lines=("Good evening and welcome back to the show. Tonight we're talking about the housing market."
       "Thanks for having me. Prices went up again this spring, mostly in the big cities."
       "So what should first-time buyers do right now? Wait, or jump in?"
       "Honestly, it depends on interest rates. Nobody can time the market perfectly."
       "Let's take a quick look at the weather before the break. Rain in the west, sun in the east."
       "And after the break, the best new music of the year. Stay with us.")
voices=("Daniel" "Orbit" "Karen" "Moira" "Daniel" "Orbit")
for i in {1..6}; do say -v "${voices[$i]}" -o "$TMP/$i.aiff" "${lines[$i]}"; done
files=($TMP/*.aiff)

start_log=$(wc -l < "$LOG")
start_cap=$([[ -f $CAP ]] && wc -l < "$CAP" || echo 0)
echo "Playing ~25 s of talk through the speakers..."
for f in $files; do afplay "$f"; sleep 0.3; done
sleep 4
echo
echo "== Orbit's log during the test =="
new=$(tail -n +$((start_log + 1)) "$LOG")
echo "$new" | grep -E "You:|for Orbit|ignored|Echo|capture" || echo "(nothing: Orbit ignored all of it)"
if echo "$new" | grep -q "You:"; then
  echo "RESULT: FAIL - Orbit took something the Mac played as a command."
else
  echo "RESULT: PASS - nothing the Mac played was taken as a command."
fi
if [[ -f $CAP ]]; then
  echo
  echo "== Mic levels (dBFS) while playing: mic before / Mac output / after echo cancelling =="
  tail -n +$((start_cap + 1)) "$CAP" | awk -F, 'NR>0 && $3 > -60 {n++; m+=$2; s+=$3; c+=$4} END {
    if (n) printf "%d s with sound playing: mic %.1f, Mac output %.1f, cleaned %.1f  (removed %.1f dB)\n", n, m/n, s/n, c/n, m/n - c/n;
    else print "No Mac output was captured: echo cancelling may be off (check the log for [capture])." }'
else
  echo "(no logs/capture.csv: echo cancelling isn't running, so only the wake-word gate protected Orbit)"
fi
rm -rf "$TMP"
