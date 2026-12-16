# Changes

## Live view (2026-12-16)

- "Put my name above my head", "show how many fingers I hold up", "put a hat on me": Orbit opens its own small
  always-on-top camera window (mirrored like a selfie) and draws what was asked so it follows your face and hands
  in real time. The model composes it from a small spec (text with live variables and conditions, props, shapes,
  anchors such as face_top or right_hand), so new combinations need no code; bad specs come back as a list of
  exact errors. Tools: live_view, live_view_update (by id), live_view_stop, live_view_state (numbers only).
- On-device Apple Vision (hand pose and face rectangles) at 15 fps on 640x480 frames; finger counts are
  smoothed so they don't flicker. Frames never leave the Mac and are never written anywhere.
- The camera is only on while the window shows: Esc, "stop the live view", the window's close button, two
  minutes with nobody in the picture, 30 minutes without a change, or quitting Orbit turn it off.

## Samantha is now Orbit (2026-12-16)

- New name everywhere: the `orbit` package (`python -m orbit`), Orbit.app with bundle id `local.orbit.assistant`
  (still signed with the "Samantha Local Signing" certificate), `orbit-capture`, the in-process MCP server `orbit`
  (tools `mcp__orbit__*`), `ORBIT_HOME` / `ORBIT_LOG_DIR`, and "it" instead of "she".
- Wake word "Hey Orbit": a new detector (`orbit/models/hey_orbit.npz`) trained the same way as before; the speech
  model's check now looks for "orbit".
- Logo "Drifting rings": three rings and a moon. Orange on the dark tile for the app icon and windows; a template
  image in the menu bar, where the rings drift with your voice while listening.
- Messages to people end with "Sent hands-free" ("no tag" still skips it once).
- The owner's folder moves from `Application Support/Samantha` to `Application Support/Orbit` on the first start;
  the old name in its text files is updated there (a local git repo, so it can be undone). Keychain items keep
  their `samantha-*` service names so no login is lost.

## Guide mode and the companion (2026-12-16)

- Guide mode: "how do I...", "where is...", "show me where...", "guide me", "just show me" make her answer out
  loud and point at the spot instead of acting: ui_guide draws boxes, circles, arrows with labels, numbered steps
  and a short answer card on the controls from ui_look (screen points only as a fallback). Drawings fade after a
  few seconds unless kept. For that request her own UI steps that act are refused in uiax itself (tasks are not
  affected); the menu's new "Guide" mode refuses them for everyone until switched back.
- The companion: a small mark in Samantha's look that shows listening, thinking (by the pointer), working (it
  flies to the control she acts on, with a short trail; in background mode the only sign of where she works),
  paused (amber), error (one shake and a few words) and done. Reduce Motion turns off flight, trail and shake.
  Menu: Working in apps > Show companion (on). It takes the place of the watch-mode ring.
- `scripts/freefall_ui_samples.py` renders the pill, every guide drawing and every companion state over a made-up
  window into `samples/ui/freefall/`.
- After Freefall's drawing and companion code (MIT, see THIRD_PARTY_NOTICES.md).

## One worker at a time on the mouse and keyboard (2026-12-16)

- Background tasks still run side by side and Samantha stays free to talk, but only one of them drives the Mac's
  UI at a time: every ui_ step that sends input (click, type, key, menu, scroll, draw, click_xy, fill, set, focus,
  ui_do) and every instant command holds a file lock (flock in the run folder, so separate processes too; a crash
  lets go at once). Reads (ui_look), opening apps, MCP tools, the shell and the web never wait for it.
- A task that finds the screen taken waits in its own thread (up to 2 minutes, "Another task is using the
  screen; waiting"); the guard and instant commands wait at most 5 s and then say who has the screen. Task lists
  show who is using the screen and who waits. After Freefall's acting lock (MIT, see THIRD_PARTY_NOTICES.md).

## Confirmation pill at the control (2026-12-16)

- When a UI step needs a yes (uiax.risk), a small pill in Samantha's look appears right at the button or field
  she is about to press ("Press Send", Cancel, Yes). No countdown, nothing runs by itself; voice yes/no and the
  floating question card work as before, and the pill closes when the question is answered any way. After
  Freefall's ConfirmPill (MIT, see THIRD_PARTY_NOTICES.md).

## Instant commands in the app in front (2026-12-16)

- No model for: scroll up/down [N] / a bit / a lot, "again" and "a little more" (the last scroll, or half of it,
  within 15 s), next/previous tab, zoom in/out, "press cmd+t" / "press return", "type <text>", "open <App>"
  (only an installed app by that exact name) and "open <domain or URL>". They act in the app in front with the
  uiax helpers, in the current mode, and go through the same risk gate as the ui_ tools ("press return" in a
  chat app asks). Anything that reads like a task goes to Claude. Adapted from Freefall (MIT, see
  THIRD_PARTY_NOTICES.md).

## Type to Samantha (2026-12-15)

- Cmd+Shift+Space or the menu turns the "You" line of the live window into a text field. Typed text is handled like speech, interrupts her,
  answers yes/no questions, and teaches the vocabulary a name she misheard in the request before. A question in
  her answer to a typed message reopens the text field instead of the mic.

## Norwegian speech, remembered permissions, tone of voice (2026-12-15)

- Norwegian speech in, English voice out: low-confidence Parakeet transcripts are heard again by NB-Whisper
  small (tested: 6 of 6 Norwegian clips right, English untouched, +0.5 s only for Norwegian). Vocabulary
  words are passed as a hint, so names like Linear and Fiken come out right.
- Drafts default to Norwegian unless the thread says otherwise; Norwegian drafts are read back in English.
- Standing permissions (`grants.py`, `rules/permissions.yaml`, voice tool `permissions`): sending, deleting
  and paying always ask; any other yes is kept.
- `me/tone-of-voice.md` (personal folder) is read with the other notes about the user.

## She learns from her mistakes, and the owner's folder gets a layout that can grow (2026-12-15)

- Layout 2 of the home folder (`samantha/profile.py`): `me/`, `contexts/<area>/`, `people/`, `rules/`,
  `vocabulary/`, `learning/`, `integrations/`, `settings/`, `data/`, `logs/`, `run/`, all from one path table.
  The folder is a local git repo with no remote. Layout 1 is migrated on start, and old files go to
  `_migrated/<date>/`. Templates moved to `home.example/`.
- Episodes (`samantha/episodes.py`): every guard turn, with failed tool calls (new `TurnResult.tool_errors`),
  labelled success, corrected, retried, failed or cancelled from what came next. Scoreboard per week. The old
  `logs/guard.csv` is backfilled once.
- Lessons (`samantha/lessons.py`): Haiku writes one lesson after a correction, retry or failure, paired with the
  fix. Write-time dedupe and replace, a safety hold, a secret filter, matching per request in the guard's prompt
  and in task instructions, wins and losses with auto-suspect, a journal with undo for lessons, facts, rules and
  skills, a Sonnet tidy on threshold plus idle or on request, and replay cases.
- Skills (`samantha/skills.py`): how-tos from multi-step fixes and from tasks that finished well. They start as
  candidates, are promoted after a success, and are archived after two failures.
- Voice tools `learning_report`, `undo_learning`, `tidy_learning`. Menu > Privacy has "What she learned from
  mistakes…" and "Undo the last thing she learned". New CLI `python -m samantha.improve`.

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
