"""The end of the day: save everything, put the radio back, turn it off. And picking up again next time."""
import datetime
import threading
import time

from . import config, guard
from .errors import Busy
from .radio import MODES, RadioError
from .session import session_for

NAMES = {v: k for k, v in MODES.items()}


class Finish:
    def finish_init(self):
        self.session = session_for(self.radio, self.log, self.tasks, self.cfg)
        self.started = time.time()
        self.fin = {"stage": "", "text": "", "done": [], "bad": [], "summary": {}}
        self.reading = False
        r = config.load_json("resume.json", None)
        self._resume_line = "" if not r else (
            f"{r['freq'] / 1e6:.4f} MHz, " + (r["job"].get("mode") or {"sstv": "pictures"}.get(r["job"]["kind"]) or r["mode"]))

    def adopt_radio(self):
        """Called as soon as the radio connects, before anything may change it."""
        self.reading = True
        try:
            self.session.begin()
        finally:
            self.reading = False

    # -- where you were
    def save_mine(self):
        s = self.st
        if not (s["radio"] and s["freq"]):
            return
        job = {"ft8": {"kind": "ft8", "mode": self.slot_mode}, "text": {"kind": "text", "mode": self.txt.get("mode")},
               "sstv": {"kind": "sstv"}, "cw": {"kind": "cw"}}.get(self.activity, {"kind": "voice"})
        keep = {k: v for k, v in self.controls.items() if v is not None and k in self.radio.controls and k not in ("lock", "split", "clar")}
        config.save_json("resume.json", {"t": time.time(), "freq": s["freq"], "mode": s["mode"], "power": s["power"],
                                         "controls": keep, "job": job})

    def resume(self):
        """Back to where you left off. Only listens."""
        self._resume_line = ""
        r = config.load_json("resume.json", None)
        if not r:
            raise Busy("There's nothing saved from last time yet.")
        self._need_idle(); self._need_radio()
        k, band = r["job"]["kind"], guard.band_of(r["freq"])
        if k == "ft8":
            self.ft8_start(band, r["job"]["mode"], r["freq"])
        elif k == "text" and r["job"]["mode"] != "CW":
            self.text_start(r["job"]["mode"], band, r["freq"])
        elif k == "cw" or r["job"].get("mode") == "CW":
            self.cw_start(band, r["freq"])
        elif k == "sstv":
            self.sstv_start(band)
        elif r["mode"] in NAMES:
            self.radio.set_mode(r["mode"])
            self.radio.set_freq(r["freq"])
            self.radio.set_power(min(r["power"], self.cfg["digital_top"]) if r["mode"].startswith("DATA") else r["power"]) if r["power"] else None
        for name, v in r["controls"].items():
            try:
                if name in self.radio.controls and self.radio.get_control(name) != v:
                    self.set_control(name, v)
            except (RadioError, ValueError):
                if not self.radio.connected:
                    raise
        self.log("Back to where you left off.", "good")

    def today(self):
        day = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        since = datetime.datetime.fromtimestamp(day, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        q = [x for x in self.book.search(n=5000) if x["ts"] >= since and x["wrl"] != "imported"]
        mail = [m for m in config.load_json("winlink-sessions.json", []) if m["t"] >= day]
        far = max((dict(x, **self.places.describe(x["call"], x["grid"])) for x in q), key=lambda x: x["km"] or 0, default=None)
        return {"contacts": len(q), "calls": [x["call"] for x in q][:30], "minutes": round((time.time() - self.started) / 60),
                "heard": sum(h["t"] >= day for h in self.heard.values()), "mail": sum(m["ok"] for m in mail), "received": sum(m["got"] for m in mail),
                "far": {"call": far["call"], "km": far["km"], "exact": far["exact"]} if far and far["km"] else None}

    # -- power off
    def finish_start(self, off=True, anyway=False):
        if self.fin["stage"] == "working":
            raise Busy("Already shutting down.")
        if self.reading:
            raise Busy("The radio's settings are still being read. Try again in a few seconds.")
        self.fin = {"stage": "working", "text": "Saving today", "done": [], "bad": [], "summary": {}}
        threading.Thread(target=self._finish, args=(off, anyway), daemon=True).start()

    def _finish(self, off, anyway):
        try:
            self.fin.update(self.finish(off, anyway))
        except Exception as e:
            self.fin.update(stage="problem", text=str(e))
            self.log(f"Power off stopped: {e}", "error")

    def finish(self, off=True, anyway=False):
        """Order matters: silence first, then save, restore, check, and only then switch off."""
        if not anyway:
            self.save_mine()
        if self.activity != "idle":
            self.stop_all()
        if self.activity != "idle":
            raise Busy("Something is still running. Press Stop transmitting, then try again.")
        self.ptt.close()
        summary = self.today()
        days = config.load_json("days.json", {})
        days[time.strftime("%Y-%m-%d")] = summary
        config.save_json("days.json", dict(sorted(days.items())[-400:]))
        b = config.DIR / "backups"
        b.mkdir(exist_ok=True)
        (b / f"log-{time.strftime('%Y%m%d')}.adi").write_text(self.book.adif(self.cfg["mycall"], self.cfg["grid"]), encoding="utf-8")
        for f in sorted(b.glob("log-*.adi"))[:-30]:
            f.unlink()
        done, bad, on = [], [], True
        if self.radio.connected and self.session.ready:
            self.fin["text"] = "Putting the radio back"
            self.reading = True                       # nothing else may use the radio now
            self.want_radio = False
            try:
                done, bad = self.session.restore()
                for name, old, new in done:
                    self.log(f"Put back {name}: {old} to {new}")
                if bad and not anyway:
                    raise RadioError("These did not go back: " + ", ".join(bad) + ". The radio is still on and nothing is lost.")
                if off:
                    self.fin["text"] = "Turning the radio off"
                    on = not self.radio.switch_off()
                if not bad:
                    self.session.close()
            except Exception:
                self.want_radio = self.session.ready
                raise
            finally:
                self.reading = False
            self.radio.close()
            text = ("The radio is back the way it was" if not bad else "The radio is back except for " + ", ".join(bad)) + (" and turned off." if not on else ". Now turn it off with its own power button." if off
                                                           else ". It's still on, and this app has let go of it.")
        elif config.load_json("radio-session.json", {}).get("open"):
            text = "The radio isn't connected, so it couldn't be put back yet. Its settings are saved. Next time it's plugged in, power off from here."
        else:
            text = "Today is saved. No radio was connected."
        self.want_radio = False
        self.st.update(radio=False, tx=False, radio_msg="Finished for today.")
        self.log(text, "good")
        return {"stage": "done", "text": text, "done": done, "bad": bad, "summary": summary}

    def radio_on(self):
        """Start again after powering off, or just reconnect."""
        if self.radio.connected:
            return
        try:
            self.radio.switch_on()
        except (RadioError, OSError):
            pass                                      # it may already be on, or need its own button
        self.fin = {"stage": "", "text": "", "done": [], "bad": [], "summary": {}}
        self.st["radio_msg"] = "Waiting for the radio. If it's still dark, press its power button."
        self.started, self.want_radio = time.time(), True
