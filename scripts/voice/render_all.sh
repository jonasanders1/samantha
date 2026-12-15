#!/bin/zsh
# Renders every candidate voice to ~/samantha/voice-samples (files only, nothing is played).
cd ~/samantha
OUT=voice-samples; PY=.venv/bin/python; R=scripts/voice/render_sample.py
: > $OUT/metrics.jsonl
run() { $PY $R "$@" 2>$OUT/err_$1.txt | grep '^{' >> $OUT/metrics.jsonl || echo "{\"label\": \"$1\", \"error\": \"$(tail -1 $OUT/err_$1.txt | tr -d '\"')\"}" >> $OUT/metrics.jsonl; }
run kokoro_af_heart  mlx-community/Kokoro-82M-bf16 af_heart a
run kokoro_af_bella  mlx-community/Kokoro-82M-bf16 af_bella a
run kokoro_am_michael mlx-community/Kokoro-82M-bf16 am_michael a
run kokoro_bf_emma   mlx-community/Kokoro-82M-bf16 bf_emma b
run kokoro_bm_george_current mlx-community/Kokoro-82M-bf16 bm_george b
run pocket_tts       mlx-community/pocket-tts -
run chatterbox_turbo mlx-community/chatterbox-turbo-8bit -
run kitten_mini      mlx-community/kitten-tts-mini-0.8 -
run soprano          mlx-community/Soprano-1.1-80M-bf16 -
run qwen3_tts_0_6b   mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit -
run csm_1b           mlx-community/csm-1b-8bit -
# macOS built-in voices (Premium/Enhanced ones only if downloaded in System Settings > Accessibility > Spoken Content)
for v in Samantha Daniel Karen; do
  for i in 1 2 3; do
    s=$(sed -n "$((i+0))p" <<'S'
Hi Alex, Globex fix is done: all 42 tests pass and the branch is pushed.
Do you want me to send this to Ola on Slack: I'm running ten minutes late?
It's quarter past nine and you have two meetings tomorrow.
S
)
    say -v $v -o $OUT/macos_${v:l}_$i.wav --data-format=LEI16@24000 "$s"
  done
  # timing for macOS voices: measured separately (whole sentence rendered with say -o)
done
echo done
