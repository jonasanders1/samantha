"""The owner's own data lives outside the code, in Orbit's home folder (layout 2):

    ~/Library/Application Support/Orbit/      (ORBIT_HOME overrides it; the tests use a temp folder)
        README.md, layout.yaml   what lives where, and the layout version (for migrations)
        me/            profile.yaml (who you are), memory.md (what you told it), facts.md (what it picked up)
        contexts/<x>/  one folder per area of your life: context.yaml (aliases, repo, tool accounts, Chrome
                       profile, kind: work|personal) and notes.md (how things get done there)
        people/        people.yaml: who's who
        rules/         routing.md (deciding between contexts), rules.md (added by voice), learned.md (corrections)
        vocabulary/    words.yaml (yours), auto.yaml (harvested)
        learning/      what it learns on its own
        integrations/  worker-mcp.json, mail.yaml (secrets stay in the Keychain)
        settings/      config.yaml (menu and voice settings), private-words.txt (the repo's privacy check)
        data/          kept history: episodes, finished task reports, replay cases (not versioned)
        logs/          operational logs, safe to clear;  run/  lock files

Everything except data/, logs/ and run/ is a local git repo with no remote, so any change can be undone.
Every location comes from PATHS below. The repo only has templates (home.example/). ensure() migrates an older
layout (old files are moved to _migrated/<date>/, never deleted) and fills in missing files from the templates.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "home.example"
LAYOUT = 2

PATHS = {
    "readme": "README.md", "layout": "layout.yaml",
    "profile": "me/profile.yaml", "memory": "me/memory.md", "facts": "me/facts.md", "facts_held": "me/facts.held.md",
    "contexts": "contexts", "people": "people/people.yaml",
    "routing": "rules/routing.md", "rules": "rules/rules.md", "learned": "rules/learned.md", "permissions": "rules/permissions.yaml",
    "vocabulary": "vocabulary/words.yaml", "vocabulary_auto": "vocabulary/auto.yaml",
    "learning": "learning", "lessons": "learning/lessons.jsonl", "journal": "learning/journal.jsonl",
    "skills": "learning/skills", "review": "learning/review.md",
    "integrations": "integrations", "worker_mcp": "integrations/worker-mcp.json", "mail": "integrations/mail.yaml",
    "config": "settings/config.yaml", "private_words": "settings/private-words.txt",
    "data": "data", "episodes": "data/episodes", "task_reports": "data/tasks", "handoffs": "data/handoffs.json", "replay": "data/replay",
    "logs": "logs", "run": "run",
}
# Where layout 1 kept things (relative to home), for the migration.
LEGACY = {
    "agent/memory.md": "memory", "agent/memory.auto.md": "facts", "agent/memory.held.md": "facts_held",
    "agent/routing.md": "routing", "agent/rules.md": "rules", "agent/learned.md": "learned",
    "agent/vocabulary.yaml": "vocabulary", "agent/vocabulary.auto.yaml": "vocabulary_auto",
    "agent/worker-mcp.json": "worker_mcp", "config.yaml": "config", "private-words.txt": "private_words",
    "logs/task-reports": "task_reports",
}
# Old file names some code still asks for -> their key.
_BY_NAME = {Path(k).name: v for k, v in LEGACY.items()}
USER_FILES = ("memory", "routing", "learned", "rules", "vocabulary", "vocabulary_auto")


OLD_HOME = Path.home() / "Library/Application Support/Samantha"  # before the rename to Orbit (2026-12-16)
# Old names in the owner's own files -> the new ones. Keychain service names ("samantha-spotify", ...) stay as they are.
_RENAMES = (("mcp__samantha__", "mcp__orbit__"), ("samantha_fiken", "orbit_fiken"), ("samantha_bring", "orbit_bring"),
            ("Sent by Samantha", "Sent hands-free"), ("Samantha's", "Orbit's"), ("Samantha", "Orbit"))


def home() -> Path:
    env = os.environ.get("ORBIT_HOME")
    if env:
        return Path(env).expanduser()
    h = Path.home() / "Library/Application Support/Orbit"
    if not h.exists() and OLD_HOME.is_dir():
        rename_home(OLD_HOME, h)
    return h


def rename_home(old: Path, new: Path) -> None:
    """Move Samantha's folder to Orbit's and update the old name inside the owner's text files (the folder is a
    git repo, so every change can be seen and undone there). Keychain names and the vocabulary files are kept."""
    shutil.move(str(old), str(new))
    for f in new.rglob("*"):
        if (not f.is_file() or f.suffix not in (".md", ".yaml", ".yml", ".json", ".txt") or ".git" in f.parts
                or "_migrated" in f.parts or "vocabulary" in f.parts or "logs" in f.parts):
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        out = text
        for a, b in _RENAMES:
            out = out.replace(a, b)
        if out != text:
            f.write_text(out, encoding="utf-8")


def path(key: str) -> Path:
    """Where one kind of thing lives, e.g. path("memory") -> <home>/me/memory.md."""
    return home() / PATHS[key]


def user_dir() -> Path:
    """Kept for older callers: the folder that used to hold the owner's agent files."""
    return home() / "rules"


def user_file(name: str) -> Path:
    """An owner's file by its old name ("memory.md", "learned.md"...), at its place in the current layout."""
    key = _BY_NAME.get(name)
    return path(key) if key else home() / name


def _yaml(p: Path) -> dict:
    try:
        return yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


_cache: dict = {"mtime": None, "path": None, "data": {}}


def load() -> dict:
    """profile.yaml (the template's values if there's none yet). Re-read when the file changes."""
    p = path("profile")
    if not p.exists():
        p = home() / "profile.yaml"  # layout 1
    if not p.exists():
        p = TEMPLATES / PATHS["profile"]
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
    """The line every message to people ends with (the same for every owner)."""
    return "Sent hands-free"


def contexts() -> dict[str, dict]:
    """Every area of the owner's life: {'acme': {kind, aliases, dir, tools, chrome_profile, ...}, 'personal': ...}
    from contexts/<name>/context.yaml, plus work areas still listed under projects: in profile.yaml."""
    out = {str(k).lower(): {"kind": "work", **(v or {})} for k, v in (load().get("projects") or {}).items()}
    d = path("contexts")
    if d.is_dir():
        for f in sorted(d.glob("*/context.yaml")):
            out[f.parent.name.lower()] = {"kind": "work", **out.get(f.parent.name.lower(), {}), **_yaml(f)}
    return out


def context_notes(name: str) -> str:
    try:
        return (path("contexts") / name / "notes.md").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def projects() -> dict[str, dict]:
    """{'acme': {'aliases': [...], 'dir': '~/code/acme', 'tools': [...]}, ...}: work areas whose accounts must
    never mix (every context that isn't kind: personal)."""
    return {k: v for k, v in contexts().items() if str(v.get("kind", "work")).lower() != "personal"}


def people() -> list[dict]:
    """[{name, aliases, context, relation, reach...}] from people/people.yaml."""
    got = _yaml(path("people")).get("people") or []
    return [p for p in got if isinstance(p, dict) and p.get("name")]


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
    m.update(_yaml(path("mail")))
    m.setdefault("label", "Work")
    m.setdefault("keychain_service", "samantha-imap-mail")
    return m


def fill(text: str) -> str:
    """Put the owner's details into a prompt: {user}, {tag}, {which}."""
    return text.replace("{user}", name()).replace("{tag}", tag()).replace("{which}", ask_which() or "Which one?")


def ensure() -> Path:
    """Create or migrate the home folder, then fill in missing files from the templates."""
    h = home()
    h.mkdir(parents=True, exist_ok=True)
    migrate()
    for key in ("logs", "run", "data", "learning", "contexts", "integrations", "settings"):
        (h / PATHS.get(key, key)).mkdir(parents=True, exist_ok=True)
    for key in ("profile", "worker_mcp") + USER_FILES:
        dest, src = path(key), TEMPLATES / PATHS[key]
        if not dest.exists() and src.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, dest)
    if not path("people").exists():  # the template's people are made up: start empty
        path("people").parent.mkdir(parents=True, exist_ok=True)
        path("people").write_text(PEOPLE_HEADER + "people: []\n", encoding="utf-8")
    if not any(path("contexts").glob("*/context.yaml")) and not load().get("projects"):
        shutil.copytree(TEMPLATES / "contexts", path("contexts"), dirs_exist_ok=True)
    for name, text in (("layout", f"layout: {LAYOUT}\n"), ("readme", README)):
        if not path(name).exists():
            path(name).write_text(text, encoding="utf-8")
    if not (h / ".gitignore").exists():
        (h / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    commit("Orbit folder: layout {}".format(LAYOUT), init=True)
    return h


def layout_version() -> int:
    return int(_yaml(path("layout")).get("layout") or (1 if (home() / "agent").exists() or
                                                          (home() / "profile.yaml").exists() else LAYOUT))


def migrate() -> list[str]:
    """Layout 1 -> 2. Copies every file to its new place, splits profile.yaml into me/profile.yaml,
    contexts/<area>/context.yaml and integrations/mail.yaml, then moves the old files to _migrated/<date>/.
    Nothing is deleted. Returns what was moved."""
    h = home()
    if layout_version() >= LAYOUT:
        return []
    moved, old = [], []
    for rel, key in LEGACY.items():
        src, dest = h / rel, path(key)
        if not src.exists():
            continue
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if src.is_dir() else shutil.copy2)(src, dest)
        moved.append(f"{rel} -> {PATHS[key]}")
        old.append(rel)
    prof = h / "profile.yaml"
    if prof.exists():
        data = _yaml(prof)
        for name, area in (data.pop("projects", None) or {}).items():
            f = path("contexts") / str(name).lower() / "context.yaml"
            if not f.exists():
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(yaml.safe_dump({"kind": "work", **(area or {})}, sort_keys=False, allow_unicode=True),
                             encoding="utf-8")
                moved.append(f"profile.yaml projects.{name} -> contexts/{name}/context.yaml")
        if data.get("mail") and not path("mail").exists():
            path("mail").parent.mkdir(parents=True, exist_ok=True)
            path("mail").write_text(yaml.safe_dump(data.pop("mail"), sort_keys=False), encoding="utf-8")
            moved.append("profile.yaml mail -> integrations/mail.yaml")
        data.pop("mail", None)
        if not path("profile").exists():
            path("profile").parent.mkdir(parents=True, exist_ok=True)
            path("profile").write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        old.append("profile.yaml")
    logs = h / "logs"
    if logs.is_dir():  # sort the old logs folder: evals and pre-cleanup backups get their own folders
        for f in list(logs.iterdir()):
            sub = "evals" if f.name.startswith("eval-") else "old" if ".before-cleanup-" in f.name else None
            if sub:
                (logs / sub).mkdir(exist_ok=True)
                shutil.move(str(f), str(logs / sub / f.name))
        for name in ("jarvis.lock", "jarvis.log"):  # left over from the old name
            if (logs / name).exists():
                old.append(f"logs/{name}")
    keep = h / "_migrated" / f"{datetime.now():%Y-%m-%d}"
    for rel in old:
        src = h / rel
        if src.exists():
            (keep / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(keep / rel))
    agent = h / "agent"
    if agent.is_dir() and not any(p.name != ".DS_Store" for p in agent.iterdir()):
        shutil.rmtree(agent)  # only an empty folder (or a Finder .DS_Store) is removed
    path("layout").parent.mkdir(parents=True, exist_ok=True)
    path("layout").write_text(f"layout: {LAYOUT}\nmigrated: {datetime.now():%Y-%m-%d}\n", encoding="utf-8")
    return moved


def commit(message: str, init: bool = False) -> bool:
    """Commit the home folder's changes to its local git repo (no remote, ever). Best effort."""
    h = home()
    try:
        if not (h / ".git").exists():
            if not init:
                return False
            subprocess.run(["git", "init", "-q", str(h)], check=True, capture_output=True, timeout=10)
            for k, v in (("user.name", "Orbit"), ("user.email", "orbit@localhost"), ("commit.gpgsign", "false")):
                subprocess.run(["git", "-C", str(h), "config", k, v], check=True, capture_output=True, timeout=10)
        subprocess.run(["git", "-C", str(h), "add", "-A"], check=True, capture_output=True, timeout=20)
        r = subprocess.run(["git", "-C", str(h), "commit", "-q", "-m", message], capture_output=True, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


PEOPLE_HEADER = """# Who's who. Orbit reads this on every request: relation or role, which context, how to reach them.
# source and confidence say where an entry came from, so wrong ones are easy to spot and fix.
"""

GITIGNORE = """# Kept history and operational files: not versioned
data/
logs/
run/
_migrated/
.DS_Store
"""

README = """# Orbit's folder

Everything Orbit knows about you lives here, never in its code repo.

- me/            profile.yaml (who you are), memory.md (what you told it), facts.md (what it picked up itself)
- contexts/<x>/  one folder per area of your life: context.yaml (accounts, repo, Chrome profile) and notes.md
- people/        people.yaml: who's who and how to reach them
- rules/         routing.md (deciding between contexts), rules.md (added by voice), learned.md (corrections)
- vocabulary/    words.yaml (yours), auto.yaml (harvested)
- learning/      what it learns on its own
- integrations/  tool settings; passwords and tokens stay in the macOS Keychain
- settings/      config.yaml (menu settings), private-words.txt (kept out of the public repo)
- data/          history it keeps: episodes, task reports, replay cases
- logs/          operational logs, safe to clear;  run/  lock files

A new area of your life = a new folder in contexts/. A new kind of thing = a new top-level folder.
This folder is a local git repo with no remote (data/, logs/ and run/ are left out): `git log` shows every change.
"""
