# Changes

## Secrets, learning, live status (2026-12-15)

- Secrets never reach Claude (`samantha/hidden.py`): API keys, tokens, private keys, passwords, one-time codes,
  card numbers and Norwegian ID numbers become `[SECRET_n]` in the clipboard and browser snapshot, your request,
  every MCP tool result and Bash output (a PostToolUse hook, guard and workers), the guard log and the
  transcript. A copied password-manager entry is hidden whole. Values stay in memory for 10 minutes. She never
  types a placeholder; only her local voice reads a one-time code aloud. Not covered: screenshots, and Claude
  Code's own Read/Grep in workers. Menu > Privacy, or `agent.hide_secrets`.
- She learns about you on her own (`samantha/learn.py`): after a personal exchange, Haiku (on your Claude Code
  login, no tools) notes up to 3 lasting facts in `memory.auto.md`, apart from `memory.md`. Facts holding
  secrets are dropped and instruction-like ones are held aside, never shown to the model. Trim the file from
  Menu > Privacy, or say "forget that ...". `agent.learn`, `agent.learn_model`.
- The live window and menu bar show what she's doing: the tool in use ("Gmail · search threads"), the step
  count, and an effort level (thinking, working, working hard) that speeds up the bars and the icon.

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
