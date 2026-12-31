"""Internet services: World Radio League logging, POTA spots, solar numbers and callsign lookup. All optional."""
import calendar
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

WRL = "https://api.worldradioleague.com"
POTA = "https://api.pota.app/spot/activator"
# WRL's name for each column of the log. Several columns share its notes.
FIELDS = {"call": "call", "ts": "timestamp", "freq": "freq", "band": "band", "mode": "mode", "rst_sent": "rstSent", "rst_rcvd": "rstRcvd", "grid": "gridsquare",
          "power": "txPwr", "comment": "notes", "contest": "notes", "exch_sent": "notes", "exch_rcvd": "notes", "name": "name", "state": "state",
          "park": "theirActivities", "my_park": "myActivities"}
KEY_TROUBLE = {"MEMBERSHIP_REQUIRED": "Your World Radio League membership doesn't include sending from other programs right now. Check it on their site.",
               "INSUFFICIENT_SCOPE": "This WRL key isn't allowed to do that. Make a new key and save it in Settings.",
               "IP_NOT_ALLOWED": "This WRL key only works from certain internet addresses. Change that on their site, or make a new key.",
               "KEY_REVOKED": "This WRL key was turned off. Make a new key and save it in Settings."}
GRID = re.compile(r"[A-R]{2}(\d\d([A-X]{2}(\d\d)?)?)?", re.I)


class WrlError(Exception):
    def __init__(self, msg, retry=False, wait=0, code="", field=""):
        super().__init__(msg)
        self.retry, self.wait, self.code, self.field = retry, wait, code, field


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
        code = err.get("code") or ("NOT_FOUND" if e.code == 404 else "")
        if code == "DUPLICATE_CONTACT" and not method:
            return {"id": err.get("existingContactId"), "duplicate": True}
        if e.code in (401, 403):
            raise WrlError(KEY_TROUBLE.get(code, "World Radio League didn't accept the key. Make a new one and save it in Settings."), retry=True, wait=600, code=code)
        if e.code == 429 or e.code >= 500:
            w = e.headers.get("Retry-After", "")
            raise WrlError("World Radio League is busy right now.", retry=True, wait=int(w) if w.isdigit() else 60)
        if code == "LOGBOOK_REQUIRED":
            raise WrlError("You have more than one WRL logbook. Choose one in Settings.", retry=True, wait=60)
        say = " ".join(x.strip().rstrip(".") + "." for x in (err.get("message"), err.get("hint")) if x)
        raise WrlError(say or f"WRL error {e.code}.", code=code, field=err.get("field") or "")
    except (urllib.error.URLError, OSError, ValueError):
        raise WrlError("Can't reach World Radio League right now.", retry=True, wait=60)


def wrl_check(key, base=WRL):
    return _call(base, "/v1/me", key)


def kind_of(ref):
    """Which program a park, summit or island number belongs to."""
    return ("WWFF" if re.fullmatch(r"[A-Z0-9]{1,3}FF-\d{4}", ref) else "SOTA" if "/" in ref else
            "IOTA" if re.fullmatch(r"(AF|AN|AS|EU|NA|OC|SA)-\d{3}", ref) else "POTA")


def exchange(q):
    """A contest exchange. WRL has no field for it, so it goes in the notes there."""
    return f"Contest {q['contest']}: sent {q['exch_sent']}, received {q['exch_rcvd']}" if q.get("exch_sent") else ""


def wrl_contact(q, mycall="", mygrid=""):
    """One contact in WRL's own field names. It refuses names it doesn't know, and values that are too long or malformed."""
    c = {"call": q["call"], "timestamp": q["ts"], "freq": q["freq"], "band": q["band"], "mode": q["mode"].upper(), "rstSent": (q["rst_sent"] or "")[:10],
         "rstRcvd": (q["rst_rcvd"] or "")[:10], "gridsquare": q["grid"] if GRID.fullmatch(q["grid"] or "") else "", "txPwr": str(q["power"] or "")[:20],
         "stationCallsign": q.get("my_call") or mycall, "myGridsquare": q.get("my_grid") or mygrid,
         "notes": "; ".join(x for x in (q["comment"], exchange(q)) if x)[:2000], "name": (q.get("name") or "")[:255], "state": (q.get("state") or "")[:50]}
    for field, refs in (("theirActivities", q["park"]), ("myActivities", q.get("my_park"))):
        c[field] = [{"type": kind_of(r), "ref": r, "isPrimary": n == 0} for n, r in enumerate([r for r in (refs or "").split(",") if r][:7])]
    return {k: v for k, v in c.items() if v not in ("", None, [])}


def from_wrl(c):
    """The other way around: a contact as WRL gives it, in this log's columns."""
    refs = lambda k: ",".join(a["ref"] for a in c.get(k) or [] if a.get("ref"))          # noqa: E731
    b = c.get("band") or 0
    return {"call": c["call"].upper(), "ts": c["timestamp"][:19] + "Z", "freq": c.get("freq") or 0, "band": (f"{b:g}m" if b >= 1 else f"{b * 100:g}cm") if b else "",
            "mode": c.get("mode") or "", "rst_sent": c.get("rstSent") or "", "rst_rcvd": c.get("rstRcvd") or "", "grid": (c.get("gridsquare") or "").upper(),
            "power": c.get("txPwr") or "", "comment": c.get("notes") or "", "name": c.get("name") or "", "state": c.get("state") or "",
            "park": refs("theirActivities"), "my_park": refs("myActivities"), "my_call": c.get("stationCallsign") or "", "my_grid": c.get("myGridsquare") or ""}


def _parks_or_notes(c, send, notes="", clear=False):
    """A park WRL has never heard of shouldn't lose the contact, so it goes in the notes instead, and "told" says so."""
    odd = []
    while True:
        try:
            r = send(c) or {}
            return {**r, "told": f"WRL doesn't know {' or '.join(odd)}, so it's in the notes there."} if odd else r
        except WrlError as e:
            sides = [k for k in ("theirActivities", "myActivities") if c.get(k)]
            if e.code not in ("UNKNOWN_ACTIVITY_REFERENCE", "AMBIGUOUS_ACTIVITY_REFERENCE") or not sides:
                raise
            side = next((k for k in sides if e.field.startswith(k)), sides[0])
            odd.append(", ".join(a["ref"] for a in c[side]))
            notes = "; ".join(x for x in (c.get("notes", notes), "Park " + odd[-1]) if x)[:2000]
            c = {**{k: v for k, v in c.items() if k != side}, **({side: []} if clear else {}), "notes": notes}


def wrl_send(key, q, mycall, mygrid, base=WRL, logbook=""):
    if not q["freq"]:
        raise WrlError("It has no frequency. Add one with Edit.")
    c = {"programId": "Grayline", **({"logbookId": logbook} if logbook else {}), **wrl_contact(q, mycall, mygrid)}
    return _parks_or_notes(c, lambda c: _call(base, "/v1/contacts", key, c))


def wrl_update(key, wid, q, base=WRL):
    """Only what was changed here, so nothing corrected on WRL is put back. The station's own callsign and grid stay as they were logged."""
    full, cols = wrl_contact(q), (q.get("changed") or "*").split(",")
    if {"park", "my_park", "comment"} & set(cols) and (q.get("wrl_note") or "").startswith("WRL doesn't know"):
        cols += ["park", "my_park", "comment"]                # that park's number lives in the notes there, so they go together
    c = {f: full.get(f, [] if f.endswith("Activities") else "") for k, f in FIELDS.items() if k in cols or "*" in cols}
    c = {f: v for f, v in c.items() if v != "" or f in ("rstSent", "rstRcvd", "txPwr", "notes", "name", "state")}      # it can't blank the others
    return _parks_or_notes(c, lambda c: _call(base, f"/v1/contacts/{wid}", key, c, "PATCH"), full.get("notes", ""), True) if c else {}


def wrl_one(key, wid, base=WRL):
    return _call(base, f"/v1/contacts/{wid}", key)


def wrl_delete(key, wid, base=WRL):
    try:
        return _call(base, f"/v1/contacts/{wid}", key, method="DELETE")
    except WrlError as e:
        if e.code != "NOT_FOUND":                             # already gone is what was wanted
            raise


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


_calls, _read = {}, None
# Whose license records are public: the FCC's, and Canada's through the second source.
LISTED = {"United States", "Alaska", "Hawaii", "Puerto Rico", "US Virgin Islands", "Guam", "American Samoa", "Mariana Islands", "Canada", "Sable Island", "St. Paul Island"}


def _load():
    """Answers from earlier days, so a name is found at once and also without internet."""
    global _read
    f = config.DIR / "calls.jsonl"
    if _read == f or config.TESTING:
        return
    _read, n = f, 0
    try:
        for n, x in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            try:
                r = json.loads(x)
                _calls[r["call"]] = r
            except (ValueError, KeyError, TypeError):         # a line cut short when the computer was switched off
                continue
        if n > 2 * len(_calls) + 500 or len(_calls) > 8000:   # the same people over and over: keep the newest of each
            keep = sorted(_calls.values(), key=lambda r: r.get("t", 0))[-6000:]
            config._write(f, "".join(json.dumps(r) + "\n" for r in keep))
    except OSError:
        pass


def _keep(r):
    _calls[r["call"]] = r = {**r, "t": round(time.time())}
    if r["found"] and not config.TESTING:
        try:
            with open(config.DIR / "calls.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(r) + "\n")
        except OSError:
            pass
    return r


def base_call(call):
    """The part of a callsign the license belongs to: W1AW from VP9/W1AW, W1AW/7 or W1AW/P."""
    parts = [p for p in call.strip().upper().split("/") if re.fullmatch(r"(?=.*\d)(?=.*[A-Z])[A-Z0-9]{3,12}", p)]
    return max(parts, key=lambda p: (len(p), len(re.search(r"[A-Z]*$", p)[0]))) if parts else ""


def _proper(s, club=False):
    """The records are in capitals. MCDONALD becomes McDonald, and the club ARRL HQ OPERATORS CLUB becomes ARRL HQ Operators Club."""
    s = re.sub(r"[A-Z]+", lambda m: m[0] if club and (m[0] in ("ARRL", "ARC", "ARS", "ARA", "ARES", "RACES", "USA") or re.fullmatch("[^AEIOUY]{2,3}", m[0]) and m[0] not in ("ST", "MT", "FT")) else m[0].title(), s.upper())
    return re.sub(r"\bMc([a-z])", lambda m: "Mc" + m[1].upper(), s).replace("'S", "'s")


def _hamdb(call, url="https://api.hamdb.org/v1/{}/json/ham891"):
    """A second source, used when the first has no record or no location."""
    c = _json(url.format(call))["hamdb"]["callsign"]
    if c.get("call", "").upper() != call:
        return None
    name = " ".join(x for x in (c.get("fname"), c.get("name")) if x)
    return {"call": call, "found": True, "name": _proper(name, not c.get("fname")), "state": c.get("state", ""), "town": f"{_proper(c.get('addr2', ''))}, {c.get('state', '')} {c.get('zip', '')}".strip(", "),
            "class": {"T": "Technician", "G": "General", "E": "Extra"}.get(c.get("class", ""), ""), "grid": c.get("grid", "")}


def cached_grid(call):
    _load()
    return (_calls.get(call) or {}).get("grid", "")


def lookup(call, url="https://callook.info/{}/json", second=_hamdb):
    """Name, town and grid for a US or Canadian callsign, from the public license records."""
    call = base_call(call)
    if not call:
        raise ValueError("That doesn't look like a callsign.")
    _load()
    old = _calls.get(call)
    if old and time.time() - old.get("t", time.time()) < 90 * 86400:
        return old
    r, missed = None, False
    try:
        j = _json(url.format(call)) if call[0] in "AKNW" else {}      # callook.info holds only the FCC's records
        if j.get("status") == "VALID":
            where = (j.get("address") or {}).get("line2", "")
            r = {"call": call, "found": True, "name": _proper(j.get("name", ""), j.get("type") == "CLUB"), "town": re.sub(r"\b[A-Z][a-z](?= \d{5})", lambda m: m[0].upper(), _proper(where)),
                 "state": (re.findall(r"\b([A-Z]{2}) \d{5}", where) or [""])[0], "class": (j.get("current") or {}).get("operClass", "").title(),
                 "grid": (j.get("location") or {}).get("gridsquare", "")}
    except Exception:
        missed = True
    if not r or not r["grid"]:
        try:
            b = second(call)
            if b:
                r = {**b, **{k: v for k, v in (r or {}).items() if v}}
        except Exception:
            missed = True
    if missed and not (r and r["grid"]):                      # ask again next time, rather than remember half an answer
        if r or old:
            return r or old                                   # months old, but better than nothing
        raise ValueError("Callsign lookup isn't reachable right now.")
    return _keep(r or {"call": call, "found": False})
