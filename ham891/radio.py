"""FT-891 CAT control. The only code that talks to the radio's CAT port."""
import re
import threading
import time

# (read command, value) pairs. See ~/ft891/CHANGE-LOG.md for how these were found.
DIGITAL = [("EX0801", "1"), ("EX0803", "+1500"), ("EX0804", "+1500"), ("EX0805", "00"),
           ("EX0807", "00"), ("EX0809", "1"), ("EX0810", "0"), ("EX0812", "0"),
           ("EX1616", "0"), ("SH0", "117"), ("NR0", "0")]
FIRST_KEPT = [("EX0801", "0"), ("EX0803", "+0000"), ("EX0804", "+0000"), ("EX0805", "05"),
       ("EX0807", "47"), ("EX0809", "1"), ("EX0810", "0"), ("EX0812", "0"),
       ("EX1616", "1"), ("SH0", "010"), ("NR0", "1")]
NAMES = {"EX0801": "08-01 DATA MODE", "EX0803": "08-03 OTHER DISP", "EX0804": "08-04 OTHER SHIFT",
         "EX0805": "08-05 LCUT", "EX0807": "08-07 HCUT", "EX0809": "08-09 DATA IN",
         "EX0810": "08-10 DATA PTT", "EX0812": "08-12 DATA BFO", "EX1616": "16-16 VOX SELECT",
         "SH0": "Width", "NR0": "Noise reduction"}
MODES = {"1": "LSB", "2": "USB", "3": "CW", "4": "FM", "5": "AM", "6": "RTTY-L", "7": "CW-R",
         "8": "DATA-L", "9": "RTTY-U", "B": "FM-N", "C": "DATA-U", "D": "AM-N"}
SETTABLE = re.compile(r"(F[AB]\d{9}|MD0[1-9A-D]|PC\d{3}|SH0[01]\d\d|NR0[01]|VX0|TX0|EX\d{4}[+-]?\d+"
                      r"|AG0\d{3}|RG0\d{3}|SQ0\d{3}|MG\d{3}|PA0[01]|RA0[01]|NB0[01]|NL0\d{3}|RL0\d\d|BC0[01]"
                      r"|BP00\d{3}|BP01\d{3}|GT0[0-4]|IS0[01][+-]\d{4}|CF0[01]0|KS\d{3}|KP\d\d|PR0[01]|PL\d{3}"
                      r"|ML[01]\d{3}|LK[01]|ST[01]|NA0[01]|MC\d{3}|SV|AB|BA|RC);")

# Every numbered menu except group 17 (factory reset) and 18 (versions).
MENUS = [f"EX{g:02d}{n:02d}" for g, last in {1: 3, 2: 7, 3: 2, 4: 11, 5: 20, 6: 7, 7: 13, 8: 12, 9: 6, 10: 11, 11: 9, 12: 4, 13: 2, 14: 7, 15: 18, 16: 23}.items()
         for n in range(1, last + 1)]
# Never written back: the CAT link itself (05-06 to 05-08), the reference oscillator and the emergency frequency.
NEVER = {"EX0506", "EX0507", "EX0508", "EX0517", "EX1623"}

# What the Radio page shows. Formats are from Yaesu's FT-891 CAT reference. `q` is the read command.
CONTROLS = {
    "af": dict(label="Volume", q="AG0", lo=0, hi=255, d=3, group="Receive"),
    "rf": dict(label="RF gain", q="RG0", lo=0, hi=30, d=3, group="Receive"),
    "squelch": dict(label="Squelch", q="SQ0", lo=0, hi=100, d=3, group="Receive"),
    "agc": dict(label="AGC", q="GT0", opts={"0": "Off", "1": "Fast", "2": "Mid", "3": "Slow", "4": "Auto"}, group="Receive"),
    "preamp": dict(label="Preamp", q="PA0", opts={"0": "Off (IPO)", "1": "On"}, group="Receive"),
    "att": dict(label="Attenuator", q="RA0", opts={"0": "Off", "1": "On"}, group="Receive"),
    "nb": dict(label="Noise blanker", q="NB0", opts={"0": "Off", "1": "On"}, group="Noise and filters"),
    "nb_level": dict(label="Blanker level", q="NL0", lo=0, hi=10, d=3, group="Noise and filters"),
    "dnr": dict(label="Noise reduction", q="NR0", opts={"0": "Off", "1": "On"}, group="Noise and filters"),
    "dnr_level": dict(label="Reduction level", q="RL0", lo=1, hi=15, d=2, group="Noise and filters"),
    "autonotch": dict(label="Auto notch", q="BC0", opts={"0": "Off", "1": "On"}, group="Noise and filters"),
    "notch": dict(label="Manual notch", q="BP00", opts={"000": "Off", "001": "On"}, group="Noise and filters"),
    "notch_hz": dict(label="Notch at", q="BP01", lo=1, hi=320, d=3, scale=10, unit="Hz", group="Noise and filters"),
    "shift": dict(label="IF shift", q="IS0", lo=-1200, hi=1200, step=20, signed=True, unit="Hz", group="Noise and filters"),
    "narrow": dict(label="Narrow filter", q="NA0", opts={"0": "Off", "1": "On"}, group="Noise and filters"),
    "mic": dict(label="Mic gain", q="MG", lo=0, hi=100, d=3, group="Transmit audio"),
    "proc": dict(label="Speech processor", q="PR0", opts={"0": "Off", "1": "On"}, group="Transmit audio"),
    "proc_level": dict(label="Processor level", q="PL", lo=0, hi=100, d=3, group="Transmit audio"),
    "monitor": dict(label="Monitor", q="ML0", opts={"000": "Off", "001": "On"}, group="Transmit audio"),
    "monitor_level": dict(label="Monitor level", q="ML1", lo=0, hi=100, d=3, group="Transmit audio"),
    "keyspeed": dict(label="Key speed", q="KS", lo=4, hi=60, d=3, unit="wpm", group="CW and dial"),
    "pitch": dict(label="CW pitch", q="KP", lo=0, hi=75, d=2, scale=10, offset=300, unit="Hz", group="CW and dial"),
    "split": dict(label="Split", q="ST", opts={"0": "Off", "1": "On"}, group="CW and dial"),
    "clar": dict(label="Clarifier", q="CF0", opts={"00": "Off", "10": "On"}, group="CW and dial"),
    "lock": dict(label="Dial lock", q="LK", opts={"0": "Off", "1": "On"}, group="CW and dial"),
}


class RadioError(Exception):
    pass


def allowed_set(cmd):
    """Whitelist of write commands. CAT transmit, VOX on and 05-06 are never allowed."""
    return bool(SETTABLE.fullmatch(cmd)) and not cmd.startswith("EX0506") \
        and (not cmd.startswith("EX") or cmd[:6] in NAMES)


class Radio:
    name, manual, dial_ok, can_off, tcp, generation = "FT-891", False, True, True, 0, 0
    controls, caps = CONTROLS, {"power": True, "smeter": True, "po": True, "swr": True, "alc": True, "ptt": True}

    def __init__(self, opener, log=lambda *a: None):
        self._opener, self._log = opener, log
        self._s, self._lock = None, threading.RLock()
        self.before = self.after = None          # the session save watches every write through these

    @property
    def connected(self):
        return self._s is not None

    def open(self):
        with self._lock:
            if self._s:
                return
            self._s = self._opener()
            try:
                if self.ask("ID;") != "ID0650;":
                    raise RadioError("The FT-891 isn't answering. Is it turned on?")
            except Exception:
                self.close()
                raise

    def close(self):
        with self._lock:
            if self._s:
                try:
                    self._s.close()
                finally:
                    self._s = None

    def ask(self, cmd):
        if not re.fullmatch(r"(ID|FA|MD0|PC|TX|VX|SM0|RM[1-7]|SH0|NR0|EX\d{4}|FB|AG0|RG0|SQ0|MG|PA0|RA0|NB0|NL0|RL0|BC0"
                            r"|BP0[01]|GT0|IS0|CF0|KS|KP|PR0|PL|ML[01]|LK|ST|NA0|MC|MR\d{3});", cmd) or cmd.startswith("EX17"):
            raise RadioError(f"not a read command: {cmd}")
        with self._lock:
            if not self._s:
                raise RadioError("Radio is not connected.")
            try:
                for _ in range(2):
                    self._s.reset_input_buffer()
                    self._s.write(cmd.encode())
                    r = self._s.read_until(b";").decode("ascii", "replace")
                    if r.startswith(cmd[:-1]) and r.endswith(";"):
                        return r
            except OSError as e:            # serial.SerialException is an OSError
                self.close()
                raise RadioError("Lost the radio's USB connection.") from e
            raise RadioError(f"No valid reply from the radio to {cmd}")

    def value(self, key):
        return self.ask(key + ";")[len(key):-1]

    def put(self, key, val, verify=True):
        cmd = f"{key}{val};"
        if not allowed_set(cmd):
            raise RadioError(f"blocked command: {cmd}")
        with self._lock:
            if not self._s:
                raise RadioError("Radio is not connected.")
            if self.before:
                self.before(key)
            self._write(cmd)
            if verify:
                for _ in range(5):
                    time.sleep(0.05)
                    if self.value(key) == val:
                        if self.after:
                            self.after(key, val)
                        return
                raise RadioError(f"{NAMES.get(key, key)} did not change to {val}")

    def _write(self, cmd):
        try:
            self._s.write(cmd.encode())
        except OSError as e:
            self.close()
            raise RadioError("Lost the radio's USB connection.") from e

    def restore_menu(self, key, now, val):
        """Put one menu back to a value read from this radio earlier. Same length, never a protected menu."""
        if key not in MENUS or key in NEVER or len(val) != len(now) or not re.fullmatch(r"[+-]?\d+", val):
            raise RadioError(f"blocked menu: {key}")
        with self._lock:
            if not self._s:
                raise RadioError("Radio is not connected.")
            self._write(f"{key}{val};")
            for _ in range(5):
                time.sleep(0.05)
                if self.value(key) == val:
                    return
        raise RadioError(f"{key} did not change")

    def switch_off(self):
        """Yaesu's power command. True when the radio has stopped answering."""
        with self._lock:
            if self.tx_state() != "0":
                raise RadioError("The radio is transmitting, so it was left on.")
            self._write("PS0;")
            for _ in range(8):
                time.sleep(0.5)
                try:
                    self.ask("ID;")
                except RadioError:
                    return True
            return False

    def switch_on(self):
        """The manual asks for dummy data, then the command between one and two seconds later."""
        with self._lock:
            if not self._s:
                self._s = self._opener()
            try:
                self._write("PS1;")
                time.sleep(1.3)
                self._write("PS1;")
            finally:
                self.close()

    # -- everyday operations
    def freq(self):
        return int(self.value("FA"))

    def set_freq(self, hz):
        self.put("FA", f"{int(hz):09d}")

    def mode(self):
        return MODES.get(self.value("MD0"), "?")

    def get_control(self, name):
        """The value in everyday units, or the option's key."""
        c = CONTROLS[name]
        v = self.value(c["q"])
        if "opts" in c:
            if name == "agc" and v in "456":
                v = "4"
            if v not in c["opts"]:
                raise RadioError(f"unexpected {c['label']} value {v}")
            return v
        return int(v[-5:]) if c.get("signed") else int(v)

    def set_control(self, name, val):
        c = CONTROLS[name]
        if "opts" in c:
            if str(val) not in c["opts"]:
                raise ValueError("unknown option")
            raw = str(val)
        else:
            n = max(c["lo"], min(c["hi"], int(round(float(val) / c.get("step", 1)) * c.get("step", 1))))
            raw = f"{1 if n else 0}{n:+05d}" if c.get("signed") else f"{n:0{c['d']}d}"
        self.put(c["q"], raw, verify=False)
        time.sleep(0.05)
        got = self.get_control(name)
        if self.after:
            self.after(c["q"], raw)
        if str(got) != (str(val) if "opts" in c else str(n)):
            raise RadioError(f"{c['label']} did not change.")
        return got

    def do(self, action):
        self.put({"swap": "SV", "a2b": "AB", "b2a": "BA", "clar0": "RC"}[action], "", verify=False)

    def memories(self, progress=lambda f: None):
        """Read the radio's stored channels. Nothing is written."""
        out = []
        for n in range(1, 100):
            try:
                v = self.value(f"MR{n:03d}")
            except RadioError:
                if not self.connected:
                    raise
                break                                # the radio answers "?" for an empty channel
            out.append({"n": n, "hz": int(v[:9]), "mode": MODES.get(v[16:17], "")})
            progress(n / 99)
        return out

    def set_mode(self, name, any_mode=False):
        self.put("MD0", {v: k for k, v in MODES.items()}[name])

    def mode_key(self):
        return self.value("MD0")

    def is_data(self, name):
        return name == "DATA-U"

    def prepare_data(self):
        return self.apply(DIGITAL)

    def power(self):
        return int(self.value("PC"))

    def set_power(self, watts):
        self.put("PC", f"{max(5, min(100, int(watts))):03d}")

    def tx_state(self):
        """'0' receive, '1' keyed by CAT, '2' keyed by a PTT line or the mic."""
        return self.value("TX")

    def meters(self):
        return {k: int(self.value(c)) for k, c in
                (("po", "RM5"), ("alc", "RM4"), ("swr", "RM6"))}

    def smeter(self):
        return int(self.value("SM0"))

    def apply(self, profile):
        """Apply the DIGITAL settings. Returns [(name, old, new)] for the activity list."""
        with self._lock:
            self.set_mode("DATA-U")          # width and DNR are stored per mode
            done = []
            for key, val in profile:
                old = self.value(key)
                if old != val:
                    self.put(key, val)
                    done.append((NAMES[key], old, val))
                    self._log(f"{NAMES[key]}: {old} -> {val}")
            return done

    def mismatches(self, profile):
        return [NAMES[k] for k, v in profile if self.value(k) != v]


def open_cat(port, baud=38400):
    import serial
    s = serial.Serial()
    s.port, s.baudrate, s.stopbits = port, baud, 2
    s.timeout, s.write_timeout, s.exclusive = 0.4, 1, True
    s.rts = s.dtr = False
    s.open()
    return s


class HardwarePtt:
    """Keys through a serial port's RTS or DTR line. `find` gives the port each time it's opened."""
    def __init__(self, find, line="rts"):
        self._s, self._find, self._line = None, find, line

    def open(self):
        import serial
        if self._s:
            return
        s = serial.Serial()
        s.port, s.baudrate, s.exclusive = self._find(), 9600, True
        s.rts = s.dtr = False
        s.open()
        self._s = s

    def key(self, on):
        if self._s:
            setattr(self._s, self._line, bool(on))
        elif on:
            raise RadioError("The PTT port isn't open.")

    def close(self):
        if self._s:
            try:
                setattr(self._s, self._line, False)
            finally:
                self._s.close()
                self._s = None
