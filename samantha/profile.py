"""The owner's own data lives outside the code, in Samantha's home folder:

    ~/Library/Application Support/Samantha/      (SAMANTHA_HOME overrides it; the tests use a temp folder)
        profile.yaml     who she works for: name, work areas ("projects") and which tool accounts belong to each,
                         the IMAP mail account's label
        config.yaml      settings changed from the menu or by voice (on top of the repo's config.yaml defaults)
        agent/           memory.md, routing.md, learned.md, rules.md (added by voice), vocabulary.yaml,
                         vocabulary.auto.yaml, and optionally worker-mcp.json (wins over the repo's)
        logs/            transcript, logs

The repo only has templates (agent/*.example, profile.example.yaml). ensure() creates the folder on first start:
files an older install kept in the repo are copied over, anything else starts from its template.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
USER_FILES = ("memory.md", "routing.md", "learned.md", "rules.md", "vocabulary.yaml", "vocabulary.auto.yaml")


def home() -> Path:
    env = os.environ.get("SAMANTHA_HOME")
    return Path(env).expanduser() if env else Path.home() / "Library/Application Support/Samantha"


def user_dir() -> Path:
    """memory.md, routing.md, learned.md, vocabulary.yaml: the owner's, never in the repo."""
    return home() / "agent"


def user_file(name: str) -> Path:
    return user_dir() / name


_cache: dict = {"mtime": None, "path": None, "data": {}}


def load() -> dict:
    """profile.yaml (the template's values if there's none yet). Re-read when the file changes."""
    p = home() / "profile.yaml"
    if not p.exists():
        p = ROOT / "profile.example.yaml"
    try:
        m = p.stat().st_mtime
    except OSError:
        return {}
    if _cache["path"] != p or _cache["mtime"] != m:
        try:
            _cache["data"] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            _cache["data"] = {}
        _cache["path"], _cache["mtime"] = p, m
    return _cache["data"]


def name() -> str:
    """The owner's first name ("the user" if not set)."""
    return str(load().get("name") or "the user")


def tag() -> str:
    """The line every message to people ends with."""
    n = load().get("name")
    return f"Sent by Samantha ({n}'s assistant)" if n else "Sent by Samantha (an AI assistant)"


def projects() -> dict[str, dict]:
    """{'acme': {'aliases': [...], 'dir': '~/code/acme', 'tools': [...]}, ...}: work areas kept apart."""
    out = {}
    for k, v in (load().get("projects") or {}).items():
        out[str(k).lower()] = v or {}
    return out


def project_names() -> tuple[str, ...]:
    """The work areas plus "personal"."""
    return tuple(projects()) + ("personal",)


def ask_which() -> str:
    """The short question when a request could belong to either work area: "Acme or Globex?"."""
    names = [k.capitalize() for k in projects()]
    return " or ".join(names) + "?" if names else ""


def mail() -> dict:
    """The IMAP/SMTP mail account: {label, project, keychain_service}."""
    m = dict(load().get("mail") or {})
    m.setdefault("label", "Work")
    m.setdefault("keychain_service", "samantha-imap-mail")
    return m


def fill(text: str) -> str:
    """Put the owner's details into a prompt: {user}, {tag}, {which}."""
    return text.replace("{user}", name()).replace("{tag}", tag()).replace("{which}", ask_which() or "Which one?")


def ensure() -> Path:
    """Create the home folder: copy user files an older install kept in the repo, else start from the templates."""
    h = home()
    ud = user_dir()
    ud.mkdir(parents=True, exist_ok=True)
    (h / "logs").mkdir(exist_ok=True)
    for f in USER_FILES:
        dest = ud / f
        if dest.exists():
            continue
        legacy = ROOT / "agent" / f
        template = ROOT / "agent" / (f + ".example")
        if legacy.exists():
            shutil.copy(legacy, dest)  # copied: the repo copy is removed by hand once it is safe
        elif template.exists():
            shutil.copy(template, dest)
    if not (h / "profile.yaml").exists() and (ROOT / "profile.example.yaml").exists():
        shutil.copy(ROOT / "profile.example.yaml", h / "profile.yaml")
    return h
