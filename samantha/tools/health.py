"""Garmin health and training data (read-only). Sign-in: "Connect Garmin…" in the Samantha menu."""

from __future__ import annotations

from .macos import ActionError
from .registry import tool


@tool(
    "Read the user's Garmin watch data (read-only). what: sleep (score, duration, stages; 'last night' = today), "
    "body_battery, hrv (heart rate variability; days=7+ for a trend), daily (steps, distance, stress, resting HR, "
    "calories, intensity minutes), stress, resting_hr, steps, activities (runs, rides... with distance, pace, HR, "
    "training effect; kind=running|cycling|swimming|walking|hiking to filter, days=7 is this week), training "
    "(training readiness, training status, VO2 max), weight (weight, BMI, body fat). when: today, yesterday or "
    "YYYY-MM-DD (the last day of the range). days: how many days back for a trend or summary. A table is shown "
    "on screen by itself; speak one or two sentences. Examples: 'how did I sleep?', 'what's my Body Battery?', "
    "'summarise this week's runs', 'what's my HRV trend?'.",
    {
        "what": {"type": "string", "enum": ["sleep", "body_battery", "hrv", "daily", "stress", "resting_hr", "steps",
                                            "activities", "training", "weight"]},
        "when": {"type": "string", "description": "today, yesterday or YYYY-MM-DD (default today)"},
        "days": {"type": "integer", "description": "Days back from 'when' (trends, weekly summaries)"},
        "kind": {"type": "string", "description": "activities only: running, cycling, swimming, walking, hiking..."},
    },
    required=["what"],
)
def garmin(what: str, when: str = "today", days: int = 0, kind: str = "") -> str:
    from .. import garmin as g

    try:
        return g.report(what, when or "today", days or 0, kind or "")
    except g.NotConnected as e:
        raise ActionError(str(e)) from None
    except RuntimeError as e:
        raise ActionError(str(e)) from None
