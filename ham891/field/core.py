"""Everything on the VHF/UHF and field side, behind the app's own server. Shares only settings, log lines and progress with HF."""
import collections
import json
import pathlib
import re
import socket
import threading
import time

from .. import config, online
from ..places import grid_to_ll, ll_to_grid, path
from . import aprs, binder, export, forms, jobs, script
from . import links, mesh
from .ble import LinkError
from .civ import CivError, CivLink, Control
from .desk import CALL, PRECEDENCE, Desk
from .uvl import COUNT, CTCSS, Image, POWER, Programmer, RadioError, SIZE, from_chirp

DEFAULTS = {"radio": "", "kiss_host": "localhost:8001", "kiss_port": "", "kiss_baud": 9600, "aprs_mhz": 144.39, "ssid": 7, "symbol": "/[", "comment": "Grayline", "path": "WIDE1-1,WIDE2-1", "lat": None, "lon": None, "minutes": 30, "auto": False, "address": "", "internet": False, "radius": 150, "side": "ask", "classic": "", "control": True, "aprs_side": "B", "map": "satellite"}
RADIOS = {"uvl15w": "UVL-15W", "kiss_ble": "Bluetooth TNC", "kiss_serial": "TNC", "kiss_tcp": "TNC", "": "radio"}
GAP, RETRY = 10, (30, 60, 120)     # seconds between any two packets; waits before a message is sent again
MEMORY_APRS = 0xD528               # where the radio keeps its APRS frequency (seen on firmware 3.12)


class Problem(Exception):
    """Shown to the user."""


class Field:
    def __init__(self, cfg, log, tasks, save_file, sim=False, link=None):
        self.cfg, self.log, self.tasks, self.save_file, self.sim = cfg, log, tasks, save_file, sim
        self.dir = config.DIR / "field"
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.vault = config.DIR / "uvl15w"
        kept = config.load_json("field.json", {})
        self.set = {**DEFAULTS, **{k: v for k, v in kept.items() if k in DEFAULTS}}
        if "radio" not in kept and (kept or link or sim or cfg.get("first_station")):
            self.set["radio"] = "uvl15w"                # the only radio there was before Setup asked
        self.desk, self.binder = Desk(self.dir / "field.db"), binder.Binder(self.dir)
        from .sim import SimCiv, SimLink
        self._given = link or (SimLink if sim else None)
        self.link = self._make_link()
        self.prog, self.kiss = Programmer(lambda b: self.link.write(b)), aprs.Kiss()
        self.pretend = isinstance(self.link, SimLink)
        self.civ = SimCiv(self.link) if self.pretend else CivLink()
        self.ctl, self.tuned, self.ctl_msg, self.ctl_at, self._ctl = Control(self.civ, 0 if self.pretend else .12), [0, 0], "", 0.0, threading.Lock()
        self.want, self.busy, self.msg, self.firmware = False, "", "", ""
        self.heard, self.packets = {}, collections.deque(maxlen=300)
        self.beacon_on, self.next_beacon, self.sent, self.last_tx, self.last_rx = False, 0.0, 0, 0.0, 0.0
        self.pending, self.seen_msgs = {}, collections.OrderedDict()
        self.unlocked, self.fresh = 0.0, None            # writing is locked at every start; fresh is what was just read
        self._num, self._tx, self._quit = int(time.time()) % 900, threading.Lock(), threading.Event()
        self._net, self.net_msg = None, ""
        self._work, self.retry_at = threading.Lock(), 0.0
        self.image = self._latest()
        self.mesh = mesh.Mesh(self.dir, self.here, log, tasks, sim, self._taken)
        self.features()
        threading.Thread(target=self._loop, daemon=True).start()

    def on(self, name):
        return name not in self.cfg.get("off", [])

    def features(self):
        """Parts that were turned off stop working, not just showing."""
        if not self.on("aprs"):
            self.stop()
            if self.want:
                self.disconnect()
            if self._net:
                self._net.set()
                self._net, self.net_msg = None, ""
        elif self.set["internet"]:
            self._internet()
        if not self.on("mesh") and self.mesh.want:
            self.mesh.disconnect()

    def _taken(self):
        """Ports that belong to the HF radio or the VHF TNC."""
        from .. import detect
        r = self.cfg.get("rig") or {}
        out = [r.get("port"), r.get("ptt_port"), self.set["kiss_port"] if self.set["radio"] == "kiss_serial" else ""]
        out += [p["stable"] for p in detect.ports() if not r.get("kind") or r.get("ptt_port") == "auto" if "CP2102N" in p["stable"] + p["text"]]     # could be the HF interface, and opening that could key the radio
        return [x for x in out if x and x != "auto"]

    def _make_link(self):
        if self._given:
            return self._given(self._bytes, self._lost)
        return links.make(self.set["radio"], self._bytes, self._lost, self.set)

    @property
    def uvl(self):
        """The UVL-15W has channels, settings and live tuning. Other radios here only send and hear packets."""
        return self.set["radio"] == "uvl15w"

    @property
    def radio_name(self):
        return RADIOS.get(self.set["radio"], "radio")

    @property
    def aprs_hz(self):
        return round(self.set["aprs_mhz"] * 1e6)

    def settings_changed(self):
        """Setup on the HF side changed the callsign or place."""
        if self._net:
            self._net.set()
            self._net, self.net_msg = None, ""
        self.features()

    def close(self):
        self._quit.set()
        self.mesh.close()
        self.want = self.beacon_on = False
        self.pending.clear()
        self.civ.close()
        self.link.close()

    def save(self, **v):
        self.set.update(v)
        config.save_json("field.json", self.set)

    @property
    def me(self):
        return self.cfg["mycall"] + (f"-{self.set['ssid']}" if self.set["ssid"] else "")

    def here(self):
        return (self.set["lat"], self.set["lon"]) if self.set["lat"] is not None else grid_to_ll(self.cfg["grid"])

    # ---- link
    def connect(self):
        if self.link.connected:
            return
        if not self.set["radio"]:
            raise Problem("Choose your VHF or UHF radio in Settings first.")
        if not self._work.acquire(blocking=False):
            raise Problem("Already working with the radio.")
        self.want, self.busy, self.msg = True, "connect", f"Looking for the {self.radio_name}"
        self.tasks.set("uvl", self.radio_name, "Looking for the radio" + (" over Bluetooth" if self.set["radio"] in ("uvl15w", "kiss_ble") else ""))
        try:
            f = self.link.connect(self.set["address"] or None)
            if self.set["radio"] in ("uvl15w", "kiss_ble"):
                self.save(address=f["address"])
            if not self.uvl:
                self.msg, self.firmware = "", ""
                self.tasks.end("uvl", f"Connected to {f['name']}.")
                return
            time.sleep(0 if self.sim else .5)
            self.firmware = self.prog.identify()["firmware"]
            self.msg, self.ctl_at = "", 0.0             # live control opens within a second
            self.tasks.end("uvl", f"Connected. Firmware {self.firmware}.")
        except (LinkError, RadioError) as e:
            self.link.close()
            self.want, self.msg = False, str(e)
            self.tasks.end("uvl", str(e), ok=False)
            raise Problem(str(e))
        finally:
            self.busy = ""
            self._work.release()

    def disconnect(self):
        self.want = self.beacon_on = False
        self.pending.clear()
        self.civ.close()
        self.link.close()
        self.msg, self.tuned = "", [0, 0]

    def _lost(self):
        if self.want and self.busy not in ("read", "write"):
            self.msg = "The radio went out of range or turned off. Trying again."
            self.log(f"The {self.radio_name} disconnected.", "warn")

    def _bytes(self, b):
        self.last_rx = time.time()
        if self.busy in ("connect", "read", "write"):
            self.prog.feed(b)
        if self.busy in ("read", "write"):
            return                                      # memory contents, not packets
        for p in self.kiss.feed(b):
            q = aprs.unax25(p)
            if q:
                self._packet(q, "radio")

    # ---- live control: what the radio is tuned to
    def _control(self):
        """Opens the control link when the radio is connected. The rest works without it."""
        if not self.uvl or self.civ.connected or not self.set["control"]:
            return
        self.ctl_at = time.time() + 45
        a = "SIM" if self.pretend else self.set["classic"] or self.link.classic()
        if not a:
            self.ctl_msg = "Live control wasn't found. On the radio, turn Bluetooth off and on, then connect again."
            return
        try:
            self.civ.connect(a)
            self.tuned, self.ctl_msg, self.ctl.side, self.ctl_at = self.ctl.freqs(), "", "", time.time() + 3
            if a != self.set["classic"] and not self.pretend: self.save(classic=a)
        except CivError as e:
            self.civ.close()
            self.ctl_msg = str(e)

    def _live(self):
        self._need()
        self._need_uvl()
        if self.busy:
            raise Problem("Wait until the radio's memory is done.")
        if not self.civ.connected:
            self._control()
        if not self.civ.connected:
            raise Problem(self.ctl_msg or "Live control is off. Turn it on in Settings.")

    def _drive(self, f):
        self._live()
        with self._ctl:
            try:
                r = f()
                self.tuned = self.ctl.freqs()
                return r
            except CivError as e:
                raise Problem(str(e))

    def tune(self, mhz, side=""):
        hz = round(float(str(mhz).replace(",", ".")) * 1e6)
        if not (108_000_000 <= hz < 174_000_000 or 400_000_000 <= hz < 520_000_000):
            raise Problem("The radio covers 108 to 174 and 400 to 520 MHz.")
        def f():
            if side: self.ctl.pick(side)
            self.ctl.tune(hz)
        self._drive(f)
        ham = 144e6 <= hz <= 148e6 or 420e6 <= hz <= 450e6
        return {"note": f"{hz / 1e6:.4f} MHz. No repeater offset or tone is set, so talk here only on simplex." if ham else f"{hz / 1e6:.4f} MHz. Listen only: it's outside the ham bands."}

    def go_channel(self, n, side=""):
        c = self.image.channel(int(n)) if self.image and 0 <= int(n) < COUNT else None
        if not c:
            raise Problem("Read the radio first, so Grayline knows its channels.")
        def f():
            if side: self.ctl.pick(side)
            if self.ctl.memory(c["n"], c["rx"]): return True
            self.ctl.tune(c["rx"])
            return False
        if self._drive(f):
            return {"note": f"{c['name']} is up."}
        plain = c["tx"] == c["rx"] and not c["tone"] or c["rxonly"]
        return {"note": f"Tuned to {c['name']}." if plain else f"You can hear {c['name']}, but its offset and tone aren't set. To talk, choose channel {c['n']} on the radio.", "listen": not plain}

    def aprs_ready(self):
        """True, False, or None when there's no way to know."""
        return self.aprs_hz in self.tuned if self.civ.connected and any(self.tuned) else None

    def aprs_switch(self):
        """Puts one side on the APRS frequency and leaves the other alone. Uses the radio's own APRS channel when it has one."""
        ch = next((c for c in (self.image.channels() if self.image else []) if c["rx"] == self.aprs_hz), None)
        def f():
            if self.aprs_hz in self.ctl.freqs(): return
            other = "A" if self.set["aprs_side"] == "B" else "B"
            self.ctl.pick(self.set["aprs_side"])
            try:
                if not (ch and self.ctl.memory(ch["n"], self.aprs_hz)): self.ctl.tune(self.aprs_hz)
            finally:
                self.ctl.pick(other)
        self._drive(f)
        if not self.aprs_ready():
            raise Problem(f"The radio didn't move to {self.set['aprs_mhz']:.3f}. Set it on the radio.")
        self.log(f"Side {self.set['aprs_side']} of the UVL-15W is on APRS.", "good")

    # ---- memory
    def _latest(self):
        for f in sorted(self.vault.glob("*.bin"), reverse=True) if self.vault.is_dir() else []:
            try:
                return Image(f.read_bytes())
            except (OSError, RadioError):
                continue
        return None

    def _keep(self, data):
        self.vault.mkdir(parents=True, exist_ok=True, mode=0o700)
        f, n = self.vault / time.strftime("%Y%m%d-%H%M%S.bin"), 1
        while f.exists():
            f, n = f.with_name(f"{f.stem.split('_')[0]}_{n}.bin"), n + 1
        f.touch(mode=0o600)
        f.write_bytes(data)
        return f

    def _need(self):
        if not self.link.connected:
            raise Problem(f"Connect the {self.radio_name} first.")

    def _need_uvl(self):
        if not self.uvl:
            raise Problem("Only the UVL-15W can be tuned and programmed from here. Do that on the radio.")

    def _job(self, name, f):
        self._need()
        self._need_uvl()
        if not self._work.acquire(blocking=False):
            raise Problem("Already working with the radio.")
        self.busy = name
        self.civ.close()                                # the radio restarts after this, so control comes back on its own
        try:
            with self._tx:
                return f()
        except (LinkError, RadioError) as e:
            self.tasks.end("uvl", str(e), ok=False)
            raise Problem(str(e))
        finally:
            self.busy = ""
            self._work.release()

    def read(self):
        def f():
            self.tasks.set("uvl", "UVL-15W", "Reading and backing up the channels", 0)
            d = self.prog.read(lambda x: self.tasks.set("uvl", "UVL-15W", "Reading and backing up the channels", x))
            self._keep(d)
            self.image, self.fresh = Image(d), (time.time(), d)
            self.tasks.end("uvl", "Channels read and backed up. The radio restarts now.")
            return {"n": len(self.image.channels())}
        r = self._job("read", f)
        self._after_restart()
        return r

    def _after_restart(self):
        """The radio restarts after a read or write, which drops Bluetooth. The loop connects again."""
        self.link.close()
        self.msg, self.retry_at = "The radio is restarting. Grayline will reconnect.", time.time() + (0 if self.sim else 9)

    def unlock(self, word):
        if word != "WRITE":
            raise Problem("Type WRITE to unlock.")
        if not self.fresh or time.time() - self.fresh[0] > 1800:
            raise Problem("Read the radio first, so there is a fresh backup.")
        self.unlocked = time.time() + 900

    def compare(self, text):
        """What a channel file would change. Changes nothing."""
        L, bad = from_chirp(text)
        if not self.image:
            raise Problem("Read the radio first.")
        keys, out = ("rx", "tx", "tone", "rtone", "rxonly", "mode"), []
        for c in L:
            if not 0 <= c["n"] < COUNT:
                bad.append(c["name"] or str(c["n"])); continue
            old = self.image.channel(c["n"])
            if not 144e6 <= c["tx"] <= 148e6 and not 420e6 <= c["tx"] <= 450e6:
                c["rxonly"] = True
            if old:
                c["power"], c["name"] = old["power"], c["name"] or old["name"]
            what = "new" if not old else "same" if all(old[k] == c[k] for k in keys) else "changed"
            out.append({**c, "what": what, "old": old, "renamed": bool(old and old["name"] != c["name"])})
        return {"channels": out, "bad": bad}

    def write(self, channels, settings=None):
        if time.time() > self.unlocked:
            raise Problem("Writing to the radio is locked.")
        if not channels and not settings:
            raise Problem("Choose at least one change.")

        def f():
            say = lambda t: lambda x: self.tasks.set("uvl", "UVL-15W", t, x)
            if not self.fresh or time.time() - self.fresh[0] > 1800:
                raise RadioError("Read the radio again first. The last backup is too old.")
            before = self.fresh[1]
            new = Image(before)
            for c in channels:
                n = int(c["n"])
                if not 0 <= n < COUNT:
                    raise RadioError("Channel numbers run from 0 to 999.")
                new.put(n, c)
            for k, v in (settings or {}).items():
                new.set(k, v)
            self.prog.write(bytes(new.d), before, say("Writing to the radio. Keep it on"))
            self.unlocked, self.fresh = 0.0, None
            self.tasks.end("uvl", "Written. Read the radio again to check it.")
            self.log(f"Wrote {len(channels)} channels and {len(settings or {})} settings to the UVL-15W. Read it again to check.", "good")
        self._job("write", f)
        self._after_restart()

    # ---- hearing
    def _packet(self, q, via):
        p = aprs.parse(q)
        t = time.time()
        p.update(t=t, via=via)
        self.packets.append(p)
        call = p["call"]
        if p["kind"] in ("message", "ack", "rej") and p["to"] == self.me:
            self._message(p)
        if call == self.me:
            return
        old = self.heard.get(call, {"n": 0, "trail": []})
        new = {**old, **{k: v for k, v in p.items() if k not in ("raw", "to", "num") and (v != "" or k not in old)}, "n": old["n"] + 1}
        if p["kind"] in ("message", "ack", "rej"):
            new["text"], new["kind"] = old.get("text", ""), old.get("kind", "message")
        if p.get("ll"):
            if not old["trail"] or old["trail"][-1] != p["ll"]:
                new["trail"] = (old["trail"] + [p["ll"]])[-30:]
            h = self.here()
            if h:
                new["km"], new["deg"] = path(h, p["ll"])
            new["grid"] = ll_to_grid(*p["ll"])
        new["radio"] = t if via == "radio" else old.get("radio", 0)
        if p.get("gone"):
            self.heard.pop(call, None)
        else:
            self.heard[call] = new
        while len(self.heard) > 1500:
            self.heard.pop(min(self.heard, key=lambda c: self.heard[c]["t"]))

    def _message(self, p):
        if p["kind"] != "message":
            for i, m in list(self.pending.items()):
                if m["num"] == p["num"] and m["to"] == p["call"]:
                    self.desk.aprs_state(i, "Delivered" if p["kind"] == "ack" else "Refused")
                    del self.pending[i]
            return
        key = (p["call"], p["num"], p["text"])
        again = time.time() - self.seen_msgs.get(key, 0) < 3600
        self.seen_msgs[key] = time.time()
        while len(self.seen_msgs) > 500:
            self.seen_msgs.popitem(last=False)
        if not again:
            self.desk.aprs_add(p["call"], self.me, p["text"], p["num"], "Received")
            self.log(f"APRS message from {p['call']}: {p['text']}", "alert")

    def acknowledge(self, i):
        """Only when the operator presses it: the app never answers by itself."""
        m = self.desk.one("aprs", i)
        if m["state"] != "Received" or not m["num"]:
            raise Problem("That message doesn't need an answer.")
        self._send(aprs.message(m["frm"], "ack" + m["num"]))
        self.desk.aprs_state(i, "Confirmed")

    # ---- sending: only from a button, a message retry that a button started, or the timed beacon
    def _send(self, info):
        self._need()
        if not self.cfg["mycall"] or self.cfg.get("license") == "none":
            raise Problem("Sending needs a license and your callsign. Enter them in Settings, Open Setup.")
        if self.busy:
            raise Problem("Wait until the radio's memory is done.")
        if self.uvl and self.image and self.aprs_channel() and self.aprs_channel() != self.aprs_hz:
            raise Problem(f"The radio's own APRS frequency was {self.aprs_channel() / 1e6:.3f} MHz when it was last read, not {self.set['aprs_mhz']:.3f}. Fix that first.")
        if self.aprs_ready() is False:
            raise Problem(f"Neither side of the radio is on {self.set['aprs_mhz']:.3f}. Switch to APRS first.")
        with self._tx:
            wait = self.last_tx + GAP - time.time()
            if wait > 0:
                raise Problem(f"One moment. APRS is a shared channel, so wait {round(wait) or 1} more seconds.")
            p = aprs.ax25(self.me, info, [x for x in self.set["path"].split(",") if x])
            try:
                self.link.write(aprs.kiss(p))
            except LinkError as e:
                raise Problem(str(e))
            self.last_tx, self.sent = time.time(), self.sent + 1
        q = aprs.parse(aprs.unax25(p))
        q.update(t=time.time(), via="sent")
        self.packets.append(q)

    def aprs_channel(self):
        if not self.image or self.image.layout != 2:
            return 0
        f = int.from_bytes(self.image.d[MEMORY_APRS:MEMORY_APRS + 4], "big")
        return f if 136e6 <= f <= 480e6 else 0

    def beacon(self):
        h = self.here()
        if not h:
            raise Problem("Set your position first.")
        self._send(aprs.position(*h, self.set["symbol"], self.set["comment"]))
        self.next_beacon = time.time() + self.set["minutes"] * 60
        self.log(f"Sent my position as {self.me}.", "good")

    def message(self, to, text):
        self._num = self._num % 999 + 1
        num, to = str(self._num), to.strip().upper()
        info = aprs.message(to, text, num)
        self._send(info)
        i = self.desk.aprs_add(self.me, to, text.strip(), num, "Sent")
        self.pending[i] = {"to": to, "num": num, "info": info, "tries": 0, "next": time.time() + RETRY[0]}

    def stop(self):
        """Cancels everything waiting to go out."""
        had = self.beacon_on or self.pending
        self.beacon_on = False
        for i in list(self.pending):
            self.desk.aprs_state(i, "Stopped")
        self.pending.clear()
        if had:
            self.log("APRS sending stopped.", "warn")

    def _loop(self):
        while not self._quit.wait(1):
            try:
                self._turn(time.time())
            except (Problem, LinkError) as e:
                self.msg = str(e)
            except Exception as e:
                self.log(f"Field side: {type(e).__name__}: {e}", "error")
                self._quit.wait(5)

    def _turn(self, t):
        if self.want and not self.link.connected and not self.busy and t >= self.retry_at:
            self.retry_at = t + 20
            try:
                self.connect()
            except Problem:
                self.want = True                        # keep trying until they press Disconnect
            return
        if self.link.connected and not self.busy and self.set["control"] and self._ctl.acquire(blocking=False):
            try:
                if self.civ.connected:
                    if t >= self.ctl_at: self.ctl_at, self.tuned = t + 3, self.ctl.freqs()
                elif t >= self.ctl_at and not self.beacon_on: self._control()
            except CivError as e:
                self.ctl_msg, self.ctl_at = str(e), t + 10
            finally:
                self._ctl.release()
        if not self.link.connected or self.busy or t < self.last_tx + GAP:
            return
        for i, m in list(self.pending.items()):
            if t >= m["next"]:
                if m["tries"] >= len(RETRY) - 1:
                    self.desk.aprs_state(i, "No answer")
                    self.pending.pop(i, None)
                    continue
                m["tries"] += 1
                m["next"] = t + RETRY[m["tries"]]
                self._send(m["info"])
                self.desk.aprs_state(i, f"Sent {m['tries'] + 1} times")
                return
        if self.beacon_on and t >= self.next_beacon:
            self.beacon()

    # ---- the internet feed: receive only
    def _internet(self):
        if self._net or self.sim or not self.on("aprs"):
            return
        stop = self._net = threading.Event()

        def run():
            while not stop.is_set() and not self._quit.is_set():
                h = self.here()
                if not h or not self.cfg["mycall"]:
                    self.net_msg = "The internet feed needs your callsign and grid square. Enter them in Settings, Open Setup."
                    return
                try:
                    self.net_msg = "Connecting to the internet feed"
                    with socket.create_connection(("rotate.aprs2.net", 14580), 15) as s:
                        s.settimeout(90)
                        s.sendall(f"user {self.cfg['mycall']} pass -1 vers Grayline 1.0 filter r/{h[0]:.1f}/{h[1]:.1f}/{int(self.set['radius'])}\r\n".encode())
                        self.net_msg = "Internet feed is on"
                        f = s.makefile("rb")
                        while not stop.is_set() and not self._quit.is_set():
                            line = f.readline(1000)
                            if not line:
                                break
                            q = not line.startswith(b"#") and aprs.from_text(line)
                            if q:
                                self._packet(q, "internet")
                except OSError:
                    self.net_msg = "The internet feed isn't reachable. Trying again in a minute."
                stop.wait(60)
        threading.Thread(target=run, daemon=True).start()

    def settings(self, v):
        c = {}
        for k, x in v.items():
            if k == "ssid": c[k] = max(0, min(15, int(x)))
            elif k == "symbol" and x in aprs.SYMBOLS: c[k] = x
            elif k == "comment": c[k] = aprs.clean(x, 43)
            elif k == "minutes": c[k] = max(10, min(180, int(x)))
            elif k == "radius": c[k] = max(10, min(500, int(x)))
            elif k == "side" and x in ("ask", "hf", "field"): c[k] = x
            elif k == "path" and x in ("WIDE1-1,WIDE2-1", "WIDE1-1", "WIDE2-1", ""): c[k] = x
            elif k == "ll":
                c["lat"], c["lon"] = (None, None) if x is None else (max(-90.0, min(90.0, float(x[0]))), max(-180.0, min(180.0, float(x[1]))))
            elif k in ("internet", "control"): c[k] = bool(x)
            elif k == "map" and x in ("satellite", "topo", "plain"): c[k] = x
            elif k == "aprs_side" and x in ("A", "B"): c[k] = x
            elif k == "radio" and x in RADIOS: c[k] = x
            elif k == "kiss_host" and re.fullmatch(r"[\w.-]+:\d{1,5}", str(x).strip()): c[k] = str(x).strip()
            elif k == "kiss_port": c[k] = str(x)[:200]
            elif k == "kiss_baud" and int(x) in (1200, 4800, 9600, 19200, 38400, 57600, 115200): c[k] = int(x)
            elif k == "aprs_mhz" and 144 <= float(x) <= 148: c[k] = round(float(x), 4)
            elif k in ("kiss_host", "aprs_mhz"): raise Problem("Write an address like localhost:8001." if k == "kiss_host" else "Write a frequency from 144 to 148 MHz, like 144.390.")
        relink = any(k in c and c[k] != self.set[k] for k in ("radio", "kiss_host", "kiss_port", "kiss_baud"))
        if relink:
            if self.busy: raise Problem("Wait until the radio is done.")
            self.disconnect()
            if c.get("radio", self.set["radio"]) != self.set["radio"]: c["address"] = ""
        self.save(**c)
        if relink:
            self.kiss = aprs.Kiss()
            if not self.pretend: self.link = self._make_link()
        if c.get("control") is False: self.civ.close(); self.tuned = [0, 0]
        if "internet" in c or "radius" in c or "ll" in v:
            if self._net:
                self._net.set()
                self._net, self.net_msg = None, ""
            if self.set["internet"]:
                self._internet()

    # ---- calls, forms, binder
    def _look(self, call):
        def f():
            try:
                r = online.lookup(call)
                if r.get("found"):
                    self.desk.fill(call, r.get("name", ""), re.sub(r"\s*\d{5}.*$", "", r.get("town", "")))
            except Exception:
                pass                                    # no internet in the field is normal
        if not self.sim:
            threading.Thread(target=f, daemon=True).start()

    def form(self, kind, dep=None, net=None):
        if kind not in forms.FORMS:
            raise Problem("That form isn't available.")
        L, asked = self.desk.nets(), dep
        if net:                                         # a past net brings its own deployment, or none
            dep = self.desk.one("net", net)["dep"]
        d = None if net and not dep else self.desk.dep_view(dep)
        n = self.desk.net_view(net) if net else self.desk.net_view() or (self.desk.net_view(L[0]["id"]) if L else None)
        if net:
            d = d and {**d, "messages": []}
        if asked and not net:                          # a past deployment uses its own nets, never today's
            mine = self.desk.q("SELECT id FROM net WHERE dep=? ORDER BY id DESC LIMIT 1", asked)
            n = self.desk.net_view(mine[0]["id"]) if mine else None
        saved = None if net else (d or {}).get("forms", {}).get(kind)
        v = forms.prefill(kind, self.cfg, d, n, self.image.channels() if self.image and kind == "205" else [])
        if saved:                                      # typed text stays; the running logs stay current
            v.update({k: x for k, x in saved.items() if not (k == "log" and kind in ("214", "309", "211", "net") and not (d or {}).get("closed"))})
        return v

    def act(self, a, p):
        d = self.desk
        if a.startswith("mesh_"): return self.mesh.act(a, p)
        if a == "tune": return self.tune(p["mhz"], p.get("side", ""))
        elif a == "channel": return self.go_channel(p["n"], p.get("side", ""))
        elif a == "pick": self._drive(lambda: self.ctl.pick(p["side"]))
        elif a == "aprs_switch": self.aprs_switch()
        elif a == "edit": d.edit(p["table"], p["id"], p["values"])
        elif a == "add": return {"id": d.add(p["table"], p["parent"], p["values"])}
        elif a == "remove": return {"undo": d.remove(p["table"], p["id"])}
        elif a == "restore": d.restore(p["id"])
        elif a == "reopen": d.reopen(p["table"], p["id"])
        elif a == "my_job": d.my_job(p.get("tactical", ""), p.get("job", ""))
        elif a == "script_make": return {"steps": script.build(p.get("kind", ""), str(p.get("activity", ""))[:200], str(p.get("topic", ""))[:500], str(p.get("bulletins", ""))[:2000])}
        elif a == "script_read": return {"steps": script.parse(p["text"])}
        elif a == "script_save": return {"id": d.script_save(p["name"], p["steps"], p.get("id", 0))}
        elif a == "net_script": d.net_script(p["steps"])
        elif a == "net_step": d.net_step(p["n"])
        elif a == "net_said": d.net_said()
        elif a == "export":
            heard, ch = sorted(list(self.heard.values()), key=lambda s: -s["t"]), self.image.channels() if self.image else []
            n, b = export.everything(d, heard, ch) if p["kind"] == "all" else export.make(d, p["kind"], p.get("id", 0), p.get("format", "csv"), heard, ch)
            return {"path": self.save_file(n, b)}
        elif a == "packet":
            K = [k for k in p["kinds"] if k in forms.FORMS]
            if not K: raise Problem("Choose at least one form.")
            return {"path": self.save_file(f"Deployment packet {time.strftime('%Y%m%d-%H%M')}.pdf", forms.packet([(k, self.form(k, p.get("dep"))) for k in K]))}
        elif a == "connect": self.connect()
        elif a == "disconnect": self.disconnect()
        elif a == "read": return self.read()
        elif a == "unlock": self.unlock(p.get("word", ""))
        elif a == "lock": self.unlocked = 0.0
        elif a == "write": self.write(p["channels"], p.get("settings"))
        elif a == "compare": return self.compare(p["text"])
        elif a == "chirp":
            if not self.image: raise Problem("Read the radio first.")
            return {"path": self.save_file(f"UVL-15W-{time.strftime('%Y%m%d')}.csv", self.image.chirp_csv().encode())}
        elif a == "settings": self.settings(p["changes"])
        elif a == "beacon": self.beacon()
        elif a == "timed":
            if p["on"]:
                self._need(); self.beacon(); self.beacon_on = True
            else: self.beacon_on = False
        elif a == "message": self.message(p["to"], p["text"])
        elif a == "ack": self.acknowledge(p["id"])
        elif a == "stop": self.stop()
        elif a == "net_open": return {"id": d.open_net(p["name"], p.get("freq", ""), p.get("ncs") or self.cfg["mycall"], p.get("backup", ""), p.get("kind", "Directed"), (d.dep_now() or {}).get("id", 0) if p.get("dep", True) else 0, p.get("steps"))}
        elif a == "net_edit": d.net_edit(p)
        elif a == "net_close": return {"id": d.close_net()}
        elif a == "net_mark": d.mark(p["what"])
        elif a == "checkin":
            r = d.check_in(p["call"], **{k: p[k] for k in ("place", "tactical", "traffic", "notes", "name") if p.get(k)})
            if r.get("lookup"): self._look(p["call"].strip().upper())
            return r
        elif a == "checkin_edit": d.edit_in(p["id"], p)
        elif a == "checkout": d.check_out(p["id"], bool(p.get("back")))
        elif a == "checkin_remove": return {"undo": d.remove_in(p["id"])}
        elif a == "traffic": d.message(p.get("from", ""), p.get("to", ""), p["text"], p.get("prec", "R"))
        elif a == "traffic_done": d.message_done(p["id"], bool(p.get("undo")))
        elif a == "person":
            d.person(p["call"], **{k: p[k] for k in ("name", "town", "notes", "regular") if k in p})
            if CALL.fullmatch(p["call"].strip().upper()) and not p.get("name"): self._look(p["call"].strip().upper())
        elif a == "person_remove": d.forget(p["call"])
        elif a == "people_import": return {"n": d.import_people(p["text"])}
        elif a == "dep_open": return {"id": d.dep_open(p["name"], p.get("kind", ""), p.get("agency", ""), p.get("place", ""), self.cfg["mycall"], p.get("tactical", ""), p.get("role", "lead"), p.get("job", ""), p.get("boss", ""))}
        elif a == "dep_close": return {"id": d.dep_close()}
        elif a == "stage": d.stage(p["n"])
        elif a == "tick": d.tick(p["key"], bool(p["on"]), p.get("text", ""))
        elif a == "note": d.note(p["text"])
        elif a == "post": d.post(p)
        elif a == "post_seen": d.post_seen(p["id"], p.get("status", "On post"))
        elif a == "form_save": d.form_save(p["kind"], p["values"], p.get("dep"))
        elif a in ("form_pdf", "form_text"):
            if p["kind"] not in forms.FORMS: raise Problem("That form isn't available.")
            if a == "form_text": return {"text": forms.text(p["kind"], p["values"]), "title": forms.FORMS[p["kind"]][0]}
            return {"path": self.save_file(f"{forms.FORMS[p['kind']][0]} {time.strftime('%Y%m%d-%H%M')}.pdf", forms.pdf(p["kind"], p["values"]))}
        elif a == "binder_load":
            self.tasks.set("binder", "Field binder", "Reading the PDF")
            try:
                n = self.binder.load(name=str(p.get("name") or ""))
                self.tasks.end("binder", f"{n} pages ready.")
                return {"n": n}
            except binder.BinderError as e:
                self.tasks.end("binder", str(e), ok=False)
                raise Problem(str(e))
        else: raise ValueError("unknown action")
        return {}

    def get(self, what, q):
        d, t = self.desk, time.time()
        if what.startswith("mesh"): return self.mesh.get(what, q)
        if what == "state":
            n, dep = d.net_now(), d.dep_now()
            late = d.q("SELECT COUNT(*) AS n FROM post WHERE t_out=0 AND dep=? AND seen+every*60<?", dep["id"], t)[0]["n"] if dep else 0
            return {"connected": self.link.connected, "want": self.want, "busy": self.busy, "msg": self.msg, "firmware": self.firmware, "me": self.me, "set": self.set, "here": self.here(), "uvl": self.uvl, "radio": self.radio_name, "aprs_want": self.aprs_hz,
                    "beacon": self.beacon_on, "next": self.next_beacon if self.beacon_on else 0, "sent": self.sent, "tx": t - self.last_tx < 2, "waiting": len(self.pending), "heard": len(self.heard), "net_msg": self.net_msg,
                    "unlocked": max(0, round(self.unlocked - t)), "image": self.image is not None, "aprs_hz": self.aprs_channel(), "net": n and n["name"], "dep": dep and dep["name"], "late": late, "role": dep["role"] if dep else "", "job": dep["job"] if dep else "", "tactical": dep["tactical"] if dep else "",
                    "control": self.civ.connected, "ctl_msg": self.ctl_msg, "tuned": self.tuned, "active_side": self.ctl.side, "aprs_ready": self.aprs_ready(),
                    "binder": self.binder.d["name"], "last_rx": self.last_rx, "mesh": self.mesh.ready, "mesh_new": self.mesh.unread()}
        if what == "about": return {"forms": forms.describe(), "precedence": PRECEDENCE, "symbols": {k: v for k, v in aprs.SYMBOLS.items() if k[0] == "/"}, "power": POWER, "tones": CTCSS, "jobs": jobs.describe(), "net_kinds": script.KINDS, "blanks": script.BLANKS}
        if what == "aprs": return {"stations": sorted(({k: v for k, v in s.items() if k != "raw"} for s in list(self.heard.values())), key=lambda s: -s["t"])[:600], "packets": [{k: p.get(k) for k in ("t", "call", "raw", "via", "path")} for p in list(self.packets)[-120:]], "messages": d.aprs_all()}
        if what == "channels":
            f = sorted(self.vault.glob("*.bin"), reverse=True) if self.vault.is_dir() else []
            return {"channels": self.image.channels() if self.image else [], "zones": self.image.zones() if self.image else [], "backups": [x.stem for x in f][:20], "settings": self.image.settings() if self.image else {}}
        if what == "net": return {"net": d.net_view(int(q["id"]) if q.get("id") else None)}
        if what == "net_raw":
            n = d.net_now(); return {"steps": json.loads(n["script"]) if n and n["script"] else script.GENERIC}
        if what == "messages": return {"messages": d.q("SELECT * FROM message ORDER BY t DESC LIMIT 1000")}
        if what == "nets": return {"nets": d.nets()}
        if what == "scripts": return {"scripts": d.scripts()}
        if what == "trash": return {"trash": d.trash()}
        if what == "people": return {"people": d.people()}
        if what == "match": return {"people": d.match(q.get("q", ""))}
        if what == "dep": return {"dep": d.dep_view(int(q["id"]) if q.get("id") else None), "lists": self.binder.lists()}
        if what == "deps": return {"deps": d.deps()}
        if what == "form": return {"values": self.form(q["kind"], int(q["dep"]) if q.get("dep") else None, int(q["net"]) if q.get("net") else None)}
        if what == "binder": return {"name": self.binder.d["name"], "made": self.binder.d.get("made", 0), "newer": self.binder.update_ready(), "pdfs": binder.choices(), "pages": self.binder.index()}
        if what == "binder_page": return self.binder.page(int(q["n"]))
        if what == "binder_picture": return self.binder.picture(int(q["n"]))
        if what == "binder_search": return {"found": self.binder.search(q.get("q", ""))}
        raise ValueError("not found")


ERRORS = (Problem, LinkError, RadioError, CivError, binder.BinderError)
