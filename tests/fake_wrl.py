"""A stand-in for World Radio League that follows its API document: refuses what it refuses, and changes only the fields it's sent."""
import json
import re
import threading
import uuid
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

SPEC = json.loads((Path(__file__).parent / "wrl_fields.json").read_text())
BANDS = {"160m": 160, "80m": 80, "40m": 40, "20m": 20, "15m": 15, "10m": 10, "6m": 6, "2m": 2, "1.25m": 1.25, "70cm": .7}
PLACES = {"US-0001": ["POTA"], "US-0002": ["POTA"], "US-0662": ["POTA"], "KFF-0662": ["WWFF"], "W7M/BE-001": ["SOTA"], "NA-001": ["IOTA"], "XX-0009": ["POTA", "WWFF"]}
LONGEST = {"rstSent": 10, "rstRcvd": 10, "txPwr": 20, "notes": 2000, "name": 255, "state": 50, "programId": 64}
VOICE = {"SSB", "USB", "LSB"}
when = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))


class No(Exception):
    def __init__(self, status, code, message, **more): self.args_ = status, {"code": code, "message": message, **more}


class FakeWrl:
    def __init__(self):
        self.contacts, self.calls, self.down, self.on_call = {}, [], None, None
        outer = self

        class H(BaseHTTPRequestHandler):
            def _go(self):
                u, n = urlsplit(self.path), int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                outer.calls.append((self.command, u.path, body))
                try:
                    if outer.down: raise No(*outer.down)
                    status, out = outer.answer(self.command, u.path, {k: v[0] for k, v in parse_qs(u.query).items()}, body)
                except No as e:
                    status, out = e.args_[0], {"data": None, "meta": None, "error": e.args_[1]}
                if outer.on_call: outer.on_call(self.command, body)      # something happening here while the answer is on its way
                b = json.dumps(out).encode()
                self.send_response(status); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            do_GET = do_POST = do_PATCH = do_DELETE = _go
            def log_message(self, *a): pass
        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self): self.server.shutdown(); self.server.server_close()

    def check(self, c, which):
        s = SPEC[which]
        for k, v in c.items():
            if k not in s["fields"]: raise No(400, "VALIDATION_ERROR", f"Unknown field {k}", field=k)
            if s["types"][k] == "string" and not isinstance(v, str): raise No(422, "VALIDATION_ERROR", f"{k} must be text", field=k)
            if len(str(v)) > LONGEST.get(k, 10**6): raise No(422, "VALIDATION_ERROR", f"{k} is too long", field=k)
        for k in s["required"]:
            if c.get(k) in (None, ""): raise No(422, "VALIDATION_ERROR", f"{k} is required", field=k)
        if "band" in c and c["band"] not in BANDS: raise No(422, "VALIDATION_ERROR", "Not a band we recognise", field="band")
        for k in ("gridsquare", "myGridsquare"):
            if k in c and not re.fullmatch(r"[A-Ra-r]{2}(\d\d([A-Xa-x]{2}(\d\d)?)?)?", c[k]): raise No(422, "VALIDATION_ERROR", f"{k} isn't a locator", field=k)
        for side in ("theirActivities", "myActivities"):
            for a in c.get(side) or []:
                at = PLACES.get(a["ref"], [])
                if not at or a.get("type") and a["type"] not in at: raise No(422, "UNKNOWN_ACTIVITY_REFERENCE", f"{a['ref']} isn't known")
                if len(at) > 1 and not a.get("type"): raise No(422, "AMBIGUOUS_ACTIVITY_REFERENCE", f"{a['ref']} could be {' or '.join(at)}")

    def store(self, c, **new):
        c = {**c, **{k: v for k, v in new.items() if k not in ("programId", "logbookId")}}
        for side in ("theirActivities", "myActivities"):
            c[side] = [{"type": a.get("type") or PLACES[a["ref"]][0], "ref": a["ref"], "isPrimary": i == 0} for i, a in enumerate(c.get(side) or [])]
        if isinstance(c.get("band"), str): c["band"] = BANDS[c["band"]]
        c["call"], c["timestamp"] = c["call"].upper(), when(c["timestamp"]).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.contacts[c["id"]] = c
        return c

    def add(self, **c):
        """A contact logged on the WRL site or phone app."""
        base = {"id": str(uuid.uuid4()), "stationCallsign": "KD7XAB", "myGridsquare": "DN36qt", "freq": 14.26, "band": 20, "mode": "SSB", "rstSent": "59", "rstRcvd": "59",
                "txPwr": None, "notes": None, "name": None, "state": None, "gridsquare": None, "qth": None, "updatedAt": None}
        return self.store({**base, **c})

    def answer(self, method, path, q, body):
        if path == "/v1/me": return 200, {"data": {"defaultLogbook": {"logbookId": "b" * 36, "resolution": "sole"}}}
        if path == "/v1/logbooks": return 200, {"data": [{"id": "b" * 36, "name": "Home", "isLocked": False}]}
        if path == "/v1/contacts" and method == "GET":
            rows = sorted(self.contacts.values(), key=lambda c: c["timestamp"], reverse=True)
            if q.get("since"): rows = [c for c in rows if when(c["timestamp"]) >= when(q["since"])]
            at = int(q.get("cursor", 0)); n = int(q["limit"])
            return 200, {"data": rows[at:at + n], "meta": {"nextCursor": str(at + n) if at + n < len(rows) else None}}
        if path == "/v1/contacts":
            self.check(body, "ContactCreate")
            fam = lambda m: "SSB" if m in VOICE else m
            for c in self.contacts.values():
                if c["call"] == body["call"].upper() and c["band"] == BANDS[body["band"]] and fam(c["mode"]) == fam(body["mode"]) and abs(when(c["timestamp"]) - when(body["timestamp"])) <= timedelta(minutes=15):
                    raise No(409, "DUPLICATE_CONTACT", "Already logged", existingContactId=c["id"])
            return 201, {"data": self.store({"id": str(uuid.uuid4())}, **body)}
        c = self.contacts.get(path.rsplit("/", 1)[1])
        if not c: raise No(404, "NOT_FOUND", "No such contact.")
        if method == "PATCH":
            self.check(body, "ContactUpdate"); return 200, {"data": self.store(c, **body)}
        if method == "DELETE": del self.contacts[c["id"]]; return 200, {"data": {"id": c["id"], "deleted": True}}
        return 200, {"data": c}
