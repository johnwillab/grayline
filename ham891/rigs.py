"""Radios other than the FT-891, through Hamlib's rigctld, and the pieces that make up a station.

HamlibRadio offers the same everyday operations as radio.Radio, so the rest of the app doesn't care which one it has.
What a radio can't do (report its power, say) is None, never a guess."""
import os
import re
import socket
import subprocess
import threading
import time

from . import audio, bands, config, detect, tools
from .radio import HardwarePtt, Radio, RadioError, open_cat

# everyday name: Hamlib's
MODES = {"LSB": "LSB", "USB": "USB", "CW": "CW", "CW-R": "CWR", "FM": "FM", "FM-N": "FMN", "AM": "AM", "AM-N": "AMN",
         "DATA-U": "PKTUSB", "DATA-L": "PKTLSB", "RTTY-L": "RTTY", "RTTY-U": "RTTYR"}
BACK = {v: k for k, v in MODES.items()}
NETWORK = {2: "4532", 4: "12345"}               # Hamlib NET rigctl and flrig, with their usual ports
_pct = dict(lo=0, hi=100, scale=1, unit="%")
# name: (level or function, how the Radio page shows it)
LEVELS = {"af": ("AF", dict(label="Volume", group="Receive", **_pct)), "rf": ("RF", dict(label="RF gain", group="Receive", **_pct)),
          "squelch": ("SQL", dict(label="Squelch", group="Receive", **_pct)), "dnr_level": ("NR", dict(label="Reduction level", group="Noise and filters", **_pct)),
          "mic": ("MICGAIN", dict(label="Mic gain", group="Transmit audio", **_pct)), "proc_level": ("COMP", dict(label="Processor level", group="Transmit audio", **_pct)),
          "keyspeed": ("KEYSPD", dict(label="Key speed", group="CW and dial", lo=5, hi=50, unit="wpm")),
          "pitch": ("CWPITCH", dict(label="CW pitch", group="CW and dial", lo=300, hi=1000, step=10, unit="Hz"))}
FUNCS = {"nb": ("NB", "Noise blanker", "Noise and filters"), "dnr": ("NR", "Noise reduction", "Noise and filters"), "autonotch": ("ANF", "Auto notch", "Noise and filters"),
         "proc": ("COMP", "Speech processor", "Transmit audio"), "monitor": ("MON", "Monitor", "Transmit audio"), "lock": ("LOCK", "Dial lock", "CW and dial")}


class Unsupported(RadioError):
    """This radio, or Hamlib's driver for it, doesn't have that."""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class HamlibRadio:
    LOST = 3                                    # silent answers in a row before the link counts as lost

    def __init__(self, rig, log=lambda *a: None):
        self.rig, self._log = rig, log
        self.manual = rig["kind"] == "manual"
        self.model = 1 if self.manual else int(rig["model"])
        self.name = rig["name"] or "radio"
        self._s = self._p = None
        self._lock = threading.RLock()
        self.tcp, self.generation, self._bad = 0, 0, 0
        self.controls, self.caps, self._ratio = {}, {}, {}
        self.before = self.after = None
        self.can_off = self._keyed = False
        self.sees_tx = True
        self.dial_ok = not self.manual          # with no control link, the person says when the dial is set
        self._at = next((bands.T["FT8"][b] for b in ("40m", "20m", *bands.ORDER) if b in bands.T["FT8"]), 14_074_000)

    # -- link
    def command(self):
        r = self.rig
        c = ["rigctld", "-m", self.model, "-T", "127.0.0.1", "-t", self.tcp]
        if r["kind"] == "network":
            c += ["-r", r["host"]]
        elif int(self.model) != 1:              # Hamlib's own pretend radio has no port, and on Windows it won't start if given one
            c += ["-r", r["port"]] + (["-s", r["baud"]] if r["baud"] else []) + (["-c", str(int(r["civ"], 16))] if r["civ"] else [])
        if r["ptt"] in ("rts", "dtr", "cm108"):
            c += ["-P", r["ptt"].upper(), "-p", r["ptt_port"]]
        elif r["ptt"] == "cat" and r["kind"] == "hamlib" and int(r["model"]) == 1:
            c += ["-P", "RIG"]                  # Hamlib's own pretend radio has no transmit command until told. Real ones must not get this: it makes Kenwoods send the microphone
        if r["kind"] == "hamlib" and not (r["ptt"] in ("rts", "dtr") and r["ptt_port"] == r["port"]) and self._plain_lines():
            c += ["--set-conf=rts_state=OFF,dtr_state=OFF"]     # some radios transmit when these lines go high
        return c

    def _plain_lines(self):
        """True when the port has RTS and DTR lines and the radio doesn't use them for its own signalling."""
        if not re.match(r"ttyUSB|ttyACM|COM\d|cu\.", os.path.basename(os.path.realpath(self.rig["port"]) if self.rig["port"].startswith("/") else self.rig["port"])):
            return False                        # Bluetooth and network ports have no such lines, and Hamlib gives up on them
        try:
            t = tools.run(["rigctl", "-m", self.model, "--dump-caps"], capture_output=True, text=True, errors="replace", timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        m = re.search(r"Port type:\s*(.+)", t)
        return bool(m and "RS-232" in m[1]) and not re.search(r"Serial speed:.*(Hardware|RTS)|handshake\s+(CTS|Hardware)|RTS/CTS", t, re.I)

    @property
    def connected(self):
        return self._s is not None

    def open(self):
        with self._lock:
            if self._s:
                return
            self._there()
            self.tcp = free_port()
            try:
                self._p = tools.tied(self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            except OSError as e:
                raise RadioError("Hamlib isn't installed, so this radio can't be controlled. See Settings, Setup.") from e
            tail = []
            threading.Thread(target=lambda p: [(tail.append(x.decode("utf-8", "replace")), tail.__delitem__(slice(0, -20))) for x in p.stderr],
                             args=(self._p,), daemon=True).start()
            try:
                end = time.monotonic() + 8
                while not self._s:
                    try:
                        self._s = socket.create_connection(("127.0.0.1", self.tcp), 1)
                    except OSError:
                        if self._p.poll() is not None or time.monotonic() > end:
                            raise RadioError(self._why(" ".join(tail)))
                        time.sleep(0.1)
                self._s.settimeout(15)                  # Hamlib retries a slow radio by itself first
                self._bad = 0
                for i in range(2):
                    try:
                        hz = self.freq()
                        break
                    except RadioError:
                        if i or not self._s:
                            raise RadioError(self._why(" ".join(tail)))
                if hz <= 0:
                    raise RadioError(self._why(""))
                self._learn()
                self.generation += 1
                if self.manual and hz != self._at:              # Hamlib's stand-in starts at 145 MHz
                    self.set_mode("DATA-U")
                    self.set_freq(self._at)
            except Exception:
                self.close()
                raise

    def _there(self):
        """Hamlib tries for ten seconds before it gives up on something that isn't there, so look first."""
        r = self.rig
        if r["kind"] == "hamlib" and r["port"].startswith("/dev/") and not os.path.exists(r["port"]):
            raise RadioError(self._why("no such file"))
        if r["kind"] == "network":
            host, _, port = r["host"].rpartition(":")
            try:
                socket.create_connection((host, int(port)), 4).close()
            except (OSError, ValueError) as e:
                raise RadioError(self._why("")) from e

    def _why(self, t):
        t = t.lower()
        if "permission denied" in t:
            return "This account may not use serial ports yet. In a terminal run: sudo usermod -aG dialout $USER, then sign out and back in."
        if "busy" in t or "access is denied" in t or "locked" in t:
            return "Another program is using the radio. Close WSJT-X, flrig, or your logging program."
        if "no such file" in t or "cannot find" in t or "no such device" in t:
            return "The radio's port is gone. Check the USB cable and that the radio is on."
        if self.rig["kind"] == "network":
            return f"Nothing answered at {self.rig['host']}. Check that the other program is running and sharing its radio."
        return f"The {self.name} isn't answering. Check that it's on, that the port is right, and that the speed matches the radio's own menu."

    def close(self):
        with self._lock:
            s, p, self._s, self._p = self._s, self._p, None, None
            if s:
                try:
                    s.close()
                except OSError:
                    pass
            if p and p.poll() is None:          # ending it also drops any transmit line it holds
                p.terminate()
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()

    def ask(self, line):
        """One command to rigctld. Returns the lines of its answer."""
        with self._lock:
            if not self._s:
                raise RadioError("Radio is not connected.")
            try:
                self._s.sendall(f"+\\{line}\n".encode())
                buf = b""
                while not (m := re.search(rb"RPRT (-?\d+)\r?\n$", buf)):
                    d = self._s.recv(65536)
                    if not d:
                        raise OSError("closed")
                    buf += d
            except OSError as e:
                self.close()
                raise RadioError("Lost the radio's connection.") from e
            code = int(m[1])
            if code == 0:
                self._bad = 0
                return buf.decode("utf-8", "replace").splitlines()[1:-1]
            if code in (-1, -4, -11, -17):      # invalid, not implemented, not available, wrong for this VFO
                raise Unsupported(f"The {self.name} can't do that ({line.split()[0]}).")
            self._bad += 1
            if self._bad >= self.LOST:
                self.close()
                raise RadioError("Lost the radio's connection.")
            raise RadioError(f"The {self.name} didn't answer ({line.split()[0]}).")

    def _one(self, line):
        r = self.ask(line)
        if not r:
            raise RadioError("The radio's answer was empty.")
        return r[0].rsplit(": ", 1)[-1].strip()

    def _learn(self):
        """Ask Hamlib what this radio has, then keep only what really answers."""
        self._patience = time.monotonic() + 12          # a radio that ignores many questions shouldn't hold up connecting
        t = "\n".join(self.ask("dump_caps"))
        words = lambda head: set(re.findall(r"([A-Z][A-Z0-9_]+)(?:\(|\s|$)", (re.search(rf"^{head}:(.*)$", t, re.M) or ["", ""])[1]))
        get, put, fget, fput = words("Get level"), words("Set level"), words("Get functions"), words("Set functions")
        self.modes = words("Mode list")
        if self.manual:
            get = put = fget = fput = set()
        self.can_off = not self.manual and bool(re.search(r"Can set [Pp]ower [Ss]tat:\s*Y", t))
        both, self.controls = get & put, {}
        power = "RFPOWER" in both and self._answers("get_level RFPOWER")     # asked first: it decides whether the app can hold power down
        for k, (lv, c) in LEVELS.items():
            if lv in both and self._answers(f"get_level {lv}"):
                self.controls[k] = {**c, "q": lv, "kind": "level"}
        for k, (fn, label, group) in FUNCS.items():
            if fn in fget & fput and self._answers(f"get_func {fn}"):
                self.controls[k] = dict(label=label, group=group, opts={"0": "Off", "1": "On"}, q=fn, kind="func")
        for k, lv, label in (("preamp", "PREAMP", "Preamp"), ("att", "ATT", "Attenuator")):
            db = re.findall(r"(\d+)dB", (re.search(rf"^{'Preamp' if k == 'preamp' else 'Attenuator'}:(.*)$", t, re.M) or ["", ""])[1])
            if lv in both and db and self._answers(f"get_level {lv}"):
                self.controls[k] = dict(label=label, group="Receive", opts={"0": "Off", **{d: f"{d} dB" for d in db}}, q=lv, kind="level")
        agc = re.findall(r"(\d+)=(\w+)", (re.search(r"^AGC levels:(.*)$", t, re.M) or ["", ""])[1])
        if "AGC" in both and agc and self._answers("get_level AGC"):
            self.controls["agc"] = dict(label="AGC", group="Receive", opts={n: w.capitalize() for n, w in agc}, q="AGC", kind="level")
        self.caps = {"power": power, "smeter": "STRENGTH" in get,
                     "po": "RFPOWER_METER" in get, "swr": "SWR" in get, "alc": "ALC" in get, "ptt": True}

    def _answers(self, line):
        """Does this one thing work here? A radio that stays silent on it just goes without that control."""
        if time.monotonic() > self._patience:
            return False
        try:
            return bool(self.ask(line))
        except RadioError:
            if not self._s:
                raise
            self._bad = 0
            return False

    # -- everyday operations
    def freq(self):
        return int(float(self._one("get_freq")))

    def set_freq(self, hz):
        old = self.freq()
        self.ask(f"set_freq {int(hz)}")
        if self.manual:
            self.dial_ok = self.dial_ok and old == int(hz)
        for _ in range(6):
            if abs(self.freq() - int(hz)) <= 10:                 # some radios tune in 10 Hz steps
                return self._told("freq", self.freq())
            time.sleep(0.1)
        raise RadioError("The radio didn't change frequency. Is its dial locked?")

    def _told(self, what, value):
        """The saved session watches every change this app makes, so it can tell them from a hand on the knob."""
        if self.after:
            self.after(what, value)

    def _mode(self):
        r = self.ask("get_mode")
        return r[0].split(": ")[-1].strip(), int(float(r[1].split(": ")[-1])) if len(r) > 1 else 0

    def mode(self):
        m = self._mode()[0]
        return BACK.get(m, m)

    def mode_key(self):
        return self.mode()

    def _hamlib_mode(self, name):
        m = MODES.get(name, name)
        return "USB" if m == "PKTUSB" and (self.rig["data"] == "usb" or "PKTUSB" not in self.modes and not self.manual) else m

    def set_mode(self, name, width=0):
        want = self._hamlib_mode(name)
        for w in dict.fromkeys((width, 0, -1)):
            try:
                self.ask(f"set_mode {want} {w}")
                break
            except Unsupported:
                if w == -1:
                    raise RadioError(f"The {self.name} has no {name} mode that Hamlib can set.")
        for _ in range(5):
            if self._mode()[0] == want:
                self._told("mode", want)
                return self._told("width", self._mode()[1])
            time.sleep(0.1)
        raise RadioError("The radio didn't change mode.")

    def is_data(self, name):
        """True when this mode is the one used for digital, so sound from the computer goes out."""
        return MODES.get(name, name) == self._hamlib_mode("DATA-U")

    def prepare_data(self):
        """Ready for sound from the computer. [(name, old, new)] for the activity list."""
        old = self.mode()
        self.set_mode("DATA-U", 3000)
        new, out = self.mode(), []
        if old != new:
            out.append(("Mode", old, new))
        for k in ("dnr", "nb", "autonotch", "proc"):             # each of these spoils digital signals
            if k in self.controls and self.get_control(k) == "1":
                self.set_control(k, "0")
                out.append((self.controls[k]["label"], "On", "Off"))
        return out

    def power(self):
        if not self.caps["power"]:
            return None
        f = float(self._one("get_level RFPOWER"))
        return round(f * self._watts())

    def _watts(self):
        """The radio's full power on this band."""
        b = self.freq() // 1_000_000
        if b not in self._ratio:
            try:
                w = float(self._one(f"power2mW 1.0 {self.freq()} {self._mode()[0]}")) / 1000
            except (RadioError, ValueError):
                w = 0
            self._ratio[b] = w if 0.5 <= w <= 2000 else self.rig["watts"]
        return self._ratio[b]

    def set_power(self, watts):
        """Does nothing on a radio whose power can't be set from here; power() is None then."""
        if not self.caps["power"]:
            return
        top = self._watts()
        f = max(0.0, min(1.0, watts / top))
        self.ask(f"set_level RFPOWER {f:.4f}")
        for _ in range(5):
            got = self.power()
            if abs(got - watts) <= max(1.5, top * 0.02) or f in (0.0, 1.0):
                return self._told("power", got)
            time.sleep(0.1)
        if got > watts:
            raise RadioError(f"The radio's power stayed at {got} W. Turn it down on the radio.")

    def tx_state(self):
        try:
            on = self._one("get_ptt") not in ("0", "")
            self.sees_tx = True
        except Unsupported:                     # it can't say, so go by what it was last told
            on, self.sees_tx = self._keyed, False
        return "2" if on else "0"

    def meters(self):
        out = {}
        for k, lv, f in (("po", "RFPOWER_METER", lambda v: round(v * 255)), ("swr", "SWR", lambda v: max(0, round((v - 1) * 100))), ("alc", "ALC", lambda v: round(v * 217))):
            if self.caps[k]:
                try:
                    out[k] = f(float(self._one(f"get_level {lv}")))
                except (Unsupported, ValueError):
                    self.caps[k] = False
        return out

    def smeter(self):
        """0 to 255, where 130 is S9."""
        if not self.caps["smeter"]:
            return None
        try:
            db = float(self._one("get_level STRENGTH"))
        except (Unsupported, ValueError):
            self.caps["smeter"] = False
            return None
        return round(max(0, min(255, 130 + db * (130 / 54 if db < 0 else 2))))

    def key(self, on):
        """3 asks for sound from the computer instead of the microphone. Kenwoods need that; Hamlib makes it plain "on" for radios that don't."""
        if not on:
            self.ask("set_ptt 0")
            self._keyed = False
            return
        self._keyed = True                      # set first, so a lost answer still counts as transmitting
        try:
            self.ask("set_ptt 3")
        except Unsupported:
            self.ask("set_ptt 1")

    # -- front panel
    def get_control(self, name):
        c = self.controls[name]
        v = self._one(f"get_{c['kind']} {c['q']}")
        if "opts" in c:
            v = str(int(float(v)))
            if v not in c["opts"]:
                raise RadioError(f"unexpected {c['label']} value {v}")
            return v
        return round(float(v) * (100 if c.get("unit") == "%" else 1))

    def set_control(self, name, val):
        c = self.controls[name]
        if "opts" in c:
            if str(val) not in c["opts"]:
                raise ValueError("unknown option")
            raw = str(val)
        else:
            n = max(c["lo"], min(c["hi"], int(float(val))))
            raw = f"{n / 100:.3f}" if c.get("unit") == "%" else str(n)
        self.ask(f"set_{c['kind']} {c['q']} {raw}")
        time.sleep(0.05)
        got = self.get_control(name)
        if (got != raw) if "opts" in c else abs(got - n) > max(2, c.get("step", 1)):
            raise RadioError(f"{c['label']} did not change.")
        self._told(name, got)
        return got

    def do(self, action):
        self.ask({"swap": "vfo_op XCHG", "a2b": "vfo_op CPY", "clar0": "set_rit 0"}[action])

    def memories(self, progress=lambda f: None):
        raise RadioError("Reading stored channels only works on the FT-891 so far.")

    def switch_off(self):
        """True when the radio has turned itself off."""
        if self.tx_state() != "0":
            raise RadioError("The radio is transmitting, so it was left on.")
        if not self.can_off:
            return False
        try:
            self.ask("set_powerstat 0")
            return True
        except RadioError:
            return False

    def switch_on(self):
        """Most radios can't be woken over their cable once they're off, so the app just waits for it."""


class RigPtt:
    """Keys through Hamlib: by command, or by the RTS, DTR or sound-adapter line it was given."""
    def __init__(self, radio):
        self.radio, self._on = radio, False

    def open(self):
        pass

    def key(self, on):
        if not on and not self.radio.connected:
            self._on = False                    # the link is gone and took its transmit line with it
            return
        if on or self._on:
            for i in range(3):                  # letting go matters most, so try hard
                try:
                    self.radio.key(on)
                    break
                except RadioError:
                    if on or not self.radio.connected:
                        if on:
                            raise
                        break
                    if i == 2:
                        self.radio.close()      # last resort: dropping the link drops the line
        self._on = bool(on)

    def close(self):
        self._on = True                         # always send the release, even if someone else keyed
        try:
            self.key(False)
        except RadioError:
            pass


class VoxPtt:
    """The radio keys itself when it hears sound."""
    def open(self): pass
    def key(self, on): pass
    def close(self): pass


class NoPtt(VoxPtt):
    def key(self, on):
        if on:
            raise RadioError("Transmitting isn't set up. Choose how to key the radio in Settings, Setup.")


class Cm108Ptt:
    """Keys from a sound adapter's own pin, pin 3 as on the DRA and AIOC. Linux only."""
    def __init__(self, dev):
        self.dev, self._f = dev, None

    def open(self):
        if not self._f:
            try:
                self._f = open(self.dev, "wb", buffering=0)
            except PermissionError as e:
                raise RadioError("This account may not use the sound adapter's transmit pin. The README says how to allow it.") from e

    def key(self, on):
        if self._f:
            self._f.write(bytes([0, 0, 4 if on else 0, 4, 0]))
        elif on:
            raise RadioError("The PTT port isn't open.")

    def close(self):
        if self._f:
            try:
                self.key(False)
            finally:
                self._f.close()
                self._f = None


class NoRadio:
    """Nothing chosen yet, or a station with no radio on this computer."""
    connected = manual = can_off = False
    dial_ok = True
    controls, caps, before, after, tcp, generation = {}, {}, None, None, 0, 0

    def __init__(self, why="Choose your radio in Settings, Setup."):
        self.name, self.why = "radio", why

    def open(self): raise RadioError(self.why)
    def close(self): pass
    def switch_on(self): pass


class Parts:
    """Everything that depends on which radio and sound devices were chosen."""
    def __init__(self, cfg):
        r = cfg["rig"]
        kind = r["kind"]
        audio.use(r)
        self.radio, self.ptt, self.ardop, self.no_winlink = NoRadio("No radio on this computer." if kind == "none" else NoRadio().why), NoPtt(), [], ""
        if kind == "ft891":
            self.radio = Radio(lambda: open_cat(self._port(r["port"], detect.ft891_ports)))
        elif kind in ("hamlib", "network", "manual"):
            self.radio = HamlibRadio(r)
        how = r["ptt"]
        if how == "vox":
            self.ptt = VoxPtt()
        elif how == "none" or kind in ("", "none"):
            self.no_winlink = "Transmitting isn't set up. Choose how to key the radio in Settings, Setup."
        elif kind == "ft891":
            if how in ("rts", "dtr"):
                find = lambda: self._port(r["ptt_port"], detect.interface_port)
                self.ptt, self.ardop = HardwarePtt(find, how), lambda: ["-p", find()]
                self.no_winlink = "" if how == "rts" else "Winlink by radio can't key through DTR on this radio. Choose RTS in Setup."
            else:
                self.ptt = Cm108Ptt(r["ptt_port"])
                self.ardop = lambda: ["-p", next((c["id"] for c in detect.cm108() if c["device"] == r["ptt_port"]), "")]
        else:
            self.ptt = RigPtt(self.radio)

    @staticmethod
    def _port(name, find):
        if name != "auto":
            return name
        try:
            return find()
        except LookupError as e:
            raise RadioError(str(e)) from e


def test(rig, bauds=()):
    """Try a radio's settings. {"ok", "freq", "mode", "baud"} or {"ok": False, "why"}. Never transmits."""
    why = ""
    for b in bauds or [rig["baud"]]:
        r = {**rig, "baud": b, "ptt": "none"}
        radio = Radio(lambda: open_cat(Parts._port(r["port"], detect.ft891_ports))) if rig["kind"] == "ft891" else HamlibRadio(r)
        try:
            radio.open()
            return {"ok": True, "freq": radio.freq(), "mode": radio.mode(), "baud": b, "power": radio.power(),
                    "controls": len(radio.controls), "meters": [k for k in ("po", "swr") if radio.caps.get(k)]}
        except (RadioError, OSError) as e:
            why = str(e)
            if any(x in why for x in ("Another program", "may not use", "port is gone", "isn't installed")):
                break                           # a different speed won't help
        finally:
            radio.close()
    return {"ok": False, "why": why}
