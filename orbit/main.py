"""Orbit's command line: options and start-up. The loop itself is in assistant.py.

  python -m orbit                 voice mode (hotkey, wake word or Enter; see config.yaml)
  python -m orbit --text          type commands instead of speaking (build step 2)
  python -m orbit --text --speak  type commands, hear replies
  python -m orbit --dry-run       tools are logged, not run
"""

from __future__ import annotations

import argparse
import os
import sys
import warnings
from pathlib import Path

from . import config as config_mod
from .tools import TOOLS, macos


def clean_inherited_env() -> None:
    """Drop Claude Code session variables Orbit may inherit when it's started from a Claude Code session.

    Orbit's own Claude calls must run as a fresh, standalone client on the owner's claude.ai login,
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


# ---------------------------------------------------------------------------
BOLD, DIM, YELLOW, RESET = ("\033[1m", "\033[2m", "\033[33m", "\033[0m") if sys.stdout.isatty() else ("",) * 4
MIC_BLOCKED = (
    f"{YELLOW}! The microphone is giving pure silence. macOS is probably blocking it.\n"
    "  Open System Settings > Privacy & Security > Microphone, turn on the app you run Orbit from\n"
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


# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> None:
    clean_inherited_env()
    from . import profile

    profile.ensure()  # create or migrate the owner's folder before anything reads it
    from . import episodes

    episodes.backfill()  # once: the old guard.csv becomes the first episodes, so the scoreboard has a history
    p = argparse.ArgumentParser(prog="orbit", description="Voice assistant for macOS")
    p.add_argument("--config", help="path to config.yaml")
    p.add_argument("--text", action="store_true", help="type commands instead of speaking")
    p.add_argument("--speak", action="store_true", help="with --text: speak the replies")
    p.add_argument("--dry-run", action="store_true", help="log tool actions instead of running them")
    p.add_argument("--trigger", choices=["always", "hotkey", "wakeword", "enter"], help="override trigger.mode")
    p.add_argument("--list-tools", action="store_true")
    p.add_argument("--list-devices", action="store_true", help="show microphones and speakers")
    args = p.parse_args(argv)

    cfg = config_mod.load(args.config)
    if args.trigger:
        cfg["trigger"]["mode"] = args.trigger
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
    from . import assistant

    if args.text:
        assistant.run_text(cfg, args.speak)
    else:
        assistant.run_voice(cfg)


if __name__ == "__main__":
    main()
