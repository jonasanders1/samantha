"""Orbit v2: speech in -> Claude Code guard (+ background workers) -> speech out.

    python -m orbit                 voice (wake word "Orbit", the shortcut, follow-ups)
    python -m orbit --text          type instead of talking (answers printed)
    python -m orbit --text --speak  type, hear the answers

The voice loop owns the mic and the speaker. Everything else (the guard's streamed answer,
task news, yes/no questions from workers) goes through Conversation.
"""

from __future__ import annotations

import csv
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from . import fillers, signoff, soul
from . import config as config_mod
from . import instant, transcript
from .agent_core import Gate
from .conversation import Conversation, classify, is_yes
from .tools import ToolCall, dispatch, macos
from .tools import system as system_tools

QUIT = re.compile(r"^\s*(goodbye|good bye|bye|exit|quit|shut down)[\s,]+(orbit|orbit)[.!]?\s*$", re.I)
BOLD, DIM, RESET = ("\033[1m", "\033[2m", "\033[0m") if sys.stdout.isatty() else ("",) * 3
SPOKEN_TOOLS = {"get_time_or_date", "spotify_control:now_playing", "get_battery"}


class Assistant:
    """Wires the guard, the task manager and the instant lane together. No audio in here."""

    def __init__(self, cfg: dict, conv: Conversation, guard_factory=None, worker_factory=None):
        from .agent_tools import (build_options, context_tools, hands_agents, orbit_tools, load_worker_servers,
                                  task_tools, ui_tools)
        from .context import snapshot
        from .guard import AgentLoop, Guard, guard_system_prompt
        from .tasks import TaskManager, notify_mac, worker_system_prompt

        self.cfg = cfg
        acfg = cfg.get("agent") or {}
        self.acfg = acfg
        self.conv = conv
        from . import uiax

        uiax.set_mode(acfg.get("ui_mode") or "background")  # background or watch (menu, or "show me" by voice)
        from . import hidden, learn

        hidden.ENABLED[0] = bool(acfg.get("hide_secrets", True))  # secrets -> [SECRET_n] before Claude sees them
        learn.ENABLED[0] = bool(acfg.get("learn", True))  # pick up lasting facts after personal exchanges
        learn.MODEL[0] = str(acfg.get("learn_model") or "haiku")
        from . import lessons

        lessons.ENABLED[0] = bool(acfg.get("learn_from_mistakes", True))  # lessons and skills from corrections
        lessons.MODEL[0] = str(acfg.get("learn_model") or "haiku")
        lessons.TIDY_MODEL[0] = str(acfg.get("tidy_model") or "sonnet")
        if not conv.notify_set:
            conv.notify = notify_mac if acfg.get("notifications", True) else (lambda a, b: None)
        log_dir = config_mod.logs_dir(cfg)
        self.loop = AgentLoop().loop
        ctx_cfg = acfg.get("context") or {}
        self.snapshot = (lambda: snapshot(ctx_cfg)) if ctx_cfg.get("enabled", True) else (lambda: "")
        write_roots = [str(Path(p).expanduser()) for p in acfg.get("write_roots", [])]

        worker_servers = load_worker_servers(acfg.get("worker_mcp"))
        worker_auto = list(acfg.get("worker_auto") or [])

        def worker_options(gate: Gate, resume: str | None, model: str | None = None):
            gate.worker, gate.write_roots, gate.auto_tools = True, write_roots, worker_auto
            tools = orbit_tools() + context_tools(self.snapshot) + ui_tools(who=gate.who)
            from . import routing

            own, other = routing.project_servers(gate.project)
            prompt = worker_system_prompt() + (f"\n\nThis task is {gate.project.capitalize()} work: use only "
                                               f"{gate.project.capitalize()}'s accounts and tools." if own or other else "")
            return build_options(acfg, gate, prompt, tools, model or acfg.get("worker_model"),
                                 partial=False, resume=resume, max_turns=int(acfg.get("worker_max_turns", 150)),
                                 extra_servers={**worker_servers, **own}, exclude=other)

        self.tasks = TaskManager(acfg, self.loop, conv, worker_options, client_factory=worker_factory,
                                 log_dir=log_dir)
        self.tasks.dry_run = macos.DRY_RUN

        def guard_options(gate: Gate):
            gate.dry_run = macos.DRY_RUN
            tools = orbit_tools() + context_tools(self.snapshot) + task_tools(self.tasks) + ui_tools(who="")
            return build_options(acfg, gate, guard_system_prompt(soul.enabled(acfg)), tools, acfg.get("guard_model"),
                                 partial=True, max_turns=int(acfg.get("guard_max_turns", 30)),
                                 setting_sources=acfg.get("guard_settings") or ["project"],
                                 exclude=acfg.get("guard_exclude", []), agents=hands_agents(acfg))

        self.guard = Guard(acfg, self.loop, conv, guard_options, snapshot=self.snapshot,
                           client_factory=guard_factory, log_dir=log_dir)
        self.log_path = log_dir / "requests.csv"
        self.on_mode = None  # personality changed by voice: the menu bar saves it and ticks its menu

    def start(self) -> None:
        self.guard.warm()

    def prewarm(self) -> None:
        """The user started talking (wake word or shortcut): get ready while they speak. Reconnect Claude Code if
        it was dropped after a long break, and read the front app's window once (its Accessibility tree built and
        watched), so a request about it starts with no waiting."""
        if not self.acfg.get("prewarm", True):
            return
        self.guard.warm()

        def prime():
            from . import uiax

            uiax.prime(None)

        threading.Thread(target=prime, daemon=True, name="prewarm").start()

    @property
    def busy(self) -> bool:
        return self.guard.busy

    def stop(self) -> None:
        self.guard.cancel()

    def handle(self, text: str, heard_at: float | None = None, on_done=None) -> str:
        """Route one command. Returns "instant", "stop" or "guard" (the guard answers in the background)."""
        heard_at = heard_at or time.perf_counter()
        signoff.new_request(text)  # "no tag" in a request leaves the tag off its messages
        if soul.enabled(self.acfg) and (m := soul.spoken_mode(text)):
            soul.set_mode(self.acfg, m, save=self.on_mode)
            self.conv.say(soul.SAID[m])
            self._log(text, "instant", heard_at, None)
            return "instant"
        from . import guide, uiax

        guiding = guide.is_guide_request(text)
        uiax.REQUEST_GUIDE[0] = guiding  # "how do I...", "show me where...", "guide me": its UI steps only show
        hit = instant.match(text)
        if hit == "stop":
            self.stop()
            self._log(text, "stop", heard_at, None)
            return "stop"
        if isinstance(hit, instant.UiCall):  # a step in the app in front: off this thread, it may ask first
            threading.Thread(target=self.run_ui, args=(hit,), daemon=True, name="instant-ui").start()
            print(f"   {DIM}-> {hit.tool}({hit.args}){RESET}")
            self._log(text, "instant", heard_at, None)
            return "instant"
        if isinstance(hit, ToolCall):
            res = dispatch(hit, confirmed=True)
            key = hit.name + (f":{hit.arguments.get('action')}" if "action" in hit.arguments else "")
            if key in SPOKEN_TOOLS or not getattr(res, "ok", True):
                self.conv.say(res.result)
            print(f"   {DIM}-> {hit.name}({hit.arguments}) = {res.result}{RESET}")
            self._log(text, "instant", heard_at, None)
            return "instant"
        if self.guard.busy:
            self.guard.cancel()  # a new request replaces the one being answered
        from . import guide_overlay

        guide_overlay.clear()  # what was pointed at belongs to the last request (it draws again if still needed)

        def done(res):
            print(f"   {DIM}[guard {res.seconds:.1f}s | first sentence "
                  f"{'-' if res.first_text_s is None else f'{res.first_text_s:.1f}s'} | "
                  f"tools: {', '.join(res.tools) or '-'}"
                  + (f" | ${res.cost_usd:.3f}" if res.cost_usd else "") + (f" | {res.error}" if res.error else "")
                  + f"]{RESET}")
            self._log(text, "guard", heard_at, res)
            if on_done:  # off the agents loop: on_done may wait for speech to finish
                threading.Thread(target=on_done, args=(res,), daemon=True).start()

        self.guard.submit(guide.GUARD_NOTE + text if guiding else text, on_done=done)
        return "guard"

    def run_ui(self, call) -> str:
        """An instant step in the app in front, through the same risk gate as Claude's ui_ tools: a step that
        sends, deletes or pays is asked out loud (and on screen) first, every time."""
        from . import uiax
        from .agent_core import ui_ask

        app = None
        if call.tool != "ui_open":
            try:
                app = uiax.frontmost()[1]
            except Exception:
                app = None
        args = dict(call.args, app=app) if app and call.tool in ("ui_key", "ui_type") else dict(call.args)
        if macos.DRY_RUN:
            print(f"   {DIM}-> dry run: {call.tool} not done{RESET}", flush=True)
            return "Dry run: nothing done."
        try:
            ask = ui_ask(call.tool, args)
            if ask and not self.conv.ask(ask):
                return "The user said no."
            from . import acting

            with acting.acting("Orbit (instant command)", acting.QUICK_WAIT_S, abort=uiax._check_abort):
                res = instant.run_ui(call, app)
            note = uiax.take_notes()
        except uiax.GuideOnly:
            self.conv.say("I'm only showing things right now, not doing them.")
            return uiax.GUIDE_REFUSED
        except acting.Busy as e:
            who = e.holder or "Another task"
            self.conv.say(f"{who} is using the screen right now, so I didn't do that. Try again in a moment.")
            return str(e)
        except uiax.Stopped as e:
            uiax.take_notes()
            return str(e)
        except Exception as e:  # noqa: BLE001
            res, note = f"Error: {e}", ""
        print(f"   {DIM}-> {res}{RESET}", flush=True)
        if uiax.FAILED.search(res.splitlines()[0] if res else ""):
            self.conv.say(res.splitlines()[0])
        elif note:
            self.conv.say(re.sub(r"\s*Tell the user that out loud.*$", "", note))
        return res

    def _log(self, text: str, lane: str, heard_at: float, res) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            new = not self.log_path.exists()
            with self.log_path.open("a", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "request", "lane", "first_sentence_s", "answer_s", "cost_usd", "tools", "error"])
                w.writerow([datetime.now().isoformat(timespec="seconds"), text, lane,
                            "" if res is None or res.first_text_s is None else round(res.first_text_s, 2),
                            round(time.perf_counter() - heard_at, 2),
                            "" if res is None or res.cost_usd is None else round(res.cost_usd, 4),
                            "" if res is None else ";".join(res.tools), "" if res is None else (res.error or "")])
        except OSError:
            pass


# -----------------------------------------------------------------------------
def run_text(cfg: dict, speak: bool) -> None:
    speaker = None
    if speak:
        from .tts import Speaker

        speaker = Speaker(cfg["tts"])
        speaker.load()

    def say(t: str) -> None:
        print(f"Orbit: {fillers.plain(t)}", flush=True)
        if speaker:
            speaker.speak(t)

    conv = Conversation(speak=say)
    system_tools.on_timer_done = conv.announce
    orbit = Assistant(cfg, conv)
    orbit.start()
    print("Orbit v2 (text mode). Type a request, or 'quit'.")
    while True:
        for n in conv.take_news():
            say(n)
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text.lower() in ("quit", "exit") or QUIT.match(text):
            break
        if orbit.handle(text) != "guard":
            continue
        while orbit.busy or (orbit.guard.future and not orbit.guard.future.done()):
            q = conv.next_question()
            if q:
                conv.resolve(q, input(f"Orbit asks: {q.text} (yes/no) "))
            time.sleep(0.05)
        if speaker:
            speaker.wait()
    orbit.tasks.cancel_all()


# -----------------------------------------------------------------------------
def tick(cfg: dict, key: str = "ack_sound") -> None:
    """A short, quiet sound: "I heard you" / "stopped listening" (no speech, ~0.1 s)."""
    default = "/System/Library/Sounds/Pop.aiff" if key == "stop_sound" else "/System/Library/Sounds/Tink.aiff"
    sound = (cfg.get("agent") or {}).get(key, default)
    if sound:
        try:
            subprocess.Popen(["afplay", "-v", str((cfg.get("agent") or {}).get("ack_volume", 0.25)), sound],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass


def run_voice(cfg: dict, status=None, on_ready=None, on_tasks=None, on_question=None, on_details=None,
              live=None, on_mode=None) -> None:
    """live: a LiveFeed (orbit.live) for the live window: your words while you talk, its reply as it says it."""
    from .main import MIC_BLOCKED, _quiet

    transcript.setup(config_mod.logs_dir(cfg) / "transcript.log")
    from .stt import FRAME as FRAME_SIZE, Listener
    from .trigger import address, make_trigger, strip_name
    from .tts import Speaker

    status = status or (lambda s: None)
    print("Loading...")
    t0 = time.perf_counter()
    from . import sensitivity

    sens = sensitivity.configure(cfg["stt"], cfg.get("trigger"))
    print(f"Mic sensitivity: {sens.profile().label}", flush=True)
    listener = Listener(cfg["stt"])
    _quiet(listener.load)
    speaker = Speaker(cfg["tts"])
    _quiet(speaker.load)
    conv = Conversation(speak=lambda t: (print(f"Orbit: {fillers.plain(t)}", flush=True), speaker.speak(t)))
    system_tools.on_timer_done = conv.announce
    orbit = Assistant(cfg, conv)
    if on_details:  # task reports also go to the Orbit window
        from . import garmin
        garmin.on_details = on_details  # Garmin tables go to the result card
        mac_notify = conv.notify
        conv.notify = lambda title, text: (mac_notify(title, text[:200]), on_details(title, text))
    orbit.tasks.on_change = (lambda: on_tasks(orbit.tasks)) if on_tasks else (lambda: None)
    orbit.on_mode = on_mode
    orbit.start()
    if live is not None:
        speaker.on_play = live.sentence
        speaker.on_idle = live.idle
        orbit.guard.on_tool = lambda name, inp: live.tool(name)

    trigger = make_trigger(cfg["trigger"], cfg["stt"].get("input_device"))
    tcfg = cfg["trigger"]
    always = tcfg.get("mode", "always") == "always"
    push = tcfg.get("mode") == "push"
    names = (tcfg.get("names") or ["orbit"]) if always and tcfg.get("require_name", True) else []
    wake_threshold = float(tcfg.get("wake_threshold", 0.2))
    weak_threshold = float(tcfg.get("wake_weak_threshold", 0.1))
    follow_up_s = float(tcfg.get("follow_up_s", 6))
    show_ignored = bool(tcfg.get("show_ignored", False))
    barge_level = float(tcfg.get("interrupt_wake_level", 0.6))
    if names and tcfg.get("wake_model", True):
        try:
            from .stt import WakeDetector

            listener.wake = _quiet(lambda: WakeDetector(tcfg.get("wakeword_model", "hey_jarvis")))
        except Exception as e:
            print(f"[wake] openWakeWord unavailable ({e}); only the transcript is checked for \"Orbit\".")
    # Echo cancelling: everything the Mac plays (any app) is removed from the mic, for its own voice too. In shortcut
    # mode it also feeds the "Hey Orbit" detector, so music or a video can't start or spoil a turn.
    if cfg["stt"].get("capture", "auto") in ("aec", "auto"):
        from .capture import helper_path, make_echo_cancelled_mic

        if cfg["stt"].get("capture") == "aec" or helper_path():
            listener.source = make_echo_cancelled_mic(FRAME_SIZE, int(cfg["stt"].get("echo_delay_ms", 0)),
                                                      str(config_mod.logs_dir(cfg) / "capture.csv"),
                                                      cfg["stt"].get("echo_canceller", "webrtc"))
    aec = listener.source is not None
    if aec:
        sensitivity.METER_SOURCE = lambda cb: listener.source.stream(cb, blocksize=512)
        print("Echo cancelling on: the Mac's own sound is removed from the mic, so you can interrupt Orbit.")
        if cfg["stt"].get("duck_while_listening", False):
            from .duck import Ducker

            listener.on_listen = Ducker(float(cfg["stt"].get("duck_level", 0.3)),
                                        playing=listener.source.playing).listening

    if hasattr(trigger, "on_any_press"):  # Esc or the shortcut stop a running UI action
        from . import uiax

        trigger.on_any_press = lambda key, stop: stop and uiax.stop_key(str(key) == "Key.esc") and print(
            "[ui] stopped by the user", flush=True)

    # "Hey Orbit": a small always-on detector next to the shortcut (orbit/wake.py).
    if push and tcfg.get("voice_wake", True) and hasattr(trigger, "fire_voice"):
        try:
            from .wake import CHUNK as WAKE_CHUNK, MODEL, VoiceWake

            if MODEL.exists():
                def heard_not_echo(audio):
                    """The name check, minus its own voice: while it talks, a transcript that is mostly
                    what it just said ("…Sent hands-free…") is its echo, not you."""
                    text = listener.transcribe(audio)
                    if speaker.speaking and text and echo_of(text, spoken_recently(speaker, 8)):
                        return ""
                    return text

                vw = VoiceWake(trigger, names=[n for n in (tcfg.get("names") or ["orbit"]) if n != "jarvis"],
                               threshold=float(tcfg.get("voice_wake_threshold", 0.5)),
                               verify=heard_not_echo if tcfg.get("voice_wake_check", True) else None,
                               # while it talks, "Hey Orbit" stops it (the loop turns it into an interrupt)
                               busy=lambda: bool(speaker.speaking) and not tcfg.get("wake_interrupts", True),
                               device=cfg["stt"].get("input_device"), log=lambda m: print(m, flush=True),
                               stream_factory=(lambda on_audio: listener.source.stream(
                                   lambda d, n, t, st: on_audio(d[:, 0]), blocksize=WAKE_CHUNK)) if aec else None)
                vw.use_sensitivity = True
                listener.voice_wake = vw
                trigger.voice_wake = vw
                vw.set_enabled(True)
            else:
                print(f"[wake] no model at {MODEL}: only the shortcut starts a turn.", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[wake] \"Hey Orbit\" unavailable ({e}); the shortcut still works.", flush=True)

    if hasattr(trigger, "take_press"):
        def on_press():
            orbit.stop()
            speaker.stop()
            status("listening")
            print(f"\n{BOLD}Listening...{RESET} {DIM}(shortcut){RESET}")
        trigger.on_press = on_press

    def barge_in(score: float) -> None:
        if speaker.speaking:
            print(f"   {DIM}(interrupted, wake {score:.2f}){RESET}")
            speaker.stop()

    print(f"Ready in {time.perf_counter() - t0:.1f}s.")
    print(f"{BOLD}{trigger.describe()} Say \"goodbye Orbit\" or press Ctrl+C to quit.{RESET}")
    if on_ready:
        on_ready(trigger)
    if (cfg.get("agent") or {}).get("greeting", True):
        speaker.speak("Orbit online.")
        speaker.wait()
    status("ready")

    def listen_answer() -> str:
        speaker.wait()
        time.sleep(0.2)
        audio, _ = listener.record()
        return listener.transcribe(audio) if len(audio) else ""

    if push:
        lst = getattr(trigger, "_listener", None)
        trusted = getattr(lst, "IS_TRUSTED", None)
        print(f"Shortcut listener: {'running' if trigger.ok else 'FAILED: ' + str(trigger.error)}"
              + ("" if trusted is None else f", macOS trusts it: {trusted}"), flush=True)
        _push_loop(cfg, orbit, conv, listener, speaker, trigger, status, listen_answer, follow_up_s,
                   show_question=on_question or (lambda q: None), live=live)
        orbit.tasks.cancel_all()
        print("Bye.")
        return

    replied_at = 0.0
    awaiting = False
    silent_s, warned = 0.0, False
    while True:
        # 1. A yes/no question from the guard or a worker comes first.
        q = conv.next_question()
        if q:
            status("speaking")
            speaker.speak(q.text)
            answer = listen_answer()
            print(f"Orbit: {q.text}\nYou: {answer or '(no answer)'}")
            transcript.you(answer) if answer else transcript.note("no answer")
            conv.resolve(q, answer)
            if not q.answer:
                speaker.speak("Okay, I won't.")
            status("ready")
            continue
        # 2. News from background tasks, when nothing else is being said.
        if conv.pending() and not orbit.busy and not speaker.speaking:
            for n in conv.take_news():
                speaker.speak(n)
            replied_at = time.perf_counter()
        if not aec:
            speaker.wait()  # without echo cancelling the mic would hear Orbit
        try:
            trigger.wait()
        except (KeyboardInterrupt, EOFError):
            break
        deliverable = not orbit.busy and not speaker.speaking
        t_listen = time.perf_counter()
        try:
            audio, tm = listener.record(
                on_start=lambda: (status("listening"), getattr(orbit, "prewarm", lambda: None)()),
                abort=conv.attention if (deliverable or not conv.has_question()) else None,
                idle_s=1.0 if (conv.pending() or orbit.busy or speaker.speaking) else None,
                on_wake=barge_in if aec else None, wake_level=barge_level)
        except KeyboardInterrupt:
            break
        if tm.get("aborted"):
            continue
        forced = False
        if hasattr(trigger, "take_press"):
            forced = trigger.take_press(tm["vad_end"] if len(audio) else None)
        if listener.last_peak < 1e-6:
            silent_s += time.perf_counter() - t_listen
            if silent_s >= 5 and not warned:
                print(MIC_BLOCKED)
                warned = True
        else:
            silent_s = 0.0
        if not len(audio):
            status("ready")
            continue
        wake = tm.get("wake", 0.0)
        quiet_now = not speaker.speaking and not orbit.busy
        follow_up = bool(names) and follow_up_s > 0 and replied_at > 0 and quiet_now and \
            len(audio) <= 8 * 16000 and tm.get("speech_start", 0) - replied_at <= follow_up_s
        if not names or forced or awaiting or follow_up or wake >= weak_threshold:
            text = listener.transcribe(audio)
        else:
            start_text = listener.transcribe_start(audio)
            text = listener.transcribe(audio) if (address(start_text, names, wake, wake_threshold,
                                                          weak_threshold)[0] is not None
                                                  or QUIT.match(start_text)) else ""
            if not text and start_text and show_ignored:
                print(f"   {DIM}(ignored: {start_text}  wake {wake:.2f}){RESET}")
        if not text:
            awaiting = False
            status("ready")
            continue
        if QUIT.match(text):
            you_said(text)
            speaker.stop()
            speaker.speak("Goodbye.")
            speaker.wait()
            break
        if getattr(trigger, "paused", False) and not forced:
            continue
        if names and not awaiting and not forced:
            command, reason = address(text, names, wake, wake_threshold, weak_threshold)
            if command is None and follow_up:
                command, reason = text, "follow-up"
            if command is None:
                if show_ignored:
                    print(f"   {DIM}(ignored: {text}  wake {wake:.2f}){RESET}")
                status("ready")
                continue
            print(f"   {DIM}(for Orbit: {reason}, wake {wake:.2f}){RESET}")
            if command == "":
                you_said(text)
                speaker.stop()
                tick(cfg)
                awaiting = True
                status("ready")
                continue
            text = command
        elif names:
            text = strip_name(text, names) or text
        awaiting = False
        you_said(text)
        speaker.stop()  # whatever Orbit was saying, you have the word now
        speaker.reset_timer()
        tick(cfg)
        status("thinking")
        heard_at = tm["vad_end"]

        def answered(res, heard_at=heard_at):
            nonlocal replied_at
            speaker.wait()
            replied_at = time.perf_counter()
            if speaker.first_audio_at:
                print(f"   {DIM}[first sound {speaker.first_audio_at - heard_at:.1f}s after you stopped talking]{RESET}")
            status("ready")

        lane = orbit.handle(text, heard_at=heard_at, on_done=answered)
        if lane != "guard":
            if lane == "stop":
                speaker.stop()
            replied_at = time.perf_counter()
            status("ready")
    orbit.tasks.cancel_all()
    print("Bye.")


def is_yes_answer(text: str) -> bool:
    return is_yes(text)


def _push_loop(cfg, orbit, conv, listener, speaker, trigger, status, listen_answer, follow_up_s,
               show_question=lambda q: None, live=None) -> None:
    """Keyboard shortcut mode: the mic is closed except while you use the shortcut, while Orbit waits for
    a yes/no answer, and for follow_up_s seconds after an answer (no shortcut needed for a follow-up)."""
    from .live import LiveFeed

    live = live or LiveFeed(enabled=False)
    follow = threading.Event()
    from . import typed as typed_box
    from .intent import real_request
    from .trigger import strip_name

    # question | always | off; read each time, so the menu's "Keep listening after it replies" works at once
    follow_mode = lambda: str((cfg.get("trigger") or {}).get("follow_up", "question"))  # noqa: E731
    names = [n for n in ((cfg.get("trigger") or {}).get("names") or ["orbit"]) if n != "jarvis"]
    last_said = [""]       # its last reply: did it end with a question?
    current = [0]          # id of the latest request: only its answer reports timing / opens the follow-up
    typed_req = [-1]       # id of the latest typed request: its follow-up is the type box, not the mic
    res_heard = [0.0]
    asking = [None]        # the yes/no question on screen right now
    hushed = [0.0]         # when Esc / an interrupt last stopped it
    listening_on = threading.Event()  # set while it listens on by itself after a reply (Esc clears)
    esc_stop = threading.Event()

    class _Either:  # abort a recording on a key press or on Esc
        def is_set(self) -> bool:
            return trigger.pressed.is_set() or esc_stop.is_set() or typed_box.has()

    def interrupt(why: str, everything: bool = False) -> bool:
        """Stop it now: speech, the answer being worked on, the mic, a follow-up, an open question (= no).
        Background tasks keep running unless everything (Esc held 1 s). False if it wasn't doing anything."""
        from . import liveview

        viewing = liveview.stop_if_on("Esc")  # Esc always turns the live camera view off
        q = asking[0]
        recording = trigger.state in ("down", "tap", "voice")
        active = bool(speaker.speaking or orbit.busy or recording or q is not None or follow.is_set()
                      or listening_on.is_set())
        if not active and not everything:
            if live.state.mode != "hidden":
                live.cancel()  # Esc on a finished answer that is still on screen: put it away
            return viewing
        hushed[0] = time.monotonic()
        esc_stop.set()       # ends listening on after a reply
        current[0] += 1      # whatever answer is still coming must not speak or open the mic
        follow.clear()
        speaker.stop()
        orbit.stop()
        if recording:
            trigger.state = "cancel"  # the recording ends and is thrown away
        if q is not None and not q.done.is_set():
            conv.resolve(q, "")
        live.cancel()
        from . import guide_overlay

        guide_overlay.clear()  # kept drawings too: Esc means "enough"
        status("ready")
        print(f"   {DIM}[stopped: {why}]{RESET}", flush=True)
        transcript.note(f"stopped ({why})")
        if everything:
            orbit.tasks.cancel_all()
            speaker.speak("Stopped everything.")
        else:
            tick(cfg, "stop_sound")
        return True

    trigger.on_escape = lambda held: interrupt("Esc held" if held else "Esc", everything=held)

    def answered(res, req_id):
        speaker.wait()
        if req_id != current[0]:
            return  # replaced by a newer request
        live.done()
        if speaker.first_audio_at:
            print(f"   {DIM}[first sound {speaker.first_audio_at - res_heard[0]:.1f}s after you stopped talking]{RESET}")
        status("ready")
        said = " ".join(res.sentences).strip()
        last_said[0] = said
        if time.monotonic() - hushed[0] < 5:
            return  # stopped by the user: no follow-up mic
        if req_id == typed_req[0]:  # typed (maybe because talking isn't possible): a question reopens the text field
            if said.endswith("?") and getattr(trigger, "on_type", None):
                trigger.on_type()
            return
        if follow_up_s > 0 and (follow_mode() == "always" or (follow_mode() == "question" and said.endswith("?"))):
            time.sleep(0.6)  # let the last word die away in the room before the mic opens
            follow.set()

    def run_command(text: str, heard_at: float, was_typed: bool = False) -> bool:
        """False = quit."""
        if QUIT.match(text) and not was_typed:
            speaker.stop()
            speaker.speak("Goodbye.")
            speaker.wait()
            return False
        if was_typed:
            learned = typed_box.learn_from(text)
            if learned:
                print(f"   {DIM}[vocabulary: learned {', '.join(learned)}]{RESET}", flush=True)
        else:
            if echo_of(text, spoken_recently(speaker)) or echo_of(text, [" ".join(spoken_recently(speaker))]):
                print(f"   {DIM}(ignored my own voice: {text}){RESET}")
                return True
            typed_box.heard(text)
        you_said(text + (" (typed)" if was_typed else ""))
        live.heard(text)
        speaker.reset_timer()
        status("thinking")
        res_heard[0] = heard_at
        current[0] += 1
        req = current[0]
        if was_typed:
            typed_req[0] = req
        lane = orbit.handle(text, heard_at=heard_at, on_done=lambda res: answered(res, req))
        if lane != "guard":
            if lane == "stop":
                speaker.stop()
                live.cancel()
            else:
                threading.Thread(target=lambda: (speaker.wait(), live.done()), daemon=True).start()
            status("ready")
        return True

    def live_partials(stop: threading.Event) -> None:
        """While you talk: transcribe what's been said so far, about once a second (skips a round when the
        model is busy, so the final transcription never waits on it)."""
        while not stop.wait(0.8):
            try:
                live.partial(listener.transcribe_partial())
            except Exception:
                pass

    toggle = getattr(trigger, "toggle", False)
    max_s = float((cfg.get("trigger") or {}).get("max_listen_s", 180))

    def record_turn():
        """One recording with the shortcut (already pressed). (text, timings) or (None, ...) if cancelled."""
        tick(cfg)
        getattr(orbit, "prewarm", lambda: None)()
        status("listening")
        how = "Hey Orbit, ends when you stop talking" if trigger.state == "voice" else \
            f"shortcut{', tap again when done' if toggle else ''}"
        print(f"\n{BOLD}Listening...{RESET} {DIM}({how}){RESET}")
        live.listening()
        stop = threading.Event()
        if live.enabled:
            threading.Thread(target=live_partials, args=(stop,), daemon=True).start()
        try:
            audio, tm = listener.record_ptt(trigger, max_s=max_s)
        finally:
            stop.set()
        status("ready")
        if audio is None or not len(audio):
            live.cancel()
        if audio is None:
            print(f"   {DIM}(not for Orbit: another key was pressed with the shortcut){RESET}")
            return None, tm
        if toggle:
            tick(cfg, "stop_sound")
        if tm.get("max"):
            print(f"   {DIM}(stopped listening after {max_s:.0f} s){RESET}")
        return (listener.transcribe(audio) if len(audio) else ""), tm

    def answer_question(q) -> str | None:
        """Yes/no answers use the shortcut too (no open mic, so Orbit can't answer itself).
        None if the owner answered with the on-screen buttons meanwhile."""
        speaker.wait()
        trigger.wait(timeout=0)  # drop a press made while the question was being spoken
        status("waiting")
        if toggle_answer and voice_answer_s > 0:
            # Hands-free: once it has finished asking, the mic opens by itself for a short while (echo-cancelled,
            # so its own voice isn't taken as the answer). The buttons, Return and the shortcut still work.
            stop = threading.Event()
            trigger.pressed.clear()  # a press from before the question (the request itself) isn't an answer

            def watch():
                while not stop.is_set():
                    if q.done.is_set() or trigger.pressed.is_set() or typed_box.has():
                        stop.set()
                        return
                    time.sleep(0.1)

            threading.Thread(target=watch, daemon=True).start()
            status("listening")
            live.waiting(f"{q.text}  (listening: say yes or no)")
            audio, tm = listener.record(abort=stop, idle_s=voice_answer_s)
            stop.set()
            status("waiting")
            if q.done.is_set():
                return None
            if typed_box.has():
                return typed_box.take()
            if "aborted" not in tm and len(audio):
                text = listener.transcribe(audio)
                if text:
                    return text
        if toggle_answer:
            end = time.time() + answer_wait_s
            while time.time() < end:
                if q.done.is_set():
                    return None
                if typed_box.has():
                    return typed_box.take()
                if trigger.wait(timeout=0.2):
                    if q.done.is_set():
                        return None
                    text, _ = record_turn()
                    return text or ""
            return ""
        time.sleep(0.2)
        if typed_box.has():
            return typed_box.take()
        audio, _ = listener.record()
        if typed_box.has():
            return typed_box.take()
        return listener.transcribe(audio) if len(audio) else ""

    toggle_answer = toggle

    def handle_question(q) -> None:
        """Say the plain question, show the details on screen, and only take a clear yes as yes.
        "What is it?" gets an explanation and the question again; buttons on screen work too."""
        asking[0] = q
        show_question(q)
        live.waiting(q.text)
        status("speaking")
        speaker.speak(q.text)
        rounds = 0
        while not q.done.is_set():
            answer = answer_question(q)
            if answer is None:  # answered on screen
                transcript.note(f"answered {'Yes' if q.answer else 'No'} on screen")
                break
            kind = classify(answer)
            print(f"Orbit: {q.text}\nYou: {answer or '(no answer)'} [{kind}]")
            transcript.you(answer) if answer else transcript.note("no answer")
            if kind in ("yes", "no", "none") or rounds >= 3:
                conv.resolve(q, answer if kind == "yes" else "")
                break
            rounds += 1
            live.waiting(q.text)
            if kind == "explain":
                speaker.speak(q.explain or "The details are in the Orbit window.")
                speaker.speak("Should I go ahead? Say yes or no.")
            else:
                speaker.speak("Sorry, was that a yes or a no?")
        asking[0] = None
        show_question(None)
        live.resume("Going ahead…" if q.answer else "")
        trigger.wait(timeout=0)  # a press used for the answer must not start a new recording
        if not q.answer and time.monotonic() - hushed[0] > 2:  # after Esc: quiet
            speaker.speak("Okay, I won't.")
        status("ready")
    answer_wait_s = float((cfg.get("trigger") or {}).get("answer_wait_s", 90))
    voice_answer_s = float((cfg.get("trigger") or {}).get("voice_answer_s", 15))  # 0 = answer with the shortcut only

    while True:
        q = conv.next_question()
        if q:
            handle_question(q)
            continue
        if conv.pending() and not orbit.busy and not speaker.speaking:
            for n in conv.take_news():
                speaker.speak(n)
        text = typed_box.take()
        if text is not None:  # typed in the type box: like a spoken request, exact, and it stops its talking
            if speaker.speaking or orbit.busy:
                interrupt("typed")
            follow.clear()
            esc_stop.clear()
            live.listening()
            if not run_command(text, time.perf_counter(), was_typed=True):
                break
            continue
        try:
            pressed = trigger.wait(timeout=0.2)
        except KeyboardInterrupt:
            break
        if not pressed:
            # Follow-up: right after an answer, listen briefly without the shortcut.
            if follow.is_set() and not orbit.busy and not speaker.speaking and not conv.pending():
                # Conversation: it finished, so it listens on by itself (no "Hey Orbit", no shortcut).
                # Noise, a breath or "uh" is dropped and it keeps listening; follow_up_s of silence ends it,
                # Esc ends it at once.
                follow.clear()
                asked = last_said[0].rstrip().endswith("?")
                tick(cfg)
                print(f"\n{BOLD}Listening...{RESET} {DIM}(go on, no need to say its name; Esc to stop){RESET}")
                live.listening()
                status("listening")
                deadline = time.monotonic() + follow_up_s
                text, tm = "", {}
                esc_stop.clear()
                listening_on.set()
                while time.monotonic() < deadline - 0.5 and not _Either().is_set():
                    audio, tm = listener.record(abort=_Either(), idle_s=deadline - time.monotonic(),
                                                conversational=True)
                    if not len(audio) or tm.get("aborted") or esc_stop.is_set():
                        break
                    heard = listener.transcribe(audio)
                    if heard and echo_of(heard, spoken_recently(speaker)):
                        print(f"   {DIM}(ignored my own voice: {heard}){RESET}")
                        continue
                    ok, why = real_request(heard, after_question=asked, hands_free=True,
                                           loud_fraction=getattr(listener, "take_loud_fraction", lambda: None)())
                    if ok:
                        text = heard
                        break
                    print(f"   {DIM}(dropped, still listening: {why}: {heard!r}){RESET}")
                listening_on.clear()
                status("ready")
                if esc_stop.is_set():
                    continue  # Esc: stopped, quietly
                if not text:
                    live.cancel()
                    if not trigger.pressed.is_set():
                        print(f"   {DIM}(quiet, stopped listening){RESET}")
                elif not run_command(text, tm["vad_end"]):
                    break
            continue
        # The shortcut (or "Hey Orbit") while it talks or works: stop it, nothing else. Only a press while
        # it's idle starts listening.
        if speaker.speaking or orbit.busy:
            how = "Hey Orbit" if trigger.state == "voice" else "shortcut"
            trigger.state = "idle"
            interrupt(how)
            continue
        follow.clear()
        speaker.stop()
        by_voice = trigger.state == "voice"
        text, tm = record_turn()
        if text is None:  # Cmd+C and friends
            continue
        if text and by_voice:  # "Hey Orbit, what's ..." -> "what's ..."
            stripped = strip_name(text, names)
            text = text if stripped is None else stripped
        ok, why = real_request(text, hands_free=by_voice, loud_fraction=getattr(listener, "take_loud_fraction", lambda: None)())
        if not ok:  # noise, a breath, "uh", the tail of its name: no answer made up from it
            print(f"   {DIM}(nothing heard){RESET}" if not text else
                  f"   {DIM}(dropped: {why}: {text!r}){RESET}")
            live.cancel()
            status("ready")
            continue
        if not run_command(text, tm["vad_end"]):
            break


NO = re.compile(r"^\s*(no|nope|nah|don'?t|do not|stop|cancel|never ?mind|wait|not now)\b", re.I)


def spoken_recently(speaker, seconds: float = 20.0) -> list[str]:
    now = time.perf_counter()
    return [t for at, t in getattr(speaker, "history", []) if now - at <= seconds]


def echo_of(heard: str, said: list[str], threshold: float = 0.6) -> bool:
    """True if what the mic heard is mostly something Orbit just said (its voice coming back)."""
    import difflib

    words = re.findall(r"[a-z0-9']+", heard.lower())
    if not words or not said:
        return False
    for s in said:
        ref = re.findall(r"[a-z0-9']+", s.lower())
        if not ref:
            continue
        m = difflib.SequenceMatcher(None, words, ref)
        matched = sum(b.size for b in m.get_matching_blocks())
        if matched / len(words) >= threshold:
            return True
    return False


def you_said(text: str) -> None:
    print(f"You: {text}")
    transcript.you(text)
