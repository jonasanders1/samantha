"""Two languages: the user writes and talks Norwegian, Samantha speaks English.

Messages she writes for the user are Norwegian by default (the guard and worker prompts say so). Her voice is
English, so when she reads a Norwegian draft back before sending, she says it in English: a small model (Haiku,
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
            "mvh", "hilsen", "gjerne", "litt", "mye", "noe", "ingen", "alle", "dette", "denne", "her", "der"}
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


@lru_cache(maxsize=64)
def to_english(text: str) -> str | None:
    """English rendering of a Norwegian message, or None if the model can't be reached."""
    async def go() -> str:
        from claude_agent_sdk import ClaudeAgentOptions, query
        from claude_agent_sdk.types import ResultMessage

        opts = ClaudeAgentOptions(model=MODEL[0], setting_sources=[], tools=[], max_turns=1, system_prompt=PROMPT)

        async def prompts():
            yield {"type": "user", "message": {"role": "user", "content": hidden.hide(text)}}
        out = ""
        async for m in query(prompt=prompts(), options=opts):
            if isinstance(m, ResultMessage):
                out = m.result or ""
        return out.strip()
    try:
        return asyncio.run(asyncio.wait_for(go(), 20)) or None
    except Exception:  # noqa: BLE001 - fall back to saying it's in Norwegian
        return None


def spoken(text: str, translate=None) -> str:
    """How to say a message's text aloud: as is if it's English, else in English, marked as a translation."""
    if not ENABLED[0] or not is_norwegian(text):
        return f'word for word: "{text}"'
    en = (translate or to_english)(text)
    if en:
        return f'in Norwegian. In English it says: "{en}"'
    return "in Norwegian (it's on your screen)"
