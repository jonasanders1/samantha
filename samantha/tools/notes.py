"""Notes: create, read, change, rename and move notes via AppleScript (deleting is not offered here)."""

from __future__ import annotations

import html
import re

from . import macos
from .macos import applescript_str
from .registry import tool


@tool(
    "Create a new note in the Notes app. Example: 'make a note called groceries: milk and eggs'.",
    {
        "title": {"type": "string", "description": "Short title of the note"},
        "body": {"type": "string", "description": "Text of the note"},
    },
    required=["title"],
)
def create_note(title: str, body: str = "") -> str:
    # Notes stores the body as HTML; the first line becomes the title.
    content = f"<h1>{html.escape(title)}</h1>" + (to_notes_html(body) if body else "")
    macos.osascript(
        f'tell application "Notes" to make new note at folder 1 of default account '
        f"with properties {{body:{applescript_str(content)}}}"
    )
    return f"Created a note called {title}."


def _inline(text: str) -> str:
    t = html.escape(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', t)
    return re.sub(r"(?<![\"'>])(https?://[^\s<]+)", r'<a href="\1">\1</a>', t)


def to_notes_html(text: str) -> str:
    """Light Markdown (headings, - bullets, 1. lists, **bold**, links) to the HTML Notes stores."""
    out, lst = [], None
    for line in str(text).splitlines():
        m = re.match(r"^\s*([-*•]|\d+[.)])\s+(.*)", line)
        kind = ("ol" if m.group(1)[0].isdigit() else "ul") if m else None
        if lst and kind != lst:
            out.append(f"</{lst}>")
            lst = None
        if m:
            if not lst:
                out.append(f"<{kind}>")
                lst = kind
            out.append(f"<li>{_inline(m.group(2))}</li>")
            continue
        h = re.match(r"^(#{1,3})\s+(.*)", line)
        if h:
            out.append(f"<h{len(h.group(1)) + 1}>{_inline(h.group(2))}</h{len(h.group(1)) + 1}>")
        else:
            out.append(f"<div>{_inline(line) or '<br>'}</div>")
    if lst:
        out.append(f"</{lst}>")
    return "".join(out)


def _find(title: str) -> str:
    return f'(notes whose name contains {applescript_str(title.strip())})'


@tool(
    "Read the text of a note in the Notes app, by (part of) its title. Example: 'what\'s on my wishlist note'.",
    {"title": {"type": "string", "description": "Title or part of it"}},
    required=["title"],
)
def read_note(title: str) -> str:
    out = macos.osascript(
        'tell application "Notes"\n'
        f'  set hits to {_find(title)}\n'
        '  if (count of hits) is 0 then return "none"\n'
        '  return (name of item 1 of hits) & linefeed & (plaintext of item 1 of hits)\n'
        'end tell', timeout=20)
    if out.strip() == "none":
        raise macos.ActionError(f"I couldn't find a note called {title}")
    return out.strip()[:6000]


@tool(
    "Change an existing note in the Notes app: append text (default), replace its text, rename it, or move it "
    "to another folder. Text may use light Markdown (# headings, - bullets, **bold**, links). "
    "Example: 'add climbing shoes to my Christmas wishlist note'.",
    {
        "title": {"type": "string", "description": "Title or part of it of the note to change"},
        "action": {"type": "string", "enum": ["append", "replace", "rename", "move"]},
        "text": {"type": "string", "description": "Text to append, or the new text for replace"},
        "new_title": {"type": "string", "description": "For rename"},
        "folder": {"type": "string", "description": "For move: the folder name"},
    },
    required=["title"],
)
def edit_note(title: str, action: str = "append", text: str = "", new_title: str = "", folder: str = "") -> str:
    find = _find(title)
    if action == "rename":
        if not new_title:
            raise macos.ActionError("What should the new name be?")
        # The name is the note's first line: swap it in the HTML body.
        body = f'"<h1>" & {applescript_str(html.escape(new_title))} & "</h1>"'
        script = (f'set n to item 1 of hits\nset b to body of n\n'
                  'set AppleScript\'s text item delimiters to "</h1>"\n'
                  'if (count of text items of b) > 1 then\n'
                  '  set rest to (text items 2 thru -1 of b) as text\nelse\n  set rest to b\nend if\n'
                  'set AppleScript\'s text item delimiters to ""\n'
                  f'set body of n to {body} & rest\nreturn name of n')
    elif action == "move":
        if not folder:
            raise macos.ActionError("Which folder should it go in?")
        script = f'move item 1 of hits to folder {applescript_str(folder)}\nreturn name of item 1 of hits'
    elif action == "replace":
        script = (f'set n to item 1 of hits\nset t to name of n\n'
                  f'set body of n to "<h1>" & t & "</h1>" & {applescript_str(to_notes_html(text))}\nreturn t')
    else:
        if not text:
            raise macos.ActionError("What should I add to the note?")
        script = (f'set n to item 1 of hits\nset body of n to (body of n) & {applescript_str(to_notes_html(text))}\n'
                  'return name of n')
    out = macos.osascript(
        f'tell application "Notes"\n  set hits to {find}\n  if (count of hits) is 0 then return "none"\n'
        + "\n".join("  " + line for line in script.splitlines()) + "\nend tell", timeout=20)
    if out.strip() == "none":
        raise macos.ActionError(f"I couldn't find a note called {title}")
    name = out.strip() or title
    return {"rename": f"Renamed the note to {new_title}.", "move": f"Moved {name} to {folder}.",
            "replace": f"Rewrote the note {name}."}.get(action, f"Added that to the note {name}.")


@tool(
    "Open one note in the Notes app on screen, by (part of) its title. Example: 'open the pitch deck note'.",
    {"title": {"type": "string", "description": "Title or part of it"}},
    required=["title"],
)
def open_note(title: str) -> str:
    t = macos.applescript_str(title.strip())
    out = macos.osascript(
        'tell application "Notes"\n'
        f'  set hits to (notes whose name contains {t})\n'
        '  if (count of hits) is 0 then return "none"\n'
        '  activate\n'
        '  show item 1 of hits\n'
        '  return name of item 1 of hits\n'
        'end tell')
    if out.strip() == "none":
        raise macos.ActionError(f"I couldn't find a note called {title}")
    return f"Opened the note {out.strip() or title}."


@tool(
    "Open a file or folder on screen in its default app (Finder for folders). Example: 'open Kuaks-pitch.md'.",
    {"path": {"type": "string", "description": "Absolute path, or ~/..."}},
    required=["path"],
)
def open_file(path: str) -> str:
    import os

    p = os.path.expanduser(path.strip())
    if not macos.DRY_RUN and not os.path.exists(p):
        raise macos.ActionError(f"There's no file at {path}")
    macos.run(["open", p])
    return f"Opened {os.path.basename(p.rstrip('/')) or p}."
