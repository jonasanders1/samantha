"""Tool registry: the whitelist of actions the LLM may call.

A tool is a plain Python function registered with @tool. The registry turns it
into the JSON schema that Ollama's `tools` parameter expects, and `dispatch`
checks the arguments the model produced before calling the function.
Nothing outside this registry can be run by the model.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from .macos import ActionError


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, dict[str, Any]]
    required: list[str]
    func: Callable[..., str]
    # Destructive tools return a question that must be answered "yes" first.
    confirm: Callable[..., str] | None = None

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": self.parameters,
                    "required": self.required,
                },
            },
        }


TOOLS: dict[str, Tool] = {}


def tool(
    description: str,
    parameters: dict[str, dict[str, Any]] | None = None,
    required: list[str] | None = None,
    confirm: Callable[..., str] | None = None,
):
    def wrap(func: Callable[..., str]) -> Callable[..., str]:
        params = parameters or {}
        TOOLS[func.__name__] = Tool(
            name=func.__name__,
            description=description,
            parameters=params,
            required=list(params) if required is None else required,
            func=func,
            confirm=confirm,
        )
        return func

    return wrap


def schemas(enabled: list[str] | None = None) -> list[dict]:
    return [t.schema() for n, t in TOOLS.items() if enabled is None or n in enabled]


@dataclass
class ToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolOutcome:
    ok: bool
    result: str
    # Set when the tool needs a spoken yes/no before it runs.
    needs_confirmation: str | None = None


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


def validate(t: Tool, args: dict[str, Any]) -> dict[str, Any]:
    """Coerce and check arguments against the tool's schema. Raises ActionError."""
    if isinstance(args, str):  # some models send arguments as a JSON string
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError as e:
            raise ActionError(f"Arguments for {t.name} were not valid JSON") from e
    clean: dict[str, Any] = {}
    for key, spec in t.parameters.items():
        if key not in args or args[key] in (None, ""):
            if key in t.required:
                raise ActionError(f"Missing argument '{key}' for {t.name}")
            continue
        value = args[key]
        typ = spec.get("type", "string")
        if typ == "integer" and isinstance(value, (str, float)):
            try:
                value = int(float(value))
            except ValueError as e:
                raise ActionError(f"'{key}' must be a whole number") from e
        if typ == "number" and isinstance(value, str):
            try:
                value = float(value)
            except ValueError as e:
                raise ActionError(f"'{key}' must be a number") from e
        if typ == "string" and not isinstance(value, str):
            value = str(value)
        if not isinstance(value, _TYPES.get(typ, object)) or (
            typ in ("integer", "number") and isinstance(value, bool)
        ):
            raise ActionError(f"'{key}' must be of type {typ}")
        if "enum" in spec:
            if isinstance(value, str):
                value = value.strip().lower()
            if value not in spec["enum"]:
                raise ActionError(f"'{key}' must be one of {spec['enum']}")
        if "minimum" in spec and value < spec["minimum"]:
            raise ActionError(f"'{key}' must be at least {spec['minimum']}")
        if "maximum" in spec and value > spec["maximum"]:
            raise ActionError(f"'{key}' must be at most {spec['maximum']}")
        clean[key] = value
    return clean


def dispatch(call: ToolCall, confirmed: bool = False) -> ToolOutcome:
    t = TOOLS.get(call.name)
    if t is None:
        return ToolOutcome(False, f"Unknown tool '{call.name}'. Use only the listed tools.")
    try:
        args = validate(t, call.arguments or {})
        if t.confirm is not None and not confirmed:
            return ToolOutcome(True, "", needs_confirmation=t.confirm(**args))
        return ToolOutcome(True, t.func(**args) or "Done.")
    except ActionError as e:
        return ToolOutcome(False, f"Error: {e}")
    except TypeError as e:  # wrong argument names
        return ToolOutcome(False, f"Error: bad arguments for {t.name}: {e}")
