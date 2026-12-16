"""Load config.yaml on top of the defaults below."""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
_REAL_ROOT = ROOT

DEFAULTS: dict = {
    "llm": {
        "model": "nemotron-3-nano:4b",
        "host": "http://localhost:11434",
        "temperature": 0.6,
        "think": False,
        "keep_alive": -1,
        "max_tool_rounds": 3,
        "history_turns": 6,
        "direct_tool_replies": True,
        "keep_warm_s": 90,
    },
    "stt": {
        "model": "mlx-community/parakeet-tdt-0.6b-v2",
        "vad_threshold": 0.5,
        "silence_ms": 700,
        "max_seconds": 15,
        "no_speech_timeout_s": 5,
        "input_device": None,
        "capture": "auto",
        "echo_delay_ms": 0,
    },
    "tts": {
        "engine": "kokoro",
        "model": "mlx-community/Kokoro-82M-bf16",
        "voice": "bm_george",
        "lang_code": "b",
        "speed": 1.1,
    },
    "trigger": {
        "mode": "always",
        "require_name": True,
        "names": ["orbit", "orbits", "orbitz", "orbids", "orbut", "orbet", "jarvis"],
        "wake_model": True,
        "wake_threshold": 0.2,
        "wake_weak_threshold": 0.1,
        "follow_up_s": 6,
        "show_ignored": False,
        "hotkey": "<alt_r>",
        "wakeword_model": "hey_jarvis",
        "wakeword_threshold": 0.5,
        "voice_wake": True,             # push mode: "Hey Orbit" also starts a turn (orbit/wake.py)
        "voice_wake_threshold": 0.5,
        "voice_wake_check": True,       # confirm its name with the speech model before listening
    },
    "tools": {"enabled": None},
    "claude": {
        "enabled": True,
        "model": "claude-sonnet-5-5",
        "max_turns": 25,
        "max_budget_usd": 0.5,
        "timeout_s": 300,
        "workspace": None,
        "read_only_patterns": None,
    },
    "spotify": {"client_id": ""},
    "search_url": "https://duckduckgo.com/?q={q}",
    "log_dir": "logs",
}

CONFIG: dict = copy.deepcopy(DEFAULTS)


def logs_dir(cfg: dict | None = None) -> Path:
    """Where logs go. ORBIT_LOG_DIR overrides it (the test suite points it at a temp folder)."""
    import os

    env = os.environ.get("ORBIT_LOG_DIR")
    if env and ROOT == _REAL_ROOT:  # a test that moved ROOT keeps its own folder
        return Path(env)
    if ROOT != _REAL_ROOT:
        return ROOT / ((cfg or {}).get("log_dir") or "logs")
    from . import profile

    return profile.home() / ((cfg or {}).get("log_dir") or "logs")  # never in the repo: they hold what was said


def user_config_path() -> Path:
    """Settings changed from the menu or by voice: the home folder's config.yaml (the repo's only has defaults)."""
    if ROOT != _REAL_ROOT:  # a test that moved ROOT keeps its own file
        return ROOT / "config.yaml"
    from . import profile

    return profile.path("config")


def _merge(base: dict, extra: dict) -> None:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v


def load(path: str | Path | None = None) -> dict:
    """Reset CONFIG to defaults and merge the YAML file into it (in place)."""
    given = path is not None
    path = Path(path) if path else ROOT / "config.yaml"
    fresh = copy.deepcopy(DEFAULTS)
    if path.exists():
        _merge(fresh, yaml.safe_load(path.read_text()) or {})
    user = user_config_path()
    if not given and user != path and user.exists():  # the owner's own settings win over the repo's defaults
        _merge(fresh, yaml.safe_load(user.read_text()) or {})
    CONFIG.clear()
    CONFIG.update(fresh)
    return CONFIG


def save_value(section: str, key: str, value) -> None:
    """Write one `section: key: value` setting to the owner's config.yaml (two-space indent), keeping the rest."""
    import re

    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text() if path.exists() else ""
    line = f"  {key}: {value}"
    m = re.search(rf"(?m)^{re.escape(section)}:.*\n((?:[ \t]+.*\n|\n)*)", text)
    if m and re.search(rf"(?m)^  {re.escape(key)}: ", m.group(1)):
        block = re.sub(rf"(?m)^  {re.escape(key)}: .*$", line, m.group(1), count=1)
        text = text[:m.start(1)] + block + text[m.end(1):]
    elif m:
        text = text[:m.start(1)] + line + "\n" + text[m.start(1):]
    else:
        text = text.rstrip("\n") + f"\n{section}:\n{line}\n"
    path.write_text(text)
    CONFIG.setdefault(section, {})[key] = value
