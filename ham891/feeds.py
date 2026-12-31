"""Public feeds with no account: contest calendar, space weather, weather warnings, WWFF spots, park facts. And one post: a POTA spot."""
import json
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET

from .online import _json, _open

_cache, _lock = {}, threading.Lock()


class NotFound(ValueError):
    """The site answered, and it doesn't know this one."""


def cached(key, seconds, f):
    """The last good answer is kept when a site is down."""
    with _lock:
        c = _cache.setdefault(key, {"t": 0.0, "v": None, "error": ""})
        if time.time() - c["t"] < seconds:
            return c
        c["t"] = time.time()
    try:
        c.update(v=f(), error="")
    except Exception:
        c.update(error="not reachable", t=time.time() - seconds + 60)
    return c


def contests(url="https://www.contestcalendar.com/calendar.rss"):
    def go():
        root = ET.fromstring(_open(url).read(1_000_000))
        return [{"name": i.findtext("title", ""), "when": i.findtext("description", ""), "link": i.findtext("link", "")} for i in root.iter("item")][:40]
    return cached("contests", 6 * 3600, go)


def outlook(base="https://services.swpc.noaa.gov"):
    """Highest Kp and radio blackout chance for each of the next three days, plus notices from the last day."""
    def go():
        t = _open(base + "/text/3-day-forecast.txt").read(20_000).decode()
        rows = [[float(x) for x in re.findall(r"\d+\.\d\d", ln)] for ln in t.splitlines() if re.match(r"\d\d-\d\dUT", ln)]
        days = re.findall(r"[A-Z][a-z]{2} \d\d", next(ln for ln in t.splitlines() if re.match(r"\s+[A-Z][a-z]{2} \d\d", ln)))
        r = [int(x) for x in re.findall(r"(\d+)%", next(ln for ln in t.splitlines() if ln.startswith("R1-R2")))]
        now, notes = time.time(), []
        for a in _json(base + "/products/alerts.json"):
            import calendar
            when = calendar.timegm(time.strptime(a["issue_datetime"][:19], "%Y-%m-%d %H:%M:%S"))
            line = next((x.strip() for x in a["message"].splitlines() if re.match(r"(CONTINUED |EXTENDED )?(ALERT|WARNING|WATCH|SUMMARY):", x)), "")
            if line and now - when < 86400:
                notes.append({"t": when, "text": line})
        return {"days": [{"day": d, "k": max(x[i] for x in rows), "r": r[i]} for i, d in enumerate(days[:3])], "notes": notes[:5]}
    return cached("outlook", 1800, go)


def warnings(area, base="https://api.weather.gov"):
    """Weather warnings for a whole state. Only the state is sent, never the station's grid."""
    if not re.fullmatch(r"[A-Z]{2}", area):
        return {"v": [], "error": ""}
    def go():
        j = _json(f"{base}/alerts/active?area={area}")
        return [{"event": p["event"], "where": p["areaDesc"][:200], "head": p.get("headline") or "", "severity": p["severity"]}
                for p in (f["properties"] for f in j["features"])][:12]
    return cached("wx" + area, 900, go)


def wwff(url="https://spots.wwff.co/static/spots.json"):
    def go():
        return [{"call": s["activator"].upper(), "khz": float(s["frequency_khz"]), "mode": s["mode"] or "", "park": s["reference"], "name": s["reference_name"] or "",
                 "loc": "", "t": s["spot_time"], "grid": "", "note": (s["remarks"] or "")[:60], "by": s["spotter"], "snr": None}
                for s in json.loads(_open(url).read(2_000_000)) if time.time() - s["spot_time"] < 5400]
    return cached("wwff", 90, go)


def park(ref, base="https://api.pota.app"):
    if not re.fullmatch(r"[A-Z0-9]{1,3}-\d{4,5}", ref):
        raise ValueError("A park number looks like US-1234.")
    def go():
        p = _json(f"{base}/park/{ref}") or {}
        loc = p.get("locationDesc") or ""                     # a trail across several states says nothing about where on it someone is
        return {"ref": ref, "name": f"{p.get('name', '')} {p.get('parktypeDesc', '')}".strip(), "where": p.get("locationName", ""),
                "grid": "" if "," in loc else p.get("grid6") or "", "state": loc[3:] if re.fullmatch(r"(US|CA)-[A-Z]{2}", loc) else ""}
    c = cached("park" + ref, 86400, go)
    if not c["v"] or not c["v"]["name"]:
        raise ValueError("The parks site isn't reachable right now.") if c["error"] else NotFound("That park wasn't found.")
    return c["v"]


def post_spot(spotter, call, khz, ref, mode, note, url="https://api.pota.app/spot/"):
    """Publishes a spot everyone can see. Only ever called from a button the operator pressed."""
    if not re.fullmatch(r"[A-Z0-9]{1,3}-\d{4,5}", ref):
        raise ValueError("A park number looks like US-1234.")
    body = json.dumps({"activator": call, "spotter": spotter, "frequency": f"{khz:.1f}", "reference": ref, "mode": mode, "source": "ham891",
                       "comments": note[:80]}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "ham891"}), timeout=15).close()
    except OSError as e:
        raise ValueError("The parks site didn't take the spot. Try again in a minute.") from e
