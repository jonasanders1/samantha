"""Two languages: the user writes and talks Norwegian, Orbit speaks English.

Messages it writes for the user are Norwegian by default (the guard and worker prompts say so). Its voice is
English, so when it reads a Norwegian draft back before sending, it says it in English: a small model (Haiku,
no tools, through your Claude Code login) translates it, and the exact Norwegian text is on screen.
"""
from __future__ import annotations

import asyncio
import re
from functools import lru_cache

from . import hidden

ENABLED = [True]
MODEL = ["haiku"]

NO_WORDS = {"jeg", "du", "ikke", "det", "er", "og", "på", "til", "med", "som", "har", "kan", "vil", "skal", "hei",
            "takk", "for", "en", "et", "den", "de", "vi", "meg", "deg", "seg", "hva", "hvordan", "når", "hvor",
            "fra", "om", "bare", "også", "nå", "så", "men", "eller", "ha", "være", "blir", "var", "fint", "ses",
            "mvh", "hilsen", "gjerne", "litt", "mye", "noe", "ingen", "alle", "dette", "denne", "it", "der"}
EN_WORDS = {"the", "and", "is", "are", "you", "i", "to", "of", "for", "with", "that", "this", "it", "be", "have",
            "will", "can", "my", "your", "we", "on", "at", "from", "hi", "thanks", "please", "best", "regards"}

PROMPT = """Translate the user's message into natural spoken English, keeping its meaning, tone and names.
Reply with ONLY the translation."""


def is_norwegian(text: str) -> bool:
    words = re.findall(r"[a-zæøå]+", (text or "").lower())
    if not words:
        return False
    no = sum(w in NO_WORDS for w in words) + 2 * sum(any(c in w for c in "æøå") for w in words)
    en = sum(w in EN_WORDS for w in words)
    return no >= 2 and no > en


GIST = """The user is about to send this message to a coding agent and hears it summed up before saying yes or no.
Sum it up for the user in at most 20 spoken words: what they decided, then what the agent will do next. Talk to
the user as "you" ("the owner" or "he" in the message is the user). Short plain sentences, no file names,
commands, test steps or report formats, no quotes, no markdown.
Example: You approved the laughs and want to keep everything. Finish up and push to main.
Reply with ONLY the summary."""


def _ask(system: str, text: str) -> str | None:
    """One answer from the small model (no tools, secrets hidden), or None if it can't be reached."""
    async def go() -> str:
        from claude_agent_sdk import ClaudeAgentOptions, query
        from claude_agent_sdk.types import ResultMessage

        opts = ClaudeAgentOptions(model=MODEL[0], setting_sources=[], tools=[], max_turns=1, system_prompt=system)

        async def prompts():
            yield {"type": "user", "message": {"role": "user", "content": hidden.hide(text)}}
        out = ""
        async for m in query(prompt=prompts(), options=opts):
            if isinstance(m, ResultMessage):
                out = m.result or ""
        return out.strip()
    try:
        return asyncio.run(asyncio.wait_for(go(), 20)) or None
    except Exception:  # noqa: BLE001 - the caller falls back
        return None


@lru_cache(maxsize=64)
def to_english(text: str) -> str | None:
    """English rendering of a Norwegian message, or None if the model can't be reached."""
    return _ask(PROMPT, text)


@lru_cache(maxsize=64)
def gist(text: str) -> str | None:
    """A one- or two-sentence spoken summary of a message to a coding agent, or None if the model can't be reached."""
    return _ask(GIST, text)


def brief(text: str, summarize=None) -> str:
    """What to say of a long message to a coding agent: its gist, else its first sentence."""
    said = (summarize or gist)(text)
    if said:
        return said.strip().rstrip(".") + "."
    first = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)[0]
    words = first.split()
    return " ".join(words[:30]).rstrip(".,;:") + ("..." if len(words) > 30 else ".") + " The rest is on screen."


def spoken(text: str, translate=None) -> str:
    """How to say a message's text aloud: as is if it's English, else in English, marked as a translation."""
    if not ENABLED[0] or not is_norwegian(text):
        return f'word for word: "{text}"'
    en = (translate or to_english)(text)
    if en:
        return f'in Norwegian. In English it says: "{en}"'
    return "in Norwegian (it's on your screen)"
