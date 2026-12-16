"""The Python side of the Swift UI: the same objects menubar.py uses (live window, cards panel, menu), but instead
of drawing they send what to show over orbit/ui_bridge.py. Parsing stays here (tested, one place); Swift only
draws. Safe to call from any thread: nothing here touches AppKit.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import re
import threading
import time
from typing import Callable

from . import ui_bridge as bridge
from .live import LiveState

_ids = itertools.count(1)


# -- markdown -> lines Swift can draw --------------------------------------------------------------------
def _inline(text: str) -> str:
    """Inline markdown Swift's AttributedString understands; bare URLs become [site](url)."""
    from .markdown_view import URL, _site

    return URL.sub(lambda m: f"[{_site(m.group(1))}]({m.group(1)})", text)


def md_lines(md: str) -> list[dict]:
    """[{k: p|li|h|cap|kv, text, indent, mark}] from the light markdown reports use (as markdown_view.to_html)."""
    out: list[dict] = []
    nums: dict[int, int] = {}
    lines = str(md or "").replace("\r", "").split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)([-*•]|\d+[.)])\s+(.*)", line)
        if m:
            indent = 1 if len(m.group(1).expandtabs(4)) >= 2 else 0
            if m.group(2)[0].isdigit():
                nums[indent] = nums.get(indent, 0) + 1
                mark = f"{nums[indent]}."
            else:
                mark = "•"
            out.append({"k": "li", "indent": indent, "mark": mark, "text": _inline(m.group(3))})
            continue
        if not line.strip():
            nxt = next((x for x in lines[i + 1:] if x.strip()), "")
            if not re.match(r"^\s*([-*•]|\d+[.)])\s+", nxt):
                nums.clear()
            continue
        nums.clear()
        h = re.match(r"^(#{1,4})\s+(.*)", line)
        if h:
            out.append({"k": "h", "text": _inline(h.group(2))})
        elif re.match(r"^\s*([A-Z][\w ()/-]{1,30}):\s*$", line):
            out.append({"k": "cap", "text": line.strip().rstrip(":")})
        else:
            lv = re.match(r"^([A-Z][\w ()/-]{1,24}):\s+(.+)$", line.strip())
            out.append({"k": "p", "text": f"**{lv.group(1)}:** {_inline(lv.group(2))}" if lv else _inline(line.strip())})
    return out


def card_blocks(md: str) -> list[dict]:
    """A result card's body as blocks: tiles, grid, stages, md (see cards.py for the rules)."""
    from .cards import STAGE_SHADES, _minutes, blocks, is_tiles, short_date, tiles

    out = []
    for kind, data in blocks(md):
        if kind == "table":
            head, rows = data
            if not rows:
                continue
            if is_tiles(head, rows):
                out.append({"k": "tiles", "items": [{"label": a, "value": b, "sub": c} for a, b, c in tiles(head, rows)]})
            else:
                rows = [[re.sub(r"\*\*", "", short_date(c)) for c in r] + [""] * (len(head) - len(r)) for r in rows]
                out.append({"k": "grid", "head": [re.sub(r"\*\*", "", h) for h in head], "rows": rows})
        elif kind == "stages":
            out.append({"k": "stages", "items": [
                {"label": a, "value": b, "minutes": _minutes(b), "color": STAGE_SHADES[i % len(STAGE_SHADES)]}
                for i, (a, b) in enumerate(data)]})
        else:
            out.append({"k": "md", "lines": md_lines(data)})
    return out


# -- the live window -------------------------------------------------------------------------------------
def live_msg(s: LiveState, event: str = "") -> dict:
    return {"t": "live", "event": event, "mode": s.mode, "you": s.you, "stable": s.stable_words,
            "status": s.status, "effort": s.effort, "reply": s.reply, "started": s.started,
            "finished": s.finished, "seq": s.seq}


class SwiftLivePanel:
    """menubar.py's LivePanel, drawn by Swift."""

    def __init__(self, on_open: Callable[[str], None] | None = None):
        self.on_open = on_open or (lambda text: None)
        self.state = LiveState()
        self.typing = False
        self.on_send: Callable[[str], None] | None = None
        bridge.on("live_click", lambda m: self.on_open(" ".join(self.state.reply)))
        bridge.on("typed", self._typed)
        bridge.on("typing", self._typing)
        bridge.on("typing_check", _typing_check)

    def show(self, state: LiveState, event: str = "") -> None:
        self.state = state
        bridge.send(live_msg(state, event))

    def tick(self, level: float = 0.0) -> None:  # Swift animates on its own
        pass

    def start_typing(self, on_send: Callable[[str], None]) -> None:
        self.on_send, self.typing = on_send, True
        bridge.send({"t": "type_box", "on": True, "event": "type_box"})

    def stop_typing(self) -> None:
        self.typing = False
        bridge.send({"t": "type_box", "on": False})

    def _typing(self, m: dict) -> None:
        self.typing = bool(m.get("on"))
        if not self.typing and m.get("why") and m.get("why") != "sent":
            print(f"[type] stopped typing ({m.get('why')})", flush=True)

    def _typed(self, m: dict) -> None:
        self.typing = False
        text = str(m.get("text") or "").strip()
        if text and self.on_send:
            print("[type] typed in the Swift live window", flush=True)
            self.on_send(text)


def _typing_check(m: dict) -> None:
    if m.get("lost"):
        print(f"[type] the live window lost the keyboard to {m.get('front')} (the box stays; click it to type)",
              flush=True)
    else:
        print(f"[type] typing in the live window (has the keyboard: {bool(m.get('key'))}, "
              f"field focused: {bool(m.get('field'))}, front app: {m.get('front')})", flush=True)


# -- the cards panel -------------------------------------------------------------------------------------
class SwiftPanel:
    """menubar.py's Panel (confirm, tasks, result cards), drawn by Swift."""

    def __init__(self):
        self.tasks: list[dict] = []
        self.question: dict | None = None
        self._answers: dict[int, Callable[[bool], None]] = {}
        bridge.on("answer", self._answer)

    def ask(self, question: str, details: str, on_answer: Callable[[bool], None], sentence: str = "",
            event: str = "") -> None:
        qid = next(_ids)
        self._answers = {qid: on_answer}
        self.question = {"text": question}
        bridge.send({"t": "ask", "id": qid, "text": question, "details": (details or "").strip(),
                     "sentence": sentence, "event": event})

    def info(self, title: str, body: str, event: str = "") -> None:
        from .report import parse

        r = parse(body)
        names = [re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", x) for x in r.sources]
        bridge.send({"t": "info", "title": title, "headline": r.headline or title, "blocks": card_blocks(r.body),
                     "sources": names, "event": event})

    def set_tasks(self, rows: list[dict]) -> None:
        self.tasks = [r for r in rows if r.get("status") in ("starting", "running", "waiting")]  # waiting: its agent works
        bridge.send({"t": "tasks", "rows": [{"name": r["name"], "seconds": r.get("seconds", 0),
                                             "cost": r.get("cost", 0), "detail": r.get("detail") or ""}
                                            for r in self.tasks]})

    def hide(self) -> None:
        self.question, self._answers = None, {}
        bridge.send({"t": "ask_hide"})

    def _answer(self, m: dict) -> None:
        cb = self._answers.pop(int(m.get("id", 0)), None)
        self.question = None
        if cb:
            cb(bool(m.get("yes")))


# -- the menu ---------------------------------------------------------------------------------------------
def menu_tree(menu) -> list[dict]:
    """rumps menu -> [{id, title, state, enabled, children, sep}] (ids are the item paths)."""
    out = []
    for key, item in menu.items():
        if item is None or type(item).__name__ == "SeparatorMenuItem":
            out.append({"sep": True})
            continue
        node = {"id": item.title, "title": item.title, "state": int(bool(getattr(item, "state", 0))),
                "action": item.callback is not None}
        view = getattr(item, "_swift_view", None)
        if view:
            node["view"] = view
        if len(item):
            node["children"] = menu_tree(item)
        out.append(node)
    return out


def find_item(menu, path: list[str]):
    item = None
    cur = menu
    for title in path:
        item = next((v for v in cur.values() if v is not None and getattr(v, "title", None) == title), None)
        if item is None:
            return None
        cur = item
    return item


class MenuSync:
    """Sends the menu to Swift whenever it changes (checked a few times a second; costs a hash)."""

    def __init__(self, app):
        self.app = app
        self.last = ""
        bridge.on("menu_click", self._click)

    def check(self) -> None:
        tree = menu_tree(self.app.menu)
        data = json.dumps(tree, sort_keys=True)
        h = hashlib.md5(data.encode()).hexdigest()
        if h != self.last:
            self.last = h
            bridge.send({"t": "menu", "items": tree})

    def _click(self, m: dict) -> None:
        item = find_item(self.app.menu, list(m.get("path") or []))
        if item is None or item.callback is None:
            return
        self.app.ui(lambda: item.callback(item), "menu_click")


# -- mic level while it matters ---------------------------------------------------------------------------
class LevelPump:
    """While it listens (or the menu is open) send the mic level ~15x a second; otherwise nothing.
    While the menu is open also the "Mic sensitivity" meter's numbers."""

    def __init__(self, wanted: Callable[[], bool], mic: Callable[[], bool] = lambda: False):
        self.wanted, self.mic = wanted, mic
        threading.Thread(target=self._run, name="ui-level", daemon=True).start()

    def _run(self) -> None:
        from . import stt
        from .sensitivity import SENS

        while True:
            if self.wanted():
                bridge.send({"t": "level", "v": round(float(stt.LEVEL[0]), 4)})
                if self.mic():
                    bridge.send({"t": "mic", "step": SENS.step, "auto": bool(SENS.auto), "label": SENS.profile().label,
                                 "level": round(float(SENS.level), 1), "floor": round(float(SENS.floor), 1),
                                 "line": round(float(SENS.bar()), 1)})
                time.sleep(1 / 15)
            else:
                time.sleep(0.1)
