"""Public transport (Ruter, Vy, buses, trams, metro, ferries) from Entur's open journey planner: free, no key,
read-only. Ruter's own app is where tickets are bought; this only answers "when's the next metro" and
"how do I get to X"."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime

CLIENT = "samantha-assistant"   # Entur asks every client to name itself
GEOCODER = "https://api.entur.io/geocoder/v1/autocomplete"
PLANNER = "https://api.entur.io/journey-planner/v3/graphql"
MODES = {"metro": "T-bane", "tram": "trikk", "bus": "buss", "rail": "tog", "water": "båt", "coach": "buss"}


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"ET-Client-Name": CLIENT})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def _gql(query: str, variables: dict) -> dict:
    req = urllib.request.Request(PLANNER, data=json.dumps({"query": query, "variables": variables}).encode(),
                                 headers={"ET-Client-Name": CLIENT, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        d = json.loads(r.read())
    if d.get("errors"):
        raise RuntimeError(d["errors"][0].get("message", "journey planner error"))
    return d["data"]


def find_place(text: str, stops_only: bool = False) -> dict | None:
    """{'id', 'name', 'lat', 'lon'} for a stop, address or place name (Oslo area first)."""
    q = {"text": text, "lang": "no", "size": 1, "focus.point.lat": 59.91, "focus.point.lon": 10.75}
    if stops_only:
        q["layers"] = "venue"
    feats = _get(GEOCODER + "?" + urllib.parse.urlencode(q)).get("features") or []
    if not feats:
        return None
    p, (lon, lat) = feats[0]["properties"], feats[0]["geometry"]["coordinates"]
    return {"id": p.get("id", ""), "name": p.get("label") or p.get("name", text), "lat": lat, "lon": lon}


def _hm(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime("%H:%M")


def departures(stop: str, n: int = 8) -> str:
    """The next departures from a stop, with realtime times."""
    place = find_place(stop, stops_only=True)
    if not place or not place["id"].startswith("NSR:StopPlace"):
        return f"I couldn't find a stop called {stop!r}."
    q = """query($id:String!,$n:Int!){stopPlace(id:$id){name estimatedCalls(numberOfDepartures:$n){
      expectedDepartureTime realtime destinationDisplay{frontText} serviceJourney{line{publicCode transportMode}}}}}"""
    sp = _gql(q, {"id": place["id"], "n": n})["stopPlace"]
    lines = [f"Departures from {sp['name']}:"]
    for c in sp["estimatedCalls"]:
        line = c["serviceJourney"]["line"]
        mode = MODES.get(line.get("transportMode", ""), line.get("transportMode", ""))
        rt = "" if c.get("realtime") else " (timetable)"
        lines.append(f"- {_hm(c['expectedDepartureTime'])} {mode} {line['publicCode']} to "
                     f"{c['destinationDisplay']['frontText']}{rt}")
    return "\n".join(lines)


def trip(origin: str, destination: str, when: str = "", arrive_by: bool = False, n: int = 3) -> str:
    """The best few journeys from A to B (now, or `when` as 'HH:MM' or ISO time)."""
    a, b = find_place(origin), find_place(destination)
    if not a or not b:
        return f"I couldn't find {origin if not a else destination!r}."
    t = datetime.now().astimezone()
    if when:
        try:
            t = (t.replace(hour=int(when[:2]), minute=int(when[3:5]), second=0) if len(when) <= 5
                 else datetime.fromisoformat(when).astimezone())
        except ValueError:
            pass
    q = """query($from:Location!,$to:Location!,$t:DateTime!,$arr:Boolean!,$n:Int!){trip(from:$from,to:$to,
      dateTime:$t,arriveBy:$arr,numTripPatterns:$n){tripPatterns{expectedStartTime expectedEndTime duration
      legs{mode fromPlace{name} toPlace{name} expectedStartTime line{publicCode} toEstimatedCall{destinationDisplay{frontText}}}}}}"""
    loc = lambda p: {"name": p["name"], "coordinates": {"latitude": p["lat"], "longitude": p["lon"]}}  # noqa: E731
    pats = _gql(q, {"from": loc(a), "to": loc(b), "t": t.isoformat(), "arr": arrive_by, "n": n})["trip"]["tripPatterns"]
    if not pats:
        return f"No journeys found from {a['name']} to {b['name']}."
    out = [f"{a['name']} to {b['name']}:"]
    for p in pats:
        legs = []
        for leg in p["legs"]:
            if leg["mode"] == "foot":
                continue
            legs.append(f"{MODES.get(leg['mode'], leg['mode'])} {(leg.get('line') or {}).get('publicCode', '')} "
                        f"{_hm(leg['expectedStartTime'])} from {leg['fromPlace']['name']}".replace("  ", " "))
        out.append(f"- leave {_hm(p['expectedStartTime'])}, arrive {_hm(p['expectedEndTime'])} "
                   f"({round(p['duration'] / 60)} min): " + ("; ".join(legs) or "walk"))
    return "\n".join(out)
