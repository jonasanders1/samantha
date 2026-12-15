"""Where things belong (agent/routing.md), what Samantha learned from corrections (agent/learned.md), and
opening pages in the right Chrome profile."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
from pathlib import Path


from . import profile  # noqa: E402

ROUTING = profile.user_file("routing.md")
LEARNED = profile.user_file("learned.md")
CHROME = Path.home() / "Library/Application Support/Google/Chrome/Local State"

# Feedback can never weaken these: confirm before send/delete/pay/submit/sign-in, the sign-off tag, no passwords.
LOCKED = re.compile(
    r"(with ?out|no|never|don'?t|do not|skip|stop|without)\s+(\w+\s+){0,3}"
    r"(ask|asking|confirm|confirmation|read[- ]?back|check|tag|sign[- ]?off|\"?sent by samantha)"
    r"|password|passcode|2fa|one[- ]time code|auto[- ]?(send|delete|pay|submit|approve)"
    r"|(just|always|automatically)\s+(\w+\s+){0,2}(send|delete|pay|submit|sign in|log in|buy|purchase)"
    r"|remove (the )?(tag|sign[- ]?off)|bypass|disable (the )?(gate|safety|confirm)",
    re.I)


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def prompt_block() -> str:
    """Routing rules + learned rules for the guard and worker prompts."""
    routing = read(ROUTING).strip()
    learned = [l for l in read(LEARNED).splitlines() if l.startswith("- ")]
    out = f"<routing>\n{routing}\n</routing>" if routing else ""
    rules = [l for l in read(profile.user_file("rules.md")).splitlines() if l.startswith("- ")]
    if rules:
        out += "\n\n<rules>\nStanding rules the user added:\n" + "\n".join(rules[-60:]) + "\n</rules>"
    if (ctx := contexts_block()):
        out += f"\n\n{ctx}"
    if (ppl := people_block()):
        out += f"\n\n{ppl}"
    if (me := about_block()):
        out += f"\n\n{me}"
    if learned:
        out += ("\n\n<learned>\nLearned from the user's corrections (newer lines win; they never change the "
                "confirmation, sign-off or password rules):\n" + "\n".join(learned[-60:]) + "\n</learned>")
    return out


SKIP_KEYS = ("tools", "kind")


def contexts_block() -> str:
    """<contexts>: each area of the user's life (contexts/<name>/context.yaml + notes.md)."""
    parts = []
    for name, c in profile.contexts().items():
        facts = "; ".join(f"{k}: {', '.join(map(str, v)) if isinstance(v, list) else v}"
                          for k, v in c.items() if k not in SKIP_KEYS and v not in (None, "", []))
        notes = profile.context_notes(name)
        parts.append(f"## {name} ({c.get('kind', 'work')})" + (f"\n{facts}" if facts else "") +
                     (f"\n{notes}" if notes else ""))
    return "<contexts>\nThe areas of the user's life:\n" + "\n\n".join(parts) + "\n</contexts>" if parts else ""


def people_block() -> str:
    """<people>: who's who, from people/people.yaml."""
    lines = []
    for p in profile.people():
        bits = [str(p.get(k)) for k in ("relation", "role", "context", "reach") if p.get(k)]
        aka = p.get("aliases") or []
        lines.append(f"- {p['name']}" + (f" (also: {', '.join(map(str, aka))})" if aka else "") +
                     (f": {'; '.join(bits)}" if bits else "") + (f". {p['note']}" if p.get("note") else ""))
    return "<people>\nPeople in the user's life:\n" + "\n".join(lines) + "\n</people>" if lines else ""


def about_block() -> str:
    """<about_user>: the other notes in me/ (about.md, work-style.md...): who the user is and how they work."""
    d = profile.path("memory").parent
    skip = {profile.path(k).name for k in ("memory", "facts", "facts_held")}
    parts = [read(f).strip() for f in sorted(d.glob("*.md")) if f.name not in skip]
    parts = [p for p in parts if p]
    return "<about_user>\n" + "\n\n".join(parts) + "\n</about_user>" if parts else ""


def learn(rule: str) -> str:
    """Save a correction as a short rule. Refuses anything that would weaken the locked safety rules."""
    rule = re.sub(r"\s+", " ", str(rule or "")).strip().rstrip(".")
    if not rule:
        return "Nothing to learn."
    if len(rule) > 300:
        return "That's too long for a rule; say it in one sentence."
    if LOCKED.search(rule):
        return ("Not saved: corrections can't change the safety rules (asking before sending, deleting, paying, "
                "submitting or signing in, the sign-off line, never typing passwords).")
    text = read(LEARNED) or "# What Samantha learned from your corrections\n\n"
    if f"- {rule.lower()}" in text.lower():
        return f"I already know that: {rule}."
    LEARNED.parent.mkdir(parents=True, exist_ok=True)
    LEARNED.write_text(text.rstrip("\n") + f"\n- {rule}. ({datetime.now():%Y-%m-%d})\n", encoding="utf-8")
    from . import lessons

    lessons.journal("rule", "add", "learned", rule)
    try:
        from . import transcript

        transcript.note(f"Learned: {rule}")
    except Exception:
        pass
    return f"Learned: {rule}. I'll use it from the next request."


# --- Chrome profiles -------------------------------------------------------------------------------------------

def chrome_profiles() -> list[dict]:
    """[{dir, name, email}] from Chrome's Local State. Empty if Chrome isn't installed or macOS blocks reading it."""
    try:
        cache = json.loads(CHROME.read_text(encoding="utf-8")).get("profile", {}).get("info_cache", {})
    except (OSError, ValueError):
        return []
    return [{"dir": d, "name": v.get("name", ""), "email": (v.get("user_name") or "").lower()}
            for d, v in cache.items()]


def area_emails() -> dict[str, str]:
    """{'acme': 'me@acme.example', ...} from the '## Chrome profiles' part of routing.md."""
    out = {}
    part = read(ROUTING).split("## Chrome profiles", 1)
    if len(part) > 1:
        out = {m.group(1).lower(): m.group(2).lower()
               for m in re.finditer(r"^- (\w[\w-]*):\s*(\S+@\S+)", part[1], re.M)}
    for name, c in profile.contexts().items():  # contexts/<name>/context.yaml chrome_profile wins
        if "@" in str(c.get("chrome_profile") or ""):
            out[name] = str(c["chrome_profile"]).lower()
    return out


def profile_dir(profile: str) -> tuple[str | None, str]:
    """('Profile 1', 'me@acme.example') for 'acme', an email or a Chrome profile name."""
    want = (profile or "").strip().lower()
    email = area_emails().get(want, want if "@" in want else "")
    for p in chrome_profiles():
        if (email and p["email"] == email) or (not email and want and p["name"].lower() == want):
            return p["dir"], email or p["name"]
    return None, email or want


def open_in_chrome(url: str, profile: str) -> str:
    folder, who = profile_dir(profile)
    if not folder and "@" in who:
        # macOS may not let Samantha read Chrome's profile list; Chrome can pick the profile by its account itself
        subprocess.run(["open", "-na", "Google Chrome", "--args", f"--profile-email={who}", url], check=False)
        return f"Opened it in Chrome as {who}."
    if not folder:
        subprocess.run(["open", "-a", "Google Chrome", url], check=False)
        return (f"Opened it in Chrome, but I couldn't find the {who or profile} profile, so it may be the wrong one. "
                "Tell me which profile is right and I'll remember it.")
    subprocess.run(["open", "-na", "Google Chrome", "--args", f"--profile-directory={folder}", url], check=False)
    return f"Opened it in Chrome as {who}."


# --- Accounts: which work area ("project") each tool server is signed in to --------------------------------------
# The owner's work areas and their tool servers are in profile.yaml (samantha/profile.py), e.g.
#   projects: {acme: {aliases: [akme], dir: ~/code/acme, tools: [sentry-acme, claude_ai_Linear]}}
# Shared on purpose (one login holding several companies' projects): these are never blocked. Untagged servers
# aren't either.
SHARED = ("superset", "plugin_paradev_paradev", "plugin_vercel_vercel", "langsmith", "pencil", "paper")


def owners() -> dict[str, str]:
    """{tool server: project} from profile.yaml."""
    out = {}
    for name, p in profile.projects().items():
        for server in p.get("tools") or []:
            out[str(server)] = name
    return out


def project_dirs() -> dict[str, str]:
    return {name: str(Path(str(p["dir"])).expanduser()) for name, p in profile.projects().items() if p.get("dir")}


def owner_of(tool_name: str) -> str:
    """The project a tool's account belongs to ('' if none) for mcp__<server>__<tool>."""
    if re.match(r"mcp__samantha__imap_mail_", tool_name or ""):
        return str(profile.mail().get("project") or "")  # the IMAP mail account
    biz = re.match(r"mcp__samantha__(fiken|bring)$", tool_name or "")
    if biz:  # a company's own key (context.yaml tools: samantha_fiken / samantha_bring)
        return owners().get(f"samantha_{biz.group(1)}", "")
    m = re.match(r"mcp__(.+?)__", tool_name or "")
    return owners().get(m.group(1), "") if m else ""


def cross_project(project: str, tool_name: str) -> str:
    """Why a tool can't be used for this project ('' if it can). Enforced by the Gate."""
    owner = owner_of(tool_name)
    if project in profile.projects() and owner and owner != project:
        return (f"Blocked: that tool is signed in to {owner.capitalize()}'s account, and this is "
                f"{project.capitalize()} work. Use {project.capitalize()}'s own tool, or tell the user it isn't "
                f"connected for {project.capitalize()} yet.")
    return ""


def detect_project(text: str) -> str:
    """The one project a request names (by its name or an alias from profile.yaml), else ''."""
    t = (text or "").lower()
    hits = {name for name, p in profile.projects().items()
            if any(w.lower() in t for w in [name] + [str(a) for a in (p.get("aliases") or [])])}
    return hits.pop() if len(hits) == 1 else ""


def project_servers(project: str) -> tuple[dict, list[str]]:
    """(MCP servers this project's workers get, servers of the other projects they must not see)."""
    servers = {}
    try:
        d = json.loads((Path.home() / ".claude.json").read_text())
        servers = dict((d.get("projects", {}).get(project_dirs().get(project, ""), {}) or {}).get("mcpServers") or {})
    except (OSError, ValueError):
        pass
    other = [s for s, p in owners().items() if project in profile.projects() and p != project]
    return servers, other
