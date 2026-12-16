"""Orbit watches the coding agents it hands work to, and says what they did as soon as they stop.

A coding task is handed to a Claude agent in a Paradev workspace (on this Mac or the dev VM). Whoever handed it
off, the guard or a background worker, usually ends its own turn long before that agent is done, so Orbit
watches the agent itself, in code:
- Every handoff is seen as it happens. A PostToolUse hook on the guard and the workers reads each Paradev call
  that starts an agent or sends one a message (`paradev ws create --agent`, `agents create`, `terminals send`,
  `sessions create/send`, and the same Paradev MCP tools) and arms a watch on that agent; message_remote_session
  arms one itself. A follow-up to the same agent re-arms its watch.
- A watch blocks in Paradev's own `agents wait --until settled` (no LLM, no busy polling). It counts the agent as
  done only when its last event is newer than the hand-off (`agents wait` returns at once for an agent that is
  still idle from before) and its screen shows no background shell or subagent it is still waiting for.
- Then it reads the agent's last message. The owner hears "<name> is ready." with 1-2 sentences of it, or the
  agent's question, or that it needs approval or stopped; the whole message goes on screen and into the task.
- Active watches are kept in data/handoffs.json and carry on after Orbit restarts; an agent that finished while
  Orbit was off is reported once on start. A host that is offline is retried with backoff.
"""

from __future__ import annotations

import asyncio
import json
import re
import shlex
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Callable

BUSY = {"working", "starting"}
SETTLED = {"idle", "blocked"}
# Claude's screen while its turn is over but something it started still runs: "· 1 shell still running",
# "Waiting for 1 background agent to finish", and the status line's "· 2 shells".
BACKGROUND = re.compile(r"\b\d+ (?:background )?(?:shells?|agents?|tasks?) still running\b"
                        r"|\bWaiting for \d+ background (?:agents?|shells?|tasks?)\b"
                        r"|·\s*\d+ shells?\b", re.I)
# Paradev MCP tools that start an agent or give one a prompt (plugin and older superset server names).
MCP_HANDOFF = re.compile(r"^mcp__(?:plugin_)?(?:paradev|superset)[a-z_]*__"
                         r"(workspaces_create|agents_create|sessions_create|terminals_send|sessions_send)$")
BLOCKED = "its agent waits for your approval in Paradev"
CURRENT: list[Any] = [None]  # the running app's Watcher, for the hooks and remote_workers


class ParadevError(RuntimeError):
    pass


@dataclass
class Watch:
    host: str                      # Paradev host id, or "local"
    workspace: str
    agent: str                     # the agent's terminal id, or a chat session id (kind "chat")
    kind: str = "terminal"         # terminal | chat
    name: str = ""                 # the workspace's name
    task: str = ""                 # uid of the Orbit task that handed it off ("" = the guard)
    armed_at: float = field(default_factory=time.time)  # just before the prompt went in
    seen_busy: bool = False        # saw it working since then
    status: str = "watching"       # watching | settled
    outcome: str = ""              # done | question | failed | gone
    message: str = ""              # the agent's last message, whole
    settled_at: float = 0.0
    announced: bool = False
    note: str = ""                 # what it's doing now, for task lists

    @property
    def key(self) -> str:
        return f"{self.host}/{self.workspace}/{self.agent}"


# -- reading a handoff from a tool call -----------------------------------------------------------------
def _json_in(text: str) -> Any:
    """The first JSON value in a command's output (a CLI may print a line before it)."""
    text = (text or "").strip()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                return json.JSONDecoder().raw_decode(text[i:])[0]
            except ValueError:
                continue
    return None


def _payloads(resp: Any) -> list:
    """Parsed JSON from a tool result: Bash's stdout, MCP text blocks, or a dict as it is."""
    if isinstance(resp, dict) and "stdout" in resp:
        return [x for x in [_json_in(str(resp.get("stdout") or ""))] if x is not None]
    if isinstance(resp, str):
        return [x for x in [_json_in(resp)] if x is not None]
    if isinstance(resp, dict) and isinstance(resp.get("content"), list):
        return _payloads(resp["content"])
    if isinstance(resp, list):
        out = []
        for b in resp:
            if isinstance(b, dict) and b.get("type") == "text":
                out += _payloads(str(b.get("text") or ""))
            elif isinstance(b, (dict, list)):
                out += _payloads(b)
        return out
    return [resp] if isinstance(resp, dict) else []


def _agents_in(obj: Any) -> tuple[dict, list[tuple[str, str]]]:
    """(workspace info, [(kind, id)]) from what Paradev returned for a create: `workspace` {id, hostId, name}
    and `agents` [{kind, sessionId}], or one agent's {kind, sessionId|terminalId}."""
    ws: dict = {}
    found: list[tuple[str, str]] = []

    def agent(d: dict) -> None:
        if d.get("ok") is False:
            return
        kind = "chat" if str(d.get("kind", "")).lower() == "chat" else "terminal"
        aid = d.get("sessionId") if kind == "chat" else (d.get("sessionId") or d.get("terminalId"))
        if aid and (kind, str(aid)) not in found:
            found.append((kind, str(aid)))

    def walk(o: Any) -> None:
        if isinstance(o, list):
            for x in o:
                walk(x)
        elif isinstance(o, dict):
            if isinstance(o.get("workspace"), dict):
                w = o["workspace"]
                ws.update({k: w[k] for k in ("id", "hostId", "name") if w.get(k)})
            if isinstance(o.get("agents"), list):
                for a in o["agents"]:
                    if isinstance(a, dict):
                        agent(a)
            elif o.get("sessionId") or (o.get("terminalId") and "workspace" not in o):
                agent(o)
            for k in ("result", "data", "structuredContent"):
                if isinstance(o.get(k), (dict, list)):
                    walk(o[k])
    walk(obj)
    return ws, found


_BOOL_FLAGS = {"--local", "--json", "--quiet", "--wait", "--no-submit", "--skip-branch-prefix", "--help", "-h"}


def _flags(tokens: list[str], bools: set[str]) -> tuple[list[str], dict[str, str]]:
    words, flags, i = [], {}, 0
    while i < len(tokens):
        t = tokens[i]
        if t.startswith("--") and "=" in t:
            k, v = t.split("=", 1)
            flags[k] = v
        elif t.startswith("-") and t not in bools and i + 1 < len(tokens):
            flags[t] = tokens[i + 1]
            i += 1
        elif t.startswith("-"):
            flags[t] = "1"
        else:
            words.append(t)
        i += 1
    return words, flags


def _commands(cmd: str) -> list[list[str]]:
    """Each paradev/superset command line in a shell command (chains with && ; | split apart)."""
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return []
    out, cur = [], []
    for t in tokens + [";"]:
        if t and set(t) <= set("&|;()"):
            if cur:
                out.append(cur)
            cur = []
        else:
            cur.append(t)
    found = []
    for c in out:
        names = [Path(x).name for x in c]
        i = next((i for i, n in enumerate(names) if n in ("paradev", "superset")), None)
        if i is not None:
            found.append(c[i:])
    return found[:8]


def handoffs_in(tool: str, inp: dict, resp: Any) -> list[dict]:
    """The agents a tool call handed work to: [{host, workspace, agent, kind, name}]. Empty for anything else."""
    inp = inp or {}
    out: list[dict] = []
    if tool == "Bash":
        for c in _commands(str(inp.get("command", ""))):
            words, fl = _flags(c[1:], _BOOL_FLAGS | ({"--session"} if c[1:3] in (["ws", "create"],
                                                                                  ["workspaces", "create"]) else set()))
            sub = " ".join(words[:2])
            host = fl.get("--host") or ("local" if "--local" in fl else "")
            if sub in ("ws create", "workspaces create", "agents create", "agents run", "sessions create"):
                if sub.startswith("w") and "--agent" not in fl:
                    continue
                for p in _payloads(resp):
                    ws, agents = _agents_in(p)
                    for kind, aid in agents:
                        out.append({"host": host or ws.get("hostId") or "local",
                                    "workspace": fl.get("--workspace") or ws.get("id", ""), "agent": aid, "kind": kind,
                                    "name": fl.get("--name") or ws.get("name", "")})
            elif sub in ("terminals send", "term send") and fl.get("--terminal"):
                submits = ("--text" in fl and "--no-submit" not in fl) or "enter" in fl.get("--keys", "").lower()
                if submits:
                    out.append({"host": host or "local", "workspace": fl.get("--workspace", ""),
                                "agent": fl["--terminal"], "kind": "terminal", "name": ""})
            elif sub == "sessions send" and fl.get("--session"):
                out.append({"host": host or "local", "workspace": fl.get("--workspace", ""),
                            "agent": fl["--session"], "kind": "chat", "name": ""})
    elif (m := MCP_HANDOFF.match(tool or "")):
        what = m.group(1)
        host = str(inp.get("hostId") or inp.get("host") or "")
        if what == "terminals_send":
            if inp.get("terminalId") and (inp.get("text") or "enter" in str(inp.get("keys", "")).lower()) \
                    and not inp.get("noSubmit"):
                out.append({"host": host or "local", "workspace": str(inp.get("workspaceId", "")),
                            "agent": str(inp["terminalId"]), "kind": "terminal", "name": ""})
        elif what == "sessions_send":
            if inp.get("sessionId"):
                out.append({"host": host or "local", "workspace": str(inp.get("workspaceId", "")),
                            "agent": str(inp["sessionId"]), "kind": "chat", "name": ""})
        else:
            for p in _payloads(resp):
                ws, agents = _agents_in(p)
                for kind, aid in agents:
                    out.append({"host": host or ws.get("hostId") or "local",
                                "workspace": str(inp.get("workspaceId") or ws.get("id", "")), "agent": aid,
                                "kind": kind, "name": str(inp.get("name") or ws.get("name", ""))})
    return [h for h in out if h["workspace"] and h["agent"]]


# -- reading an agent through the paradev CLI ------------------------------------------------------------
def last_assistant(transcript: str) -> str:
    """The agent's last message from `agents read`'s "User: ... / Assistant: ..." text."""
    parts = re.split(r"(?m)^(User|Assistant): ", transcript or "")
    for i in range(len(parts) - 2, 0, -2):
        if parts[i] == "Assistant" and parts[i + 1].strip():
            return parts[i + 1].strip()
    return ""


def _chat_state(row: dict) -> str:
    st = str(row.get("status") or "").lower()
    if row.get("closedAt") or row.get("live") is False:
        return "exited"
    if row.get("queuedCount"):
        return "working"
    if st in ("idle", "ready", "done", "completed"):
        return "idle"
    if any(w in st for w in ("perm", "approv", "input", "block", "wait")):
        return "blocked"
    if any(w in st for w in ("error", "fail", "stopped", "exit")):
        return "exited"
    return "working" if st else "none"


class CliProbe:
    """Reads one agent's state, last message and screen with the paradev CLI (async, never blocks the loop)."""

    async def _cli(self, *args: str, timeout: float = 60) -> Any:
        from .remote_workers import PARADEV

        for exe in PARADEV:
            if exe != "paradev" and not Path(exe).exists():
                continue
            try:
                proc = await asyncio.create_subprocess_exec(exe, *args, "--json", stdout=asyncio.subprocess.PIPE,
                                                            stderr=asyncio.subprocess.PIPE)
            except FileNotFoundError:
                continue
            try:
                out, err = await asyncio.wait_for(proc.communicate(), timeout)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                proc.kill()
                raise
            if proc.returncode != 0:
                lines = (err or out).decode("utf-8", "ignore").strip().splitlines()
                raise ParadevError(next((x for x in lines if x.strip()), f"exit {proc.returncode}")[:200])
            return json.loads(out.decode("utf-8", "ignore") or "null")
        raise ParadevError("Paradev's command line tool isn't installed")

    @staticmethod
    def _where(w: Watch) -> list[str]:
        return ["--local"] if w.host in ("", "local") else ["--host", w.host]

    async def state(self, w: Watch) -> dict:
        if w.kind == "chat":
            rows = await self._cli("sessions", "list", *self._where(w), "--workspace", w.workspace)
            row = next((r for r in rows or [] if r.get("sessionId") == w.agent), None)
            return {"state": _chat_state(row), "at": row.get("updatedAt")} if row else {"state": "none"}
        d = await self._cli("agents", "explain", *self._where(w), "--workspace", w.workspace, "--terminal", w.agent)
        return {"state": d.get("state") or "none", "at": d.get("lastEventAt"), "type": d.get("lastEventType")}

    async def wait(self, w: Watch, until: str, timeout: float) -> None:
        if w.kind == "chat":  # chats have no wait of their own: look again in a few seconds
            await asyncio.sleep(min(timeout, 4))
            return
        try:
            await self._cli("agents", "wait", *self._where(w), "--workspace", w.workspace, "--terminal", w.agent,
                            "--until", until, "--timeout", str(int(timeout)), timeout=timeout + 30)
        except ParadevError as e:
            if "timed out" not in str(e).lower():
                raise

    async def last_message(self, w: Watch) -> str:
        if w.kind == "chat":
            d = await self._cli("sessions", "read", *self._where(w), "--workspace", w.workspace,
                                "--session", w.agent, "--limit", "200")
            said = [((e.get("event") or {}).get("item") or {}) for e in (d or {}).get("envelopes", [])]
            said = [i.get("text", "") for i in said if i.get("kind") == "agent_message" and (i.get("text") or "").strip()]
            return said[-1].strip() if said else ""
        d = await self._cli("agents", "read", *self._where(w), "--workspace", w.workspace, "--terminal", w.agent,
                            timeout=90)
        return last_assistant((d or {}).get("text", ""))

    async def background(self, w: Watch) -> bool:
        """Its turn ended but a background shell or subagent of its own still runs (it wakes up when that ends)."""
        if w.kind == "chat":
            return False
        d = await self._cli("terminals", "read", *self._where(w), "--workspace", w.workspace, "--terminal", w.agent,
                            "--max-lines", "25")
        return bool(BACKGROUND.search((d or {}).get("text", "")))

    async def name(self, w: Watch) -> str:
        d = await self._cli("snapshot", *self._where(w), "--workspace", w.workspace)
        return next((x.get("name", "") for x in (d or {}).get("workspaces", []) if x.get("id") == w.workspace), "")


# -- what is said ---------------------------------------------------------------------------------------
def _question(text: str) -> str:
    """The agent's closing question, if its message ends with one."""
    from .tasks import clean_for_speech

    body = clean_for_speech(text)
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]
    return sentences[-1] if sentences and sentences[-1].rstrip().endswith("?") else ""


def spoken(w: Watch, name: str) -> tuple[str, bool]:
    """(what Orbit says about a settled agent, whether the screen has more)."""
    from .tasks import speakable_summary

    name = name or "The coding agent"
    summary, more = speakable_summary(w.message, max_sentences=2)
    if w.outcome == "question":
        q = _question(w.message)
        return f"{name} needs your input. {summary if summary.endswith(q) else (summary + ' ' + q).strip()}", more
    if w.outcome == "blocked":
        return f"{name} is waiting for your approval in Paradev.", False
    if w.outcome == "failed":
        return f"{name} stopped: its agent exited." + (f" Last it said: {summary}" if summary else ""), more
    if w.outcome == "gone":
        return f"{name}: its agent's terminal is gone, so I can't tell how it ended.", False
    return (f"{name} is ready. {summary}" if summary else f"{name} is ready."), more


# -- the watcher ----------------------------------------------------------------------------------------
class Watcher:
    """Watches handed-off agents until they settle. on_settled(watch) -> True when its task takes the result
    over; otherwise the watcher says it itself."""

    def __init__(self, loop: asyncio.AbstractEventLoop, conversation, path: Path,
                 on_settled: Callable[[Watch], bool] | None = None, probe: Any = None,
                 log: Callable[[str], Any] = lambda s: print(s, flush=True)):
        self.loop = loop
        self.conv = conversation
        self.path = path
        self.on_settled = on_settled or (lambda w: False)
        self.name_of: Callable[[Watch], str] = lambda w: w.name  # what it's called out loud (its task's name)
        self.probe = probe or CliProbe()
        self.log = log
        self.watches: dict[str, Watch] = {}
        self.known: dict[str, tuple[str, str]] = {}  # agents said before: key -> (task uid, name), for follow-ups
        self._runs: dict[str, Any] = {}
        self._lock = threading.Lock()
        self.wait_s = 300.0        # one `agents wait` call, then look again
        self.settle_s = 1.5        # a Stop and a queued prompt starting right after it: look twice
        self.start_grace_s = 120.0  # never saw it take the prompt up: report what it last said anyway
        self.poll_s = 4.0
        self.max_backoff_s = 120.0

    # -- arming ---------------------------------------------------------------------------------------
    def observe(self, gate: Any, tool: str, inp: dict, resp: Any, at: float | None = None) -> list[Watch]:
        """A tool call finished (PostToolUse): arm a watch for each agent it handed work to."""
        try:
            found = handoffs_in(tool, inp, resp)
        except Exception as e:  # noqa: BLE001 - never break a tool call over this
            self.log(f"[handoffs] couldn't read {tool}: {e}")
            return []
        task = getattr(gate, "task", None)
        return [self.arm(task=getattr(task, "uid", "") or "", armed_at=at, **h) for h in found]

    def arm(self, host: str, workspace: str, agent: str, kind: str = "terminal", name: str = "", task: str = "",
            armed_at: float | None = None) -> Watch:
        """Watch this agent until it settles on what it was just given. Again for the same agent: re-armed."""
        with self._lock:
            w = Watch(host=host or "local", workspace=workspace, agent=agent, kind=kind)
            old = self.watches.get(w.key)
            if old is not None:
                w = old
            else:  # a follow-up to an agent that was said before stays with its task and name
                w.task, w.name = self.known.get(w.key, ("", ""))
            w.name = name or w.name
            w.task = task or w.task
            w.armed_at = armed_at or time.time()
            w.seen_busy, w.status, w.outcome, w.message, w.announced, w.note = False, "watching", "", "", False, ""
            self.watches[w.key] = w
            self._save()
        self.log(f"[handoffs] watching {w.name or w.workspace} ({w.kind} {w.agent[:8]} on {w.host})")
        self._start(w)
        return w

    def _start(self, w: Watch) -> None:
        run = self._runs.get(w.key)
        if run is not None and not run.done():
            return  # its loop sees the new armed_at
        self._runs[w.key] = asyncio.run_coroutine_threadsafe(self._follow(w), self.loop)

    def for_task(self, uid: str) -> list[Watch]:
        return [w for w in self.watches.values() if uid and w.task == uid]

    def drop_task(self, uid: str) -> None:
        for w in self.for_task(uid):
            self.drop(w)

    def drop(self, w: Watch) -> None:
        with self._lock:
            self.watches.pop(w.key, None)
            self._save()
        run = self._runs.pop(w.key, None)
        if run is not None:
            run.cancel()

    def delivered(self, w: Watch) -> None:
        """Its result was said: forget it (a later follow-up arms it again)."""
        w.announced = True
        self.known[w.key] = (w.task, w.name)
        with self._lock:
            if self.watches.get(w.key) is w and w.status == "settled":
                self.watches.pop(w.key)
            self._save()

    def close(self) -> None:
        for run in list(self._runs.values()):
            run.cancel()

    # -- persistence ----------------------------------------------------------------------------------
    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"watches": [asdict(w) for w in self.watches.values()]}, ensure_ascii=False))
            tmp.replace(self.path)
        except OSError as e:
            self.log(f"[handoffs] couldn't save: {e}")

    def resume(self) -> None:
        """After a restart: carry on with every saved watch, and say what settled while Orbit was off."""
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        names = {f.name for f in fields(Watch)}
        for d in data.get("watches", []):
            try:
                w = Watch(**{k: v for k, v in d.items() if k in names})
            except TypeError:
                continue
            self.watches[w.key] = w
        for w in list(self.watches.values()):
            if w.status == "settled" and not w.announced:
                self.loop.call_soon_threadsafe(self._settled, w)
            elif w.status == "watching":
                self._start(w)

    # -- following one agent --------------------------------------------------------------------------
    async def _follow(self, w: Watch) -> None:
        fails, missing = 0, 0
        while w.status == "watching":
            try:
                s = await self.probe.state(w)
                st, at = s.get("state") or "none", float(s.get("at") or 0) / 1000
                fails = 0
                if st in BUSY:
                    w.seen_busy, missing, w.note = True, 0, ""
                    await self.probe.wait(w, "settled", self.wait_s)
                    continue
                if st == "none":
                    missing += 1
                    if missing >= 3 and time.time() - w.armed_at > 20:
                        self._finish(w, "gone", "")
                        return
                    await asyncio.sleep(self.poll_s)
                    continue
                missing = 0
                fresh = w.seen_busy or at > w.armed_at - 0.5 or time.time() - w.armed_at > self.start_grace_s
                if not fresh:  # still idle from before the prompt went in: wait for it to take it up
                    await asyncio.sleep(self.poll_s)
                    continue
                if st == "exited":
                    self._finish(w, "failed", await self._safe_message(w))
                    return
                if st not in SETTLED:
                    await asyncio.sleep(self.poll_s)
                    continue
                await asyncio.sleep(self.settle_s)
                again = await self.probe.state(w)
                if again.get("state") != st or float(again.get("at") or 0) / 1000 != at:
                    continue
                if st == "idle" and await self.probe.background(w):
                    w.note = "its agent waits for its own background work"
                    await self.probe.wait(w, "working", 30)
                    continue
                if not w.name:
                    try:
                        w.name = await self.probe.name(w)
                    except Exception:  # noqa: BLE001 - a name is nice, not needed
                        pass
                if st == "blocked":  # said once; it goes on after the owner's OK, and its result comes after
                    if w.note != BLOCKED:
                        w.note = BLOCKED
                        self.conv.announce(spoken(Watch(**{**asdict(w), "outcome": "blocked"}), self.name_of(w))[0])
                        self.conv.notify(f"Orbit: {self.name_of(w) or 'coding agent'}", BLOCKED)
                    await self.probe.wait(w, "working", self.wait_s)
                    continue
                message = await self.probe.last_message(w)
                self._finish(w, "question" if _question(message) else "done", message)
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - offline host, CLI error: try again later, never crash
                fails += 1
                w.note = "can't reach Paradev right now, retrying"
                self.log(f"[handoffs] {w.name or w.workspace}: {e}")
                await asyncio.sleep(min(self.max_backoff_s, self.poll_s * 2 ** min(fails, 6)))

    async def _safe_message(self, w: Watch) -> str:
        try:
            return await self.probe.last_message(w)
        except Exception:  # noqa: BLE001
            return ""

    def _finish(self, w: Watch, outcome: str, message: str) -> None:
        w.status, w.outcome, w.message, w.settled_at, w.note = "settled", outcome, (message or "").strip(), time.time(), ""
        with self._lock:
            self._save()
        self.log(f"[handoffs] {w.name or w.workspace} settled: {outcome}")
        self._settled(w)

    def _settled(self, w: Watch) -> None:
        try:
            taken = self.on_settled(w)
        except Exception as e:  # noqa: BLE001
            self.log(f"[handoffs] task update failed: {e}")
            taken = False
        if not taken:
            self.say(w, w.name)

    def say(self, w: Watch, name: str) -> None:
        text, more = spoken(w, name)
        self.conv.announce(text + (" The details are on screen." if more else ""))
        self.conv.notify(f"Orbit: {name or 'coding agent'}", w.message or text)
        self.delivered(w)


# -- hooks ----------------------------------------------------------------------------------------------
def post_tool_hook(gate: Any) -> Callable:
    """PostToolUse hook for one agent (guard or worker): arms watches on the agents its tool calls handed work to."""
    async def hook(input_data: dict, tool_use_id: str | None, context: Any) -> dict:
        watcher = CURRENT[0]
        if watcher is not None:
            at = (getattr(gate, "allowed_at", None) or {}).pop(tool_use_id, None) if tool_use_id else None
            watcher.observe(gate, str(input_data.get("tool_name", "")), input_data.get("tool_input") or {},
                            input_data.get("tool_response"), at=at)
        return {}
    return hook


def arm(host: str, workspace: str, agent: str, name: str = "", armed_at: float | None = None) -> None:
    """For Orbit's own sends (message_remote_session), which don't go through a hook."""
    watcher = CURRENT[0]
    if watcher is not None:
        watcher.arm(host, workspace, agent, name=name, armed_at=armed_at)
