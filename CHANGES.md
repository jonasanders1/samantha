# Changes

## First public release (2026-12-15)

Samantha is a local voice assistant for macOS: speech recognition, wake word and text to speech run on the Mac,
and the thinking runs through the Claude Agent SDK on your own Claude Code login (no API keys).

- Personal data moved out of the code into `~/Library/Application Support/Samantha` (`samantha/profile.py`):
  profile, memory, routing, learned rules, vocabulary, settings and logs. The repo has only templates.
- Work areas ("projects") and which tool accounts belong to each come from `profile.yaml`; a worker only gets
  its area's tools.
- The IMAP/SMTP mail tools are `imap_mail_*`; the account's label comes from the profile.
- `scripts/check_private.py`: a pre-commit check for personal words and secrets.
- Using Mac apps: background mode (the default: apps stay behind, the mouse never moves) and watch mode (apps
  come forward, a marker shows each click); the user's touch pauses her while she drives the real mouse and
  keyboard, and a double Esc stops her.

The history before this release is kept privately.
