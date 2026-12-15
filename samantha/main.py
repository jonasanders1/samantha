"""Samantha main loop: trigger -> listen -> transcribe -> think -> act -> speak.

  python -m samantha                 voice mode (hotkey, wake word or Enter; see config.yaml)
  python -m samantha --text          type commands instead of speaking (build step 2)
  python -m samantha --text --speak  type commands, hear replies
  python -m samantha --dry-run       tools are logged, not run
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import threading
import time
import warnings
from datetime import datetime
from pathlib import Path

from . import config as config_mod
from .tools import TOOLS, macos
from .tools import system as system_tools

YES = re.compile(r"\b(yes|yeah|yep|sure|do it|go ahead|confirm|ok|okay|please do|affirmative)\b", re.I)
NO = re.compile(r"\b(no|nope|don't|do not|cancel|stop|never ?mind)\b", re.I)
DISMISS = re.compile(r"^\s*(never ?mind|cancel|nothing|stop)[.!]?\s*$", re.I)
QUIT = re.compile(r"^\s*(goodbye|good bye|bye|exit|quit|shut down)[\s,]+samantha[.!]?\s*$", re.I)


def is_yes(answer: str) -> bool:
    return bool(YES.search(answer)) and not NO.search(answer)


class LatencyLog:
    FIELDS = ["time", "text", "tools", "vad_end_ms", "stt_ms", "llm_first_token_ms", "llm_ms",
              "tool_ms", "first_audio_ms", "total_ms"]

    def __init__(self, log_dir: str):
        self.path = config_mod.logs_dir({"log_dir": log_dir}) / "latency.csv"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            with self.path.open("w", newline="") as f:
                csv.writer(f).writerow(self.FIELDS)

    def write(self, row: dict) -> None:
        with self.path.open("a", newline="") as f:
            csv.DictWriter(f, self.FIELDS, extrasaction="ignore").writerow(
                {k: (round(v) if isinstance(v, float) else v) for k, v in row.items()}
            )


def print_timings(row: dict) -> None:
    parts = [f"{k.replace('_ms', '')} {row[k]:.0f}ms" for k in
             ("stt_ms", "llm_first_token_ms", "llm_ms", "tool_ms", "first_audio_ms", "total_ms")
             if isinstance(row.get(k), (int, float))]
    print("   [" + " | ".join(parts) + "]")


def clean_inherited_env() -> None:
    """Drop Claude Code session variables Samantha may inherit when it's started from a Claude Code session.

    Samantha's own Claude calls must run as a fresh, standalone client on the owner's claude.ai login,
    not as a child of whatever session launched the app."""
    for k in list(os.environ):
        if k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_AGENT_SDK_VERSION"):
            os.environ.pop(k, None)


def quiet_startup(cfg: dict) -> None:
    """Hide download chatter once the models are on disk.

    Must run before parakeet_mlx / mlx_audio import huggingface_hub, which
    reads these variables at import time.
    """
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("TQDM_DISABLE", "1")  # Chatterbox draws a progress bar per sentence
    # A library leaves one semaphore for multiprocessing's tracker to clean up at exit: harmless, hide the warning.
    os.environ.setdefault("PYTHONWARNINGS", "ignore:resource_tracker:UserWarning")
    warnings.filterwarnings("ignore", message=r"resource_tracker")
    warnings.filterwarnings("ignore", message=r".*torch\.jit\.script.*is deprecated")
    hub = Path(os.environ.get("HF_HUB_CACHE") or Path(os.environ.get("HF_HOME", Path.home() / ".cache/huggingface")) / "hub")
    repos = [cfg["stt"]["model"]] + ([cfg["tts"]["model"]] if cfg["tts"].get("engine", "kokoro") in ("kokoro", "mlx") else [])
    if all(any((hub / f"models--{r.replace('/', '--')}" / "snapshots").glob("*/*")) for r in repos):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")  # no network check, no "unauthenticated requests" warning


def setup_claude(cfg: dict, say, confirm):
    """Connect ask_claude to the Claude Code bridge. Returns the bridge, or None if off/unavailable."""
    from .tools import claude as claude_tool

    ccfg = cfg.get("claude") or {}
    if not ccfg.get("enabled"):
        return None
    try:
        from .claude_bridge import ClaudeBridge
    except ImportError as e:
        print(f"[claude] not available ({e}). Run: .venv/bin/pip install claude-agent-sdk")
        return None
    bridge = ClaudeBridge(ccfg, log_dir=config_mod.logs_dir(cfg), dry_run=macos.DRY_RUN)
    bridge.warm()  # start Claude Code now so the first request doesn't wait for it
    confirming = threading.Event()

    def confirm_by_voice(question: str) -> bool:
        confirming.set()
        try:
            return confirm(question)
        finally:
            confirming.clear()

    def handler(request: str) -> str:
        say("On it.")
        done = threading.Event()

        def progress():
            wait = 12
            while not done.wait(wait):
                if not confirming.is_set():
                    say("Still working on it.")
                wait = 25

        threading.Thread(target=progress, daemon=True).start()
        try:
            r = bridge.ask(request, confirm=confirm_by_voice)
        finally:
            done.set()
        cost = f"${r.cost_usd:.3f}" if r.cost_usd is not None else "$?"
        print(f"   [claude {r.seconds:.1f}s | {cost} | tools: {', '.join(r.tools) or '-'}"
              + (f" | denied: {', '.join(r.denied)}" if r.denied else "") + (f" | error: {r.error}" if r.error else "") + "]")
        return r.text

    claude_tool.HANDLER = handler
    return bridge


def build_brain(cfg: dict):
    from .llm import Brain

    llm_cfg = dict(cfg["llm"])
    return Brain(llm_cfg, enabled_tools=cfg["tools"].get("enabled"))


# ---------------------------------------------------------------------------
def run_text(cfg: dict, speak: bool) -> None:
    brain = build_brain(cfg)
    try:
        brain.warm_up()
    except Exception as e:
        sys.exit(f"Can't reach Ollama at {cfg['llm']['host']} ({e}). Is the Ollama app running? "
                 f"Did you run: ollama pull {cfg['llm']['model']}")
    speaker = None
    if speak:
        from .tts import Speaker

        speaker = Speaker(cfg["tts"])
        speaker.load()
        system_tools.on_timer_done = speaker.speak
    else:
        system_tools.on_timer_done = lambda t: print(f"\nSamantha: {t}")
    log = LatencyLog(cfg["log_dir"])

    def text_confirm(question: str) -> bool:
        if speaker:
            speaker.speak(question)
        return is_yes(input(f"Samantha: {question} (yes/no) "))

    setup_claude(cfg, say=(speaker.speak if speaker else lambda t: print(f"Samantha: {t}")), confirm=text_confirm)
    print("Samantha (text mode). Type a command, or 'quit'.")
    while True:
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        if text.lower() in ("quit", "exit") or QUIT.match(text):
            return
        t0 = time.perf_counter()
        if speaker:
            speaker.reset_timer()

        def confirm(question: str) -> bool:
            if speaker:
                speaker.speak(question)
            return is_yes(input(f"Samantha: {question} (yes/no) "))

        result = brain.respond(text, on_sentence=speaker.speak if speaker else None, confirm=confirm)
        print(f"Samantha: {result.reply}")
        for call, res in zip(result.tool_calls, result.tool_results):
            print(f"   -> {call.name}({call.arguments}) = {res}")
        row = {"time": datetime.now().isoformat(timespec="seconds"), "text": text,
               "tools": ";".join(c.name for c in result.tool_calls), **result.timings}
        if speaker:
            speaker.wait()
            if speaker.first_audio_at:
                row["first_audio_ms"] = (speaker.first_audio_at - t0) * 1000
        row["total_ms"] = (time.perf_counter() - t0) * 1000
        print_timings(row)
        log.write(row)


# ---------------------------------------------------------------------------
BOLD, DIM, YELLOW, RESET = ("\033[1m", "\033[2m", "\033[33m", "\033[0m") if sys.stdout.isatty() else ("",) * 4
MIC_BLOCKED = (
    f"{YELLOW}! The microphone is giving pure silence. macOS is probably blocking it.\n"
    "  Open System Settings > Privacy & Security > Microphone, turn on the app you run Samantha from\n"
    f"  (Terminal, iTerm, VS Code...), then quit and reopen that app.{RESET}"
)


def _quiet(fn, *args):
    """Run a model loader without its chatty prints; show them only if it fails."""
    import contextlib
    import io

    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            return fn(*args)
    except BaseException:
        print(buf.getvalue(), end="")
        raise


def run_voice(cfg: dict, status=None, on_ready=None) -> None:
    """status(state) is called with ready/listening/thinking/speaking (used by the menu bar app)."""
    status = status or (lambda s: None)
    from .stt import FRAME as FRAME_SIZE, Listener
    from .trigger import address, make_trigger, strip_name
    from .tts import Speaker

    print("Loading models...")
    t = time.perf_counter()
    brain = build_brain(cfg)
    try:
        brain.client.show(cfg["llm"]["model"])  # quick check: Ollama is up and the model is pulled
    except Exception as e:
        sys.exit(f"Can't reach Ollama at {cfg['llm']['host']} ({e}). Is the Ollama app running? "
                 f"Did you run: ollama pull {cfg['llm']['model']}")
    listener = Listener(cfg["stt"])
    _quiet(listener.load)
    speaker = Speaker(cfg["tts"])
    _quiet(speaker.load)
    # Warm up last: loading the speech models can push Ollama's prompt cache out
    # of memory, and then the first command pays ~10 s to rebuild it.
    brain.warm_up()
    system_tools.on_timer_done = speaker.speak
    trigger = make_trigger(cfg["trigger"], cfg["stt"].get("input_device"))
    log = LatencyLog(cfg["log_dir"])
    always = cfg["trigger"].get("mode", "always") == "always"
    need_name = always and cfg["trigger"].get("require_name", True)
    names = (cfg["trigger"].get("names") or ["samantha"]) if need_name else []
    bridge = setup_claude(cfg, say=speaker.speak, confirm=lambda q: is_yes(ask(q)))
    if hasattr(trigger, "take_press"):  # shortcut: stop talking and show we're listening
        def on_press():
            if bridge is not None and bridge.busy:
                bridge.cancel()  # the shortcut also stops a running Claude request
            speaker.stop()
            status("listening")
            print(f"\n{BOLD}Listening...{RESET} {DIM}(shortcut){RESET}")
        trigger.on_press = on_press
    print(f"Ready in {time.perf_counter() - t:.1f}s.")
    print(f"{BOLD}{trigger.describe()} Say \"goodbye Samantha\" or press Ctrl+C to quit.{RESET}")
    if on_ready:
        on_ready(trigger)
    speaker.speak("Samantha online.")
    speaker.wait()
    status("ready")

    def ask(question: str) -> str:
        speaker.speak(question)
        speaker.wait()  # don't record our own voice
        time.sleep(0.3)
        answer, _ = listener.listen()
        print(f"   (answer: {answer})")
        return answer

    tcfg = cfg["trigger"]
    wake_threshold = float(tcfg.get("wake_threshold", 0.2))
    weak_threshold = float(tcfg.get("wake_weak_threshold", 0.1))
    follow_up_s = float(tcfg.get("follow_up_s", 6))
    show_ignored = bool(tcfg.get("show_ignored", False))
    if need_name and tcfg.get("wake_model", True):
        try:
            from .stt import WakeDetector

            listener.wake = _quiet(lambda: WakeDetector(tcfg.get("wakeword_model", "hey_jarvis")))
        except Exception as e:  # missing package or model: the transcript check still works
            print(f"[wake] openWakeWord unavailable ({e}); only the transcript is checked for \"Samantha\".")
    capture = cfg["stt"].get("capture", "auto")
    if capture in ("auto", "aec"):
        from .capture import helper_path, make_echo_cancelled_mic

        if capture == "aec" or helper_path():
            listener.source = make_echo_cancelled_mic(FRAME_SIZE, int(cfg["stt"].get("echo_delay_ms", 0)),
                                                      str(config_mod.logs_dir(cfg) / "capture.csv"))
            if listener.source is not None:
                print("Echo cancelling on: sound the Mac plays (videos, music, Samantha) is removed from the mic.")
    replied_at = 0.0  # when Samantha last finished answering (follow-up window)
    keep_warm_s = float(cfg["llm"].get("keep_warm_s", 90))
    if keep_warm_s > 0:
        def keep_warm():
            while True:
                time.sleep(20)
                brain.keep_warm(keep_warm_s)
        threading.Thread(target=keep_warm, daemon=True, name="keep-warm").start()
    silent_s = 0.0  # how long the mic has given pure silence
    warned = False
    awaiting = False  # "Samantha" alone was said: the next utterance is the command
    announce = True
    while True:
        try:
            trigger.wait()
        except (KeyboardInterrupt, EOFError):  # EOFError: stdin closed in --trigger enter
            break
        if not always:
            speaker.stop()  # cut off a timer announcement if one is playing
        speaker.wait()
        if always:
            time.sleep(0.3)  # the mic opens only after Samantha has finished speaking
        if announce or not always:
            print("\nListening..." if not always else f"\nListening... {DIM}(start with \"Samantha\"){RESET}")
            announce = False
        if not always:
            status("listening")
        t_listen = time.perf_counter()
        try:
            # Always mode: the mic is open all the time; show "listening" only once someone speaks.
            audio, tm = listener.record(on_start=(lambda: status("listening")) if always else None)
        except KeyboardInterrupt:
            break
        speech_end = tm["vad_end"] if len(audio) else None

        # A mic without permission records zeros and raises no error.
        forced = False  # shortcut pressed: this utterance is a command, no name needed
        if hasattr(trigger, "take_press"):
            forced = trigger.take_press(speech_end)
            if not len(audio) and not trigger.pending and getattr(trigger, "paused", False):
                print(f"   {DIM}(nothing heard){RESET}")

        if listener.last_peak < 1e-6:
            silent_s += time.perf_counter() - t_listen
            if silent_s >= 5 and not warned:
                print(MIC_BLOCKED)
                warned = True
        else:
            silent_s = 0.0

        wake = tm.get("wake", 0.0)
        # Right after an answer, a short reply needs no name ("and turn it up"). Long stretches are background talk.
        follow_up = bool(names) and follow_up_s > 0 and replied_at > 0 and len(audio) <= 8 * 16000 and \
            tm.get("speech_start", 0) - replied_at <= follow_up_s
        text = ""
        if len(audio):
            if not names or forced or awaiting or follow_up or wake >= weak_threshold:
                text = listener.transcribe(audio)
            else:
                # Probably background talk: check only the start for "Samantha, ..." before transcribing it all.
                start_text = listener.transcribe_start(audio)
                if address(start_text, names, wake, wake_threshold, weak_threshold)[0] is not None \
                        or QUIT.match(start_text):
                    text = listener.transcribe(audio)
                elif start_text and show_ignored:
                    print(f"   {DIM}(ignored: {start_text}  wake {wake:.2f}){RESET}")
        tm["stt_end"] = time.perf_counter()

        if not text:
            if not always:
                print("   (nothing heard)")
            if awaiting:
                awaiting = False
                print(f"   {DIM}(no command after \"Samantha\"){RESET}")
            status("ready")
            continue
        if QUIT.match(text):
            print(f"You: {text}")
            speaker.speak("Goodbye.")
            speaker.wait()
            break

        if getattr(trigger, "paused", False) and not forced:
            status("ready")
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
            print(f"   {DIM}(for Samantha: {reason}, wake {wake:.2f}){RESET}")
            if command == "":
                print(f"You: {text}")
                speaker.speak("Yes?")
                speaker.wait()
                awaiting = True
                status("ready")
                continue
            text = command
        elif names:
            print(f"   {DIM}(for Samantha: {'shortcut' if forced else 'after the name'}, wake {wake:.2f}){RESET}")
            text = strip_name(text, names) or text
        awaiting = False
        if DISMISS.match(text):
            print(f"You: {text}  {DIM}(cancelled){RESET}")
            announce = True
            status("ready")
            continue
        print(f"You: {text}")
        t_heard = tm["vad_end"]
        speaker.reset_timer()
        status("thinking")
        result = brain.respond(text, on_sentence=speaker.speak, confirm=lambda q: is_yes(ask(q)))
        print(f"Samantha: {result.reply}")
        for call, res in zip(result.tool_calls, result.tool_results):
            print(f"   -> {call.name}({call.arguments}) = {res}")
        status("speaking")
        speaker.wait()
        replied_at = time.perf_counter()
        status("ready")
        announce = True
        row = {
            "time": datetime.now().isoformat(timespec="seconds"), "text": text,
            "tools": ";".join(c.name for c in result.tool_calls),
            "stt_ms": (tm["stt_end"] - t_heard) * 1000,
            # Brain timings start after transcription; shift them to "since you stopped talking".
            **{k: v + (tm["stt_end"] - t_heard) * 1000 for k, v in result.timings.items()
               if k in ("llm_first_token_ms", "llm_ms")},
            "tool_ms": result.timings.get("tool_ms"),
        }
        if speaker.first_audio_at:
            row["first_audio_ms"] = (speaker.first_audio_at - t_heard) * 1000
        row["total_ms"] = (time.perf_counter() - t_heard) * 1000
        print_timings(row)
        log.write(row)
    print("Bye.")


# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> None:
    clean_inherited_env()
    from . import profile

    profile.ensure()  # create or migrate the owner's folder before anything reads it
    from . import episodes

    episodes.backfill()  # once: the old guard.csv becomes the first episodes, so the scoreboard has a history
    p = argparse.ArgumentParser(prog="samantha", description="Local voice assistant for macOS")
    p.add_argument("--config", help="path to config.yaml")
    p.add_argument("--text", action="store_true", help="type commands instead of speaking")
    p.add_argument("--speak", action="store_true", help="with --text: speak the replies")
    p.add_argument("--dry-run", action="store_true", help="log tool actions instead of running them")
    p.add_argument("--trigger", choices=["always", "hotkey", "wakeword", "enter"], help="override trigger.mode")
    p.add_argument("--brain", choices=["claude", "local"], help="override brain (claude = v2, local = v1 Ollama)")
    p.add_argument("--list-tools", action="store_true")
    p.add_argument("--list-devices", action="store_true", help="show microphones and speakers")
    args = p.parse_args(argv)

    cfg = config_mod.load(args.config)
    if args.trigger:
        cfg["trigger"]["mode"] = args.trigger
    if args.brain:
        cfg["brain"] = args.brain
    macos.DRY_RUN = args.dry_run
    quiet_startup(cfg)

    if args.list_tools:
        for t in TOOLS.values():
            print(f"{t.name:18} {t.description}" + ("  [asks first]" if t.confirm else ""))
        return
    if args.list_devices:
        import sounddevice as sd

        print(sd.query_devices())
        return
    if cfg.get("brain", "claude") == "claude":
        from . import assistant

        if args.text:
            assistant.run_text(cfg, args.speak)
        else:
            assistant.run_voice(cfg)
    elif args.text:
        run_text(cfg, args.speak)
    else:
        run_voice(cfg)


if __name__ == "__main__":
    main()
