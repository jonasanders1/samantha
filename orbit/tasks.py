"""Background workers: longer jobs run in their own Claude Code session while you keep talking to Orbit.

The guard starts them with start_task(name, instructions). Each worker is its own
ClaudeSDKClient with the same rules, skills and MCP servers. The task manager watches
their event streams and tells you about them without interrupting you:
"Started website fix." ... "Website fix: running the tests." ... "Website fix is done: ..."
"""

from __future__ import annotations

import asyncio
import csv
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .agent_core import Gate, read_text, stream_turn


class BudgetStop(Exception):
    """The owner said no when asked whether an expensive task should keep going."""

WORKER_PROMPT = """
You are a background worker for Orbit, a voice assistant on the user's Mac. The user started you by voice
and is doing other things meanwhile; Orbit reads your progress and final message out loud.
- Do the whole task without asking questions unless it is truly ambiguous; if you must ask, end with the
  question as your final message.
- Follow the rules in CLAUDE.md and the skills (coding always in a new Paradev worktree; outgoing messages are
  read back to the user word for word by the host before they are sent - just call the tool).
- Once you've handed work to a Paradev agent, finish: Orbit watches that agent and says its result when it
  stops. Never sleep, poll or wait for it (not in the background either).
- Finish in exactly this shape (line breaks matter; never label the first part "Spoken summary"):
  1-2 plain sentences that are said out loud (no markdown, brackets or links): what you did and the result.
  Details:
  **One-line answer**
  - short bullets, one fact each (or a small Markdown table, max ~6 rows, short cells); "## " headings only
    if there are several parts; never one long paragraph
  Sources:
  - [name](link) for each page, mailbox or file you used
- Web research: WebSearch first, then mcp__fetch__fetch with a small max_length on the 3-6 best pages. Use the
  browser (playwright) only for pages that need JavaScript (sizes, stock), and read them with one
  browser_evaluate that returns just the fields you need. Never fetch the same page twice; note what you found.
  Capture the links (and image URLs if asked) while you're on each page, so nobody has to go back for them.
  Stop at about 15 pages; report what you couldn't confirm instead of digging further.
- Keep your context small, it is re-read on every step: search (Grep/Glob) before reading, read only the parts
  of files you need, and hand big explorations (a whole repo, PDFs, long web pages) to a subagent (Agent tool)
  so only its summary comes back. Don't re-read files you already read.
- Use an app's own tools (e.g. the Paper MCP for Paper) instead of raw curl/osascript commands when they exist.
- Every Bash call needs a short plain-English description (what it does, for a non-programmer): the owner hears
  it when asked to approve, never the command itself.
""".strip()


@dataclass
class Task:
    name: str
    instructions: str
    status: str = "starting"          # starting | running | waiting (its Paradev agent works on) | done | failed | cancelled
    started: float = field(default_factory=time.time)
    finished: float | None = None
    last_update: str = ""
    last_update_at: float = 0.0
    last_announced: str = ""
    last_announced_at: float = 0.0
    result: str = ""
    error: str = ""
    session_id: str | None = None
    cost_usd: float = 0.0
    tools: list[str] = field(default_factory=list)
    inbox: list[str] = field(default_factory=list)
    client: Any = None
    future: Any = None
    kind: str = "general"             # general | coding (coding gets the stronger model)
    scopes: dict = field(default_factory=dict)  # kinds of steps the user said yes to (kept for follow-ups)
    project: str = ""                 # a work area from profile.yaml, or personal: which accounts the worker may use
    model: str | None = None
    full_result: str = ""             # everything the worker said at the end (shown on screen)
    session_seen: float = 0.0         # the SDK's running total for this session, to log each run's share
    est_usd: float = 0.0              # live estimate while it runs (for the budget question)
    budget_next: float = 0.0
    uid: str = field(default_factory=lambda: uuid.uuid4().hex[:12])  # ties handed-off agents to it (handoffs.py)
    after: str = ""                   # what the worker still does once its agent is done ("After the agent: ...")
    handoff_said: bool = False        # "... is handed off" was said (once)
    next_prompt: str = ""             # the worker goes on with this when its turn has ended

    def age(self) -> str:
        s = int((self.finished or time.time()) - self.started)
        return f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"

    def summary(self) -> str:
        extra = {"running": f", {self.last_update}" if self.last_update else "",
                 "done": f": {self.result}", "failed": f": {self.error}"}.get(self.status, "")
        status = "handed off, its agent in Paradev is still working" if self.status == "waiting" else self.status
        return f"{self.name}: {status} ({self.age()}){extra}"


def _screen_status() -> str:
    """Which task drives the Mac's UI now and which wait for it (orbit.acting), for task lists."""
    try:
        from . import acting

        return acting.status()
    except Exception:
        return ""


def describe_tool(name: str, inp: dict) -> str:
    """A short progress phrase from a tool call, no LLM needed."""
    inp = inp or {}
    if name == "Bash":
        cmd = str(inp.get("command", "")).strip()
        if re.search(r"\b(pytest|npm (run )?test|yarn test|pnpm test|go test|cargo test|jest|vitest)\b", cmd):
            return "running the tests"
        if cmd.startswith("paradev"):
            return "working in Paradev"
        if cmd.startswith("git "):
            return f"running git {cmd.split()[1] if len(cmd.split()) > 1 else ''}".strip()
        return "running a command"
    if name in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return f"editing {Path(str(inp.get('file_path', 'a file'))).name}"
    if name in ("Read", "Grep", "Glob"):
        return "reading code"
    if name in ("WebSearch", "WebFetch"):
        return "looking things up online"
    if name.startswith("mcp__"):
        parts = name.split("__")
        server = re.sub(r"^claude_ai_", "", parts[1]).replace("_", " ")
        action = parts[-1].replace("_", " ")
        return f"{server}: {action}"
    if name in ("Task", "Agent"):
        return "running a helper agent"
    return f"using {name}"


class TaskManager:
    def __init__(self, cfg: dict, loop: asyncio.AbstractEventLoop, conversation, options_factory: Callable[..., Any],
                 client_factory: Callable[[Any], Any] | None = None, log_dir: Path | None = None, probe: Any = None):
        self.cfg = cfg
        self.loop = loop
        self.conv = conversation
        self.options_factory = options_factory   # (gate, resume) -> ClaudeAgentOptions
        self.client_factory = client_factory
        self.tasks: dict[str, Task] = {}
        self.max_running = int(cfg.get("max_tasks", 3))
        self.update_every = float(cfg.get("task_update_s", 60))
        self.timeout = float(cfg.get("task_timeout_s", 1800))
        self.log_path = ((log_dir or _default_logs()) / "tasks.csv").resolve()
        self.dry_run = False
        self.on_change: Callable[[], None] = lambda: None
        from . import profile

        # Finished task reports are kept history (data/tasks); a test or custom log folder keeps its own.
        default_logs = self.log_path.parent == profile.path("logs").resolve()
        self.reports_dir = profile.path("task_reports") if default_logs else self.log_path.parent / "task-reports"
        self._load_reports()
        from . import handoffs

        # Paradev agents a worker or the guard handed work to: watched until they stop, then said (handoffs.py).
        watched = profile.path("handoffs") if default_logs else self.log_path.parent / "handoffs.json"
        self.handoffs = handoffs.Watcher(loop, conversation, watched, on_settled=self._agent_settled, probe=probe)
        self.handoffs.name_of = lambda w: next((t.name for t in self.tasks.values() if w.task and t.uid == w.task),
                                               w.name)
        handoffs.CURRENT[0] = self.handoffs
        self.handoffs.resume()
        for t in self.tasks.values():  # waiting on an agent nobody watches any more (its watch was lost)
            if t.status == "waiting" and not self.handoffs.for_task(t.uid):
                t.status = "done"
        self._ticker = asyncio.run_coroutine_threadsafe(self._tick(), loop)

    # -- tool API (called from the guard's MCP tools, on the agents loop) -------
    def _key(self, name: str) -> str | None:
        q = name.strip().lower()
        if q in self.tasks:
            return q
        hits = [k for k in self.tasks if q in k or k in q]
        return hits[0] if len(hits) == 1 else None

    def running(self) -> list[Task]:
        return [t for t in self.tasks.values() if t.status in ("starting", "running")]

    def start(self, name: str, instructions: str, kind: str = "general", project: str = "") -> str:
        name = re.sub(r"\s+", " ", name).strip()[:40] or "task"
        key = name.lower()
        if key in self.tasks and self.tasks[key].status in ("starting", "running", "waiting"):
            return f"A task called {name} is already running."
        if len(self.running()) >= self.max_running:
            return f"{self.max_running} tasks are already running: " + ", ".join(t.name for t in self.running()) + \
                ". Wait for one to finish or cancel one."
        from . import routing

        project = (project or "").lower() if (project or "").lower() in routing.profile.project_names() else ""
        task = Task(name=name, instructions=instructions, kind=kind if kind in ("general", "coding") else "general",
                    project=project or routing.detect_project(f"{name} {instructions}"))
        if task.kind == "coding" and self.cfg.get("worker_coding_model"):
            task.model = self.cfg["worker_coding_model"]
        task.budget_next = float(self.cfg.get("task_budget_usd", 10.0) or 0)
        self.tasks[key] = task
        from . import lessons, skills

        learned = "\n\n".join(b for b in (lessons.prompt_block(lessons.match(f"{name} {instructions}")),
                                            skills.prompt_block(skills.match(f"{name} {instructions}"))) if b)
        first = f"{learned}\n\n{instructions}" if learned else instructions
        task.future = asyncio.run_coroutine_threadsafe(self._run(task, first), self.loop)
        self.conv.announce(f"Started {name}.")
        self.on_change()
        return f"Started background task '{name}'. The user will hear progress and the result."

    def list(self) -> str:
        if not self.tasks:
            return "No tasks."
        screen = _screen_status()
        return "\n".join(t.summary() for t in self.tasks.values()) + (f"\nScreen: {screen}" if screen else "")

    def status(self, name: str) -> str:
        key = self._key(name)
        if not key:
            return f"No task matches '{name}'. Tasks: {self.list()}"
        t = self.tasks[key]
        full = f"\nFull final report:\n{t.full_result[:8000]}" if t.full_result else ""
        screen = _screen_status()
        agents = "".join(f"\nAgent in {w.name or w.workspace} ({'this Mac' if w.host == 'local' else 'host ' + w.host}): "
                         f"{w.note or ('working' if w.status == 'watching' else w.outcome)}"
                         for w in self.handoffs.for_task(t.uid))
        return t.summary() + agents + (f"\nScreen: {screen}" if screen and t.name in screen else "") + full

    def rename(self, name: str, new_name: str) -> str:
        key = self._key(name)
        new_name = re.sub(r"\s+", " ", new_name).strip()[:40]
        if not key or not new_name:
            return f"No task matches '{name}'."
        task = self.tasks.pop(key)
        old, task.name = task.name, new_name
        self.tasks[new_name.lower()] = task
        self.on_change()
        return f"Renamed {old} to {new_name}."

    def message(self, name: str, text: str) -> str:
        key = self._key(name)
        if not key:
            return f"No task matches '{name}'."
        task = self.tasks[key]
        if task.status in ("starting", "running"):
            task.inbox.append(text)
            return f"Queued for {task.name}; it reads it after its current step."
        if task.client is not None:  # still connected: same live session, prompt cache stays warm
            if len(self.running()) >= self.max_running:
                return "Too many tasks running to continue it now."
            task.status, task.finished, task.error = "starting", None, ""
            task.future = asyncio.run_coroutine_threadsafe(self._run(task, text), self.loop)
            self.conv.announce(f"Continuing {task.name}.")
            return f"Continuing {task.name} with the new instructions."
        if not task.session_id:
            return f"{task.name} can't be continued."
        if len(self.running()) >= self.max_running:
            return "Too many tasks running to continue it now."
        task.status, task.finished, task.error = "starting", None, ""
        task.future = asyncio.run_coroutine_threadsafe(self._run(task, text, resume=task.session_id), self.loop)
        self.conv.announce(f"Continuing {task.name}.")
        return f"Continuing {task.name} with the new instructions."

    def cancel(self, name: str) -> str:
        key = self._key(name)
        if not key:
            return f"No task matches '{name}'."
        task = self.tasks[key]
        if task.status == "waiting":  # the agent goes on in Paradev; Orbit just stops waiting for it
            self.handoffs.drop_task(task.uid)
            task.status, task.finished = "cancelled", time.time()
            self._save_report(task)
            self.on_change()
            return f"Stopped waiting for {task.name}. Its agent keeps going in Paradev."
        if task.status not in ("starting", "running"):
            return f"{task.name} isn't running ({task.status})."
        task.status = "cancelled"
        if task.future:
            task.future.cancel()
        self.on_change()
        return f"Cancelled {task.name}."

    def cancel_all(self) -> None:
        for t in self.running():
            self.cancel(t.name)
        for t in self.tasks.values():
            if t.client is not None:
                asyncio.run_coroutine_threadsafe(self._close(t), self.loop)

    # -- worker --------------------------------------------------------------
    def _confirm(self, task: Task) -> Callable[[str], bool]:
        def ask(question: str) -> bool:
            return self.conv.ask(question)
        return ask

    async def _run(self, task: Task, prompt: str, resume: str | None = None) -> None:
        reuse = task.client is not None
        try:
            if not reuse:
                gate = Gate(confirm=self._confirm(task), who=f"Task {task.name}", dry_run=self.dry_run,
                            read_only_patterns=self.cfg.get("read_only_patterns"), project=task.project)
                gate._scopes = task.scopes  # one yes covers that kind of step for the whole task, follow-ups too
                gate.task = task  # the agents it hands off are this task's (handoffs.py)
                opts = self.options_factory(gate, resume, task.model) if task.model else \
                    self.options_factory(gate, resume)
                if self.client_factory:
                    client = self.client_factory(opts)
                else:
                    from claude_agent_sdk import ClaudeSDKClient

                    client = ClaudeSDKClient(opts)
                task.client = client
                await client.connect()
            client = task.client
            task.status = "running"
            self.on_change()

            def on_tool(name: str, inp: dict) -> None:
                task.tools.append(name)
                task.last_update = describe_tool(name, inp)
                task.last_update_at = time.time()
                self.on_change()

            async def on_usage(usd: float) -> None:
                task.est_usd += usd
                if task.budget_next and task.cost_usd + task.est_usd >= task.budget_next:
                    spent = task.cost_usd + task.est_usd
                    q = (f"{task.name} has used about {_dollars(spent)} of your Claude plan so far. "
                         f"Should it keep going?")
                    ok = await asyncio.get_running_loop().run_in_executor(None, self.conv.ask, q)
                    if not ok:
                        raise BudgetStop()
                    task.budget_next = spent * 2

            async def run_all() -> str:
                text = prompt
                final = ""
                while True:
                    task.est_usd = 0.0
                    res = await stream_turn(client, text, on_tool=on_tool, on_usage=on_usage)
                    if res.cost_usd is not None:  # the SDK reports this session's running total
                        if res.cost_usd >= task.session_seen:
                            task.cost_usd += res.cost_usd - task.session_seen
                        else:  # a fresh process that counts from zero
                            task.cost_usd += res.cost_usd
                        task.session_seen = res.cost_usd
                        task.est_usd = 0.0
                    task.session_id = res.session_id or task.session_id
                    if res.error:
                        raise RuntimeError(res.error)
                    final = res.raw or res.text or final  # keep the markdown: the screen shows it
                    if not task.inbox:
                        return final
                    text = task.inbox.pop(0)

            final = await asyncio.wait_for(run_all(), self.timeout)
            task.full_result = (final or "").strip()
            if self._handed_off(task, final):
                return  # waiting for its Paradev agent, or that agent's result was said already
            spoken, more = speakable_summary(final)
            task.status, task.result = "done", spoken or "Finished."
            task.finished = time.time()
            self.on_change()  # the Tasks panel drops it now, together with the result card below
            from . import skills

            skills.from_task(task.name, task.instructions, task.tools, task.full_result)
            self.conv.announce(f"{task.name} is done. {task.result}" + (" The details are on screen." if more else ""))
            self.conv.notify(f"Orbit: {task.name} done", task.full_result or task.result)
        except BudgetStop:
            task.status = "cancelled"
            self.conv.announce(f"Okay, I stopped {task.name}.")
        except asyncio.CancelledError:
            task.status = "cancelled"
            self.conv.announce(f"Stopped {task.name}.")
        except asyncio.TimeoutError:
            task.status, task.error = "failed", f"took longer than {int(self.timeout // 60)} minutes"
            self.conv.announce(f"{task.name} failed: it {task.error}.")
            self.conv.notify(f"Orbit: {task.name} failed", task.error)
        except Exception as e:  # noqa: BLE001 - report, never crash the voice loop
            task.status, task.error = "failed", _short_error(e)
            self.conv.announce(f"{task.name} failed: {task.error}")
            self.conv.notify(f"Orbit: {task.name} failed", task.error)
        finally:
            task.finished = time.time()
            if task.status == "failed":  # the agent it handed off still runs: its result is said on its own
                self._release(task)
            elif task.status == "cancelled":
                self.handoffs.drop_task(task.uid)
            keep = (task.status == "done" and float(self.cfg.get("task_keep_alive_s", 600)) > 0) or task.next_prompt
            if not keep:
                await self._close(task)
            self._log(task)
            self._save_report(task)
            self.on_change()
            if task.next_prompt:  # its agent is done and the worker had steps for after it
                prompt, task.next_prompt = task.next_prompt, ""
                task.future = asyncio.ensure_future(self._run(task, prompt, resume=task.session_id))

    # -- handed-off Paradev agents (handoffs.py) ------------------------------
    def _handed_off(self, task: Task, final: str) -> bool:
        """The worker's turn ended. If it handed work to a Paradev agent, the task isn't done until that agent
        is: it waits (said once), or, when the agent already stopped, its real result is said now, once."""
        watches = self.handoffs.for_task(task.uid)
        if not watches:
            return False
        task.after = _after_steps(final) or task.after
        if any(w.status == "watching" for w in watches):
            task.status, task.last_update = "waiting", "handed off, its agent is working"
            if not task.handoff_said:
                task.handoff_said = True
                self.conv.announce(f"{task.name} is handed off. I'll tell you when it's ready.")
            return True
        done = [w for w in watches if w.status == "settled" and not w.announced]
        if not done:
            return False
        self._agents_done(task, done)
        return True

    def _agents_done(self, task: Task, done: list) -> None:
        from . import handoffs, skills

        for w in done:
            self.handoffs.delivered(w)
        if task.after:  # the worker goes on: what it does then is the task's result
            said = "\n\n".join(f"{w.name or 'The agent'} ({w.outcome}):\n{w.message or '(no message)'}" for w in done)
            task.next_prompt = (f"The Paradev agent you handed off has stopped. Its last message:\n\n{said}\n\n"
                                f"Now do what you planned for after it: {task.after}")
            task.after, task.status, task.last_update = "", "starting", "going on now that its agent is done"
            return
        w = done[-1]
        text, more = handoffs.spoken(w, task.name)
        task.full_result = "\n\n".join(f"## {x.name or 'Agent'}\n{x.message}" for x in done) if len(done) > 1 else \
            (w.message or task.full_result)
        task.result = speakable_summary(w.message)[0] or text
        task.status = "failed" if w.outcome in ("failed", "gone") else "done"
        task.error = text if task.status == "failed" else ""
        task.finished, task.handoff_said = time.time(), False
        self.on_change()
        skills.from_task(task.name, task.instructions, task.tools, task.full_result)
        self.conv.announce(text + (" The details are on screen." if more else ""))
        self.conv.notify(f"Orbit: {task.name}", task.full_result or text)

    def _agent_settled(self, w) -> bool:
        """A watched agent stopped (on the agents loop). True when its task says it; False: the watcher does."""
        task = next((t for t in self.tasks.values() if w.task and t.uid == w.task), None)
        if task is None:
            return False
        w.name = w.name or task.name
        if task.status in ("starting", "running"):
            return True  # its worker is still on it: the result is said once, when the worker's turn ends
        if task.status != "waiting":  # an earlier task's agent answering a follow-up: keep it for "what did it say"
            task.full_result = w.message or task.full_result
            task.result = speakable_summary(w.message)[0] or task.result
            self._save_report(task)
            return False
        if any(x.status == "watching" for x in self.handoffs.for_task(task.uid)):
            return False  # one of several agents: this one is said now, the task waits for the rest
        self._agents_done(task, [w])
        if task.next_prompt:
            prompt, task.next_prompt = task.next_prompt, ""
            task.future = asyncio.ensure_future(self._run(task, prompt, resume=task.session_id))
        else:
            self._log(task)
        self._save_report(task)
        self.on_change()
        return True

    def _release(self, task: Task) -> None:
        """The worker failed after handing off: its agents are reported on their own."""
        for w in self.handoffs.for_task(task.uid):
            w.task, w.name = "", w.name or task.name
            if w.status == "settled" and not w.announced:
                self.handoffs.say(w, w.name)

    async def _close(self, task: Task) -> None:
        client, task.client = task.client, None
        if client is not None:
            try:
                await asyncio.wait_for(client.disconnect(), 10)
            except Exception:
                pass

    async def _tick(self) -> None:
        """Milestone updates: at most one per task per update_every seconds, only when something changed."""
        while True:
            await asyncio.sleep(5)
            now = time.time()
            keep = float(self.cfg.get("task_keep_alive_s", 600))
            for t in list(self.tasks.values()):  # close finished sessions nobody followed up on
                if t.client is not None and t.status not in ("starting", "running") and \
                        now - (t.finished or now) > keep:
                    await self._close(t)
            for t in self.running():
                if (t.last_update and t.last_update != t.last_announced
                        and now - max(t.last_announced_at, t.started) >= self.update_every):
                    t.last_announced, t.last_announced_at = t.last_update, now
                    self.conv.announce(f"{t.name}: {t.last_update}.")

    def _save_report(self, t: Task) -> None:
        """Finished tasks survive a restart of Orbit: name, result, full report and session (for follow-ups)."""
        import json

        try:
            self.reports_dir.mkdir(parents=True, exist_ok=True)
            slug = re.sub(r"[^a-z0-9]+", "-", t.name.lower()).strip("-")[:40] or "task"
            path = self.reports_dir / f"{datetime.fromtimestamp(t.started):%Y%m%d-%H%M%S}-{slug}.json"
            path.write_text(json.dumps({
                "name": t.name, "instructions": t.instructions, "status": t.status, "result": t.result,
                "full_result": t.full_result, "error": t.error, "started": t.started, "finished": t.finished,
                "cost_usd": round(t.cost_usd, 4), "session_id": t.session_id, "kind": t.kind,
                "scopes": sorted(t.scopes), "project": t.project, "uid": t.uid, "after": t.after,
                "handoff_said": t.handoff_said}, ensure_ascii=False))
        except OSError:
            pass

    def _load_reports(self, keep: int = 8, max_age_s: float = 2 * 86400) -> None:
        import json

        try:
            files = sorted(self.reports_dir.glob("*.json"))[-keep * 3:]
        except OSError:
            return
        for p in files:
            try:
                d = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            if time.time() - float(d.get("finished") or 0) > max_age_s:
                continue
            t = Task(name=d["name"], instructions=d.get("instructions", ""), status=d.get("status", "done"),
                     started=float(d.get("started") or 0), finished=d.get("finished"), result=d.get("result", ""),
                     full_result=d.get("full_result", ""), error=d.get("error", ""),
                     session_id=d.get("session_id"), cost_usd=float(d.get("cost_usd") or 0), kind=d.get("kind", "general"),
                     scopes={k: 0.0 for k in d.get("scopes") or []}, project=d.get("project", ""),
                     after=d.get("after", ""), handoff_said=bool(d.get("handoff_said")))
            t.uid = d.get("uid") or t.uid
            self.tasks[t.name.lower()] = t
        while len(self.tasks) > keep:
            self.tasks.pop(next(iter(self.tasks)))

    def _log(self, t: Task) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            new = not self.log_path.exists()
            with self.log_path.open("a", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "task", "status", "seconds", "cost_usd", "tools", "result", "error"])
                w.writerow([datetime.now().isoformat(timespec="seconds"), t.name, t.status,
                            round((t.finished or time.time()) - t.started), round(t.cost_usd, 4),
                            len(t.tools), t.result, t.error])
        except OSError:
            pass


def _after_steps(final: str) -> str:
    """A worker's "After the agent: ..." line: steps it does itself once its Paradev agent is done."""
    m = re.search(r"(?im)^[*_\s]*after the agent[*_\s]*:[*_\s]*(.+)$", final or "")
    return m.group(1).strip() if m else ""


def _first_sentences(text: str, n: int = 2, limit: int = 300) -> str:
    return speakable_summary(text, limit=limit, max_sentences=n)[0]


def _dollars(x: float) -> str:
    return f"{x:.0f} dollars" if x >= 1.5 else ("a dollar" if x >= 0.75 else f"{round(x * 100)} cents")


def clean_for_speech(text: str) -> str:
    """Markdown, brackets, code and links are for the screen, not the voice."""
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"\[([^\]]*)\]\((https?://[^)]*)\)", r"\1", t)
    t = re.sub(r"https?://\S+", "a link", t)
    t = re.sub(r"[\[\]{}<>*_#|~]", "", t)
    t = re.sub(r"^\s*[-•]\s*", "", t, flags=re.M)
    return re.sub(r"\s+", " ", t).strip()


def speakable_summary(text: str, limit: int = 260, max_sentences: int = 3) -> tuple[str, bool]:
    """(what to say, whether there's more). Always ends on a whole sentence, never mid-word."""
    text = re.sub(r"(?i)\**spoken summary:?\**\s*:?\s*", "", text or "")  # a label, not something to say
    from .report import _DETAILS

    body = _DETAILS.split(text, maxsplit=1)
    more = len(body) > 1 and bool(body[1].strip())
    t = clean_for_speech(body[0])
    parts = [p for p in re.split(r"(?<=[.!?])\s+", t) if p]
    out = ""
    for p in parts[:max_sentences]:
        if out and len(out) + 1 + len(p) > limit:
            break
        out = (out + " " + p).strip()
    if len(out) > limit:  # one very long sentence: cut at a clause, finish it properly
        cut = max(out.rfind(", ", 0, limit), out.rfind("; ", 0, limit), out.rfind(" and ", 0, limit))
        out = (out[:cut] if cut > 80 else out[:limit].rsplit(" ", 1)[0]).rstrip(",;: ") + "."
    more = more or len(out) < len(t)
    return out, more


def _short_error(e: Exception) -> str:
    s = str(e) or e.__class__.__name__
    return s.splitlines()[0][:160]


def notify_mac(title: str, text: str) -> None:
    """macOS notification (best effort)."""
    def q(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    try:
        subprocess.Popen(["osascript", "-e", f"display notification {q(text[:200])} with title {q(title[:80])}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def worker_system_prompt() -> str:
    from . import profile, routing

    memory = read_text(profile.user_file("memory.md"))
    where = routing.prompt_block()
    from . import hidden, learn

    return profile.fill(WORKER_PROMPT) + f"\n\n{hidden.PROMPT}" + ("\n\nWhat Orbit remembers about the user:\n" + memory if memory.strip() else "") + \
        (f"\n\n{where}" if where else "") + (f"\n\n{learn.prompt_block()}" if learn.prompt_block() else "")




def _default_logs():
    from .config import logs_dir

    return logs_dir()
