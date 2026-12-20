<p align="center">
  <img src="docs/assets/banner.svg" alt="Orbit: a voice for your Mac, with Claude Code as the brain" width="100%">
</p>

<p align="center">
  <img alt="macOS 14+" src="https://img.shields.io/badge/macOS-14%2B%20·%20Apple%20Silicon-141414?style=flat-square&logo=apple&logoColor=white">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-141414?style=flat-square&logo=python&logoColor=ff7a1a">
  <img alt="Claude Code" src="https://img.shields.io/badge/brain-Claude%20Code-ff7a1a?style=flat-square&logo=anthropic&logoColor=161616&labelColor=141414">
  <img alt="MLX" src="https://img.shields.io/badge/speech-MLX%2C%20on%20device-7cc49a?style=flat-square&labelColor=141414">
  <img alt="Tests" src="https://img.shields.io/badge/tests-495%20passing-7cc49a?style=flat-square&labelColor=141414">
</p>

<p align="center">
  <b>Say "Hey Orbit" and ask for anything.</b> It opens apps, plays music, reads and drafts your mail and
  Slack, clicks through any Mac app, and hands long jobs (code, research, decks) to background Claude Code
  sessions while it keeps listening. Speech in and out runs on the Mac; the thinking runs on your Claude Code
  plan, with no API key.
</p>

<p align="center">
  <img src="docs/assets/screens/live-3-responding.png" alt="Orbit answering a request" width="70%">
</p>

## Highlights

| | |
| --- | --- |
| 🎙️ **Hands-free, or type** | "Hey Orbit" wake word (a ~200k-weight on-device model), or tap Right ⌘. Interrupt it by talking. ⌘⇧Space to type instead. |
| 🇳🇴 **English or Norwegian** | Parakeet hears English; when it isn't sure, NB-Whisper listens again. It always answers in English. |
| 🧠 **Claude Code as the brain** | One fast guard session answers and plans; up to 3 background workers do the long jobs. |
| 🖱️ **Uses any Mac app** | Reads windows through Accessibility, clicks, fills and types, like a browser agent for the whole Mac. |
| ✋ **Asks before it matters** | Every tool call passes a gate. A yes is remembered, but sending, deleting and paying always ask again, with a read-back. |
| ✍️ **Writes like you** | Drafts follow a tone-of-voice file per person and platform, in Norwegian by default, read back to you in English. |
| 📈 **Learns from misses** | Corrections become short rules that it applies next time, with undo, tidy-up and replay to check them. |
| 🔒 **Your data stays yours** | Personal data lives in `~/Library/Application Support/Orbit`, never in the repo. Secrets are masked before Claude sees them. |

## See it

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screens/live-1-listening.png" alt="Listening, with a live transcript"><br><sub>Listening, with a live transcript</sub></td>
    <td width="50%"><img src="docs/assets/screens/live-5-needs-ok.png" alt="Asking before sending"><br><sub>Nothing is sent without your yes</sub></td>
  </tr>
  <tr>
    <td><img src="docs/assets/screens/tasks-and-result.png" alt="Background tasks and a finished result"><br><sub>Background tasks, and the result when one is done</sub></td>
    <td><img src="docs/assets/screens/confirm.png" alt="Confirming a step"><br><sub>A step that needs your OK: Return for yes, Esc for no, or say it</sub></td>
  </tr>
</table>

<sub>Screenshots are rendered from test data with <code>scripts/live_screenshots.py</code> and <code>scripts/ui_screenshots.py</code>.</sub>

## How it works

<p align="center"><img src="docs/assets/architecture.svg" alt="Orbit's architecture: hears on the Mac, thinks with Claude Code, acts through a permission gate" width="100%"></p>

The original v1 brain, a small local model in Ollama, is still there for fully offline use (`brain: local`):

| Role | Model | RAM (approx.) |
| --- | --- | --- |
| Voice activity detection | Silero VAD v5 (ONNX, no PyTorch) | a few MB |
| Speech to text | `mlx-community/parakeet-tdt-0.6b-v2` (English) | about 1.3 GB peak |
| Brain and tool calls | `nemotron-3-nano:4b` in Ollama (Q4_K_M) | about 3 GB |
| Text to speech | `mlx-community/Kokoro-82M-bf16` | under 1 GB |

## Setup

Requirements: [Claude Code](https://claude.com/claude-code) installed and signed in (any paid Claude plan), an Apple Silicon Mac (M1 or newer), macOS 14+, 16 GB RAM recommended (8 GB works but swaps), [Homebrew](https://brew.sh), about 6 GB free disk.

```bash
cd orbit
./scripts/setup.sh                 # brew packages, .venv, Python packages, all models
source .venv/bin/activate
python -m orbit.doctor            # checks Ollama, models, mic and permissions
```

Add `WAKEWORD=1` before `./scripts/setup.sh` to also install the "hey Jarvis" wake word.

### macOS permissions

Grant these to the app you run Orbit from (Terminal, iTerm, VS Code, or `.venv/bin/python` for the login item) in **System Settings > Privacy & Security**:

- **Microphone**: to hear you. Without it macOS records silence and does not show an error.
- **Accessibility** and **Input Monitoring**: for the global hotkey.
- **Automation**: macOS asks the first time Orbit controls System Events, Notes or Spotify. Click Allow.

## Use it every day: Orbit.app (no Terminal)

```bash
./scripts/build_app.sh                 # once: creates ~/Applications/Orbit.app
open ~/Applications/Orbit.app         # or Spotlight: type "Orbit"
```

The voice-bars icon appears in the menu bar (◉ ready, ● listening, ◍ thinking, ◎ speaking, ○ paused). There is no window and no Dock icon. Then:

- Say **"Hey Orbit"**: a soft tick, then say the command (it ends when you stop talking, or tap Right Command).
- Or **tap Right Command**: you hear a tick, talk, tap again when done.
- Menu: **Talk now**, **Listen for "Hey Orbit"** (off = mic fully closed), **Pause listening for 1 hour**, **Set up permissions…**, **Start at login**, **Open log**, **Quit Orbit**.

**How "Hey Orbit" works (two stages, like Siri).** A tiny network (`orbit/models/hey_orbit.npz`, ~200 k weights) looks at openWakeWord's speech features of the mic every 80 ms; nothing else runs while you are quiet (no speech model, no Claude). When it fires, the speech model (already loaded for the shortcut) checks the last 2 s for its name, and only then the listening window opens. It is ignored while it talks. Retrain it with `scripts/wakeword/` (`gen_clips.py`, `train.py`, `measure.py`; synthetic voices only, nothing is played). Settings: `trigger.voice_wake`, `voice_wake_threshold`, `voice_wake_check`.

One-time permissions, all for "Orbit" in System Settings > Privacy & Security (menu: **Set up permissions…** asks for each in turn): **Microphone**, **Accessibility** and **Input Monitoring** (for the shortcut), **Screen & System Audio Recording** (echo cancelling), and **Automation** prompts the first time Orbit controls System Events, Notes or Spotify. **Location Services** is asked the first time you say "where am I". Logs go to `logs/orbit.log`. Only one copy runs at a time. `scripts/install_launch_agent.sh` is the older way to start at login; use the menu's **Start at login** instead.

**Using any app itself.** Orbit can operate Mac apps like Claude in Chrome does a browser: "write an email to Ola about Friday in Outlook", "make a new folder on the Desktop called invoices", "open System Settings and show me the display settings". It reads the window's controls through Accessibility, clicks, fills fields and types, and leaves sends to you: anything that sends, deletes, pays or submits needs a yes (with a read-back of what's filled in). It never types into password fields. Press Esc or Right Command to stop its mid-way.

## Orbit v2: a voice on top of Claude Code (default since 2026-12-12)

Everything you say (after the instant lane below) goes to a **guard**: one Claude Code session
(`agent.guard_model`, on your Claude plan, no API key) that answers quick things itself and hands anything
longer to **background workers** so it can keep listening.

```
you ──"Orbit, …"──▶ wake word + speech-to-text (Parakeet, on the Mac)
                         │
                         ├─ instant lane (no AI): pause, skip, volume 30, what time is it, stop
                         │
                         ▼
                    guard (Claude Code, streams its answer sentence by sentence to the voice)
                         │ start_task(name, instructions)
                         ▼
                    workers (own Claude Code sessions, max 3) ──▶ "Started X" · "X: running the tests" · "X is done: …"
```

- **Tasks**: "Orbit, fix the flaky test in Globex" → "Started Globex fix." Progress at most once a minute,
  only when something changed, and never while you're talking. The J menu lists tasks; a macOS
  notification arrives when one finishes. Ask "what are my tasks doing?", "tell Globex fix to also…",
  "cancel Globex fix".
- **Rules and skills**: `agent/CLAUDE.md` and `agent/.claude/skills/` (coding-task, send-message, music,
  sessions). Coding always happens in a new Paradev worktree. "Orbit, add a rule: …" appends to CLAUDE.md
  after a spoken yes.
- **Messages are read back word for word**: any send/post/reply tool (Slack, Gmail, Claude Code or Paradev
  sessions…) is blocked in code until you've heard "Send on Slack to Ola, word for word: … Should I send it?"
  and said yes. New text = new read-back. A long message to a coding session is summed up aloud instead ("To the
  session: you approved the laughs and want to keep everything. Finish up and push to main. Send it?"), with the exact
  text on the card.
- **What workers may do without asking**: read anything; edit files only inside Paradev worktrees
  (`agent.write_roots`); run commands except risky ones (git push/merge, gh pr create, rm -rf, sudo, deploy…).
  The guard itself asks before any edit or command.
- **Context**: each request carries a small Mac snapshot (time, front app, browser page, clipboard, Spotify).
  "What's on my screen?" takes a screenshot. "Remember that …" writes to `me/memory.md` in its home folder.
- **Conversation**: a quiet tick when Orbit heard a command; with echo cancelling on, say "Orbit" while it
  talks to cut it off (or tap the shortcut); a short follow-up within 6 s needs no name.
- **Voice**: `tts.engine: mlx` runs any mlx-audio model, e.g. `model: mlx-community/pocket-tts`. Samples
  and timings: `voice-samples/index.html`.
- **Logs**: `logs/requests.csv` (lane, time to first sentence, answer time, plan usage per request),
  `logs/guard.csv`, `logs/tasks.csv`.
- Back to v1 (local Nemotron via Ollama): `brain: local` in config.yaml, or `python -m orbit --brain local`.

## Claude Code bridge (v1): Slack, email, calendar, any song, your Claude Code sessions

Simple Mac actions stay on the local model (fast, free). Everything else goes to **Claude Code** through the
`ask_claude` tool, with your own Claude Code login, settings and MCP servers. Orbit says "On it." right away, "Still working on it." after 12 s, then speaks
Claude's one- or two-sentence answer.

- "Orbit, send Ola on Slack that I'm ten minutes late"
- "Orbit, play Blinding Lights by The Weeknd" (Claude finds the track, Orbit plays it with `spotify_play_uri`)
- "Orbit, what's on my calendar tomorrow" / "check my email for anything from the bank"
- "Orbit, what's the weather in Oslo tomorrow"
- "Orbit, Claude, tell the session working on globex to run the tests" (starting with "Claude" skips the local model)

**Safety:** every tool Claude uses passes a check first, even tools your Claude Code settings auto-allow.
Look-ups (read, search, list, get, web search and fetch) just run. Anything that sends, posts, edits, runs a
command or messages a session is read back ("Slack: send message, to a direct message: 'I'm late'. Should I do
it?") and only runs after a spoken "yes". In `--dry-run` all of those are refused. Tap the shortcut to stop
a request that's running.

**Sessions:** `list_claude_sessions` shows `claude agents --json`. `message_claude_session` continues a
*background* session (`claude --bg --resume <id> "..."`). A session open in a terminal can't be messaged from
outside; Paradev/Superset sessions can be reached through the superset MCP.

Settings are under `claude:` in config.yaml (model, max_turns, max_budget_usd, timeout_s). Each request is
logged with its duration and cost in `logs/claude.csv`. Claude works in `agent-workspace/`.

## Only hearing you: wake word and echo cancelling

- **Wake-word model.** Next to the speech model, openWakeWord's "hey jarvis" model listens to the raw audio, so
  "Orbit, ..." still works when the transcript drops or mishears the name ("H. RBS, play ..."). Background talk
  (TV, radio, a video) is no longer transcribed: only the first 2.5 s is checked for the name, and nothing is
  printed unless `trigger.show_ignored: true`. Each command logs why it was taken: `(for Orbit: name|wake|fuzzy|
  follow-up|shortcut, wake 0.93)`.
- **Follow-up.** For 6 s after an answer, a short sentence needs no name (`trigger.follow_up_s`, 0 = off).
- **Echo cancelling (`stt.capture: auto`).** `orbit-capture` (inside Orbit.app) records the mic together with a
  tap of everything the Mac plays, and WebRTC's echo canceller removes that sound from the mic, so YouTube, music
  and Orbit's own voice aren't heard as speech. Needs the "System Audio Recording" permission (macOS asks once).
  Apple's built-in voice processing can't do this: it only cancels sound played by the same app.
  Caveats: with headphones there's nothing to cancel (fine); with a TV or speaker that isn't the Mac's own output,
  only the wake-word gate protects you. Test it (plays audio!): `zsh scripts/test_echo.sh`.
  Levels are logged once a second to `logs/capture.csv`.

## Connect Spotify (play any song, queue, like, playlists)

With the Spotify Web API, Orbit plays exactly what you ask for, fast and without Claude:
"Orbit, play Blinding Lights by The Weeknd", "play some Eminem", "play my workout playlist",
"add Levitating to the queue", "like this song", "turn on shuffle", "what song is this", "skip", "pause",
"play my liked songs", "name my playlists", "what did I play recently", "who are my top artists".

One-time setup (a Spotify Premium account is needed for playback control):

1. At https://developer.spotify.com/dashboard create an app (Web API) with the Redirect URI
   `http://127.0.0.1:8888/callback`, and copy its Client ID into `config.yaml` under `spotify: client_id:`.
   No client secret is needed (the login uses PKCE).
2. Click **Connect Spotify…** in the J menu (or run `python -m orbit.spotify_auth`), log in and press Agree.

The login is stored in the macOS Keychain (service `samantha-spotify`); delete it there to disconnect.
If Spotify isn't open, Orbit opens it in the background and plays on this Mac. Without the login Orbit
falls back to AppleScript (play/pause/skip) and asks Claude to find songs. Claude uses the same Spotify tool.

## Run it (build it up in layers)

| Step | Command | What it tests |
| --- | --- | --- |
| 1 | `python -m orbit.doctor` | Environment and permissions |
| 2 | `python -m orbit --text --dry-run` | Type commands. The model picks tools, nothing runs on the Mac |
| 2b | `python -m orbit.eval` | Tool accuracy on 32 test commands, plus LLM latency |
| 3 | `python -m orbit --text` | Typed commands, actions really run |
| 4 | `python -m orbit --text --speak` | Adds Kokoro speech |
| 5 | `python -m orbit --trigger enter` | Full voice loop: press Enter, then speak |
| 6 | `python -m orbit` | **Hands-free (default):** say "Orbit, open Safari". Or say "Orbit", wait for "Yes?", then the command |
| 6a | `python -m orbit --trigger hotkey` | Tap **right Option**, then speak |
| 6b | `python -m orbit --trigger wakeword` | Say "hey Jarvis" (openWakeWord), then speak |
| 7 | `./scripts/build_app.sh` then `open ~/Applications/Orbit.app` | Menu bar app, no Terminal: "Orbit, ..." or tap right Option |

Say "never mind" to cancel and "goodbye Orbit" to quit.

In the default hands-free mode the mic stays on and Orbit only answers when you say its name, at the start or the end ("Orbit, what time is it", "open Safari, Orbit"). Everything else it hears is shown dimmed as `(ignored: ...)`, so you can see it is listening. The mic is closed while Orbit speaks, so it does not hear itself. If the mic gives pure silence for 5 seconds, Orbit prints how to allow Microphone access. Set `trigger.require_name: false` to answer everything it hears.

## What it can do

`python -m orbit --list-tools` prints the list.

| Tool | Example | How |
| --- | --- | --- |
| `open_app` | "open Safari", "launch VS Code" | `open -a`, app must exist in /Applications |
| `quit_app` | "quit Spotify" (asks first) | AppleScript `quit` |
| `open_url` | "go to youtube.com" | `open https://…`, http(s) only |
| `search_web` | "search for pasta recipes" | DuckDuckGo in the default browser |
| `set_volume` | "volume 30", "mute" | `set volume output volume` |
| `toggle_dark_mode` | "turn on dark mode" | System Events |
| `create_note` | "make a note called groceries: milk, eggs" | Notes via AppleScript |
| `spotify_control` | "pause", "next song", "play jazz on Spotify" | Spotify AppleScript; search opens Spotify's search page |
| `run_shortcut` | "run the shortcut Focus Mode" | `shortcuts run`, name must exist |
| `get_time_or_date` | "what time is it" | Python `datetime` |
| `get_battery` | "how much battery is left" | `pmset -g batt` |
| `location` | "where am I" | Location Services, asked by Orbit.app itself (`Orbit --locate`), place name from reverse geocoding |
| `set_timer` | "timer for 10 minutes for the pasta" | Spoken alert plus a notification |

**Adding abilities without code:** build a Shortcut in the Shortcuts app (for example "Start Focus", "Text Mom I'm late") and say "run the shortcut Start Focus".

**Adding a tool in code:** write a function in `orbit/tools/`, decorate it with `@tool("One sentence. Example: '…'", {params})`, and import the module in `orbit/tools/__init__.py`. Pass `confirm=` for anything destructive. Then add a few lines to `evals/commands.yaml` and re-run the eval. Keep the total at 15 tools or fewer, because small models choose less reliably from longer lists.

## Safety

- The model can only call the tools above. Nothing it says is run as a shell command: every command is an argument list passed to `subprocess.run` without a shell.
- Every argument is checked in code (types, ranges, enums, the app exists, the URL is http(s), the Shortcut exists).
- Text placed into AppleScript is escaped, so a note title can't break out and run `do shell script`.
- Destructive tools (`quit_app`) ask "Do you want me to quit Spotify?" and run only after a spoken yes.
- The mic is off while Orbit speaks, so it does not hear itself.

## Secrets and what it learns

Passwords, keys, one-time codes and card numbers are swapped for `[SECRET_n]` placeholders on your Mac before
anything goes to Claude: clipboard, requests, tool results, logs (`orbit/hidden.py`). It never types them;
it can read a one-time code aloud, since speech is local. Screenshots are not filtered.

After a personal conversation it notes lasting facts about you in `me/facts.md` in its home folder
(`orbit/learn.py`, Haiku through your Claude Code login). Menu > Privacy turns either off and opens the file.

## Norwegian, permissions, tone of voice

- **Type instead of talking**: Cmd+Shift+Space (or menu > Type to Orbit…) turns the "You" line of the live
  window into a text field; Return sends, Esc cancels (`orbit/live_panel.py`, `trigger.type_shortcut`). Typed text goes in like speech, stops it if
  it's talking, and answers a yes/no question on screen. It's exact, so it's the way to give it a number or a
  name: a name typed right after a spoken request that got it wrong is added to the vocabulary with what it was
  heard as (`orbit/typed.py`). When it answers a typed message with a question, the text field opens again
  instead of the mic.

- Talk to it in Norwegian or English, no switch. Parakeet (English) transcribes first; when it isn't sure it
  heard English (mean confidence under `stt.norwegian_below`), NB-Whisper (`stt.norwegian_model`, the National
  Library's Norwegian Whisper) listens again, about half a second more. It always answers in English.
- What it writes for you to other people is Norwegian unless the thread uses another language, in the tone
  `me/tone-of-voice.md` describes for that person and platform. When it reads a Norwegian draft back before
  sending, it says it in English (`orbit/language.py`); the exact text is on screen.
- A yes is remembered for that kind of step in `rules/permissions.yaml` (`orbit/grants.py`), across
  sessions and restarts. Sending, deleting and paying always ask. "What can you do without asking?" lists
  them; "ask me again before X" takes one back.

## It learns from its mistakes

<p align="center"><img src="docs/assets/learning.svg" alt="How it learns from a miss" width="100%"></p>

Every request is an episode (`data/episodes/`). How it went is read from what you do next: you stop it
(cancelled), it errors or it gives up (failed), you correct its within three minutes ("no, I meant...",
"nei, ...") or ask for the same thing again (retried). After a miss, Haiku reads the miss and the fix and writes
one lesson, a short rule plus the words that say when it applies, into `learning/lessons.jsonl`
(`orbit/lessons.py`). The next request that fits gets that lesson in its prompt, and so does a background
task. When the fix took several steps, it can also become a skill (`learning/skills/<name>/SKILL.md`,
`orbit/skills.py`), which stays on trial until a request that used it goes well.

- A lesson that would weaken a safety rule (asking before send, delete, pay or sign-in, the sign-off line,
  passwords) is held and never used. One that holds a secret is dropped.
- A lesson that says the same as one it already has confirms it. One about the same thing replaces it, and the
  old one is archived, never deleted.
- Lessons that keep getting corrected become "suspect" and stop being used.
- When there are more than 30 lessons and you've been quiet for ten minutes, or when you say "tidy up what
  you've learned", Sonnet merges overlapping lessons.
- "How are you improving?" gives the week's score against the week before. "Undo the last thing you learned"
  takes back the newest lesson, fact, rule or skill. Every change is journalled in `learning/journal.jsonl` and
  committed to the folder's git history. Menu > Privacy has the review page and an undo item.
- `python -m orbit.improve score|report|review|undo|tidy|replay`. `replay` asks the guard the requests it
  got wrong again, in dry-run, and checks whether it'd still miss them.

`agent.learn_from_mistakes`, `agent.tidy_model`.

## Your data stays out of the repo

Everything about you lives in Orbit's home folder, `~/Library/Application Support/Orbit/`
(`ORBIT_HOME` overrides it), created on first start from the templates in this repo:

| Folder | What |
| --- | --- |
| `me/` | `profile.yaml` (your name, for the "Sent by Orbit (Name's assistant)" line), `memory.md` ("remember that…"), `facts.md` (what it picked up itself), and any other notes about you, like `work-style.md` |
| `contexts/<area>/` | one folder per area of your life: `context.yaml` (aliases, repo, which tool accounts belong to it, Chrome profile, `kind: work` or `personal`) and `notes.md`. A new company is a new folder |
| `people/people.yaml` | who's who: relation or role, which area, how to reach them |
| `rules/` | `routing.md` (deciding between areas), `rules.md` (added by voice), `learned.md` (corrections) |
| `vocabulary/` | `words.yaml` (your words and their mishearings), `auto.yaml` (filled daily from Contacts, Slack...) |
| `learning/` | what it learns on its own: `lessons.jsonl`, `skills/`, `journal.jsonl` (every change, for undo), `review.md` |
| `integrations/` | `worker-mcp.json`, `mail.yaml` |
| `settings/` | `config.yaml` (menu and voice settings, on top of the repo's defaults), `private-words.txt` |
| `data/` | history it keeps: finished task reports, `episodes/` (every request and how it went), `replay/` (requests it got wrong, for re-testing) |
| `logs/`, `run/` | transcripts and timings; lock files |

The folder is a local git repo with no remote (`data/`, `logs/` and `run/` are left out), so every change can be
undone. The templates are in `home.example/`. An older layout is migrated on start: old files are moved to
`_migrated/<date>/`, never deleted.

Passwords and tokens are only in the macOS Keychain.

Before contributing, install the check that keeps personal data and secrets out of commits:

```bash
ln -sf ../../scripts/check_private.py .git/hooks/pre-commit
```

It reads your own list of private words from `settings/private-words.txt` in the home folder (plus your name, your areas
and their aliases, the people in `people.yaml`, and the addresses in your notes), checks common secret patterns, and runs gitleaks too if it's installed.

## Settings (`config.yaml`)

The defaults follow the design doc: temperature 0.6, thinking off, the model unloaded after each answer (`keep_alive: 0`; set `10m` if you use the local brain daily), a short system prompt. Other settings worth knowing:

- `llm.direct_tool_replies: true` speaks the tool's own result ("Volume set to 30.") instead of asking the model to phrase it. That removes a second model call, which roughly halves the reply time for actions. When a tool fails, the error still goes back to the model so it can explain.
- `tts.voice`: `bm_george` (British male) by default. `af_heart`, `bm_daniel`, `am_adam` and others also work. Set `lang_code: a` for American voices.
- `tts.engine: say` uses the built-in macOS voice if Kokoro gives you trouble.
- `stt.silence_ms`: how long a pause ends your command (700 ms). Raise it if Orbit cuts you off.
- `trigger.mode`: `always` (default, say "Orbit, ..."), `hotkey`, `enter` or `wakeword`.
- `trigger.names`: spellings of the name the speech model may produce. Add one if Orbit keeps ignoring you (check the `(ignored: ...)` lines).
- `trigger.hotkey`: any pynput hotkey, for example `<cmd>+<shift>+j`.

## Evaluation

- **Latency per stage:** every command adds a row to `logs/latency.csv` in the home folder (speech-to-text, first token, LLM, tool, first audio, total), measured from the moment you stop talking. The terminal prints the same numbers after each reply.
- **Tool accuracy:** `python -m orbit.eval` runs `evals/commands.yaml` (32 commands that cover every tool) with tools in dry-run mode, prints PASS/FAIL per command, and saves a CSV in `logs/`. Use `--model qwen3:4b` to compare another Ollama model, or `--repeat 3` to measure consistency.
- **Memory:** with all models loaded, check `python` and `ollama` in Activity Monitor.
- **Transcription accuracy:** record a few phrases and compare transcripts by hand. Not automated yet.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| "Can't reach Ollama" | Open the Ollama app or run `brew services start ollama` |
| Orbit hears nothing | Microphone permission for your terminal (Orbit warns after 5 s of pure silence). Check `python -m orbit --list-devices` and set `stt.input_device` |
| Orbit ignores you | Start with the name: "Orbit, ...". The `(ignored: ...)` lines show what it heard; add a misheard spelling to `trigger.names` |
| Hotkey does nothing | Accessibility and Input Monitoring for your terminal, then restart it. Or use `--trigger enter` |
| "macOS blocked this" | Automation permission: System Settings > Privacy & Security > Automation |
| Slow after a while | A MacBook Air has no fan and throttles. Close heavy apps, or try `Kokoro-82M-4bit` |
| Wrong tool picked | Run the eval and look at the failures. Reword the tool description in `orbit/tools/` |

## Tests

```bash
pip install -r requirements-dev.txt onnxruntime ollama && pip install --no-deps silero-vad
python -m pytest -q
```

The 86 tests cover argument validation, app and URL resolution, the exact commands each tool runs (in dry-run mode), AppleScript escaping, the confirmation flow, the LLM tool loop against a scripted fake Ollama, silence detection and the real Silero model. They run on any OS. The models, mic and macOS actions can only be tested on a Mac.

## Layout

```
orbit/
  main.py        loop: trigger -> listen -> transcribe -> think -> act -> speak
  stt.py         mic + Silero VAD + Parakeet
  llm.py         Ollama client, system prompt, tool-call loop
  tts.py         Kokoro via mlx-audio, streamed by sentence
  trigger.py     always-on with name check, hotkey, wake word, Enter
  menubar.py     menu bar app (rumps): state icon, Talk now, Pause, Start at login, single instance
  doctor.py      setup checker
  eval.py        tool-accuracy eval
  config.py      defaults + config.yaml (+ the home folder's config.yaml)
  profile.py     the home folder: your profile, memory, routing, vocabulary (never in the repo)
  uiax.py        using any Mac app through Accessibility (background or watch mode), uiwatch.py, marker.py
  claude_bridge.py  Claude Code via the Agent SDK: voice confirmations, Orbit tools as MCP, sessions
  tools/         registry.py (schemas, validation, dispatch), apps.py, system.py, notes.py, media.py, macos.py, claude.py
config.yaml      model names, hotkey, voice, temperature
evals/commands.yaml
scripts/setup.sh, scripts/build_app.sh (+ app/launcher.c), scripts/install_launch_agent.sh
tests/
```
