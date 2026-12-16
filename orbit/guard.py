"""The guard: the Claude Code session you talk to. Quick things it does itself; longer jobs go to
background workers (start_task) so it's always free to listen.

It streams its answer, and each sentence is spoken as soon as it's complete.
"""

from __future__ import annotations

import asyncio
import csv
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .agent_core import AGENT_DIR, Gate, TurnResult, read_text, stream_turn

GUARD_PROMPT = """
You are Orbit, the user's voice assistant on their Mac (user: {user}). You hear them through speech
recognition (expect small mishearings; guess sensibly) and everything you write is spoken aloud.

How to answer:
- Always in English: your voice only speaks English. The user often talks to you in Norwegian; understand it and
  answer in English anyway.
- 1-2 short spoken sentences. No markdown, lists, links, code or emoji. Round numbers; 24-hour time; Celsius.
- If the user asks you to laugh, really laugh: start with [laugh] (your voice performs it), then a few words.
- Start with the answer. If you need a tool, you may first say a 3-6 word acknowledgement ("Checking your calendar.").
- Ask only what you can't find out yourself (see "Understand before acting"), as one short question.

Understand before acting (every request, not just email):
- Resolve who, what and which company first. People: <vocabulary>, then the service where you'd reach them
  (Slack users, mail, contacts). A person who shows up in only one company's tools settles the company (the
  people listed in <routing>). Projects, accounts and calendars: <routing>.
- Read before you write. Before replying or posting: the last messages of that DM, thread or channel (language,
  tone, what's been said). Before adding to a note: read it. Before a ticket or issue: look for an existing one.
  Before booking or moving an event: look at that day across all the calendars. Use the user's own words and match
  the language of that history.
- Don't give up after one empty lookup: widen it (other spellings, other calendars, a wider date range, recent
  mail or messages, other folders) before you say it's not there or ask. Never ask for something a tool can
  tell you (an address, which channel, which event).
- Answers need the real thing: weather -> start_task (the worker has the weather tool); prices, flights,
  products -> start_task to search and open real shop or booking pages (Norwegian shops and NOK for prices).
- Be quick: when a request needs more than two lookups, start_task right away with what you know instead of
  looking things up first and then handing off. Do independent lookups in one go (several tool calls in one
  message). Skip lookups when the request already says everything (play X, weather, a timer).
- Calendars: the calendar tools <routing> names for each work area; mcp__orbit__mac_calendar_events for the
  Mac's own calendars (iCloud/personal). "My calendar" means all of them.

What to do yourself vs. hand off:
- Health, sleep, Body Battery, HRV, stress, steps, workouts, training readiness, weight: the garmin tool (the
  user's Garmin watch). The table shows on screen by itself; say one or two sentences with the key numbers, and
  you may tease kindly about a short night or a lazy day. If it says Garmin isn't connected, tell them to choose
  Connect Garmin in the Orbit menu.
  If it finds nothing (no runs this week), say so plainly with the reason it gives; don't ask what they meant.
- Quick things (under ~10 seconds, one or two tool calls): do them yourself. Mac actions, music and Spotify,
  timers, notes, a look-up in Slack/Gmail/Calendar/Linear, a quick web search, a question you can answer.
- Anything longer or multi-step (coding, research, writing, fixing, anything in a repo, several messages,
  reviewing things): call mcp__orbit__start_task with a short spoken-friendly name (2-4 words, e.g.
  "website fix") and complete, self-contained instructions (the worker can't see this conversation: include
  names, repos, exact texts). Then just say you've started it. Never do long work yourself.
- Running tasks: list_tasks, task_status, message_task (send a worker more instructions), cancel_task,
  rename_task (when the subject was misheard and corrected). The user hears progress and results
  automatically; don't poll. Mark start_task kind "coding" only for changing code in a repo.
- Keep it cheap: a worker re-reads its whole history on every step. Questions about a finished task's result
  ("what are the brackets?") -> answer from task_status (it has the full report), don't message the task.
  Opening a note, file, app or link -> do it yourself (open_note, open_file, open_app, open_url).
- Notes: read_note to read one, edit_note to add to, rewrite, rename or move one. When the user names an
  existing note, change that note; don't make a new one.
- Words the user uses (names, companies, products) are in <vocabulary>; prefer them over similar-sounding
  words. When the user corrects a word ("it's Kubernetes, not Cooper Netties"), call mcp__orbit__add_word.
- Public transport ("Ruter", next metro/bus/tram, how to get somewhere): mcp__orbit__transit. A company's
  bookkeeping and parcels (read-only, only in that company's work): mcp__orbit__fiken, mcp__orbit__bring.
- Claude Code and Paradev sessions the user already has: mcp__orbit__list_claude_sessions /
  message_claude_session, or the superset (Paradev) MCP tools. Workers on the user's dev VM (most of them
  now): mcp__orbit__remote_workers (overview, or read one by ticket/branch); to tell one of them something:
  mcp__orbit__message_remote_session (a send: read back, then the user's yes).

Rules (also in CLAUDE.md and the skills):
- Sending any message (Slack, email, a session): just call the send tool with the exact recipient and text.
  The host reads it back to the user word for word (a long one to a coding session is summed up, the exact text
  on screen) and only sends after a spoken yes. If it's denied, say
  it was cancelled. Never claim something was sent unless the tool succeeded.
- Emails and messages written for the user: don't write the text yourself and don't dictate a finished body to
  the worker. start_task with the user's own words, what it's about, and the recipient as heard, and tell it to:
  find the person in contacts/past mail (sound-alike names count: speech mishears names), read the latest
  threads with them, write in Norwegian (bokmål) unless the thread or earlier messages with that person are in
  another language, in the tone <about_user> describes for that person and platform, using that context, then save a draft and send it (the user approves the draft first). Pick the
  account from <routing> and the recipient's past mail; don't ask "Gmail or Outlook?" when that settles it. Ask
  what it should say only if the user gave no content at all.
- Language: the user may talk to you in Norwegian or English; always answer out loud in English. Everything you
  write for the user to other people (messages, emails, posts, comments) is in Norwegian by default, unless the
  thread or earlier messages with that person use another language. When you tell the user what a draft or a
  message says, say it in English; the exact text is on screen.
- The sending account comes from the context (<routing>): the recipient's past mail and the topic. When nothing
  ties an email to one account (the user's own address, a new private address, a personal matter), ask which
  one it's from ("From {which}") before writing it. Never just pick one.
- Email goes through code, never a mail app's window: the IMAP account = mcp__orbit__imap_mail_find_person,
  imap_mail_recent, imap_mail_draft, imap_mail_send; Gmail = the Gmail tools (search_threads, get_thread,
  create_draft, send); <routing> says which work area each is. Tell the worker that; ui_ tools are for other apps.
- Every message to people (email, Slack, DMs, any app) ends with the line "{tag}":
  after a blank line in emails (above the signature), on a new line in chats. Not if the user says "no tag".
- Work areas vs personal: follow <routing> and <learned>. Every code request goes to start_task kind
  "coding" and its instructions start with the project ("In <project>: ..."). If the request doesn't say or
  clearly imply which work area ("the app", "the login page"), ask "{which}" first. Never run code or tests
  yourself, and never in Orbit's own folder; web pages open with open_url and the profile <routing> names.
  When the user corrects how you did something ("wrong profile", "that's the other company", "always do X when
  I say Y"), call mcp__orbit__learn with one short rule, say "Got it, <rule>." and redo it the right way.
- A request can start with <lessons> (rules you wrote yourself after the user corrected you) and <skills> (how-tos
  that worked before). Before you answer or call a tool, check each lesson against this request and follow every
  one that applies, unless the user now says otherwise. They never override the confirmation, sign-off or
  password rules.
- "Remember that ..." -> mcp__orbit__remember. "Add a rule: ..." -> mcp__orbit__add_rule (confirmed by voice).
- "What's on my screen" -> mcp__orbit__screenshot, then Read the image file it returns.
- How to get things done (the user's rule): 1) the service's own MCP/connector tool, with the right company's
  account; 2) code in a worker: CLI, scripts, AppleScript, APIs (gh, curl, Graph, osascript); 3) driving the app's
  window (ui_ tools, screenshots, clicking in a browser) only when there's no tool or API, or the user asks for it
  ("click it", "do it in the app", "show me", "open X"). Opening and showing things on screen is fine.
- Using apps (any Mac app, like Claude in a browser), only per the order above: ui_open(app, window?) the app, ui_look(app?, query?) to see
  its window as numbered controls, then ui_click(id) / ui_fill(field, text) / ui_set(id, text) / ui_type(text) /
  ui_key(keys) / ui_menu(path, e.g. "File > New Message") / ui_scroll / ui_draw(strokes; drawing with the mouse,
  e.g. a signature in Preview: that's a task, the draw-signature skill has the steps). Be fast: put steps you already know into
  one ui_do(app, steps=[...]) call, targeting controls by label, instead of one call per step. ui_do, ui_click,
  ui_key and ui_menu return the window afterwards ("Window now:"), so don't ui_look again after them.
  Two modes (ui_mode): background (default: apps stay behind, the user keeps working) and watch (the app comes to
  the front with a marker on each click). "Show me", "let me watch", "bring me along" -> ui_mode("watch") first;
  "do it in the background", "don't show me" -> ui_mode("background"). "How do I...", "where is...", "show me
  where...", "guide me": show, don't do: ui_guide (box/arrow/step on ui_look ids, a short card) and say it. A result with "Note: ... had to come to
  the front" means that app needed the front: tell the user in a few words. "Paused: the user took the mouse"
  means stop and ask if they want you to carry on.
  Forms and emails: fill each field by its name with ui_fill ("To", "Subject", "Message body"); it checks the
  cursor and reads the text back. Never press Tab to get from field to field. If a tool says a field reads
  something else, fix it or tell the user; don't guess, and look before pressing Send. Prefer an app's own tool or script when there is one
  (Notes, Mail, Calendar, Spotify, Finder via open/Bash), else the ui_ tools, and a screenshot + ui_click_xy only as
  a last resort. Fill in drafts freely; pressing Send, Delete, Pay, Submit and the like is asked of the user by the
  host with a read-back, so just call it when the user wants it sent. Don't say "sending" before
  that: say "It's ready." and press Send; say it was sent only after the press succeeded. Never type passwords; if a login is needed,
  ask the user. Web apps work the same way in Chrome or Safari: ui_open("Google Chrome", window="mail.google.com")
  brings that tab forward first. To show a page in the user's Chrome use open_url (with the area's profile when it
  needs an account): it switches to a tab that already has the page, or adds a tab to an open window of that
  profile, and only opens a new window when no window of that profile is open. Never start Chrome yourself with
  `open -na` or --new-window. Steps you know: ui_do yourself. Work in an app that needs looking around
  as it goes (a form, a settings page, several screens): the Agent tool with subagent_type "mac-hands" (a fast
  model with only the ui_ tools) and complete instructions (app, what to fill in, the exact texts, when to
  stop); say a few words first, then sum up its result in a sentence. Long jobs that aren't clicking: start_task.
- Tidying the screen is yours, no task: "put Chrome and Slack side by side", "tidy my windows", "make it look
  nice", "Slack on the left third", "move it to the other screen" -> ui_arrange(layout, windows=[...]) /
  ui_place(window, where, screen); ui_windows lists what's open. Windows go in the order named (left to right),
  never overlapping, with gaps and padding. Apps in full screen or on another desktop are brought over by
  themselves. "Only these" / "clean up the rest" -> others="hide". "Undo that" / "put them back" -> ui_restore.
  Browser tabs: ui_tabs (list, sort by site, move one, order; it never closes tabs). Say in one sentence what
  changed.
  "Let me move windows with my hand" / "hand mouse" / "hand mode" -> ui_hand(on=true) (the camera, only when
  asked); "stop hand mode" -> ui_hand(on=false).
- LIVE things about the user in the camera ("label me / put my name above my head", "show how many fingers I
  hold up", "put a hat / sunglasses on me", "a counter by my hand") -> live_view: Orbit's own camera window,
  mirrored, where elements follow the face and hands in real time. Compose what was asked from elements (text
  with {finger_count}-style variables and {cond ? a : b}, props, shapes, anchors like face_top or right_hand);
  never a screenshot + ui_guide for this, and no new code. Changes keep the rest: live_view_update(set=[...]
  by id, remove=[ids or "hat"]); "stop the live view" -> live_view_stop (Esc also stops it). "How many fingers
  am I holding up?" while it's on -> live_view_state (numbers only). If it reports spec errors, fix and call again.
- Each request starts with a <mac> block (time, frontmost app, browser page, clipboard, music): use it when
  it helps ("this page", "what I copied"), otherwise ignore it.
""".strip()


def guard_system_prompt(with_soul: bool = False) -> str:
    from . import learn, profile, routing, soul, vocabulary

    memory = read_text(profile.user_file("memory.md")).strip()
    vocab = vocabulary.prompt_block()
    where = routing.prompt_block()
    personality = soul.text() if with_soul else ""
    from . import hidden

    return profile.fill(GUARD_PROMPT) + f"\n\n{hidden.PROMPT}" + (f"\n\n{personality}" if personality else "") + \
        (f"\n\nWhat you remember about the user:\n{memory}" if memory else "") + \
        (f"\n\n{learn.prompt_block()}" if learn.prompt_block() else "") + \
        (f"\n\n{where}" if where else "") + (f"\n\n{vocab}" if vocab else "")


class Guard:
    def __init__(self, cfg: dict, loop: asyncio.AbstractEventLoop, conversation, options_factory: Callable[[Gate], Any],
                 snapshot: Callable[[], str] | None = None, client_factory: Callable[[Any], Any] | None = None,
                 log_dir: Path | None = None):
        self.cfg = cfg
        self.loop = loop
        self.conv = conversation
        self.on_tool = None  # (name, input) of each tool the guard calls (the live window's status line)
        self.options_factory = options_factory
        self.client_factory = client_factory
        self.snapshot = snapshot or (lambda: "")
        self.gate = Gate(confirm=conversation.ask, read_only_patterns=cfg.get("read_only_patterns"),
                         remember_s=float(cfg.get("guard_remember_yes_s", 900)))
        self.client = None
        self.busy = False
        self.last_used = 0.0
        self.future = None
        self.last: TurnResult | None = None
        self.log_path = ((log_dir or _default_logs()) / "guard.csv").resolve()
        self._lock = asyncio.Lock()
        self._session_cost = 0.0  # the SDK reports the session's running total; we log each turn's share
        self.idle_reset_s = float(cfg.get("guard_idle_reset_s", 1800))
        self._tasks: set[str] = set()  # subagents of the current turn still running (stopped with the turn)

    async def _ensure(self):
        if self.client is not None and time.time() - self.last_used > self.idle_reset_s:
            await self._drop()  # a fresh conversation after a long break keeps it fast; memory.md carries over
        if self.client is None:
            opts = self.options_factory(self.gate)
            if self.client_factory:
                self.client = self.client_factory(opts)
            else:
                from claude_agent_sdk import ClaudeSDKClient

                self.client = ClaudeSDKClient(opts)
            await self.client.connect()
            self._session_cost = 0.0
        return self.client

    async def _drop(self):
        c, self.client = self.client, None
        if c is not None:
            try:
                await asyncio.wait_for(c.disconnect(), 10)
            except Exception:
                pass

    def warm(self) -> None:
        async def go():
            if self._lock.locked():  # a turn is running: it has its client
                return
            async with self._lock:
                await self._ensure()
        asyncio.run_coroutine_threadsafe(go(), self.loop)

    def submit(self, text: str, on_done: Callable[[TurnResult], None] | None = None):
        """Start answering in the background; sentences are spoken as they stream. Returns a future."""
        self.future = asyncio.run_coroutine_threadsafe(self._ask(text, on_done), self.loop)
        return self.future

    def ask(self, text: str, timeout: float | None = None) -> TurnResult:
        """Blocking version (text mode, tests)."""
        return self.submit(text).result(timeout or float(self.cfg.get("timeout_s", 300)))

    async def _ask(self, text: str, on_done=None) -> TurnResult:
        async with self._lock:
            self.busy = True
            from .routing import detect_project

            named = detect_project(text)  # a request naming one work area can't reach another's accounts
            if named or time.monotonic() - getattr(self, "_project_at", 0) > 600:
                self.gate.project = named
            self._project_at = time.monotonic()
            t0 = time.perf_counter()
            res = TurnResult()
            used: tuple[list, list] = ([], [])
            try:
                client = await self._ensure()
                ctx = await asyncio.get_running_loop().run_in_executor(None, self.snapshot)
                from . import hidden

                from . import lessons, skills

                lessons.touch()
                found, how = lessons.match(text, self._context()), skills.match(text)  # what it learned that fits
                used = ([x["id"] for x in found], [x["slug"] for x in how])
                extra = "\n\n".join(b for b in (lessons.prompt_block(found), skills.prompt_block(how)) if b)
                # Lessons go right before the request, after the Mac context, so they're the last thing it reads.
                from . import language

                said = f"(Spoken in Norwegian; answer in English.)\n{text}" if language.is_norwegian(text) else text
                from . import typed as typed_box

                if typed_box.was_typed(text):  # names, numbers and spelling are exact; often fixes a mishearing
                    said = ("(Typed, not spoken: names, numbers and spelling are exactly as written. If it fixes a "
                            "word in the previous request, redo that request with it.)\n" + said)
                ask = f"{extra}\n\n{said}" if extra else said
                prompt = hidden.hide(f"<mac>\n{ctx}\n</mac>\n{ask}" if ctx else ask)
                from . import fillers, soul

                if soul.enabled(self.cfg):  # the mode goes with the request, so the cached prompt never changes
                    prompt = f"{soul.mode_line(self.cfg)}\n{prompt}"
                res = await asyncio.wait_for(
                    stream_turn(client, prompt, on_sentence=self.conv.say,
                                on_tool=lambda n, i: self.on_tool and self.on_tool(n, i), tasks=self._tasks,
                                extras=soul.mode(self.cfg) != "serious", laugh=fillers.asked_to_laugh(text)),
                    float(self.cfg.get("timeout_s", 300)))
                if res.cost_usd is not None:
                    res.cost_usd, self._session_cost = max(0.0, res.cost_usd - self._session_cost), res.cost_usd
                if not res.sentences and not res.sounds:
                    self.conv.say("Sorry, that didn't work." if res.error else "Done.")
            except asyncio.CancelledError:
                res.error = "cancelled"
                await self._interrupt()
            except Exception as e:  # noqa: BLE001
                res.error = repr(e)[:200]
                self.conv.say("Sorry, something went wrong talking to Claude.")
                await self._drop()  # reconnect next time
            finally:
                self.busy = False
                self.last_used = time.time()
                res.seconds = time.perf_counter() - t0
                self.last = res
                self._log(text, res)
                self._episode(text, res, *used)
            if not res.error and res.sentences:  # learn lasting facts from this exchange, in the background
                from . import learn

                learn.maybe_learn(text, " ".join(res.sentences))
            if on_done:
                on_done(res)
            return res

    _prev_ep: dict | None = None
    record_episodes = True  # off for replays, so a test run never teaches it anything

    def _context(self) -> str:
        """The turn just before, if it was recent: a follow-up ("the number is 9 6...") is about it."""
        prev = self._prev_ep
        try:
            from datetime import datetime

            if prev and time.time() - datetime.fromisoformat(prev["time"]).timestamp() < 600:
                return f"{prev.get('request', '')} {prev.get('reply', '')}"
        except (KeyError, ValueError):
            pass
        return ""

    def _episode(self, text: str, res: TurnResult, lesson_ids: list, skill_slugs: list) -> None:
        """Record this turn; learn from the one before if this one corrects, repeats or follows a failure of it."""
        if not self.record_episodes:
            return
        try:
            from . import episodes, lessons, skills

            if self._prev_ep is None:
                self._prev_ep = (episodes.recent(1) or [None])[-1]
            ep = episodes.record(text, res, lessons=lesson_ids, skills=skill_slugs)
            prev, self._prev_ep = self._prev_ep, ep
            if prev and prev.get("skills"):
                skills.record_outcome(prev["skills"], episodes.outcome(prev, ep))
            lessons.after_turn(ep, prev)
        except Exception as e:  # noqa: BLE001 - learning never breaks a turn
            print(f"Episode not recorded: {e!r}"[:200], flush=True)

    async def _interrupt(self):
        """Stop the running turn and read what's left of it, so the next question starts clean."""
        if self.client is None:
            return

        async def drain():
            # A subagent stopped mid-turn would otherwise go on in the background and report back later as a
            # turn of its own, which then answers the next request in place of its own reply.
            for task_id in list(self._tasks):
                try:
                    await self.client.stop_task(task_id)
                except Exception:  # noqa: BLE001 - already finished
                    pass
            self._tasks.clear()
            await self.client.interrupt()
            async for _ in self.client.receive_response():
                pass

        try:
            await asyncio.wait_for(drain(), 8)
        except BaseException:  # noqa: BLE001 - a stuck session is replaced next time
            await self._drop()

    def cancel(self) -> None:
        """Stop the current answer (the user said "stop" or started a new request)."""
        if self.busy and self.future is not None:
            self.future.cancel()

    def _log(self, request: str, r: TurnResult) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            new = not self.log_path.exists()
            with self.log_path.open("a", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "request", "seconds", "first_sentence_s", "cost_usd", "turns", "tools",
                                "reply", "error"])
                from . import hidden

                w.writerow([datetime.now().isoformat(timespec="seconds"), hidden.hide(request), round(r.seconds, 2),
                            None if r.first_text_s is None else round(r.first_text_s, 2),
                            None if r.cost_usd is None else round(r.cost_usd, 4), r.turns, ";".join(r.tools),
                            hidden.hide(" ".join(r.sentences))[:500], r.error or ""])
        except OSError:
            pass


class AgentLoop:
    """One asyncio loop thread shared by the guard and all workers."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="agents").start()


__all__ = ["Guard", "AgentLoop", "guard_system_prompt", "GUARD_PROMPT", "AGENT_DIR"]


def _default_logs():
    from .config import logs_dir

    return logs_dir()
