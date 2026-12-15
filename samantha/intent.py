"""Is this a real request? Hands-free listening ("Hey Samantha", listening on after she replies) also hears
breaths, the tail of her name, "uh", a TV. Those are dropped quietly instead of being answered.

real_request(text, ...) -> (True, "") or (False, reason). Short real answers ("yes", "no", "stop", "the second
one", a name) pass when she has just asked a question; one-word commands ("pause", "next") always pass.
"""

from __future__ import annotations

import re

FILLER = {"uh", "um", "uhm", "umm", "hmm", "hm", "mm", "mmm", "mhm", "ah", "eh", "er", "erm", "oh", "ooh", "huh",
          "so", "and", "but", "well", "like", "hey", "hi", "hello", "the", "a", "i", "it", "is", "you", "uhh"}
ACK = {"okay", "ok", "yeah", "yes", "yep", "yup", "sure", "thanks", "thank", "cool", "great", "nice", "alright",
       "right", "good", "fine", "perfect", "awesome", "got", "no", "nope", "nah"}
COMMANDS = {"stop", "pause", "play", "resume", "next", "skip", "previous", "back", "louder", "quieter", "mute",
            "unmute", "cancel", "continue", "repeat", "again", "help", "louder", "volume", "lights", "timer"}
VERBS = COMMANDS | {"open", "close", "show", "tell", "find", "search", "send", "write", "read", "check", "make",
                    "put", "turn", "set", "start", "add", "remove", "delete", "move", "call", "text", "email",
                    "what", "what's", "whats", "who", "where", "when", "why", "how", "can", "could", "would",
                    "will", "is", "are", "do", "does", "did", "should", "give", "get", "go", "look", "remind",
                    "schedule", "book", "create", "save", "summarize", "explain", "list", "take", "let's", "lets",
                    "help", "fix", "run", "switch", "change", "reply", "answer", "ask", "need", "want"}


def words(text: str) -> list[str]:
    return re.findall(r"[a-zæøå0-9']+", (text or "").lower())


def real_request(text: str, after_question: bool = False, hands_free: bool = True,
                 loud_fraction: float | None = None) -> tuple[bool, str]:
    w = words(text)
    if not w:
        return False, "nothing said"
    if all(x in FILLER for x in w):
        return False, "only filler"
    if not hands_free:
        return True, ""  # you pressed the shortcut: anything with a real word counts
    if loud_fraction is not None and loud_fraction < 0.15:
        return False, f"mostly below the mic-sensitivity line ({loud_fraction:.0%} loud enough): background"
    if after_question:
        return True, ""  # "yes", "the second one", a name: all answers
    if all(x in FILLER or x in ACK for x in w):
        return False, "only an acknowledgement, no request"
    meaningful = [x for x in w if x not in FILLER]
    if len(meaningful) < 2 and not any(x in COMMANDS for x in meaningful):
        return False, "a single word, not a command"
    return True, ""
