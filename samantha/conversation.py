"""The one place that talks to the user: the voice loop owns the mic, everyone else posts here.

- say(text): a reply to what the user just said (spoken right away).
- announce(text): news from a background task ("website fix is done"). Queued and spoken
  only when the user isn't in the middle of talking.
- ask(question) -> bool: a yes/no question from any thread (a worker that wants to send a
  Slack message, the guard confirming a rule). Blocks the caller; the voice loop speaks it,
  listens for the answer (no name needed) and resolves it.
"""

from __future__ import annotations

import queue
import re
import threading
from dataclasses import dataclass, field
from typing import Callable

YES = re.compile(r"^\s*(?:(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|send it|correct|right|please do|"
                 r"affirmative|absolutely|of course|ja|jo)\b|that'?s right)", re.I)


def is_yes(answer: str) -> bool:
    return bool(YES.match(answer or ""))


LEAD = re.compile(r"^(?:(?:oh|ah|um|uh|uhm|well|so|hmm|okay so|hey|hi)[\s,.!]+|(?:hey[\s,]+)?samantha[\s,.!?]*)+",
                  re.I)
NO = re.compile(r"^\s*(no|nope|nah|don'?t|do not|stop|cancel|never ?mind|not now|nei)\b", re.I)
EXPLAIN = re.compile(r"\b(what|why|which|explain|clarify|tell me more|more details|repeat|again|huh|pardon|"
                     r"what'?s that|what is it|what does)\b", re.I)


def classify(reply: str) -> str:
    """yes | no | explain | unclear. Only a clear yes ever counts as yes."""
    r = (reply or "").strip()
    if not r:
        return "none"
    # "Oh, yeah." -> "yeah"; "Hey Samantha, yes" -> "yes"; just her name -> ask again
    r = LEAD.sub("", r).strip()
    if not r:
        return "unclear"
    if NO.match(r):
        return "no"
    if re.search(r"\b(won'?t|wouldn'?t|don'?t|do not|not|never|no)\b", r, re.I):
        return "no" if not is_yes(r) else "unclear"  # "okay, I won't" is not a yes
    if is_yes(r) and not EXPLAIN.search(r):
        return "yes"
    if EXPLAIN.search(r):
        return "explain"
    return "unclear"


@dataclass
class Question:
    text: str
    answer: bool | None = None
    reply: str = ""
    done: threading.Event = field(default_factory=threading.Event)
    details: str = ""      # shown on screen (exact command, file, message)
    explain: str = ""      # said when the owner asks "what is it?"
    target: tuple | None = None   # a UI step's control on screen: the confirmation pill is shown there
    action: str = ""              # what the pill says: "Press Send"


class Conversation:
    def __init__(self, speak: Callable[[str], None] | None = None, notify: Callable[[str, str], None] | None = None):
        self._speak = speak or (lambda t: print(f"Samantha: {t}"))
        self.notify_set = notify is not None
        self.notify = notify or (lambda title, text: None)
        self._news: queue.Queue[str] = queue.Queue()
        self._questions: queue.Queue[Question] = queue.Queue()
        self.attention = threading.Event()  # set when something waits: the voice loop stops waiting for speech
        self.log: Callable[[str], None] = lambda s: print(s, flush=True)

    # -- from any thread -----------------------------------------------------
    def say(self, text: str) -> None:
        if text and text.strip():
            from . import hidden

            self._speak(hidden.for_speech(text.strip()))  # a one-time code is read out; other secrets aren't

    def announce(self, text: str) -> None:
        if text and text.strip():
            from . import hidden

            self.log(f"Samantha (update): {hidden.hide(text.strip())}")
            self._news.put(hidden.for_speech(text.strip()))
            self.attention.set()

    def ask(self, question: str, timeout: float = 120) -> bool:
        """Blocking yes/no question. False if unanswered."""
        q = Question(str(question), details=getattr(question, "details", ""),
                     explain=getattr(question, "explain", ""), target=getattr(question, "target", None),
                     action=getattr(question, "action", ""))
        self._questions.put(q)
        self.attention.set()
        q.done.wait(timeout)
        return bool(q.answer)

    # -- voice loop side -----------------------------------------------------
    def has_question(self) -> bool:
        return not self._questions.empty()

    def pending(self) -> bool:
        return not self._news.empty() or not self._questions.empty()

    def take_news(self) -> list[str]:
        out = []
        while True:
            try:
                out.append(self._news.get_nowait())
            except queue.Empty:
                break
        if not self.pending():
            self.attention.clear()
        return out

    def next_question(self) -> Question | None:
        try:
            q = self._questions.get_nowait()
        except queue.Empty:
            q = None
        if not self.pending():
            self.attention.clear()
        return q

    @staticmethod
    def resolve(q: Question, reply: str) -> None:
        q.reply = reply
        q.answer = is_yes(reply)
        q.done.set()
