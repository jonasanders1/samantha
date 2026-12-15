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


# --- Reusing what is already open --------------------------------------------------------------------------------
# Opening a page used to always go through `open -na Google Chrome --args --profile-...`: a page already open got a
# second tab, and a request for a profile without a window got a new window even for neutral sites. Now an open tab
# with the page is brought forward, a window of the right profile gets a new tab, and a new window is only made
# when no window of that profile (account) is open.

_SEP = "\u241e"  # one record per tab: window id, tab index, URL


def chrome_tabs() -> list[tuple[str, int, str]]:
    """[(window id, tab index from 1, URL)] of every open Chrome tab; [] if Chrome isn't running."""
    script = f'''if application "Google Chrome" is not running then return ""
tell application "Google Chrome"
  set out to ""
  repeat with w in windows
    if mode of w is "normal" then
      set i to 0
      repeat with t in tabs of w
        set i to i + 1
        set out to out & (id of w) & "{_SEP}" & i & "{_SEP}" & (URL of t) & linefeed
      end repeat
    end if
  end repeat
  return out
end tell'''
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        text = r.stdout or ""
    except Exception:
        return []
    out = []
    for line in text.splitlines():
        parts = line.split(_SEP)
        if len(parts) == 3 and parts[1].isdigit():
            out.append((parts[0], int(parts[1]), parts[2]))
    return out


def _session_text(folder: str) -> str:
    """The URLs in a profile's newest session file (Chrome keeps it up to date while the profile is open)."""
    d = CHROME.parent / folder / "Sessions"
    try:
        newest = max(d.glob("Session_*"), key=lambda f: f.stat().st_mtime)
        return newest.read_bytes().decode("latin-1")
    except (OSError, ValueError):
        return ""


def window_profiles(tabs: list[tuple[str, int, str]], folders: list[str] | None = None) -> dict[str, str]:
    """{window id: profile folder}: the profile whose session file holds the most of that window's tab URLs.
    Chrome's scripting doesn't tell which profile a window is in; this does, without touching the windows."""
    folders = folders if folders is not None else [p["dir"] for p in chrome_profiles()]
    texts = {f: _session_text(f) for f in folders}
    by_win: dict[str, list[str]] = {}
    for wid, _, url in tabs:
        by_win.setdefault(wid, []).append(url)
    out = {}
    for wid, urls in by_win.items():
        urls = [u for u in urls if u.startswith("http")]
        scores = {f: sum(u in t for u in urls) for f, t in texts.items() if t}
        best = max(scores.values(), default=0)
        winners = [f for f, n in scores.items() if n == best]
        if best and len(winners) == 1:
            out[wid] = winners[0]
    return out


def _norm(url: str) -> str:
    u = re.sub(r"^https?://(www\.)?", "", url.strip().lower())
    return u.rstrip("/")


def same_page(want: str, have: str) -> bool:
    """The tab shows the page asked for: the same address (ignoring http/https, www, a trailing slash), or for a
    bare site ("linear.app", "mail.google.com") any page of that site."""
    w, h = _norm(want), _norm(have)
    if w == h:
        return True
    host, _, path = w.partition("/")
    return not path and h.split("/", 1)[0].split("?", 1)[0] == host


def _chrome_script(lines: str) -> bool:
    try:
        r = subprocess.run(["osascript", "-e", f'tell application "Google Chrome"\n{lines}\nend tell'],
                           capture_output=True, text=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


def _front(window_id: str) -> str:
    """Raise that window; bring Chrome forward too unless Samantha is working in the background."""
    try:
        from .uiax import background

        bg = background()
    except Exception:
        bg = False
    return f"set index of window id {window_id} to 1" + ("" if bg else "\nactivate")


def reuse_chrome(url: str, folder: str | None) -> str | None:
    """Show url in Chrome without a new window when possible. folder: the profile it must be in (None = any).
    Returns what was done, or None when there's no fitting window (the caller opens one)."""
    tabs = chrome_tabs()
    if not tabs:
        return None
    owner = window_profiles(tabs) if folder else {}
    fits = (lambda wid: owner.get(wid) == folder) if folder else (lambda wid: True)
    for wid, i, have in tabs:
        if fits(wid) and same_page(url, have):
            if _chrome_script(f"set active tab index of window id {wid} to {i}\n{_front(wid)}"):
                return "It was already open, so I switched to that tab."
    wins = [wid for wid, _, _ in tabs if fits(wid)]
    if wins:
        u = url.replace("\\", "\\\\").replace('"', '\\"')
        if _chrome_script(f'tell window id {wins[0]} to make new tab with properties {{URL:"{u}"}}\n{_front(wins[0])}'):
            return "Opened it in a new tab of your open Chrome window."
    return None


def open_in_chrome(url: str, profile: str) -> str:
    folder, who = profile_dir(profile)
    if folder:
        done = reuse_chrome(url, folder)
        if done:
            return f"{done} ({who})"
    if not folder and "@" in who:
        # macOS may not let Samantha read Chrome's profile list; Chrome can pick the profile by its account itself
        subprocess.run(["open", "-na", "Google Chrome", "--args", f"--profile-email={who}", url], check=False)
        return f"Opened it in Chrome as {who}."
    if not folder:
        subprocess.run(["open", "-a", "Google Chrome", url], check=False)
        return (f"Opened it in Chrome, but I couldn't find the {who or profile} profile, so it may be the wrong one. "
                "Tell me which profile is right and I'll remember it.")
    # No window of this profile is open: this is the one case that needs a new window.
    subprocess.run(["open", "-na", "Google Chrome", "--args", f"--profile-directory={folder}", url], check=False)
    return f"Opened it in Chrome as {who}, in a new window (no {who} window was open)."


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
