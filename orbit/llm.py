"""The brain: Ollama + Nemotron with a tool-call loop.

One call to `Brain.respond(text)` handles a whole command:
  1. send the text, the short history and the tool schemas to the model
  2. if it calls tools, validate and run them (asking for confirmation first
     when a tool is destructive)
  3. produce a short spoken reply, streamed sentence by sentence so speech
     can start before the model is done
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .tools import ToolCall, dispatch, schemas

SYSTEM_PROMPT = (
    "You are Orbit, a voice assistant on a Mac. You control the Mac only through tools. "
    "When the user asks you to do something (open, quit, go to, play, skip, queue or like a song, set the volume, dark mode, note, timer) "
    "or asks for the time, date, battery, where the Mac is or what song is playing, call the matching tool. Never say you did something without calling a tool, "
    "and never guess the time. For chat, jokes and general questions, do not call a tool: just answer "
    "in one or two short spoken sentences. If the user asks for several actions, do all of them: "
    "call one tool per action, in the order asked. When no Mac tool can do it (sending messages, Slack, email, "
    "calendar, looking things up online, coding or Claude Code sessions), "
    "call ask_claude with the user's full request. No markdown."
)

# "Claude, ..." or "ask Claude to ..." goes straight to Claude without the local model.
_DIRECT_CLAUDE = re.compile(r"^\s*(?:please\s+)?(?:ask\s+)?claude\b[\s,:.!]*(?:to\s+|,\s*)?(?P<rest>.+)$", re.I | re.S)


def direct_claude_request(text: str) -> str | None:
    m = _DIRECT_CLAUDE.match(text or "")
    return m.group("rest").strip() if m and m.group("rest").strip() else None

_MULTI = re.compile(r"\s(and|then|also|after that|plus)\s|,\s*and\s|\s&\s", re.I)


def looks_multi_action(text: str, calls: list[ToolCall] | None = None) -> bool:
    """True when the command seems to ask for more than one action.

    "and" inside a single argument does not count: "search for salt and
    pepper", "note ... milk and eggs", "play simon and garfunkel". When the
    first round's tool calls already contain the joined phrase in one of their
    string arguments, the command is treated as a single action.
    """
    if not _MULTI.search(f" {text} "):
        return False
    for call in calls or []:
        args = call.arguments if isinstance(call.arguments, dict) else {}
        for value in args.values():
            if isinstance(value, str) and _MULTI.search(f" {value} "):
                return False
    return True

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_TOOL_TAG = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


def clean_for_speech(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", text)  # markdown links
    return re.sub(r"\s+", " ", text).strip()


class SentenceStream:
    """Collects streamed tokens and emits whole sentences."""

    def __init__(self, emit: Callable[[str], None] | None):
        self.emit = emit
        self.buf = ""
        self.held = False  # looks like a raw tool call, don't speak it

    def feed(self, token: str) -> None:
        self.buf += token
        if not self.held and self.buf.lstrip()[:1] in ("<", "{"):
            if self.buf.lstrip().startswith(("<tool_call>", "{", "<think>")):
                self.held = True
        if self.held or self.emit is None:
            return
        parts = _SENTENCE_END.split(self.buf)
        for sentence in parts[:-1]:
            s = clean_for_speech(sentence)
            if s:
                self.emit(s)
        self.buf = parts[-1]

    def flush(self) -> None:
        if not self.held and self.emit is not None:
            s = clean_for_speech(self.buf)
            if s:
                self.emit(s)
        self.buf = ""


def parse_text_tool_calls(content: str) -> list[ToolCall]:
    """Fallback for models that write the tool call as text instead of structured output."""
    calls = []
    for raw in _TOOL_TAG.findall(content) or ([content.strip()] if content.strip().startswith("{") else []):
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "name" in obj:
            calls.append(ToolCall(obj["name"], obj.get("arguments") or obj.get("parameters") or {}))
    return calls


@dataclass
class TurnResult:
    reply: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[str] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)  # ms per stage


class Brain:
    def __init__(self, cfg: dict, client: Any | None = None, enabled_tools: list[str] | None = None):
        self.cfg = cfg
        if client is None:
            import ollama

            client = ollama.Client(host=cfg.get("host"))
        self.client = client
        self.tools = schemas(enabled_tools)
        self._tool_names = {t["function"]["name"] for t in self.tools}
        self.history: list[dict] = []
        self._think_supported = True
        self._lock = threading.Lock()
        self.last_used = time.monotonic()

    # -- model call -------------------------------------------------------
    def _chat(self, messages: list[dict], on_sentence: Callable[[str], None] | None):
        kwargs: dict[str, Any] = dict(
            model=self.cfg["model"],
            messages=messages,
            tools=self.tools,
            stream=True,
            options={"temperature": self.cfg.get("temperature", 0.6)},
            keep_alive=self.cfg.get("keep_alive", 0),
        )
        if self._think_supported and self.cfg.get("think") is not None:
            kwargs["think"] = self.cfg["think"]
        try:
            stream = self.client.chat(**kwargs)
            return self._consume(stream, on_sentence)
        except Exception as e:  # older Ollama / model without a think switch
            if "think" in kwargs and "think" in str(e).lower():
                self._think_supported = False
                kwargs.pop("think")
                return self._consume(self.client.chat(**kwargs), on_sentence)
            raise

    @staticmethod
    def _consume(stream, on_sentence):
        sentences = SentenceStream(on_sentence)
        content = ""
        calls: list[ToolCall] = []
        first_token_at = None
        for chunk in stream:
            msg = chunk["message"] if isinstance(chunk, dict) else chunk.message
            get = msg.get if isinstance(msg, dict) else (lambda k, d=None: getattr(msg, k, d))
            token = get("content") or ""
            if token:
                if first_token_at is None:
                    first_token_at = time.perf_counter()
                content += token
                sentences.feed(token)
            for tc in get("tool_calls") or []:
                fn = tc["function"] if isinstance(tc, dict) else tc.function
                name = fn["name"] if isinstance(fn, dict) else fn.name
                args = fn["arguments"] if isinstance(fn, dict) else fn.arguments
                calls.append(ToolCall(name, dict(args) if isinstance(args, dict) else args))
        if not calls:
            calls = parse_text_tool_calls(content)
        if calls:
            sentences.held = True  # never speak raw tool-call text
        sentences.flush()
        return content, calls, first_token_at

    # -- one command ------------------------------------------------------
    def respond(
        self,
        text: str,
        on_sentence: Callable[[str], None] | None = None,
        confirm: Callable[[str], bool] | None = None,
    ) -> TurnResult:
        with self._lock:
            try:
                return self._respond(text, on_sentence, confirm)
            finally:
                self.last_used = time.monotonic()

    def keep_warm(self, idle_s: float = 90) -> bool:
        """Re-cache the prompt prefix when idle. Under memory pressure Ollama drops its prompt cache, and the next
        command then pays ~8 s to rebuild it; doing that in the background keeps commands at ~2 s."""
        if time.monotonic() - self.last_used < idle_s or not self._lock.acquire(blocking=False):
            return False
        try:
            self.warm_up()
            return True
        except Exception:
            return False
        finally:
            self.last_used = time.monotonic()
            self._lock.release()

    def _respond(
        self,
        text: str,
        on_sentence: Callable[[str], None] | None,
        confirm: Callable[[str], bool] | None,
    ) -> TurnResult:
        t0 = time.perf_counter()
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, *self.history, {"role": "user", "content": text}]
        turn_start = len(messages) - 1  # this turn's messages go into history, tool calls included
        result = TurnResult(reply="")
        spoken: list[str] = []

        def say(s: str) -> None:
            spoken.append(s)
            if on_sentence:
                on_sentence(s)

        max_rounds = self.cfg.get("max_tool_rounds", 3)
        seen: set[str] = set()  # (name, args) already run in this command
        results_spoken = False
        for round_no in range(max_rounds + 1):
            last_round = round_no == max_rounds
            # After tool results were spoken, the model's own wrap-up text
            # ("I opened Safari and YouTube.") is not spoken: the results are
            # shorter and accurate.
            direct = direct_claude_request(text) if round_no == 0 and "ask_claude" in self._tool_names else None
            if direct:  # skip the local model
                content, calls, first_tok = "", [ToolCall("ask_claude", {"request": direct})], None
            else:
                content, calls, first_tok = self._chat(messages, None if results_spoken else say)
            key = "llm_ms" if round_no == 0 else f"llm{round_no + 1}_ms"
            result.timings[key] = (time.perf_counter() - t0) * 1000
            if first_tok and "llm_first_token_ms" not in result.timings:
                result.timings["llm_first_token_ms"] = (first_tok - t0) * 1000
            if not calls or last_round:
                result.reply = " ".join(spoken) or clean_for_speech(content)
                break

            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": [{"function": {"name": c.name, "arguments": c.arguments}} for c in calls],
            })
            all_ok = True
            outputs = []
            new_calls = 0
            t_tool = time.perf_counter()
            for call in calls:
                sig = f"{call.name}:{json.dumps(call.arguments, sort_keys=True, default=str)}"
                if sig in seen:  # the model repeated itself: don't run it twice
                    messages.append({"role": "tool", "content": "Already done.", "tool_name": call.name})
                    continue
                seen.add(sig)
                new_calls += 1
                outcome = dispatch(call)
                if outcome.needs_confirmation:
                    if confirm is not None and confirm(outcome.needs_confirmation):
                        outcome = dispatch(call, confirmed=True)
                    else:
                        outcome.result, outcome.ok = "The user cancelled. Nothing was done.", True
                result.tool_calls.append(call)
                result.tool_results.append(outcome.result)
                outputs.append(outcome.result)
                all_ok &= outcome.ok
                messages.append({"role": "tool", "content": outcome.result, "tool_name": call.name})
            result.timings["tool_ms"] = result.timings.get("tool_ms", 0) + (time.perf_counter() - t_tool) * 1000
            if not new_calls:  # only repeats: stop here
                result.reply = " ".join(spoken) or "Done."
                break

            # Tool results are already short spoken sentences. Speaking them
            # directly saves a second model call (about half the latency).
            # A multi-action command ("open Safari and go to YouTube") gets
            # another round so the model can call the next tool.
            if all_ok and self.cfg.get("direct_tool_replies", True):
                for out in outputs:
                    say(clean_for_speech(out))
                results_spoken = True
                if not looks_multi_action(text, result.tool_calls):
                    result.reply = " ".join(spoken)
                    break
        else:
            result.reply = " ".join(spoken)

        if not result.reply:
            result.reply = "Sorry, I didn't catch that."
            if on_sentence:
                on_sentence(result.reply)
        self._remember(messages[turn_start:] + [{"role": "assistant", "content": result.reply}])
        result.timings["brain_total_ms"] = (time.perf_counter() - t0) * 1000
        return result

    def _remember(self, turn: list[dict]) -> None:
        # Keep the tool calls and results, not just the spoken reply. With only
        # "Volume set to 30." in history, the model learns to answer in text
        # and stops calling tools after a few commands.
        self.history += turn
        # When it grows past history_turns, cut back to half instead of dropping
        # one turn per command: an unchanged start keeps Ollama's prompt cache
        # valid, so most commands skip reprocessing the history.
        keep = int(self.cfg.get("history_turns", 6))
        if not keep:
            self.history = []
            return
        starts = [i for i, m in enumerate(self.history) if m["role"] == "user"]
        if len(starts) > keep:
            self.history = self.history[starts[-max(1, keep // 2)]:]

    def warm_up(self) -> None:
        """Load the model and cache the prompt prefix so the first command is not slow.

        The request mirrors _chat exactly (system prompt, tools, think, stream),
        otherwise Ollama cannot reuse the cached prefix and the first real
        command pays several seconds for processing the tool schemas.
        """
        # Nemotron 3 Nano is a hybrid Mamba model: Ollama can only reuse saved
        # state checkpoints, not rewind to any token. Two requests that differ
        # only in the user message make it save a checkpoint right after the
        # tool schemas, which every later command can start from.
        for text in ("hi", "hello there"):
            self._warm_once(text)

    def unload(self) -> None:
        """Free the model's memory now. Never raises: Ollama may already be gone."""
        try:
            self.client.generate(model=self.cfg["model"], keep_alive=0)
        except Exception as e:  # noqa: BLE001
            print(f"Couldn't unload {self.cfg['model']}: {e}")

    def _warm_once(self, text: str) -> None:
        kwargs: dict[str, Any] = dict(
            model=self.cfg["model"],
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": text}],
            tools=self.tools,
            stream=True,
            options={"num_predict": 1, "temperature": self.cfg.get("temperature", 0.6)},
            keep_alive=self.cfg.get("keep_alive", 0),
        )
        if self._think_supported and self.cfg.get("think") is not None:
            kwargs["think"] = self.cfg["think"]
        try:
            for _ in self.client.chat(**kwargs):
                pass
        except Exception as e:
            if "think" in kwargs and "think" in str(e).lower():
                self._think_supported = False
                kwargs.pop("think")
                for _ in self.client.chat(**kwargs):
                    pass
            else:
                raise
