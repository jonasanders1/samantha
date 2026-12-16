"""Importing this package registers every tool in TOOLS."""

from . import apps, claude, health, location, media, notes, system  # noqa: F401  (registers tools)
from .registry import TOOLS, ToolCall, ToolOutcome, dispatch, schemas

__all__ = ["TOOLS", "ToolCall", "ToolOutcome", "dispatch", "schemas"]
