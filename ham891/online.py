"""Internet services: World Radio League logging, POTA spots, solar numbers and callsign lookup. All optional."""
import calendar
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

WRL = "https://api.worldradioleague.com"
POTA = "https://api.pota.app/spot/activator"


class WrlError(Exception):
    def __init__(self, msg, retry=False, wait=0, code=""):
        super().__init__(msg)
        self.retry, self.wait, self.code = retry, wait, code


def _call(base, path, key, body=None, method=None, whole=False):
    req = urllib.request.Request(base + path, method=method or ("POST" if body is not None else "GET"),
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                          "Accept": "application/json", "User-Agent": "ham891"})
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            j = json.load(r)
            return j if whole else j.get("data")
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e).get("error") or {}
        except Exception:
            err = {}
        if e.code == 409 and err.get("code") == "DUPLICATE_CONTACT":
            return {"id": err.get("existingContactId"), "duplicate": True}
        if e.code in (401, 403):
            raise WrlError("WRL didn't accept the API key.", retry=True, wait=600)
        if e.code == 429 or e.code >= 500:
            w = e.headers.get("Retry-After", "")
            raise WrlError("WRL is busy; will retry.", retry=True, wait=int(w) if w.isdigit() else 60)
        if err.get("code") == "LOGBOOK_REQUIRED":
            raise WrlError("You have more than one WRL logbook. Choose one in Settings.", retry=True, wait=60)
        raise WrlError(err.get("message") or f"WRL error {e.code}", code=err.get("code", ""))
    except (urllib.error.URLError, OSError, ValueError):
        raise WrlError("No internet, or WRL is unreachable; will retry.", retry=True, wait=60)


def wrl_check(key, base=WRL):
    return _call(base, "/v1/me", key)


def wrl_contact(q, mycall, mygrid):
    """One contact in WRL's own field names. It refuses names it doesn't know."""
    notes = "; ".join(x for x in (q["comment"], q.get("exch_sent") and f"Contest {q['contest']}: sent {q['exch_sent']}, received {q['exch_rcvd']}") if x)
    c = {"call": q["call"], "timestamp": q["ts"], "freq": q["freq"], "band": q["band"], "mode": q["mode"], "rstSent": q["rst_sent"], "rstRcvd": q["rst_rcvd"],
         "gridsquare": q["grid"], "txPwr": str(q["power"] or ""), "stationCallsign": mycall, "myGridsquare": mygrid, "notes": notes,
         "name": q.get("name", ""), "state": q.get("state", "")}
    for field, refs in (("theirActivities", q["park"]), ("myActivities", q.get("my_park", ""))):
        if refs:
            c[field] = [{"type": "POTA", "ref": r, "isPrimary": n == 0} for n, r in enumerate(refs.split(",")[:7])]
    return {k: v for k, v in c.items() if v not in ("", None)}


def _parks_or_notes(c, send):
    """A park WRL has never heard of shouldn't lose the contact, so it goes in the notes instead."""
    try:
        return send(c)
    except WrlError as e:
        if e.code not in ("UNKNOWN_ACTIVITY_REFERENCE", "AMBIGUOUS_ACTIVITY_REFERENCE"):
            raise
        refs = [a["ref"] for k in ("theirActivities", "myActivities") for a in c.pop(k, [])]
        return send({**c, "notes": "; ".join(x for x in (c.get("notes"), "Park " + ", ".join(refs)) if x)})


def wrl_send(key, q, mycall, mygrid, base=WRL, logbook=""):
    c = {"programId": "Grayline", **({"logbookId": logbook} if logbook else {}), **wrl_contact(q, mycall, mygrid)}
    return _parks_or_notes(c, lambda c: _call(base, "/v1/contacts", key, c))


def wrl_update(key, wid, q, mycall, mygrid, base=WRL):
    c = {"notes": "", "theirActivities": [], "myActivities": [], **wrl_contact(q, mycall, mygrid)}
    return _parks_or_notes(c, lambda c: _call(base, f"/v1/contacts/{wid}", key, c, "PATCH"))


def wrl_delete(key, wid, base=WRL):
    return _call(base, f"/v1/contacts/{wid}", key, method="DELETE")


def wrl_logbooks(key, base=WRL):
    return [{"id": x["id"], "name": x["name"], "locked": bool(x.get("isLocked"))} for x in _call(base, "/v1/logbooks?limit=100", key) or []]


def wrl_pages(key, since="", base=WRL, pause=0.6):
    """Every contact in the account, newest first, a hundred at a time. The limit is 120 reads a minute."""
    cursor = ""
    while True:
        q = {"limit": 100, **({"since": since} if since else {}), **({"cursor": cursor} if cursor else {})}
        j = _call(base, "/v1/contacts?" + urllib.parse.urlencode(q), key, whole=True)
        yield j.get("data") or []
        cursor = (j.get("meta") or {}).get("nextCursor")
        if not cursor:
            return
        time.sleep(pause)


_cache = {"t": 0.0, "spots": [], "error": ""}


def pota_spots(url=POTA, max_age=60):
    if time.time() - _cache["t"] > max_age:
        _cache["t"] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ham891"})
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = json.load(r)
            spots = []
            for s in raw:
                try:
                    khz = float(s["frequency"])
                except (KeyError, TypeError, ValueError):
                    continue
                if 1800 <= khz <= 54000:
                    spots.append({"call": s.get("activator", ""), "khz": khz, "mode": s.get("mode") or "",
                                  "park": s.get("reference", ""), "name": s.get("name") or "",
                                  "loc": s.get("locationDesc") or "", "time": s.get("spotTime", ""),
                                  "grid": s.get("grid6") or s.get("grid4") or "", "note": (s.get("comments") or "")[:60]})
            _cache.update(spots=spots, error="")
        except Exception:
            _cache["error"] = "Couldn't load POTA spots."
    return {"spots": _cache["spots"], "error": _cache["error"]}


def utc(s):
    try:
        return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return time.time()


def _open(url, timeout=10):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ham891"}), timeout=timeout)


def _json(url, timeout=10):
    with _open(url, timeout) as r:
        return json.load(r)


_sun = {"t": 0.0, "v": {}}


def solar(base="https://services.swpc.noaa.gov"):
    """Solar flux and geomagnetic activity from NOAA, refreshed every 15 minutes."""
    if time.time() - _sun["t"] > 900:
        try:
            f = _json(base + "/products/summary/10cm-flux.json")
            k = [x for x in _json(base + "/products/noaa-planetary-k-index.json") if isinstance(x, dict)]
            _sun.update(t=time.time(), v={"flux": int((f[0] if isinstance(f, list) else f)["flux"]), "k": float(k[-1]["Kp"]),
                                          "a": int(k[-1]["a_running"]), "ks": [float(x["Kp"]) for x in k[-24:]], "error": ""})
        except Exception:
            _sun.update(t=time.time() - 840, v={**_sun["v"], "error": "Couldn't reach NOAA for the solar numbers."})
    return _sun["v"]


_calls = {}


def _hamdb(call, url="https://api.hamdb.org/v1/{}/json/ham891"):
    """A second source, used when the first has no record or no location."""
    c = _json(url.format(call))["hamdb"]["callsign"]
    if c.get("call", "").upper() != call:
        return None
    name = " ".join(x for x in (c.get("fname"), c.get("name")) if x)
    return {"call": call, "found": True, "name": name.title(), "state": c.get("state", ""), "town": f"{c.get('addr2', '').title()}, {c.get('state', '')} {c.get('zip', '')}".strip(", "),
            "class": {"T": "Technician", "G": "General", "E": "Extra"}.get(c.get("class", ""), ""), "grid": c.get("grid", "")}


def cached_grid(call):
    return (_calls.get(call) or {}).get("grid", "")


def lookup(call, url="https://callook.info/{}/json", second=_hamdb):
    """Name, town and grid for a US callsign, from the public license records."""
    call = re.sub(r"/.*", "", call.strip().upper())
    if not re.fullmatch(r"[A-Z0-9]{3,8}", call):
        raise ValueError("That doesn't look like a callsign.")
    if call in _calls:
        return _calls[call]
    r, down = None, False
    try:
        j = _json(url.format(call))
        if j.get("status") == "VALID":
            where = (j.get("address") or {}).get("line2", "")
            r = {"call": call, "found": True, "name": j.get("name", "").title(), "town": re.sub(r"\b([A-Z]{2}) (\d{5})", r"\1 \2", where.title().replace(", " + where[-8:-6].title(), ", " + where[-8:-6])),
                 "state": (re.findall(r"\b([A-Z]{2}) \d{5}", where) or [""])[0], "class": (j.get("current") or {}).get("operClass", "").title(),
                 "grid": (j.get("location") or {}).get("gridsquare", "")}
    except Exception:
        down = True
    if not r or not r["grid"]:
        try:
            b = second(call)
            if b:
                r = {**b, **{k: v for k, v in (r or {}).items() if v}}
        except Exception:
            down = down and True
    if not r and down:
        raise ValueError("Callsign lookup isn't reachable right now.")
    _calls[call] = r or {"call": call, "found": False}
    return _calls[call]
