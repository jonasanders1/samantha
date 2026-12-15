"""Garmin Connect, read-only: sleep, Body Battery, HRV, stress, resting HR, steps, activities, training, weight.

Sign-in happens once in the "Connect Garmin…" window (samantha.garmin_login): the owner types their email and
password there, Garmin hands back tokens, and only those tokens are kept, in the Keychain item "samantha-garmin".
The password is never stored or logged. Tokens refresh on their own and the fresh ones are saved back.

Answers come back as short plain lines for Claude (never the raw JSON) plus a small table for the result card.
Results are cached for a few minutes so a chatty conversation doesn't hit Garmin's rate limits.
"""
from __future__ import annotations

import base64
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable

KEYCHAIN_SERVICE = "samantha-garmin"
ACCOUNT = "tokens"
CACHE_S = 300.0

on_details: Callable[[str, str], None] | None = None  # set by the assistant: shows the result card

_lock = threading.Lock()
_api = None
_saved = ""
_cache: dict[tuple, tuple[float, Any]] = {}


class NotConnected(RuntimeError):
    pass


# -- Keychain (the tokens never go on a command line: `security -i` reads the command from stdin) -------------
def keychain_get(run: Callable = subprocess.run) -> str | None:
    p = run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", ACCOUNT, "-w"],
            capture_output=True, text=True)
    if p.returncode != 0 or not p.stdout.strip():
        return None
    try:
        return base64.b64decode(p.stdout.strip()).decode()
    except Exception:
        return None


def keychain_set(tokens: str, run: Callable = subprocess.run) -> None:
    b64 = base64.b64encode(tokens.encode()).decode()
    cmd = (f'add-generic-password -U -s {KEYCHAIN_SERVICE} -a {ACCOUNT} -l "Samantha Garmin login" '
           f'-w {b64}\n')
    p = run(["security", "-i"], input=cmd, capture_output=True, text=True)
    if p.returncode != 0 or "error" in (p.stderr or "").lower():
        raise RuntimeError("Couldn't save the Garmin login in the Keychain.")


def keychain_delete(run: Callable = subprocess.run) -> None:
    run(["security", "delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", ACCOUNT], capture_output=True)


def connected() -> bool:
    return keychain_get() is not None


# -- Client ---------------------------------------------------------------------------------------------------
def client():
    """A signed-in Garmin client from the Keychain tokens (NotConnected if there are none or they stopped working)."""
    global _api, _saved
    with _lock:
        if _api is not None:
            return _api
        tokens = keychain_get()
        if not tokens:
            raise NotConnected("Garmin isn't connected yet. Open the Samantha menu and choose Connect Garmin.")
        from garminconnect import Garmin

        g = Garmin()
        try:
            g.login(tokenstore=tokens)
        except Exception as e:
            raise NotConnected("The Garmin login has expired. Open the Samantha menu and choose Connect Garmin "
                               f"to sign in again. ({type(e).__name__})") from None
        _api, _saved = g, tokens
        _save_if_refreshed()
        return g


def _save_if_refreshed() -> None:
    global _saved
    try:
        now = _api.client.dumps()
        if now and now != _saved:
            keychain_set(now)
            _saved = now
    except Exception:
        pass


def call(method: str, *args) -> Any:
    """client().method(*args), cached for CACHE_S."""
    key = (method, args)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    g = client()
    try:
        out = getattr(g, method)(*args)
    except Exception as e:
        name = type(e).__name__
        if "Authentication" in name:
            reset()
            raise NotConnected("Garmin turned the login down. Choose Connect Garmin in the Samantha menu to sign in "
                               "again.") from None
        if "TooManyRequests" in name:
            raise RuntimeError("Garmin says too many requests right now. Try again in a few minutes.") from None
        raise RuntimeError(f"Garmin didn't answer ({name}).") from None
    _cache[key] = (time.time(), out)
    _save_if_refreshed()
    return out


def reset() -> None:
    global _api
    with _lock:
        _api = None
    _cache.clear()


# -- Helpers --------------------------------------------------------------------------------------------------
def day(text: str | None = None) -> date:
    t = (text or "today").strip().lower()
    today = date.today()
    if t in ("", "today", "i dag"):
        return today
    if t in ("yesterday", "i går", "last night", "i natt"):
        return today - timedelta(days=1)
    try:
        return date.fromisoformat(t[:10])
    except ValueError:
        return today


def get(d: Any, *path, default=None):
    for p in path:
        if isinstance(d, dict):
            d = d.get(p)
        elif isinstance(d, list) and isinstance(p, int) and -len(d) <= p < len(d):
            d = d[p]
        else:
            return default
        if d is None:
            return default
    return d


def hm(seconds: Any) -> str:
    try:
        s = int(seconds)
    except (TypeError, ValueError):
        return "–"
    h, m = divmod(round(s / 60), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def num(v: Any, digits: int = 0) -> str:
    if v is None or v == "":
        return "–"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{f:.{digits}f}" if digits else f"{round(f):d}"


def pace(mps: Any, kind: str = "") -> str:
    """Runs and walks: min/km. Rides and swims: km/h. Nonsense (a GPS glitch, a hike with long stops): –."""
    try:
        v = float(mps)
    except (TypeError, ValueError):
        return "–"
    if v <= 0:
        return "–"
    if any(k in kind for k in ("cycl", "bik", "ride", "ski")):
        return f"{v * 3.6:.1f} km/h"
    s = 1000 / v
    if s > 30 * 60:
        return "–"
    return f"{int(s // 60)}:{int(s % 60):02d}/km"


def words(key: Any) -> str:
    """"FAIR" -> "fair", "NO_STATUS_2" -> "no status", "NONE" -> "–"."""
    import re

    t = re.sub(r"_\d+$", "", str(key or "")).replace("_", " ").lower().strip()
    return "–" if t in ("", "none", "null") else t


def table(head: list[str], rows: list[list[Any]]) -> str:
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def grouped(n: str) -> str:
    """'9412' -> '9,412' (cards only; the spoken lines keep plain numbers)."""
    return f"{int(n):,}" if str(n).isdigit() else str(n)


def short_date(text: str) -> str:
    from .cards import short_date as sd

    return sd(text)


def show(title: str, summary: str, md: str) -> None:
    if on_details is not None:
        try:
            on_details(f"Garmin · {title}", f"{summary}\n\n{md}")
        except Exception:
            pass


# -- Reports: each returns (spoken-ready lines for Claude, title, card markdown) ------------------------------
def sleep(d: date, days: int = 1):
    rows, lines = [], []
    for i in range(days):
        x = d - timedelta(days=i)
        s = call("get_sleep_data", x.isoformat()) or {}
        dto = s.get("dailySleepDTO") or {}
        if not dto.get("sleepTimeSeconds"):
            continue
        score = get(dto, "sleepScores", "overall", "value")
        quality = words(get(dto, "sleepScores", "overall", "qualifierKey"))
        rows.append([x.isoformat(), num(score), quality, hm(dto.get("sleepTimeSeconds")), hm(dto.get("deepSleepSeconds")),
                     hm(dto.get("lightSleepSeconds")), hm(dto.get("remSleepSeconds")), hm(dto.get("awakeSleepSeconds")),
                     num(s.get("restingHeartRate")), num(s.get("avgOvernightHrv")), num(s.get("bodyBatteryChange"))])
        lines.append(f"Night ending {x.isoformat()}: sleep score {num(score)} ({quality}), slept "
                     f"{hm(dto.get('sleepTimeSeconds'))} (deep {hm(dto.get('deepSleepSeconds'))}, light "
                     f"{hm(dto.get('lightSleepSeconds'))}, REM {hm(dto.get('remSleepSeconds'))}, awake "
                     f"{hm(dto.get('awakeSleepSeconds'))}); resting HR {num(s.get('restingHeartRate'))}, overnight HRV "
                     f"{num(s.get('avgOvernightHrv'))} ms, Body Battery change {num(s.get('bodyBatteryChange'))}.")
    if len(rows) == 1:  # one night: stage bar + stat tiles
        r = rows[0]
        md = (f"::stages Deep={r[4]}; Light={r[5]}; REM={r[6]}; Awake={r[7]}\n\n"
              + table(["Sleep score", "Total sleep", "Resting HR", "HRV", "Body Battery"],
                      [[f"{r[1]} · {r[2]}", r[3], f"{r[8]} bpm", f"{r[9]} ms", f"+{r[10]}"]]))
        head = f"Slept {r[3]} · score {r[1]}, {r[2]}"
    else:
        md = table(["Night", "Score", "Total", "Deep", "REM", "RHR", "HRV"],
                   [[short_date(r[0]), r[1], r[3], r[4], r[6], r[8], r[9]] for r in rows])
        head = f"{len(rows)} nights · latest {rows[0][3] if rows else '–'}, score {rows[0][1] if rows else '–'}"
    return lines, "Sleep", md, head


def body_battery(d: date, days: int = 1):
    rows, lines = [], []
    for i in range(days):
        x = d - timedelta(days=i)
        u = call("get_user_summary", x.isoformat()) or {}
        now, hi, lo = u.get("bodyBatteryMostRecentValue"), u.get("bodyBatteryHighestValue"), u.get(
            "bodyBatteryLowestValue")
        ch, dr = u.get("bodyBatteryChargedValue"), u.get("bodyBatteryDrainedValue")
        if now is None and hi is None:
            continue
        rows.append([x.isoformat(), num(now), num(hi), num(lo), f"+{num(ch)}", f"-{num(dr)}"])
        lines.append(f"{x.isoformat()}: Body Battery now/last {num(now)}, high {num(hi)}, low {num(lo)}, charged "
                     f"{num(ch)}, drained {num(dr)}.")
    if len(rows) == 1:
        r = rows[0]
        return lines, "Body Battery", table(["Now", "High", "Low", "Charged", "Drained"], [r[1:]]), \
            f"Body Battery {r[1]} now · high {r[2]}, low {r[3]}"
    md = table(["Day", "Latest", "High", "Low", "Charged", "Drained"], [[short_date(r[0])] + r[1:] for r in rows])
    return lines, "Body Battery", md, f"Body Battery over {len(rows)} days"


def hrv(d: date, days: int = 1):
    rows, lines = [], []
    if days > 1:
        r = call("get_hrv_data_range", (d - timedelta(days=days - 1)).isoformat(), d.isoformat()) or {}
        for h in r.get("hrvSummaries") or []:
            rows.append([h.get("calendarDate"), num(h.get("lastNightAvg")), num(h.get("weeklyAvg")), words(h.get("status"))])
            lines.append(f"{h.get('calendarDate')}: last night {num(h.get('lastNightAvg'))} ms, 7-day average "
                         f"{num(h.get('weeklyAvg'))} ms, status {words(h.get('status'))}.")
    if not rows:
        h = get(call("get_hrv_data", d.isoformat()), "hrvSummary") or {}
        b = h.get("baseline") or {}
        if h:
            rows.append([d.isoformat(), num(h.get("lastNightAvg")), num(h.get("weeklyAvg")), words(h.get("status"))])
            lines.append(f"{d.isoformat()}: HRV last night {num(h.get('lastNightAvg'))} ms, 7-day average "
                         f"{num(h.get('weeklyAvg'))} ms, status {words(h.get('status'))}, balanced range "
                         f"{num(b.get('balancedLow'))}–{num(b.get('balancedUpper'))} ms.")
    if len(rows) == 1:
        r = rows[0]
        return lines, "HRV", table(["Last night", "7-day average", "Status"], [[f"{r[1]} ms", f"{r[2]} ms", r[3]]]), \
            f"HRV {r[1]} ms last night · {r[3]}"
    md = table(["Day", "Last night", "7-day avg", "Status"], [[short_date(r[0]), f"{r[1]} ms", f"{r[2]} ms", r[3]]
                                                               for r in rows])
    return lines, "HRV", md, f"HRV over {len(rows)} days"


def daily(d: date, days: int = 1):
    """Steps, stress, resting HR, calories, intensity minutes."""
    rows, lines = [], []
    for i in range(days):
        x = d - timedelta(days=i)
        u = call("get_user_summary", x.isoformat()) or {}
        if not u:
            continue
        km = (u.get("totalDistanceMeters") or 0) / 1000
        mins = (u.get("moderateIntensityMinutes") or 0) + 2 * (u.get("vigorousIntensityMinutes") or 0)
        rows.append([x.isoformat(), num(u.get("totalSteps")), num(u.get("dailyStepGoal")), num(km, 1),
                     num(u.get("restingHeartRate")), num(u.get("averageStressLevel")), num(u.get("maxStressLevel")),
                     num(u.get("activeKilocalories")), num(mins)])
        lines.append(f"{x.isoformat()}: {num(u.get('totalSteps'))} steps (goal {num(u.get('dailyStepGoal'))}), "
                     f"{num(km, 1)} km, resting HR {num(u.get('restingHeartRate'))}, stress average "
                     f"{num(u.get('averageStressLevel'))} (max {num(u.get('maxStressLevel'))}, 0-100, under 25 is "
                     f"rest), active calories {num(u.get('activeKilocalories'))}, intensity minutes {num(mins)}, "
                     f"floors {num(u.get('floorsAscended'))}.")
    if len(rows) == 1:
        r = rows[0]
        md = table(["Steps", "Distance", "Resting HR", "Stress", "Active kcal", "Intensity min"],
                   [[f"{grouped(r[1])} · of {grouped(r[2])}", f"{r[3]} km", f"{r[4]} bpm", f"{r[5]} · max {r[6]}", r[7], r[8]]])
        return lines, "Daily summary", md, f"{grouped(r[1])} steps · {r[3]} km"
    md = table(["Day", "Steps", "km", "RHR", "Stress", "Active kcal"],
               [[short_date(r[0]), r[1], r[3], r[4], r[5], r[7]] for r in rows])
    return lines, "Daily summary", md, f"{len(rows)} days of steps and stress"


def activities(d: date, days: int = 7, kind: str = ""):
    start = d - timedelta(days=max(days, 1) - 1)
    acts = call("get_activities_by_date", start.isoformat(), d.isoformat()) or []
    if kind:  # "running" also finds trail and treadmill runs ("run" too)
        k = kind.lower().replace(" ", "_").rstrip("s")
        k = {"run": "running", "ride": "cycling", "swim": "swimming", "walk": "walking", "hike": "hiking"}.get(k, k)
        acts = [a for a in acts if k in str(get(a, "activityType", "typeKey") or "")]
    rows, lines = [], []
    tot_km = tot_s = 0.0
    for a in acts[:30]:
        km = (a.get("distance") or 0) / 1000
        tot_km += km
        tot_s += a.get("duration") or 0
        t = words(get(a, "activityType", "typeKey"))
        when = str(a.get("startTimeLocal") or "")[:16]
        te = f"{num(a.get('aerobicTrainingEffect'), 1)}/{num(a.get('anaerobicTrainingEffect'), 1)}"
        p = pace(a.get("averageSpeed"), t)
        rows.append([when, t, a.get("activityName") or "", num(km, 2), hm(a.get("duration")), p,
                     num(a.get("averageHR")), num(a.get("maxHR")), te])
        lines.append(f"{when} {t} \"{a.get('activityName') or ''}\": {num(km, 2)} km in {hm(a.get('duration'))}, pace "
                     f"{p}, avg HR {num(a.get('averageHR'))}, max HR {num(a.get('maxHR'))}, "
                     f"training effect aerobic {num(a.get('aerobicTrainingEffect'), 1)} anaerobic "
                     f"{num(a.get('anaerobicTrainingEffect'), 1)}, elevation gain {num(a.get('elevationGain'))} m.")
    what = kind or ("activity" if len(acts) == 1 else "activities")
    lines.insert(0, f"{len(acts)} {what} from {start.isoformat()} to {d.isoformat()}, total "
                    f"{num(tot_km, 1)} km in {hm(tot_s)}.")
    md = table(["When", "Activity", "km", "Time", "Pace", "HR"],
               [[short_date(r[0]), r[2] or r[1], r[3] if r[3] not in ("0.00", "–") else "–", r[4], r[5], r[6]]
                for r in rows])
    return lines, "Activities", md, f"{len(acts)} {what} · {num(tot_km, 1)} km in {hm(tot_s)}"


def training(d: date, days: int = 1):
    lines, rows = [], []
    tr = call("get_training_readiness", d.isoformat()) or []
    r = tr[0] if isinstance(tr, list) and tr else (tr if isinstance(tr, dict) else {})
    if r:
        rows.append(["Training readiness", f"{num(r.get('score'))} ({words(r.get('level'))})"])
        lines.append(f"Training readiness {num(r.get('score'))} ({words(r.get('level'))}); "
                     f"{words(r.get('feedbackShort') or r.get('feedbackLong'))}; recovery time "
                     f"{num(r.get('recoveryTime'))} min.")
    st = call("get_training_status", d.isoformat()) or {}
    latest = get(st, "mostRecentTrainingStatus", "latestTrainingStatusData") or {}
    for dev in list(latest.values())[:1]:
        status = words(dev.get("trainingStatusFeedbackPhrase") or dev.get("trainingStatus"))
        acute = get(dev, "acuteTrainingLoadDTO", "dailyTrainingLoadAcute")
        rows.append(["Training status", status])
        lines.append(f"Training status: {status}; acute load {num(acute)}.")
    vo2 = get(st, "mostRecentVO2Max", "generic", "vo2MaxPreciseValue") or get(st, "mostRecentVO2Max", "generic",
                                                                                "vo2MaxValue")
    if vo2:
        rows.append(["VO2 max", num(vo2, 1)])
        lines.append(f"VO2 max {num(vo2, 1)}.")
    return lines, "Training", table(["", "Value"], rows)


def weight(d: date, days: int = 30):
    start = d - timedelta(days=max(days, 1) - 1)
    bc = call("get_body_composition", start.isoformat(), d.isoformat()) or {}
    rows, lines = [], []
    for w in (bc.get("dateWeightList") or [])[:15]:
        kg = (w.get("weight") or 0) / 1000
        when = w.get("calendarDate") or str(w.get("date") or "")[:10]
        rows.append([when, num(kg, 1), num(w.get("bmi"), 1), num(w.get("bodyFat"), 1), num((w.get("muscleMass") or 0)
                                                                                          / 1000, 1)])
        lines.append(f"{when}: {num(kg, 1)} kg, BMI {num(w.get('bmi'), 1)}, body fat {num(w.get('bodyFat'), 1)}%.")
    if not lines:
        lines.append(f"No weigh-ins between {start.isoformat()} and {d.isoformat()}.")
        if days < 365:  # the scale may just not have been used lately: give the last one from the past year
            older = weight(d, 365)
            if not older[0][0].startswith("No weigh-ins"):
                return [lines[0] + f" The latest in the past year: {older[0][0]}"], "Weight", older[2]
    return lines, "Weight", table(["Day", "kg", "BMI", "Fat %", "Muscle kg"], [[short_date(r[0])] + r[1:] for r in rows])


def last_data_day(before: date) -> date | None:
    """The latest day in the past year the watch counted real steps (it was worn)."""
    try:
        days = call("get_daily_steps", (before - timedelta(days=365)).isoformat(), before.isoformat()) or []
    except Exception:
        return None
    worn = [x.get("calendarDate") for x in days if (x.get("totalSteps") or 0) >= 300]
    return date.fromisoformat(max(worn)) if worn else None


def last_sync() -> date | None:
    try:
        ts = call("get_sync_timestamp")
        return date.fromisoformat(str(ts)[:10]) if ts else None
    except Exception:
        return None


REPORTS = {"sleep": sleep, "body_battery": body_battery, "hrv": hrv, "daily": daily, "stress": daily,
           "resting_hr": daily, "steps": daily, "activities": activities, "training": training, "weight": weight}


def report(what: str, when: str = "today", days: int = 0, kind: str = "") -> str:
    what = (what or "daily").lower().replace(" ", "_")
    fn = REPORTS.get(what)
    if fn is None:
        return f"Unknown Garmin report {what!r}. Use one of: {', '.join(REPORTS)}."
    d = day(when)
    if what == "sleep" and (when or "today").lower() in ("today", "", "last night"):
        d = date.today()  # Garmin files last night's sleep under today's date
    n = max(1, min(int(days or (7 if what == "activities" else 30 if what == "weight" else 1)), 31))
    out = (fn(d, n, kind) if what == "activities" else fn(d, n))
    lines, title, md = out[:3]
    headline = out[3] if len(out) > 3 else ""
    stale = last_sync()
    if stale and stale < d:
        lines.append(f"Note: the watch last synced with Garmin on {stale.isoformat()}, so nothing newer is there "
                     "yet. Syncing it in the Garmin Connect app (or opening the app) brings it up to date.")
    if not [ln for ln in lines if ln and not ln.startswith("Note:")]:
        msg = f"Garmin has no {title.lower()} data for {d.isoformat()}."
        if stale and stale < d:
            return f"{msg} {lines[-1]}"
        last = last_data_day(d)
        if last and (d - last).days > 2:
            msg += (f" The watch synced recently, but the latest day it recorded anything is {last.isoformat()}, "
                    "so it seems it wasn't worn (or was switched off) after that. Once it's worn, data shows up "
                    "after the next sync.")
        return msg
    show(title, headline or lines[0], md)
    return "\n".join(lines) + f"\n(The table is on screen in the Samantha window, as of {datetime.now():%H:%M}.)"
