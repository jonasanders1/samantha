"""Garmin: read-only reports from canned Garmin JSON; tokens only through the Keychain (stdin, not argv)."""
import base64
from datetime import date

import pytest

from samantha import garmin


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    data = {
        ("get_sleep_data", "2026-12-13"): {"dailySleepDTO": {
            "sleepTimeSeconds": 6 * 3600 + 1200, "deepSleepSeconds": 3600, "lightSleepSeconds": 3 * 3600,
            "remSleepSeconds": 5400, "awakeSleepSeconds": 900,
            "sleepScores": {"overall": {"value": 64, "qualifierKey": "FAIR"}}},
            "restingHeartRate": 52, "avgOvernightHrv": 48, "bodyBatteryChange": 41},
        ("get_user_summary", "2026-12-13"): {"totalSteps": 8123, "dailyStepGoal": 10000, "totalDistanceMeters": 6400,
                                            "restingHeartRate": 52, "averageStressLevel": 31, "maxStressLevel": 88,
                                            "bodyBatteryMostRecentValue": 57, "bodyBatteryHighestValue": 81,
                                            "bodyBatteryLowestValue": 22, "bodyBatteryChargedValue": 45,
                                            "bodyBatteryDrainedValue": 39},
        ("get_activities_by_date", "2026-12-07", "2026-12-13"): [
            {"activityName": "Oslo Running", "activityType": {"typeKey": "running"}, "startTimeLocal":
             "2026-12-12 07:30:00", "distance": 10200.0, "duration": 3060.0, "averageSpeed": 3.333, "averageHR": 152,
             "maxHR": 171, "aerobicTrainingEffect": 3.4, "anaerobicTrainingEffect": 0.8, "elevationGain": 80}],
    }
    shown = []
    monkeypatch.setattr(garmin, "call", lambda m, *a: data.get((m, *a)))
    monkeypatch.setattr(garmin, "on_details", lambda t, b: shown.append((t, b)))
    monkeypatch.setattr(garmin, "date", type("D", (date,), {"today": classmethod(lambda c: date(2026, 12, 13))}))
    return shown


def test_sleep_last_night_reads_well_and_shows_a_table(fake):
    out = garmin.report("sleep", "last night")
    assert "sleep score 64 (fair)" in out and "slept 6h 20m" in out and "deep 1h 00m" in out
    title, body = fake[0]
    assert title == "Garmin · Sleep" and body.startswith("Slept 6h 20m · score 64, fair")
    assert "::stages Deep=1h 00m; Light=3h 00m; REM=1h 30m; Awake=15m" in body and "| 64 · fair |" in body
    assert "{" not in out  # never the raw JSON


def test_body_battery_and_daily():
    assert "Body Battery now/last 57, high 81, low 22" in garmin.report("body_battery")
    out = garmin.report("steps")
    assert "8123 steps (goal 10000)" in out and "6.4 km" in out and "stress average 31" in out


def test_this_weeks_runs():
    out = garmin.report("activities", "today", 7, "running")
    assert out.startswith("1 running from 2026-12-07 to 2026-12-13, total 10.2 km")
    assert "pace 5:00/km" in out and "avg HR 152" in out and "aerobic 3.4" in out


def test_no_data_and_unknown():
    assert "no weight data" not in garmin.report("weight")  # 'No weigh-ins' line instead
    assert "Unknown Garmin report" in garmin.report("blood_type")


def test_tokens_go_to_the_keychain_through_stdin_not_argv():
    calls = []

    class P:
        returncode, stdout, stderr = 0, "", ""

    def run(argv, **kw):
        calls.append((argv, kw.get("input")))
        return P()

    garmin.keychain_set('{"di_token": "secret"}', run=run)
    argv, stdin = calls[0]
    assert argv == ["security", "-i"] and "secret" not in " ".join(argv)
    assert base64.b64encode(b'{"di_token": "secret"}').decode() in stdin
    P.stdout = base64.b64encode(b'{"di_token": "secret"}').decode()
    assert garmin.keychain_get(run=run) == '{"di_token": "secret"}'


def test_the_tool_is_read_only_and_never_asks():
    import asyncio

    from samantha.agent_core import Gate
    from samantha.tools import TOOLS

    assert "garmin" in TOOLS and TOOLS["garmin"].confirm is None
    asked = []
    ok = asyncio.run(Gate(confirm=lambda q: asked.append(q) or False).decide("mcp__samantha__garmin", {"what": "hrv"}))
    assert ok[0] and asked == []
