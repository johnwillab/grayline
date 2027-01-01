"""The one owner of the radio, sound interface and PTT. Runs at most one activity at a time."""
import collections
import re
import threading
import time

from . import audio, bands, config, ft8, guard, online
from .digital import Digital
from .errors import Busy
from .finish import Finish
from .hunt import Hunt
from .mail import Mail
from .morse import Morse
from .places import grid_to_ll
from .progress import Tasks
from .radio import RadioError
from .rigs import Parts, RigPtt, test as test_radio
from .session import session_for

DIALS = {m: bands.T[m] for m in ("FT8", "FT4", "JT9", "WSPR")}
VOICE = bands.T["Voice"]
SWR_LIMIT = 100          # raw meter; 52 is about 1.4:1 on this radio
MAX_KEY = 14.5           # seconds; an FT8 transmission is 12.6. Longer modes set their own limit
KEY_CEILING = 300        # nothing this app sends may ever hold the key longer than this
NAMES = {"ft8": "the FT8/FT4/JT9 receiver", "wspr": "WSPR", "text": "the keyboard mode", "cw": "Morse", "sstv": "SSTV",
         "winlink": "the Winlink session", "tune": "the tuning carrier"}


class Station(Digital, Morse, Mail, Hunt, Finish):
    def __init__(self, cfg, radio, ptt, rx, player, book, winlink, now=time.time):
        self.cfg, self.radio, self.ptt, self.rx, self.player = cfg, radio, ptt, rx, player
        guard.use(cfg)
        self.book, self.wl, self.now = book, winlink, now
        self.activity, self.want_radio = "idle", True
        self.events = collections.deque(maxlen=300)
        self.seq = 0
        self.st = {"radio": False, "radio_msg": "", "freq": 0, "mode": "", "smeter": 0, "tx": False,
                   "power": 0, "po": 0, "alc": 0, "swr": 0}
        self.qso = ft8.Qso(cfg["mycall"], cfg["grid"])
        self.decodes = collections.deque(maxlen=400)
        self.tx_on, self.tx_even, self.tx_error = False, True, ""
        self.abort, self.quit = threading.Event(), threading.Event()
        self.keyed_at, self.max_key = None, None      # None means MAX_KEY
        self.tasks = Tasks()
        self.controls, self._ctl_i = {}, 0
        self.digital_init()
        self.morse_init()
        self.hunt_init()
        self.finish_init()
        self._lock, self._key_lock = threading.RLock(), threading.Lock()
        self.wl_state = {"busy": False, "text": "", "tries": [], "session": []}
        self._wrl_wait, self._wrl_held, self._wrl_read = 0.0, {}, config.load_json("wrl-pull.json", {}).get("at", 0)
        self._power_told, self.fixed, self.setups = False, False, 0           # fixed: the pretend radio, which Setup never swaps out
        self.no_winlink, self.last_poll = "", 0.0
        self.wrl_msg = ""

    def log(self, text, kind="info"):
        self.seq += 1
        self.events.append({"n": self.seq, "t": self.now(), "text": str(text)[:300], "kind": kind})

    def start(self):
        for f in (self._poll, self._watchdog, self._wrl_loop, self._mail_timer, self._fill_loop):
            threading.Thread(target=self._forever, args=(f,), daemon=True).start()

    def _forever(self, f):
        while not self.quit.is_set():
            try:
                f()
            except Exception as e:
                self.log(f"Internal error: {type(e).__name__}: {e}", "error")
                self.quit.wait(2)

    # -- setting up
    def use_parts(self, parts):
        """Take the radio, keying and sound devices chosen in Setup."""
        self.radio, self.ptt, self.no_winlink = parts.radio, parts.ptt, parts.no_winlink
        self.controls, self._ctl_i, self._power_told = {}, 0, False
        self.session = session_for(self.radio, self.log, self.tasks, self.cfg)
        if self.wl:
            self.wl.wire(parts.ardop, self.radio if isinstance(parts.ptt, RigPtt) else None)
        self.st.update(radio=False, radio_msg="Looking for the radio", freq=0, mode="", tx=False)

    def setup_save(self, changes):
        """New answers from Setup. The old radio is put back the way it was and let go of first."""
        self._need_idle()
        new, old = changes["rig"], self.cfg["rig"]
        if not new["mixer"] and new["out"] == old["out"]:
            new["mixer"] = old["mixer"]                 # the level worked out for this sound interface; without it the radio is overdriven
        swap = not self.fixed and (new != old or not self.cfg["setup"])
        if swap:
            if self.reading:
                raise Busy("One moment. The radio's settings are being read.")
            self.want_radio = False
            if self.radio.connected and self.session.ready:
                self.reading = True
                try:
                    _, bad = self.session.restore()
                    if not bad:
                        self.session.close()
                except RadioError as e:
                    self.log(f"The old radio couldn't be put back: {e}", "warn")
                finally:
                    self.reading = False
            self.ptt.close(); self.rx.stop(); self.radio.close()
        was = "hf" in self.cfg["off"]
        config.apply_setup(self.cfg, changes)
        self.identify()
        self.setups += 1
        if swap:
            self.use_parts(Parts(self.cfg))
        self.want_radio = "hf" not in self.cfg["off"] and (swap or was or self.want_radio)

    def identify(self):
        """The callsign, grid, bands or license changed."""
        guard.use(self.cfg)
        self.qso = ft8.Qso(self.cfg["mycall"], self.cfg["grid"])
        self.places.home = grid_to_ll(self.cfg["grid"])
        if self.wl:
            self.wl.identify(self.cfg["mycall"], self.cfg["grid"])

    def try_radio(self, rig, bauds=()):
        """Check a radio's settings from the Setup page without keeping them."""
        self._need_idle()
        if self.fixed:
            return {"ok": True, "freq": self.radio.freq(), "mode": self.radio.mode(), "baud": 0, "power": self.radio.power(), "controls": len(self.radio.controls), "meters": ["po", "swr"]}
        mine = self.radio.connected and all(rig[k] == self.cfg["rig"][k] for k in ("kind", "model", "port", "host", "civ")) and rig["baud"] in (0, self.cfg["rig"]["baud"])
        if mine:
            return {"ok": True, "freq": self.radio.freq(), "mode": self.radio.mode(), "baud": self.cfg["rig"]["baud"], "power": self.radio.power(),
                    "controls": len(self.radio.controls), "meters": [k for k in ("po", "swr") if self.radio.caps.get(k)]}
        was, self.want_radio = self.want_radio, False
        try:
            if self.radio.connected and rig["port"] == self.cfg["rig"]["port"]:
                raise Busy("That port is in use by the radio you have now. Finish with it first: Power off, then Put it back but leave it on.")
            return test_radio(rig, bauds)
        finally:
            self.want_radio = was

    def try_keying(self, seconds=1.0):
        """Key with no sound for a moment, to see that the radio switches over. In a data or voice mode nothing goes out."""
        self._need_idle(); self._need_radio(); self.need_dial()
        hz = self.radio.freq()
        guard.check(hz, 1450, 1550, "image" if guard.in_phone(hz + 1500) else "data")
        old = self.radio.mode()
        if old not in ("USB", "LSB", "DATA-U", "DATA-L"):
            raise Busy("Put the radio in USB or its data mode first, so this test sends no carrier.")
        self.abort.clear()
        self.ptt.open()
        try:
            self._key(True)
            time.sleep(seconds)
            state = self.radio.tx_state()
            seen = None if self.radio.manual or not getattr(self.radio, "sees_tx", True) else state != "0"
        finally:
            self._key(False)
            self.ptt.close()
        return {"seen": seen}

    # -- radio link
    def _poll(self):
        while not self.quit.wait(0.5):
            if not self.want_radio:
                continue
            if not self.radio.connected:
                try:
                    self.reading = True
                    self.radio.open()
                    self.st.update(radio_msg="Connected. Saving how the radio is set")
                    self.adopt_radio()
                except (RadioError, OSError) as e:
                    msg = str(e) if isinstance(e, RadioError) else self._port_problem(e)
                    self.st.update(radio=False, radio_msg=msg)
                    self.radio.close()
                    self.quit.wait(2)
                    continue
                finally:
                    self.reading = False
            try:
                tx = self.radio.tx_state() != "0" or bool(self.keyed_at)
                self.st.update(radio=True, radio_msg="", freq=self.radio.freq(), mode=self.radio.mode(), tx=tx)
                if tx:
                    self.st.update(self.radio.meters())
                    self._watch_modem()
                else:
                    self.st.update(smeter=self.radio.smeter(), power=self.radio.power(), po=0)
                    if not self.tx_on:
                        self._read_some_controls()
                    if self.want_radio and not self.reading:
                        self.session.seen(self.st["freq"], self.radio.mode_key(), self.st["power"], self.controls)
            except RadioError as e:
                if not self.want_radio:
                    continue                         # powering off on purpose
                self.radio.close()
                self.st.update(radio=False, radio_msg=str(e), tx=False)
                self.log(str(e), "error")
                if self.activity not in ("idle", "winlink"):
                    self.stop_tx("Radio connection lost")

    def _watch_modem(self):
        """ARDOP keys the radio by itself, so its SWR and time on the air are checked here."""
        if self.activity != "winlink":
            self._modem_bad = 0
            return
        self._modem_bad = getattr(self, "_modem_bad", 0) + 1 if self.st["swr"] > SWR_LIMIT else 0
        if self._modem_bad >= 2:
            self._modem_bad = 0
            self.stop_tx("SWR is too high. Check the antenna and tuner")
            self.wl_state["text"] = "Stopped: SWR is too high."

    @staticmethod
    def _port_problem(e):
        s = str(e).lower()
        if "permission denied" in s:
            return "This account may not use serial ports yet. In a terminal run: sudo usermod -aG dialout $USER, then sign out and back in."
        if "busy" in s or "lock" in s or "temporarily" in s or "access is denied" in s:
            return "Another program is using the radio. Close other radio programs, such as WSJT-X, flrig, rigctld or your logger's CAT control."
        if "no such file" in s or "could not open" in s or "cannot find" in s:
            return "Radio not found. Check the USB cable and that the radio is on."
        return f"Can't open the radio: {e}"

    def _need_radio(self):
        if not self.radio.connected:
            raise Busy("The radio isn't connected yet.")
        if self.reading:
            raise Busy("One moment. The radio's settings are being saved or put back.")

    def _need_idle(self):
        if self.activity != "idle":
            raise Busy(f"Stop {NAMES[self.activity]} first.")

    # -- front-panel controls
    def _read_some_controls(self):
        """A few per poll, so the meters stay quick."""
        keys = list(self.radio.controls)
        for _ in range(3 if keys else 0):
            k = keys[self._ctl_i % len(keys)]
            self._ctl_i += 1
            if self.controls.get(k, 0) is None and self._ctl_i > 2 * len(keys):
                continue                             # this radio didn't answer it twice; leave it alone
            try:
                self.controls[k] = self.radio.get_control(k)
            except RadioError:
                if not self.radio.connected:
                    raise
                self.controls[k] = None

    def close_window(self):
        """Set by the window when there is one."""

    def set_control(self, name, value):
        self._need_radio()
        if self.st["tx"]:
            raise Busy("Wait until the radio is receiving.")
        if name not in self.radio.controls:
            raise ValueError("unknown control")
        if name == "width" and self.activity != "idle":
            raise Busy("Width is fixed while a digital mode is running, so signals aren't cut off.")
        new = self.radio.set_control(name, value)
        self.controls[name] = new
        return new

    def vfo(self, action):
        """Small dial jobs: step, swap, copy, split."""
        self._need_radio()
        if action.startswith("step"):
            self._need_free_dial()
            self.radio.set_freq(max(30_000, min(470_000_000, self.radio.freq() + int(action[4:]))))
        elif action in ("swap", "a2b", "b2a", "clar0"):
            self._need_idle()
            self.radio.do(action)
        else:
            raise ValueError("unknown action")

    def _need_free_dial(self):
        if self.activity not in ("idle", "text", "sstv"):
            raise Busy(f"Stop {NAMES[self.activity]} first.")
        if self.keyed_at:
            raise Busy("Wait until the radio is receiving.")

    # -- keying
    def _key(self, on):
        with self._key_lock:
            if on and (self.abort.is_set() or self.quit.is_set()):
                raise Busy("Transmit was stopped.")
            self.keyed_at = time.monotonic() if on else None
            self.ptt.key(on)

    def _watchdog(self):
        while not self.quit.wait(0.25):
            t = self.keyed_at
            if t and time.monotonic() - t > min(self.max_key or MAX_KEY, KEY_CEILING):
                self.stop_tx("Transmit watchdog")

    def stop_tx(self, why="Stopped"):
        """Always safe to call, from any thread."""
        self.abort.set()
        self.tx_on = False
        self._outbox.clear()
        self._cw_say = []
        self.hunting = []
        self.wspr_state["tx"] = False
        try:
            self.player.stop()
        finally:
            self._key(False)
        if self.activity == "winlink":
            self.wl.stop_modem()                 # drops PTT at once
            self._release_ptt()
            threading.Thread(target=self.wl.disconnect, daemon=True).start()
        self.log(f"{why}: transmit is off.", "warn")

    def _release_ptt(self):
        """After the modem is gone, make sure the PTT line is off and the radio agrees."""
        try:
            self.ptt.open()
            self.ptt.key(False)
            self.ptt.close()
        except OSError:
            pass
        try:
            for _ in range(10):
                if not self.radio.connected or self.radio.tx_state() == "0":
                    return
                time.sleep(0.1)
            self.log("THE RADIO IS STILL TRANSMITTING. Turn it off now.", "error")
        except RadioError:
            pass

    # -- setup
    def prepare_digital(self, hz, watts):
        with self._lock:
            self._need_radio()
            for name, old, new in self.radio.prepare_data():
                self.log(f"Set {name}: {old} to {new}")
            self.radio.set_freq(hz)
            self.radio.set_power(watts)
            if self.radio.manual and not self.radio.dial_ok:
                self.log(f"Set your radio to {hz / 1e6:.4f} MHz, USB or its data mode, then press I've set it.", "warn")
            elif self.radio.power() is None and not self._power_told:
                self._power_told = True
                self.log(f"This radio's power can't be set from here. Set it to {watts} W or less on the radio.", "warn")

    def need_dial(self):
        """With no control link, only the person at the radio knows where it's tuned."""
        if self.radio.manual and not self.radio.dial_ok:
            raise Busy(f"Set your radio to {self.radio.freq() / 1e6:.4f} MHz first, then press I've set it.")

    def dial_set(self):
        self.radio.dial_ok = True

    def voice(self, band):
        self._need_idle(); self._need_radio()
        hz, mode = VOICE[band]
        self.radio.set_mode(mode)
        self.radio.set_freq(hz)
        self.radio.set_power(self.cfg["power_voice"])
        self.log(f"Voice on {band}: {mode}, {self.cfg['power_voice']} W. Use the hand mic.")

    def tune_to(self, hz, mode=None):
        self._need_free_dial(); self._need_radio()
        if self.activity != "idle":
            mode = None                              # keep the data settings; only the dial moves
        if not 100_000 <= hz <= 470_000_000:
            raise Busy("That frequency is out of range.")
        if mode:
            if mode.startswith("DATA") and (self.radio.power() or 0) > self.cfg["power_digital"]:
                self.radio.set_power(self.cfg["power_digital"])
            self.radio.set_mode(mode)
        self.radio.set_freq(hz)

    def set_power(self, watts):
        self._need_radio()
        top = self.cfg["digital_top"] if self.activity != "idle" or self.st["mode"].startswith("DATA") else self.cfg["rig"]["watts"]
        self.radio.set_power(min(top, watts))

    # -- FT8
    def ft8_start(self, band, mode="FT8", dial=None):
        if mode not in ("FT8", "FT4", "JT9"):
            raise ValueError("unknown mode")
        dial = int(dial or DIALS[mode][band])
        if self.activity == "ft8" and self.st["freq"] == dial and self.slot_mode == mode:
            return
        if self.activity == "ft8":
            self.ft8_stop()
        self._need_idle()
        self.may_start(dial)
        self.prepare_digital(dial, self.cfg["power_digital"])
        audio.set_levels()
        self.ptt.open()
        self.rx.start()
        self.activity, self.tx_on, self.slot_mode = "ft8", False, mode
        self.rx.hint, self.qso.roger = mode, "RRR" if mode == "JT9" else "RR73"
        self.decodes.clear()
        self.qso.reset()
        self.abort.clear()
        self._ft8_run = threading.Event()
        self._ft8_thread = threading.Thread(target=self._ft8_loop, args=(self._ft8_run,), daemon=True)
        self._ft8_thread.start()
        threading.Thread(target=ft8.warm_up, args=(mode,), daemon=True).start()
        self.log(f"{mode} on {band}. Receiving.", "good")

    def ft8_stop(self):
        if self.activity != "ft8":
            return
        self._ft8_run.set()
        self.stop_tx(f"{self.slot_mode} stopped")
        self._ft8_thread.join(20)
        self.tasks.end("slot")
        self.rx.stop()
        self.ptt.close()
        self.activity = "idle"

    def ft8_free(self, text):
        """One short message of your own, up to 13 characters."""
        self._ft8_ready()
        text = " ".join(text.upper().split())
        if not text or len(text) > 13 or not set(text) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 +-./?"):
            raise Busy("Use up to 13 letters, numbers, spaces and + - . / ?")
        if self.cfg["mycall"] not in text and time.time() - self.last_id > 540:
            raise Busy("Make a contact or call CQ first, so your callsign has been sent in the last ten minutes.")
        self.qso.say(text)
        self._arm()

    def ft8_cq(self, tag=""):
        self._ft8_ready()
        if tag and not re.fullmatch(r"[A-Z]{1,4}", tag):
            raise Busy("A CQ tag is up to four letters, such as POTA or DX.")
        self.hunting = []
        self.qso.call_cq(tag)
        slot = int(self.now() // ft8.MODES[self.slot_mode]["slot"])
        self.tx_even = (slot + 1) % 2 == 0
        self._arm()

    def ft8_message(self, state):
        """Let the operator pick which message goes out next."""
        self._ft8_ready()
        if state not in ("grid", "report", "rreport", "rr73", "73") or not self.qso.dx:
            raise Busy("Pick a station first.")
        if state in ("report", "rreport") and not self.qso.sent:
            self.qso.sent = self.qso._fmt(getattr(self.qso, "report", -10))
        self.qso.state, self.qso.repeats = state, 0
        self._arm()

    def ft8_answer(self, d):
        self._ft8_ready()
        if not d.get("call"):
            raise Busy("There's no complete callsign to answer in that message.")
        if d["call"] == self.cfg["mycall"]:
            raise Busy("That's your own callsign.")
        self.qso.answer(d)
        self.tx_even = d["slot"] % 2 == 1        # answer in the opposite slot
        self._arm()

    def _ft8_ready(self):
        if self.activity != "ft8":
            raise Busy("Start FT8 first.")
        self._need_radio()

    def _arm(self):
        guard.check(self.radio.freq(), self.cfg["ft8_tone"], self.cfg["ft8_tone"] + ft8.MODES[self.slot_mode]["width"])     # say so now, not at the next turn
        self.need_dial()
        self.tx_error = ""
        self.abort.clear()
        self.tx_on = True

    def _ft8_loop(self, stop):
        M = ft8.MODES[self.slot_mode]
        T = M["slot"]
        slot = int(self.now() // T)
        while not stop.is_set():
            transmitted = self._ft8_turn(slot)
            while self.now() < slot * T + M["listen"] and not stop.wait(0.05):
                if not transmitted and self._ft8_turn(slot):          # answered just after the turn began
                    transmitted = True
                if not transmitted:
                    gone = max(0.0, self.now() - slot * T)
                    self.tasks.set("slot", self.slot_mode, "Listening", gone / M["listen"], M["listen"] - gone)
            if stop.is_set():
                return
            if not transmitted:
                if not self.rx.alive():
                    self.log("Lost the sound interface. Check its USB cable, then restart.", "error")
                    self.stop_tx("No audio")
                    self.quit.wait(3)
                    self.rx.stop(); self.rx.start()
                else:
                    self.tasks.set("slot", self.slot_mode, "Decoding what was heard", None, 1)
                    self._ft8_rx(slot)
            slot = max(slot + 1, int(self.now() // T))
            while self.now() < slot * T and not stop.wait(0.02):
                pass

    def _ft8_turn(self, slot):
        """Send now if it's our turn and not too far into it. True if this turn was used."""
        M = ft8.MODES[self.slot_mode]
        if not self.tx_on or (slot % 2 == 0) != self.tx_even or self.now() - slot * M["slot"] >= M["late"]:
            return False
        self.tasks.end("slot")
        try:
            self._ft8_tx(slot)
        except (guard.Blocked, RadioError, Busy, ValueError, OSError) as e:
            self.tx_error = str(e)
            self.stop_tx(str(e))
        return True

    def _ft8_rx(self, slot):
        T = ft8.MODES[self.slot_mode]["slot"]
        try:
            got = ft8.decode(self.rx.since(slot * T), self.cfg["mycall"], mode=self.slot_mode)
        except Exception as e:
            self.log(f"Decoder problem: {e}", "error")
            return
        band, worked = guard.band_of(self.st["freq"]) or "", self.book.worked()
        calls = {w.split("|")[0] for w in worked}
        if len(got) >= 3:
            self.clock = round(sorted(d["dt"] for d in got)[len(got) // 2], 1)
        for d in got:
            d.update(slot=slot, t=slot * T, worked=f"{d['call']}|{band}" in worked, before=d["call"] in calls,
                     **self.locate(d["call"], d["grid"]))
            d["new"] = self.whats_new(d) if d["call"] else ""
            self.decodes.append(d)
            if d["call"]:
                self.consider_alert(d, f"heard on {band} {self.slot_mode}")
                self.heard[d["call"]] = {"call": d["call"], "grid": d["grid"] or self.heard.get(d["call"], {}).get("grid", ""),
                                         "snr": d["snr"], "t": slot * T, "mode": self.slot_mode, "band": band}
        self.last_count = len(got)
        if self.qso.state not in ("idle", "done") and self.qso.feed(got):
            self._log_qso(band)
        if self.qso.state == "done":
            self.tx_on = False
        self._hunt_step(got)

    def log_contact(self, **q):
        """Every contact goes through here, so the park, contest and side panel always agree."""
        q.setdefault("my_park", self.cfg["my_park"])
        i = self.book.add(**{"my_call": self.cfg["mycall"], "my_grid": self.cfg["grid"], **q})
        self.note_logged(q["call"].strip().upper(), i)
        return i

    def _log_qso(self, band):
        q = self.qso
        self.log_contact(call=q.dx, freq=(self.st["freq"] + self.cfg["ft8_tone"]) / 1e6, band=band, mode=self.slot_mode,
                      rst_sent=q.sent, rst_rcvd=q.rcvd, grid=q.dxgrid, power=self.cfg["power_digital"])
        self.log(f"Logged {q.dx} on {band}, sent {q.sent}, received {q.rcvd}.", "good")

    def _ft8_tx(self, slot):
        msg = self.qso.message()
        if not msg:
            self.tx_on = False
            return
        f0, M = self.cfg["ft8_tone"], ft8.MODES[self.slot_mode]
        T = M["slot"]
        y = ft8.waveform(ft8.tones(msg, self.slot_mode), f0, level_db=self.cfg["audio_db"], mode=self.slot_mode)
        start = slot * T + M["start"]
        self.ready_to_send(f0, f0 + M["width"])
        while self.now() < start - 0.05:
            if self.abort.wait(0.01):
                return
        skip = max(0.0, self.now() - start)
        self.decodes.append({"slot": slot, "t": slot * T, "text": msg, "tx": True, "snr": 0, "freq": f0, "call": "", "cq": False,
                             "to_me": False, "dt": 0, "grid": "", "worked": False})
        self.on_air(y[int(skip * 48000):], self.slot_mode, f"Sending: {msg}")
        if self.cfg["mycall"] in msg:
            self.last_id = time.time()
        if self.abort.is_set():
            return
        if not self.qso.after_tx():
            self.tx_on = False
            if self.qso.state not in ("done", "rr73"):
                self.log("No answer, so I stopped calling.", "warn")

    def _adjust_audio(self, peak):
        """Keep ALC low for a clean signal."""
        new = self.cfg["audio_db"] - 2 if peak.get("alc", 0) > 130 else self.cfg["audio_db"]
        if new != self.cfg["audio_db"]:
            config.update(self.cfg, {"audio_db": new})
            self.log(f"Audio was driving the radio too hard; lowered it to {self.cfg['audio_db']:.0f} dB.")

    # -- WRL
    def _wrl_loop(self):
        pull_at = 0.0
        while not self.quit.wait(3):
            key = config.wrl_key()
            if not key or self.fixed or time.time() < self._wrl_wait:
                continue
            try:
                for wid in self.book.doomed():
                    self._wrl_remove(key, wid)
                if self.cfg["wrl_enabled"]:
                    for q in self.book.pending():
                        if not self._wrl_early(q):
                            self._wrl_one(key, q)
                            self.quit.wait(1.1)                # it takes 60 a minute
                if self.cfg["wrl_pull"] and time.time() > pull_at:
                    self.wrl_pull()
                    pull_at = time.time() + 6 * 3600
                self.wrl_msg = ""
            except online.WrlError as e:                       # nothing is lost: it all waits for the next try
                self._wrl_wait, self.wrl_msg = time.time() + max(e.wait, 5), str(e)
            except Exception as e:                             # an answer nobody expected mustn't end sending until the next start
                why = f"Grayline couldn't read World Radio League's answer ({type(e).__name__}). It tries again in five minutes."
                if why != self.wrl_msg:
                    self.log(why, "error")
                self._wrl_wait, self.wrl_msg = time.time() + 300, why

    def _wrl_early(self, q):
        """A new contact waits a few seconds for its name and state, so it arrives complete instead of needing a second change."""
        if q["wrl"] != "pending" or q["filled"] or q["name"] and q["state"] or not self.cfg["fill_log"]:
            return False
        return time.time() < self._wrl_held.setdefault(q["id"], time.time() + 45)

    def _wrl_one(self, key, q):
        """Send one contact, or the changes to one. Raises only when it's worth trying again later."""
        change = q["wrl"] == "edited" and q["wrl_id"]
        try:
            if change:
                r = online.wrl_update(key, q["wrl_id"], q)
            else:
                r = online.wrl_send(key, q, self.cfg["mycall"], self.cfg["grid"], logbook=self.cfg["wrl_logbook"])
            if r.get("duplicate"):                             # already there, perhaps from a phone
                self.book.link(q["id"], online.wrl_one(key, r["id"]))
            else:
                self.book.taken(q, r)
            self.log(f"Updated {q['call']} in your WRL logbook." if change else f"{q['call']} is in your WRL logbook." + (" " + r["told"] if r.get("told") else ""), "good")
        except online.WrlError as e:
            if e.retry:
                raise
            lost = e.code == "NOT_FOUND"
            self.book.refused(q, "It isn't in your WRL logbook any more." if lost else str(e), lost)
            self.log(f"{q['call']} isn't in your WRL logbook any more, so the change wasn't sent. Send it again from the Log page if you want it back." if lost else
                     f"WRL refused {q['call']}: {e}", "error")

    def _wrl_remove(self, key, wid):
        try:
            online.wrl_delete(key, wid)
            self.log("Deleted a contact from your WRL logbook.", "good")
        except online.WrlError as e:
            if e.retry:
                raise
            self.log(f"WRL wouldn't delete a contact: {e}", "error")
        self.book.gone(wid)

    def wrl_pull(self, everything=False):
        """Copy contacts logged elsewhere (the WRL site or app) into this log, and what was corrected there, so 'worked before' and awards are right.
        It reads the last week or so, and the whole logbook once a week."""
        key = config.wrl_key()
        if not key:
            raise Busy("Save your WRL key in Settings first.")
        old = config.load_json("wrl-pull.json", {})
        last = "" if everything or time.time() - old.get("full", 0) > 7 * 86400 else old.get("until", "")
        began, seen, added, fixed = time.time(), 0, 0, []
        try:
            for rows in online.wrl_pages(key, last):
                seen += len(rows)
                a, f = self.book.merge_wrl(rows)
                added, fixed = added + a, fixed + f
                self.tasks.set("wrl", "World Radio League", f"Reading your logbook, {seen} contacts so far", None, None)
                if self.quit.is_set():
                    return
        finally:
            self.tasks.end("wrl")
        config.save_json("wrl-pull.json", {"until": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(began - 7 * 86400)), "full": old.get("full", 0) if last else began, "at": began})
        self._needs, self._wrl_read, self.wrl_msg = None, began, ""
        if added:
            self.log(f"Added {added} contact{'s' if added != 1 else ''} from your WRL logbook.", "good")
        if fixed:
            self.log(f"Corrected {', '.join(fixed[:5])}{f' and {len(fixed) - 5} more' if len(fixed) > 5 else ''} to match your WRL logbook.", "good")
        return {"seen": seen, "added": added, "corrected": len(fixed)}

    # -- shutdown
    def stop_all(self):
        if self.activity == "ft8":
            self.ft8_stop()
        elif self.activity in ("text", "cw", "sstv", "wspr", "tune"):
            self.digital_stop()
        elif self.activity == "winlink":
            self.stop_tx("Winlink stopped")
            for _ in range(100):
                if self.activity == "idle":
                    break
                time.sleep(0.1)

    def shutdown(self):
        if self.quit.is_set():
            return
        self.abort.set()
        if getattr(self, "field", None):
            self.field.close()
        try:
            self.stop_all()
        finally:
            self.quit.set()
            self.player.stop()
            self.ptt.close()
            self.rx.stop()
            self.wl.close()
            self.radio.close()

    def snapshot(self):
        self.last_poll = time.monotonic()
        q, n = self.qso, self.book.tally()
        return {**self.digital_snapshot(), "tasks": self.tasks.list(), "controls": self.controls,
                "reading": self.reading, "settled": len(self.needs()["call"]) >= 25, "fin": self.fin, "recovered": self.session.recovered, "saved_radio": bool(self.session.ready),
                "resume": self._resume_line, "hunt": self.hunting, "logged": self.logged, "clock": self.clock, "recording": self.rx.alive(),
                "slot_mode": self.slot_mode, "last_count": self.last_count,
                **self.st, "activity": self.activity, "want_radio": self.want_radio, "tx_on": self.tx_on,
                "tx_error": self.tx_error, "level": round(self.rx.level_db), "wl": self.wl_state,
                "qso": {"state": q.state, "dx": q.dx, "next": q.message() if self.tx_on else "", "sent": q.sent, "rcvd": q.rcvd},
                "gen": f"{self.setups}.{self.radio.generation}", "has": self.radio.caps, "rig": self.radio.name, "manual": self.radio.manual, "dial_ok": self.radio.dial_ok, "can_off": self.radio.can_off, "no_winlink": self.no_winlink, "sim": self.fixed,
                "cfg": self.cfg, "wrl_key": bool(config.wrl_key()), "wrl_msg": self.wrl_msg, "now": self.now(),
                "wrl": {"waiting": n.get("pending", 0) + n.get("edited", 0), "refused": n.get("failed", 0), "there": n.get("sent", 0), "imported": n.get("imported", 0), "lacking": n["lacking"], "read": self._wrl_read}, "log_rev": self.book.rev}
