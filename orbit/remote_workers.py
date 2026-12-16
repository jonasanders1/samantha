"""Read-only look at coding agents running on the user's other machines (a dev VM): which Claude Code sessions
worked recently, what each said last, and the state of its branch.

Two sources, both already set up by the user, nothing new to sign in to:
- Paradev's CLI (`paradev hosts list`, `paradev snapshot --host`): workspaces and whether their agent is working,
  idle or blocked right now.
- SSH to a host that has the same name in ~/.ssh/config: Claude Code's own session files
  (~/.claude/projects/*/*.jsonl), so archived workspaces and plain `claude` runs show up too, plus `git status`
  of their worktree. Only reading: a fixed script runs there, nothing is written, sent or started.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import time
from pathlib import Path

PARADEV = [str(Path.home() / ".superset/bin/paradev"), "paradev"]

# Runs on the remote host with python3 (stdin). Prints JSON. Reads only.
REMOTE = r'''
import json, os, sys, glob, time, subprocess
mode, query, hours = sys.argv[1], sys.argv[2].lower(), float(sys.argv[3])
root = os.path.expanduser("~/.claude/projects")
cut = time.time() - hours * 3600
running = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
out = []
for d in glob.glob(root + "/*"):
    files = [f for f in glob.glob(d + "/*.jsonl")]
    if not files:
        continue
    f = max(files, key=os.path.getmtime)
    mt = os.path.getmtime(f)
    name = os.path.basename(d)
    if mode == "list" and mt < cut:
        continue
    if mode == "read" and query not in name.lower():
        continue
    texts, cwd, branch, last_kind = [], "", "", ""
    try:
        with open(f, "rb") as fh:
            fh.seek(max(0, os.path.getsize(f) - 3_000_000))
            lines = fh.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        continue
    for l in lines:
        try:
            m = json.loads(l)
        except Exception:
            continue
        cwd = m.get("cwd") or cwd
        branch = m.get("gitBranch") or branch
        if m.get("type") in ("user", "assistant"):
            last_kind = m["type"]
        if m.get("type") == "assistant":
            for c in (m.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "text" and c.get("text", "").strip():
                    texts.append((m.get("timestamp", ""), c["text"].strip()))
    sid = os.path.basename(f)[:-6]
    item = {"name": name, "cwd": cwd, "branch": branch, "modified": mt, "last_kind": last_kind,
            "last": texts[-1] if texts else None, "session_id": sid, "running": sid in running}
    if mode == "read":
        item["recent"] = texts[-3:]
        if cwd and os.path.isdir(cwd):
            g = lambda *a: subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True, timeout=10).stdout.strip()
            item["git"] = {"status": g("status", "-sb")[:1500], "last_commit": g("log", "-1", "--format=%h %s (%cr)"),
                           "unpushed": g("log", "--oneline", "@{u}..")[:800] if g("rev-parse", "--abbrev-ref", "@{u}") else "no upstream (never pushed)"}
        else:
            item["git"] = {"status": "worktree is gone (archived or removed)"}
    out.append(item)
out.sort(key=lambda x: -x["modified"])
print(json.dumps(out[:25 if mode == "list" else 3]))
'''


def _run(cmd: list[str], timeout: float = 40, stdin: str | None = None) -> str:
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1:] or [f"exit {r.returncode}"])
    return r.stdout


def _paradev(*args: str, timeout: float = 60):
    for exe in PARADEV:
        if exe == "paradev" or Path(exe).exists():
            try:
                return json.loads(_run([exe, *args, "--json"], timeout=timeout))
            except FileNotFoundError:
                continue
    raise RuntimeError("Paradev's command line tool isn't installed")


def _ssh_hosts() -> set[str]:
    p = Path.home() / ".ssh/config"
    if not p.exists():
        return set()
    return {h for line in p.read_text().splitlines() if (m := re.match(r"\s*Host\s+(.+)", line, re.I))
            for h in m.group(1).split() if "*" not in h and "?" not in h}


def hosts() -> list[dict]:
    """Other machines: Paradev hosts that are online and aren't this Mac, plus SSH hosts named the same."""
    here = socket.gethostname().split(".")[0].lower()
    try:
        found = [h for h in _paradev("hosts", "list", timeout=30) if str(h.get("online")).lower() in ("yes", "true")]
    except Exception:  # noqa: BLE001
        found = []
    ssh = _ssh_hosts()
    out = [{"id": h["id"], "name": h["name"], "ssh": h["name"] in ssh} for h in found
           if h.get("name", "").lower() != here]
    return out


def _ago(ts: float) -> str:
    s = max(0, time.time() - ts)
    return f"{int(s // 60)} min ago" if s < 3600 else f"{s / 3600:.1f} h ago" if s < 86400 else f"{s / 86400:.0f} days ago"


def _label(name: str) -> str:
    """'-home-user--paradev-worktrees-Acme-per-pt-1-fix' -> 'Acme per-pt-1-fix'."""
    m = re.search(r"worktrees-(.+)$", name)
    return (m.group(1) if m else name.strip("-")).replace("-", " ", 1)


def _remote(host: str, mode: str, query: str = "", hours: float = 24) -> list[dict]:
    import shlex

    # ssh hands the words to the remote shell: quote them so a query can't run anything there
    remote_cmd = " ".join(shlex.quote(x) for x in ("python3", "-", mode, query, str(float(hours))))
    out = _run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, remote_cmd], timeout=60, stdin=REMOTE)
    return json.loads(out)


def overview(hours: float = 24) -> str:
    """Every other machine: Paradev workspaces with their agent's state now, and Claude sessions active in the
    last `hours` with the last thing each said."""
    hs = hosts()
    if not hs:
        return ("I can't see any other machine: Paradev lists no other online host. Add the VM in Paradev or as "
                "a Host in ~/.ssh/config.")
    parts = []
    for h in hs:
        lines = [f"## {h['name']}"]
        try:
            snap = _paradev("snapshot", "--host", h["id"], timeout=60)
            for w in snap.get("workspaces", []):
                states = [t["agent"]["state"] for t in w.get("terminals", []) if t.get("agent")]
                lines.append(f"- workspace {w['name']} ({w.get('project') or 'no project'}, branch {w['branch']}): "
                             f"{', '.join(states) if states else 'no agent running'}")
        except Exception as e:  # noqa: BLE001
            lines.append(f"- (Paradev: {e})")
        if h["ssh"]:
            try:
                for s in _remote(h["name"], "list", hours=hours):
                    said = (s["last"][1] if s["last"] else "").replace("\n", " ")
                    waiting = " · waiting for input" if s["last_kind"] == "assistant" else ""
                    lines.append(f"- session {_label(s['name'])} (branch {s['branch'] or '?'}), last active "
                                 f"{_ago(s['modified'])}{waiting}: {said[:220]}")
            except Exception as e:  # noqa: BLE001
                lines.append(f"- (SSH: {e})")
        else:
            lines.append("- (no SSH host of that name in ~/.ssh/config, so only Paradev's view)")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def read(what: str) -> str:
    """One worker by ticket, branch or name ("PT-3592", "grading"): its last messages and its branch's state."""
    q = re.sub(r"\s+", "-", (what or "").strip().lower())
    if not q:
        return "Say which worker: a ticket id, branch or name."
    found = []
    for h in hosts():
        if not h["ssh"]:
            continue
        try:
            found += [(h["name"], s) for s in _remote(h["name"], "read", q)]
        except Exception as e:  # noqa: BLE001
            found.append((h["name"], {"error": str(e)}))
    if not found:
        return f"No Claude session matching {what!r} on the other machines."
    out = []
    for host, s in found:
        if "error" in s:
            out.append(f"{host}: {s['error']}")
            continue
        g = s.get("git") or {}
        msgs = "\n".join(f"[{t[:16].replace('T', ' ')}] {x[:1500]}" for t, x in s.get("recent", []))
        out.append(f"## {_label(s['name'])} on {host}\nbranch {s['branch'] or '?'}, last active {_ago(s['modified'])}"
                   f"{', waiting for input' if s['last_kind'] == 'assistant' else ', mid-turn or stopped'}\n"
                   f"git: {g.get('status', '')}\nlast commit: {g.get('last_commit', '?')}\n"
                   f"not pushed: {g.get('unpushed', '?') or 'nothing'}\n\nLast messages:\n{msgs}")
    return "\n\n".join(out)


# What a resumed session may never do on its own from a message of hers: publish or merge.
NO_PUBLISH = ["Bash(git push:*)", "Bash(git push)", "Bash(gh pr merge:*)", "Bash(gh pr create:*)",
              "Bash(gh pr ready:*)", "Bash(gh api:*)", "mcp__github__merge_pull_request"]


def _log_sent(entry: dict) -> None:
    from . import profile

    p = profile.home() / "data" / "remote-messages.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}) + "\n")


def send(what: str, message: str) -> str:
    """Send one message into a Claude session on the other machine (found by ticket, branch or name). Asking
    first is the caller's job (it's a send: read back word for word). If the session is open in a Paradev
    terminal, it's typed there; if nobody has it open, it's resumed for one turn in its own folder, with
    pushing and merging blocked. Every message is logged in the personal folder."""
    import shlex

    q = re.sub(r"\s+", "-", (what or "").strip().lower())
    message = (message or "").strip()
    if not q or not message:
        return "Say which session and what to tell it."
    found = []
    for h in hosts():
        if h["ssh"]:
            found += [(h, s) for s in _remote(h["name"], "read", q)]
    if not found:
        return f"No Claude session matching {what!r} on the other machines, nothing sent."
    if len(found) > 1:
        names = "; ".join(f"{_label(s['name'])} on {h['name']}" for h, s in found)
        return f"More than one session matches {what!r}: {names}. Say which one; nothing sent."
    h, s = found[0]
    where = f"{_label(s['name'])} on {h['name']}"
    if s["running"]:
        try:
            snap = _paradev("snapshot", "--host", h["id"], timeout=60)
        except Exception:  # noqa: BLE001
            snap = {}
        for w in snap.get("workspaces", []):
            if w.get("branch") != s["branch"]:
                continue
            for t in w.get("terminals", []):
                if t.get("agent"):
                    sent_at = time.time()
                    _paradev("terminals", "send", "--host", h["id"], "--workspace", w["id"], "--terminal", t["id"],
                             "--text", message, timeout=60)
                    from . import handoffs

                    handoffs.arm(h["id"], w["id"], t["id"], name=w.get("name", ""), armed_at=sent_at)  # say its answer
                    _log_sent({"host": h["name"], "session": s["session_id"], "via": "paradev terminal",
                               "message": message})
                    return f"Typed it into {where}'s Paradev terminal. I'll say what it answers when it's done."
        return (f"{where} is open in a window I can't type into (not a Paradev terminal), so nothing was sent. "
                "Send it there yourself, or close that window and ask me again.")
    if not s["cwd"]:
        return f"I can't tell which folder {where} worked in, so nothing was sent."
    deny = " ".join(shlex.quote(x) for x in NO_PUBLISH)
    remote = (f"cd {shlex.quote(s['cwd'])} 2>/dev/null || exit 3; setsid nohup ~/.local/bin/claude "
              f"--resume {shlex.quote(s['session_id'])} -p {shlex.quote(message)} --dangerously-skip-permissions "
              f"--disallowedTools {deny} >/dev/null 2>&1 < /dev/null & echo started")
    try:
        _run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", h["name"], remote], timeout=40)
    except RuntimeError as e:
        return f"Couldn't start {where} ({e}); its folder may be gone. Nothing was sent."
    _log_sent({"host": h["name"], "session": s["session_id"], "via": "resume", "message": message})
    return (f"Sent. {where} is working on it now (pushing and merging are blocked for this turn). "
            "Ask me later what it answered.")
