"""Working a chosen station: waits until it can be called, calls, and logs. Plus what is still needed, and alerts."""
import pathlib
import time
import wave

from . import config, feeds, ft8, online
from .errors import Busy
from .places import grid_to_ll

HUNT_FOR = 20 * 60        # seconds; the hunt list never calls for longer than this without being asked again


class Hunt:
    def hunt_init(self):
        self.hunting, self.logged, self.clock = [], {}, None
        self._told, self._needs, self._needs_at, self._told_at = {}, None, 0.0, 0.0

    def hunt_add(self, call, first=True):
        self._ft8_ready()
        call = call.strip().upper()
        if call == self.cfg["mycall"]:
            raise Busy("That's your own callsign.")
        if not (3 <= len(call) <= 11 and call.replace("/", "").isalnum() and any(c.isdigit() for c in call)):
            raise Busy("That doesn't look like a callsign.")
        self.hunting = [h for h in self.hunting if h["call"] != call]
        self.hunting.insert(0 if first else len(self.hunting), {"call": call, "until": time.time() + HUNT_FOR, "tries": 0, "state": "Waiting to hear them"})
        for d in reversed(self.decodes):              # heard in the last two turns: no need to wait
            if d.get("call") == call and self._callable(d) and self.now() - d["t"] < 2.2 * ft8.MODES[self.slot_mode]["slot"]:
                if not self.tx_on:
                    self._hunt_call(self.hunting[0] if first else self.hunting[-1], d)
                break

    def hunt_drop(self, call=""):
        self.hunting = [h for h in self.hunting if call and h["call"] != call]
        if self.tx_on and (not call or self.qso.dx == call):
            self.stop_tx("Stopped calling " + (call or self.qso.dx))

    @staticmethod
    def _callable(d):
        """Calling CQ, calling me, or just finishing with somebody."""
        return d["cq"] or d["to_me"] or d["text"].split()[-1] in ("73", "RR73", "RRR")

    def _hunt_call(self, h, d):
        h["tries"] += 1
        h["state"] = "Calling"
        self.ft8_answer(d)

    def _hunt_step(self, got):
        """After each decode. Calls the first person on the list who is free."""
        self.hunting = [h for h in self.hunting if h["until"] > time.time()]
        if self.tx_on:
            return
        for h in list(self.hunting):
            d = next((x for x in got if x["call"] == h["call"]), None)
            if not d:
                h["state"] = "Listening for them" if h["tries"] == 0 else "No answer yet. Listening for them"
            elif h["tries"] >= 4:
                h["state"] = "They didn't answer after four rounds"
            elif not self._callable(d):
                h["state"] = "Heard them. They're talking to someone else"
            else:
                return self._hunt_call(h, d)

    def note_logged(self, call, i):
        self.hunting = [h for h in self.hunting if h["call"] != call]
        self.logged = {"call": call, "id": i, "t": time.time()}
        self._needs = None

    # -- where someone is
    def locate(self, call, grid=""):
        """The best grid known for a station, and where it came from. What they send on the air always wins."""
        home = "/" not in call                                # W1AW/7 isn't at the license address
        tries = [("they sent it", grid), ("you set it", self.cfg["known"].get(call)), ("heard on the air", self.heard.get(call, {}).get("grid")),
                 ("from your log", self.needs()["grids"].get(call)), ("their license address", online.cached_grid(call) if home else "")]
        good = [(s, g) for s, g in tries if g and grid_to_ll(g)]
        if not good:
            return {**self.places.describe(call), "at": "", "at_from": ""}
        src, g = good[0]
        src, g = next(((s, x) for s, x in good if len(x) > len(g) and x[:4].upper() == g[:4].upper()), (src, g))
        return {**self.places.describe(call, g), "at": g, "at_from": src}

    # -- what's new
    def needs(self):
        if self._needs is None or time.time() - self._needs_at > 60:
            q = self.book.search(n=100000)
            self._needs = {"country": {self.places.describe(x["call"])["country"] for x in q}, "state": {x["state"] for x in q if x["state"]},
                           "grid": {x["grid"][:4].upper() for x in q if x["grid"]}, "park": {p for x in q for p in (x["park"] or "").split(",")},
                           "call": {x["call"] for x in q}, "grids": {x["call"]: x["grid"] for x in reversed(q) if x["grid"]}}
            self._needs_at = time.time()
        return self._needs

    def whats_new(self, s):
        """The best reason to work this station, or ''."""
        n = self.needs()
        loc = s.get("loc", "")
        state = loc[3:5] if loc.startswith("US-") and len(loc) == 5 else ""
        if s.get("country") and s["country"] not in n["country"]:
            return "country"
        if state and state not in n["state"]:
            return "state"
        if s.get("park") and s["park"] not in n["park"]:
            return "park"
        if s.get("grid") and s["grid"][:4].upper() not in n["grid"]:
            return "grid"
        return ""

    def consider_alert(self, s, where):
        watch = [w for w in self.cfg["watch"].upper().replace(",", " ").split() if w]
        hit = any(w in s["call"] or w in s.get("park", "") for w in watch)
        settled = len(self.needs()["call"]) >= 25             # with a short log nearly everything is new
        why = "On your watch list" if hit else "" if not settled or time.time() - self._told_at < 60 else "New country: " + s["country"] if self.cfg["alert_country"] and s.get("new") == "country" else \
            "New state: " + s["loc"][3:5] if self.cfg["alert_state"] and s.get("new") == "state" else ""
        if why and time.time() - self._told.get(s["call"], 0) > 1800:
            self._told[s["call"]] = self._told_at = time.time()
            self.log(f"{s['call']} {where}. {why}.", "alert")
            self.notify(f"{s['call']} {where}", why)

    def clear_spot(self):
        """The widest quiet place in the passband, from what was heard in the last four turns."""
        T = ft8.MODES[self.slot_mode]["slot"]
        w = ft8.MODES[self.slot_mode]["width"]
        busy = sorted(d["freq"] for d in self.decodes if not d.get("tx") and self.now() - d["t"] < 4.5 * T)
        edges = [400 - w, *[f for f in busy if 400 <= f <= 2500], 2500 + w]
        a, b = max(zip(edges, edges[1:]), key=lambda p: p[1] - p[0])
        config.update(self.cfg, {"ft8_tone": (a + b) // 2})
        return self.cfg["ft8_tone"]

    # -- recorder
    def recorder(self, on):
        """Listen through the laptop while on voice, so a contact can be kept or its signal seen."""
        if on:
            self._need_radio()
            self.rx.start()
        elif self.activity == "idle":
            self.rx.stop()

    def record_save(self, seconds):
        if not self.rx.alive():
            raise Busy("Turn on the recorder first.")
        y, _ = self.rx.fresh(self.rx.count - 12000 * max(5, min(125, seconds)))
        d = config.DIR / "recordings" if config.TESTING or "sim" in str(config.DIR) else pathlib.Path.home() / "Music" / "ham891"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.st['freq'] / 1e6:.4f}.wav"
        with wave.open(str(f), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(12000)
            w.writeframes(y.tobytes())
        return {"path": str(f), "seconds": round(len(y) / 12000)}

    # -- filling in names and states for the log
    def _fill_loop(self):
        while not self.quit.wait(4):
            if not self.cfg["fill_log"] or config.TESTING:
                continue
            q = self.book.unfilled()
            if not q:
                continue
            try:
                found = self.details(q["call"], q["park"])
            except ValueError:
                self.quit.wait(60)
                continue
            self.book.edit(q["id"], quiet=q["filled"] == "wrl", filled=1, **{k: q[k] or found[k] for k in ("name", "state", "grid")})      # one logged on WRL is only completed here
            self._needs = None

    def listed(self, call):
        """Whether public license records cover this station. Asking about others only wastes time."""
        c = self.places.country(online.base_call(call))
        return not c or c["country"] in online.LISTED

    def details(self, call, park=""):
        """A station's name from the license records, and where it was: in the park, or at home if it wasn't portable. ValueError if that can't be reached now."""
        r = online.lookup(call) if self.listed(call) and online.base_call(call) else {}
        ref = next((x for x in (park or "").split(",") if x and online.kind_of(x) == "POTA"), "")
        try:
            at = feeds.park(ref) if ref else {} if "/" in call or park else r
        except feeds.NotFound:
            at = {}
        return {"name": r.get("name", ""), "state": at.get("state", ""), "grid": at.get("grid", "")}
