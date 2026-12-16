"""MCP tools Samantha gives to the guard and workers, and the ClaudeAgentOptions they run with."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from . import hidden, profile
from .agent_core import AGENT_DIR, Gate
from .claude_bridge import samantha_mcp_tools


def _text(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}]}


def task_tools(manager) -> list:
    from claude_agent_sdk import tool

    @tool("start_task", "Start a background worker (its own Claude Code session with all tools) for anything that "
          "takes longer than ~10 seconds or several steps: coding, research, writing, fixing, reviewing. "
          "name: 2-4 spoken-friendly words. instructions: complete and self-contained (the worker can't see "
          "this conversation). kind: 'coding' for writing or changing code in a repo (stronger, pricier model), "
          "otherwise 'general'. project: the work area (see <routing>) for anything about that company (code, "
          "Sentry, Stripe, tickets, mail): the worker only gets that company's accounts. personal or empty otherwise.",
          {"type": "object", "properties": {"name": {"type": "string"}, "instructions": {"type": "string"},
                                            "kind": {"type": "string", "enum": ["general", "coding"]},
                                            "project": {"type": "string", "enum": list(profile.project_names()) + [""]}},
           "required": ["name", "instructions"]})
    async def start_task(args):
        return _text(manager.start(args.get("name", "task"), args.get("instructions", ""),
                                   args.get("kind", "general"), args.get("project", "")))

    @tool("rename_task", "Rename a background task (e.g. when its subject was misheard and corrected).",
          {"type": "object", "properties": {"name": {"type": "string"}, "new_name": {"type": "string"}},
           "required": ["name", "new_name"]})
    async def rename_task(args):
        return _text(manager.rename(args.get("name", ""), args.get("new_name", "")))

    @tool("list_tasks", "List Samantha's background tasks with their status and latest progress.",
          {"type": "object", "properties": {}})
    async def list_tasks(args):
        return _text(manager.list())

    @tool("task_status", "Status, latest progress and the full final report of one background task. Use it to "
          "answer questions about a finished task's result yourself instead of messaging the task.",
          {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]})
    async def task_status(args):
        return _text(manager.status(args.get("name", "")))

    @tool("message_task", "Give a background task more instructions (or continue a finished one).",
          {"type": "object", "properties": {"name": {"type": "string"}, "text": {"type": "string"}},
           "required": ["name", "text"]})
    async def message_task(args):
        return _text(manager.message(args.get("name", ""), args.get("text", "")))

    @tool("cancel_task", "Stop a running background task.",
          {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]})
    async def cancel_task(args):
        return _text(manager.cancel(args.get("name", "")))

    return [start_task, rename_task, list_tasks, task_status, message_task, cancel_task]


def context_tools(snapshot: Callable[[], str]) -> list:
    from claude_agent_sdk import tool

    from . import context

    @tool("mac_context", "What's on the Mac right now: time, frontmost app, browser page, clipboard, music.",
          {"type": "object", "properties": {}})
    async def mac_context(args):
        return _text(snapshot())

    @tool("screenshot", "Take a screenshot of the user's screen; returns a PNG path to Read and look at.",
          {"type": "object", "properties": {}})
    async def screenshot(args):
        try:
            return _text(f"Screenshot saved to {context.screenshot()}. Read that file to see the screen.")
        except RuntimeError as e:
            return _text(f"Error: {e}")

    @tool("remember", "Save a fact about the user for future conversations ('remember that ...').",
          {"type": "object", "properties": {"fact": {"type": "string"}}, "required": ["fact"]})
    async def remember(args):
        return _text(context.remember(args.get("fact", "")))

    @tool("forget_learned", "Forget something Samantha picked up about the user on her own ('forget that I ...', "
          "'that's wrong, I don't ...'). what: the fact in a few words.",
          {"type": "object", "properties": {"what": {"type": "string"}}, "required": ["what"]})
    async def forget_learned(args):
        from . import learn

        return _text(learn.forget(args.get("what", "")))

    @tool("add_rule", "Add a standing rule for Samantha ('add a rule: ...'). The user is asked to confirm.",
          {"type": "object", "properties": {"rule": {"type": "string"}}, "required": ["rule"]})
    async def add_rule(args):
        return _text(context.add_rule(args.get("rule", "")))

    @tool("add_word", "Teach Samantha a word (name, company, product) and, if known, how speech recognition "
          "misheard it, e.g. term 'Kubernetes', heard_as 'Cooper Netties'. Use it whenever the user corrects a word.",
          {"type": "object", "properties": {"term": {"type": "string"}, "heard_as": {"type": "string"}},
           "required": ["term"]})
    async def add_word(args):
        from . import vocabulary

        return _text(vocabulary.add(args.get("term", ""), args.get("heard_as", "")))

    @tool("learn", "Remember a correction about HOW to do things, as one short rule, when the user corrects you or "
          "says 'always do X when I say Y': e.g. 'wrong profile, Linear is in my work Chrome' -> 'Linear opens "
          "in the work Chrome profile'; 'that's the other company' -> 'The checkout page belongs to <company>'. Then say in "
          "one line what you learned and redo the task the right way. Facts about the user go to remember instead.",
          {"type": "object", "properties": {"rule": {"type": "string"}}, "required": ["rule"]})
    async def learn(args):
        from . import routing

        return _text(routing.learn(args.get("rule", "")))

    @tool("learning_report", "How Samantha is doing and what she learned on her own lately ('how are you "
          "improving?', 'what have you learned?'): requests that went fine vs. were corrected, new lessons, skills. "
          "show: true also opens the full review page on screen.",
          {"type": "object", "properties": {"days": {"type": "integer"}, "show": {"type": "boolean"}}})
    async def learning_report(args):
        from . import lessons

        text = lessons.report(int(args.get("days") or 7))
        if args.get("show"):
            import subprocess

            subprocess.run(["open", "-e", str(lessons.write_review())], check=False)
        return _text(text)

    @tool("undo_learning", "Take back the newest thing Samantha learned on her own (a lesson, a fact about the "
          "user, a rule or a skill): 'undo that', 'forget the last thing you learned', 'that lesson is wrong'.",
          {"type": "object", "properties": {}})
    async def undo_learning(args):
        from . import lessons

        return _text(lessons.undo_last())

    @tool("tidy_learning", "Tidy what Samantha learned: merge overlapping lessons and put away stale ones "
          "('tidy up what you've learned'). Takes up to a minute.", {"type": "object", "properties": {}})
    async def tidy_learning(args):
        from . import lessons

        return _text(await asyncio.get_running_loop().run_in_executor(None, lessons.tidy))

    @tool("permissions", "The user's standing permissions: kinds of steps they said yes to once, which you now do "
          "without asking. action 'list' ('what can you do without asking?') or 'revoke' with what ('ask me again "
          "before running git', 'stop editing notes without asking'). Sending, deleting and paying always ask.",
          {"type": "object", "properties": {"action": {"type": "string", "enum": ["list", "revoke"]},
                                            "what": {"type": "string"}}, "required": ["action"]})
    async def permissions(args):
        from . import grants

        if args.get("action") == "revoke":
            return _text(grants.revoke(args.get("what", "")))
        return _text(grants.describe())

    @tool("remote_workers", "Coding agents on the user's other machines (the dev VM, where most of their Claude "
          "Code and Paradev workers run). Read-only. action 'overview': every workspace there with its agent's state "
          "now, and Claude sessions active in the last `hours` (default 24) with the last thing each said. action "
          "'read' with what (ticket id like PT-3592, branch or name): that worker's last messages, its branch and "
          "what isn't pushed. Use for 'how did the workers do overnight', 'what is the grading worker doing'.",
          {"type": "object", "properties": {"action": {"type": "string", "enum": ["overview", "read"]},
                                            "what": {"type": "string"}, "hours": {"type": "number"}},
           "required": ["action"]})
    async def remote_workers(args):
        from . import remote_workers as rw

        loop = asyncio.get_running_loop()
        if args.get("action") == "read":
            return _text(await loop.run_in_executor(None, rw.read, args.get("what", "")))
        return _text(await loop.run_in_executor(None, rw.overview, float(args.get("hours") or 24)))

    @tool("message_remote_session", "Send a message or instruction to a Claude Code session on the user's dev VM "
          "(find it with remote_workers first). session: its ticket id, branch or name; message: the exact text. "
          "The host reads it back and sends only after the user's yes. An idle session is resumed for one turn "
          "(it can't push or merge from it); one open in a Paradev terminal gets it typed in.",
          {"type": "object", "properties": {"session": {"type": "string"}, "message": {"type": "string"}},
           "required": ["session", "message"]})
    async def message_remote_session(args):
        from . import remote_workers as rw

        return _text(await asyncio.get_running_loop().run_in_executor(
            None, rw.send, args.get("session", ""), args.get("message", "")))

    @tool("transit", "Public transport (Ruter, Vy, all of Norway) from Entur's journey planner, realtime. action "
          "'departures' with stop ('next metro from Majorstuen'), or 'trip' with origin, destination and optional "
          "when ('HH:MM') and arrive_by. Tickets are bought in the Ruter app, not here.",
          {"type": "object", "properties": {"action": {"type": "string", "enum": ["departures", "trip"]},
                                            "stop": {"type": "string"}, "origin": {"type": "string"},
                                            "destination": {"type": "string"}, "when": {"type": "string"},
                                            "arrive_by": {"type": "boolean"}}, "required": ["action"]})
    async def transit(args):
        from . import transit as tr

        loop = asyncio.get_running_loop()
        if args.get("action") == "departures":
            return _text(await loop.run_in_executor(None, tr.departures, args.get("stop", "")))
        return _text(await loop.run_in_executor(None, lambda: tr.trip(
            args.get("origin", ""), args.get("destination", ""), args.get("when", ""), bool(args.get("arrive_by")))))

    @tool("fiken", "Read-only look at the company's bookkeeping in Fiken (only for the company it is connected "
          "to). what: 'unpaid' (customer invoices not paid, overdue marked), 'bills' (supplier bills not paid), "
          "'invoices' (latest customer invoices), 'company'. Optional search (customer name, invoice number).",
          {"type": "object", "properties": {"what": {"type": "string", "enum": ["unpaid", "bills", "invoices", "company"]},
                                            "search": {"type": "string"}}})
    async def fiken(args):
        from . import business

        return _text(await asyncio.get_running_loop().run_in_executor(
            None, business.fiken, args.get("what", "unpaid"), args.get("search", "")))

    @tool("bring", "Where a parcel is (Bring/Posten), read-only, using the company's Mybring key: query is a "
          "tracking number, package number or order reference.",
          {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
    async def bring(args):
        from . import business

        return _text(await asyncio.get_running_loop().run_in_executor(None, business.bring, args.get("query", "")))

    @tool("archive_merged_worktree", "Clean up a finished Paradev worktree: archives it only if its pull request "
          "is merged, nothing is uncommitted or unmerged, and the change is live (deployed, or checks green where "
          "the repo has no deployments). Otherwise it keeps it and says why. workspace: the Paradev workspace id; "
          "host: 'vm' for the dev VM (default) or 'local'. The user allowed this without asking.",
          {"type": "object", "properties": {"workspace": {"type": "string"}, "host": {"type": "string"}},
           "required": ["workspace"]})
    async def archive_merged_worktree(args):
        from . import remote_workers as rw, worktree_cleanup as wc

        def run():
            if args.get("host") == "local":
                return wc.archive_if_done(args["workspace"])
            hs = rw.hosts()
            if not hs:
                return "I can't see the VM, nothing archived."
            return wc.archive_if_done(args["workspace"], hs[0]["id"], hs[0]["name"])

        return _text(await asyncio.get_running_loop().run_in_executor(None, run))

    return [mac_context, screenshot, remember, forget_learned, add_rule, add_word, learn, learning_report,
            undo_learning, tidy_learning, permissions, remote_workers, message_remote_session,
            transit, fiken, bring, archive_merged_worktree]


def agent_env(cfg: dict) -> dict[str, str]:
    """Env for Samantha's Claude. Launched from Samantha.app, PATH is the bare launchd one, which has no `paradev`
    (it lives in ~/.superset/bin): without it the coding skill fell back to a Paradev workspace with no agent in it."""
    env = {k: str(v) for k, v in (cfg.get("env") or {}).items()}
    base = env.get("PATH") or os.environ.get("PATH") or "/usr/bin:/bin:/usr/sbin:/sbin"
    extra = [str(Path.home() / d) for d in (".superset/bin", ".local/bin")] + ["/opt/homebrew/bin", "/usr/local/bin"]
    parts = base.split(":")
    env["PATH"] = ":".join([d for d in extra if d not in parts and Path(d).is_dir()] + parts)
    return env


def build_options(cfg: dict, gate: Gate, system_prompt: str, tools: list, model: str | None,
                  partial: bool, resume: str | None = None, max_turns: int | None = None,
                  setting_sources: list[str] | None = None, exclude: list[str] | None = None,
                  extra_servers: dict | None = None, agents: dict | None = None) -> Any:
    from claude_agent_sdk import ClaudeAgentOptions, HookMatcher, create_sdk_mcp_server

    AGENT_DIR.mkdir(parents=True, exist_ok=True)
    # Whole MCP servers Samantha doesn't need (each one costs tokens and start-up time).
    disallowed = [f"mcp__{s}" for s in cfg.get("mcp_exclude", []) + list(exclude or [])]
    return ClaudeAgentOptions(
        cwd=str(AGENT_DIR),
        # "user": the user's MCP servers, plugins and hooks; "project": Samantha's own CLAUDE.md, skills, .mcp.json
        setting_sources=setting_sources or ["user", "project"],
        system_prompt={"type": "preset", "preset": "claude_code", "append": system_prompt},
        model=model or None,
        max_turns=max_turns,
        permission_mode="default",
        mcp_servers={"samantha": create_sdk_mcp_server("samantha", "2.0", tools), **(extra_servers or {})},
        disallowed_tools=disallowed,
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[gate.hook])],
               "PostToolUse": [HookMatcher(matcher=None, hooks=[hidden.post_tool_hook])]},  # secrets -> [SECRET_n]
        can_use_tool=gate.can_use_tool,
        include_partial_messages=partial,
        add_dirs=[str(p) for p in cfg.get("add_dirs", [])],
        resume=resume,
        env=agent_env(cfg),
        # A screenshot read back as an image is ~0.5 MB of base64 in one message; the default 1 MB cap crashed a turn.
        max_buffer_size=32 * 1024 * 1024,
        agents=agents or None,
    )


HANDS_PROMPT = """
You are Samantha's hands: you operate Mac apps for her through the mcp__samantha__ui_ tools, fast and exactly.
- Start with ui_open (if the app isn't in front) and one ui_look. Then do as many known steps as you can in one
  ui_do call, targeting controls by label. ui_do, ui_click, ui_key and ui_menu return the window afterwards
  ("Window now:"): read that instead of calling ui_look again.
- Fill fields by name with ui_fill / ui_do fill (To, Subject, Message body, or a label). Never press Tab between
  fields. Never type passwords or sign in.
- Send, Delete, Pay, Submit and the like: only if your instructions say to; press it on its own (ui_click or
  ui_key), the user is asked. ui_do stops before them by itself. If a tool says "Stopped", stop.
- A screenshot + ui_click_xy only when the controls list has nothing usable.
- Drawing (a signature, a sketch): ui_draw with strokes as fractions of the drawing area (id from ui_look, or a
  rect from a screenshot), then a screenshot to check it. The signature skill has the Preview steps.
- Finish with one or two plain sentences: what you did and what's on screen now, or exactly what blocked you.
""".strip()

HANDS_TOOLS = ["mcp__samantha__ui_open", "mcp__samantha__ui_look", "mcp__samantha__ui_do", "mcp__samantha__ui_fill",
               "mcp__samantha__ui_click", "mcp__samantha__ui_set", "mcp__samantha__ui_focus", "mcp__samantha__ui_type",
               "mcp__samantha__ui_key", "mcp__samantha__ui_menu", "mcp__samantha__ui_scroll",
               "mcp__samantha__ui_click_xy", "mcp__samantha__ui_draw", "mcp__samantha__ui_guide",
               "mcp__samantha__screenshot", "Read"]


def hands_agents(cfg: dict) -> dict:
    """The "mac-hands" subagent: the clicking steps on a fast model (Claude Code's own model choice, so it runs on
    the user's Claude Code login like everything else). agent.ui_model in config.yaml; "" turns it off."""
    model = cfg.get("ui_model", "haiku")
    if not model:
        return {}
    from claude_agent_sdk import AgentDefinition

    return {"mac-hands": AgentDefinition(
        description="Operates a Mac app's window step by step (forms, settings, several screens) with the ui_ tools.",
        prompt=HANDS_PROMPT, tools=HANDS_TOOLS, model=model, maxTurns=int(cfg.get("ui_max_turns", 25)))}


def ui_tools(who: str = "", wait_s: float | None = None) -> list:
    """Use any Mac app: read its window (Accessibility), click, fill in, type, keys, menus, scroll (samantha.uiax).

    Steps that send input hold the screen (samantha.acting): one worker at a time on the mouse and keyboard. who
    names the worker ("Task <name>", "" for the guard); wait_s is how long it waits for another worker, in its
    own thread (default: long for a task, short for the guard, who must stay free to talk)."""
    import asyncio

    from claude_agent_sdk import tool

    from . import acting, uiax

    wait = wait_s if wait_s is not None else (acting.WORKER_WAIT_S if who else acting.QUICK_WAIT_S)

    def locked(fn, *a, **k) -> str:
        waited_for: list[str] = []
        with acting.acting(who, wait, on_wait=waited_for.append, abort=uiax._check_abort) as waited:
            res = guided(fn, *a, **k)
        if waited_for:
            res = f"(Waited {waited:.0f} s: another task was using the screen.)\n" + res
        return res

    def guided(fn, *a, **k) -> str:
        """The guard's steps for a "how do I..." request only show (uiax refuses acting ones); tasks are untouched."""
        with uiax.guide_request(not who and uiax.REQUEST_GUIDE[0]):
            return fn(*a, **k)

    async def run(fn, *a, act: bool = False, **k) -> dict:
        if fn in (uiax.type_text, uiax.set_value, uiax.fill, uiax.run_steps):
            no = hidden.refuse_typing(json.dumps(a, default=str))
            if no:
                return _text(no)
        try:
            res = await asyncio.to_thread(locked, fn, *a, **k) if act else await asyncio.to_thread(guided, fn, *a, **k)
            note = uiax.take_notes()  # an app that had to come forward: she says so out loud
            return _text(res + (f"\n\nNote: {note}" if note else ""))
        except acting.Busy as e:
            return _text(str(e))
        except uiax.GuideOnly as e:
            return _text(str(e))
        except uiax.Stopped as e:
            uiax.take_notes()
            return _text(str(e))
        except Exception as e:  # noqa: BLE001
            try:
                from . import companion

                companion.set_state("error", "That step didn't work")
            except Exception:
                pass
            return _text(f"Error: {e}")

    obj = lambda props, req=(): {"type": "object", "properties": props, "required": list(req)}
    S, I = {"type": "string"}, {"type": "integer"}

    @tool("ui_open", "Open (or bring to front) a Mac app by name, e.g. 'Microsoft Outlook', 'TextEdit', 'Slack', "
          "'Google Chrome'. window: part of a window title, or for a browser a tab's title or address ('Gmail', "
          "'mail.google.com'), to bring that window or tab to the front first.",
          obj({"app": S, "window": S}, ["app"]))
    async def ui_open(a):
        return await run(uiax.open_app, a.get("app", ""), a.get("window") or "")

    @tool("ui_look", "List the controls in an app's front window with ids (buttons, fields with their values, rows, "
          "links) plus some visible text. app: name (default: the frontmost app). query: only controls whose label "
          "or value contains it. Look again after anything that changes the window: ids are only valid until then.",
          obj({"app": S, "query": S}))
    async def ui_look(a):
        return await run(uiax.look, a.get("app") or None, a.get("query") or "")

    async def then_look(app_name, fn, *args) -> dict:
        """Do an action, then (once the app has settled) show its window if it changed: no extra ui_look turn."""
        def go():
            since = uiax.window_version(app_name)
            res = fn(*args)
            if uiax.FAILED.search(res.splitlines()[0] if res else ""):
                return res
            w = uiax.after(app_name, since)
            return res + ("\n\nWindow now:\n" + w if w else "\n(the window didn't change)" if since is not None else "")
        return await run(go, act=True)

    @tool("ui_do", "Do several UI steps in one call (much faster than one call per step), then see the window once. "
          "steps: list of {do: open|look|click|fill|set|focus|type|key|menu|scroll|draw|wait, ...}: open {app, "
          "window?}, click {id or label, double?}, fill {field, text}, set {id or label, text}, focus {id or label}, "
          "type {text}, key {keys}, menu {path}, scroll {direction, amount?}, draw {strokes, id or label or rect?} "
          "(like ui_draw), wait {seconds?} (default: until the app "
          "settles). label finds the control by its name, so steps after a window change need no new look. "
          "app: the app the steps are in. Stops at the first step that fails, and before any step that sends, "
          "deletes, pays or submits: then call that one step on its own (ui_click/ui_key) and the user is asked.",
          {"type": "object", "properties": {"app": S, "steps": {
              "type": "array", "description": 'e.g. [{"do": "menu", "path": "File > New"}, {"do": "click", "label": '
              '"OK"}]; text steps like "click OK", "key cmd+n", "type hi", "fill Subject: Lunch" work too',
              "items": {"type": ["object", "string"]}}}, "required": ["steps"]})
    async def ui_do(a):
        return await run(uiax.run_steps, a.get("app") or None, a.get("steps") or [], act=True)

    @tool("ui_click", "Click/press a control by its id from ui_look (double: true to double-click). Send, Delete, "
          "Pay, Submit and the like ask the user first. The result shows the window afterwards if it changed.",
          obj({"id": I, "double": {"type": "boolean"}}, ["id"]))
    async def ui_click(a):
        try:
            app_name = uiax._item(a.get("id")).app
        except ValueError:
            app_name = None
        return await then_look(app_name, uiax.click, a.get("id"), bool(a.get("double")))

    @tool("ui_fill", "Best way to fill a form or email: fill the field with this name ('To', 'Subject', 'Message "
          "body', 'Cc', or a label from ui_look) with text. Finds it by name, checks the cursor is in it, types, and "
          "reads it back (addresses become recipients one by one). Use it instead of Tab between fields.",
          obj({"field": S, "text": S, "app": S}, ["field", "text"]))
    async def ui_fill(a):
        return await run(uiax.fill, a.get("app") or None, a.get("field") or a.get("name") or "",
                         a.get("text") if a.get("text") is not None else a.get("value", ""), act=True)

    @tool("ui_set", "Put text into a field by its id (replaces what's there; never password fields).",
          obj({"id": I, "text": S}, ["id", "text"]))
    async def ui_set(a):
        return await run(uiax.set_value, a.get("id"), a.get("text") if a.get("text") is not None else a.get("value", ""),
                         act=True)

    @tool("ui_focus", "Put the cursor in a control by its id (e.g. a message body before ui_type).",
          obj({"id": I}, ["id"]))
    async def ui_focus(a):
        return await run(uiax.focus, a.get("id"), act=True)

    @tool("ui_type", "Type text where the cursor is (app: bring that app to front first). New lines become "
          "Shift+Return so chat apps don't send.", obj({"text": S, "app": S}, ["text"]))
    async def ui_type(a):
        return await run(uiax.type_text, a.get("text", ""), a.get("app") or None, act=True)

    @tool("ui_key", "Press a key or shortcut: 'cmd+n', 'tab', 'escape', 'return', 'cmd+shift+4' (app: bring it to "
          "front first). Keys that send (Cmd+Return, Return in chat apps) ask the user first.",
          obj({"keys": S, "app": S}, ["keys"]))
    async def ui_key(a):
        return await then_look(a.get("app") or None, uiax.type_keys, a.get("keys") or a.get("key") or "",
                               a.get("app") or None)

    @tool("ui_menu", "Choose a menu-bar item: path like 'File > New Message' or 'View > Show Sidebar'.",
          obj({"path": S, "app": S}, ["path"]))
    async def ui_menu(a):
        return await then_look(a.get("app") or None, uiax.menu, a.get("path", ""), a.get("app") or None)

    @tool("ui_scroll", "Scroll the front window (or over control id): direction up/down/left/right, amount lines.",
          obj({"direction": S, "amount": I, "id": I}))
    async def ui_scroll(a):
        return await run(uiax.scroll, a.get("direction", "down"), int(a.get("amount") or 5), a.get("id"), act=True)

    @tool("ui_click_xy", "Last resort when ui_look shows nothing useful: click at screen point x,y (points, from a "
          "screenshot: its pixels are screen points).",
          obj({"x": {"type": "number"}, "y": {"type": "number"}, "double": {"type": "boolean"}}, ["x", "y"]))
    async def ui_click_xy(a):
        return await run(uiax.click_xy, a.get("x"), a.get("y"), bool(a.get("double")), act=True)

    @tool("ui_draw", "Draw with the mouse, like a hand on a trackpad (a signature in Preview, a sketch): for each "
          "stroke, press at its first point, drag smoothly through the rest (a curve through them), release. "
          "strokes: [[[x, y], [x, y], ...], ...]. Points are screen points (from a screenshot), or with id (a "
          "control from ui_look, e.g. the drawing area) or rect [x, y, width, height] they are fractions 0-1 of "
          "it, 0,0 top left. Give enough points per stroke for the shape (curves: a point every few percent). "
          "speed: 1 normal, 0.5 slower, 2 faster. Brings the app forward (it needs the real mouse). Check the "
          "result with a screenshot.",
          {"type": "object", "properties": {
              "app": S, "id": I, "rect": {"type": "array", "items": {"type": "number"}},
              "speed": {"type": "number"},
              "strokes": {"type": "array", "items": {"type": "array", "items": {
                  "type": "array", "items": {"type": "number"}}}}}, "required": ["strokes"]})
    async def ui_draw(a):
        app_name = a.get("app") or None
        if a.get("id") is not None:
            try:
                app_name = uiax._item(a.get("id")).app
            except ValueError:
                pass
        return await then_look(app_name, uiax.draw, app_name, a.get("strokes"), a.get("id"), a.get("rect"),
                               float(a.get("speed") or 1.0))

    @tool("ui_guide", "Guide mode: show the user where something is instead of doing it ('how do I...', 'where "
          "is...', 'show me where...', 'guide me'). Draws on screen over the app: shapes is a list of lines like "
          "'box #3 \"Wi-Fi\"', 'circle #5', 'arrow #7 \"Click here\"', 'step 1 #4 \"Open Settings\"', 'label #3 "
          "\"text\"', 'card \"Turn it on under Bluetooth.\"', 'clear'. #N is a control id from ui_look (first "
          "choice); objects {shape, id | control (a control's name) | x, y (screen points from a screenshot, only "
          "when ui_look has nothing), text, n, keep} work too. Numbered steps for a path through several screens. "
          "Add keep to leave it until cleared; else it fades after a few seconds. Say the answer out loud too.",
          {"type": "object", "properties": {"app": S, "shapes": {"type": "array", "items": {
              "type": ["object", "string"]}}, "add": {"type": "boolean"}}, "required": ["shapes"]})
    async def ui_guide(a):
        from . import guide

        return await run(guide.draw, a.get("shapes") or [], a.get("app") or None, not a.get("add"))

    @tool("ui_mode", "How you work in apps. background (default): apps stay behind, the mouse doesn't move, the "
          "user keeps working. watch: apps come to the front and a marker shows each click so the user can follow. "
          "guide: you only show where things are (ui_guide) and every click, typing, key, menu and scroll is "
          "refused. Switch when the user says so ('show me', 'let me watch' -> watch; 'do it in the background' -> "
          "background; 'guide me from now on', 'only point' -> guide). No mode: say which is on.",
          obj({"mode": S}))
    async def ui_mode(a):
        m = (a.get("mode") or "").strip()
        if not m:
            return _text(f"{uiax.mode().title()} mode is on.")
        res = uiax.set_mode(m)
        if not res.startswith("Unknown"):
            try:
                from . import config as config_mod

                config_mod.save_value("agent", "ui_mode", uiax.mode())
            except Exception:
                pass
        return _text(res)

    return [ui_open, ui_look, ui_do, ui_fill, ui_click, ui_set, ui_focus, ui_type, ui_key, ui_menu, ui_scroll,
            ui_click_xy, ui_draw, ui_guide, ui_mode] + layout_tools()


def layout_tools() -> list:
    """Tidy the screen: list windows, tile them without overlap, place one, put them back; reorder browser tabs;
    the camera hand mode (samantha.windows, samantha.tabs, samantha.hands)."""
    import asyncio

    from claude_agent_sdk import tool

    from . import tabs, windows

    async def run(fn, *a, **k) -> dict:
        try:
            return _text(await asyncio.to_thread(fn, *a, **k))
        except Exception as e:  # noqa: BLE001
            return _text(f"Error: {e}")

    S = {"type": "string"}
    strs = {"type": "array", "items": {"type": ["string", "integer"]}}

    @tool("ui_windows", "List the app windows on screen now (front to back, numbered), each one's app, title, "
          "size, place and screen, the screens' usable sizes, and whether any overlap. Use before arranging when "
          "you need to know what's open.", {"type": "object", "properties": {}})
    async def ui_windows(a):
        return await run(windows.describe)

    @tool("ui_arrange", "Tidy windows so they don't overlap and look neat. layout: auto (1 full, 2 side by side, "
          "3 one big + two stacked, 4+ grid), columns (side by side), rows, grid, main (the first big on the "
          "left, the rest stacked on the right; ratio = its width share, default 0.6), full, center, cascade. "
          "windows: what to arrange, in order left to right / top to bottom: numbers from ui_windows, app names "
          "('Chrome', 'Slack') or title words; the same app twice = two of its windows; 'all Chrome' = every "
          "Chrome window. Empty = every window on that screen. screen: main, other, external, a number or name. "
          "others: leave (default) | hide (hide every other app: 'only these on screen', 'clean up the rest') | "
          "minimize. gap: points between windows (default 10). ui_restore puts them back.",
          {"type": "object", "properties": {"layout": S, "windows": strs, "screen": S, "others": S,
                                            "ratio": {"type": "number"}, "gap": {"type": "number"}}})
    async def ui_arrange(a):
        w = a.get("windows")
        if isinstance(w, str):
            w = [p.strip() for p in re.split(r",| and ", w) if p.strip()]
        return await run(windows.arrange, a.get("layout") or "auto", w or None, a.get("screen") or None,
                         float(a.get("gap") if a.get("gap") is not None else windows.GAP),
                         float(a.get("ratio") or 0.6), a.get("others") or "leave")

    @tool("ui_place", "Put one window somewhere: where = left half, right half, left third, right two thirds, "
          "middle third, top half, bottom half, top left (a quarter), center, full; or [x, y, w, h] fractions of "
          "the screen. window: a number from ui_windows, an app name or title words (default: the front window). "
          "screen: other / external / main / a number to move it to that display (no where = the same place "
          "there).", {"type": "object", "properties": {
              "window": {"type": ["string", "integer"]}, "where": {"type": ["string", "array"]}, "screen": S}})
    async def ui_place(a):
        return await run(windows.place, a.get("window"), a.get("where"), a.get("screen") or None)

    @tool("ui_restore", "Put the windows of the last ui_arrange / ui_place back where they were ('undo that', "
          "'put them back').", {"type": "object", "properties": {}})
    async def ui_restore(a):
        return await run(windows.restore)

    @tool("ui_tabs", "Browser tabs in Chrome (also Brave, Edge): reorder them, never closes any. action: list "
          "(the tabs per window, numbered) | sort (by: site (default; same site together, first tab stays first), "
          "title, url, site_az) | move (tab: number or title/site words; to: a position, first, last, 'after "
          "<tab>', 'before <tab>', 'new window') | order (tabs: the tabs to put first, in that "
          "order). window: 1 = front (default), a number, or a word from one of its tabs. app: default Google "
          "Chrome.", {"type": "object", "properties": {
              "action": {"type": "string", "enum": ["list", "sort", "move", "order"]}, "app": S,
              "window": {"type": ["string", "integer"]}, "tab": {"type": ["string", "integer"]},
              "to": {"type": ["string", "integer"]}, "by": S, "tabs": strs}, "required": ["action"]})
    async def ui_tabs(a):
        act = a.get("action") or "list"
        app, win = a.get("app") or None, a.get("window")
        if act == "sort":
            return await run(tabs.sort, app, win, a.get("by") or "site")
        if act == "move":
            return await run(tabs.move, app, a.get("tab"), a.get("to"), win)
        if act == "order":
            return await run(tabs.order, app, win, a.get("tabs") or [])
        return await run(tabs.describe, app, win)

    @tool("ui_hand", "Hand mode: the user's hand in front of the camera works as a mouse (open hand = "
          "move the pointer only, close = press the button, move closed = drag, open = let go; a quick close and "
          "open is a click). on: true to turn it on ('let me use my hand as a mouse', 'move windows with my "
          "hand', 'hand mode'), false to turn it off; leave out to say whether it's on. The camera "
          "is only on while this is, and turns itself off after a few minutes without a hand.",
          {"type": "object", "properties": {"on": {"type": "boolean"}}})
    async def ui_hand(a):
        from . import hands
        from .tasks import notify_mac

        on = a.get("on")
        return await run(hands.toggle, None if on is None else bool(on), lambda s: notify_mac("Samantha", s))

    return [ui_windows, ui_arrange, ui_place, ui_restore, ui_tabs, ui_hand]


class _ToolHost:
    """samantha_mcp_tools wants a bridge-like object; it only needs nothing from it now."""


def samantha_tools() -> list:
    return samantha_mcp_tools(_ToolHost())


def _timezone() -> str:
    """The Mac's time zone name ("Europe/Oslo"), from /etc/localtime."""
    import os

    try:
        return os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1]
    except (IndexError, OSError):
        return "UTC"


def load_worker_servers(path) -> dict:
    """Extra stdio MCP servers for background tasks (integrations/worker-mcp.json). Keys starting with _ are comments."""
    import json
    from pathlib import Path

    if not path:
        return {}
    p = Path(path).expanduser()
    if not p.is_absolute():
        own = profile.user_file(p.name)  # the owner's copy (it names their folders) wins over the repo's template
        p = own if own.exists() else profile.TEMPLATES / "integrations" / p.name
    if not p.exists():
        return {}
    text = p.read_text().replace("{home}", str(Path.home())).replace("{timezone}", _timezone())
    data = json.loads(text)
    return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, dict)}
