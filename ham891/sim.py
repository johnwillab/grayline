"""Simulated FT-891 and PTT line, for testing without hardware."""
import re
import threading
import time


class SimRadio:
    def __init__(self):
        self.v = {"ID": "0650", "FA": "007102300", "MD0": "C", "PC": "025", "TX": "0", "VX": "0",
                  "SM0": "080", "SH0": "117", "NR0": "0", "EX0506": "3", "EX0801": "1",
                  "EX0803": "+1500", "EX0804": "+1500", "EX0805": "00", "EX0807": "00",
                  "EX0809": "1", "EX0810": "0", "EX0812": "0", "EX1616": "0"}
        from .radio import CONTROLS, MENUS
        signed = {"EX0513", "EX0517", "EX0803", "EX0804", "EX1202", "EX1502", "EX1505", "EX1508", "EX1511", "EX1514", "EX1517"}
        for m in MENUS:
            self.v.setdefault(m, "+00" if m in signed else "1")
        self.v["FB"] = "014250000"
        for c in CONTROLS.values():                  # a plausible front panel
            self.v.setdefault(c["q"], next(iter(c["opts"])) if "opts" in c else
                              "0+0000" if c.get("signed") else f"{(c['lo'] + c['hi']) // 3:0{c['d']}d}")
        self.v["MR001"] = "007102300+000000" + "C" + "00000"
        self.per = {"SH0", "NR0", "NB0", "NA0", "GT0"}   # the radio keeps these for each mode
        self.modes, self.off, self.stuck = {}, False, set()
        self.sent, self.keyed, self.rf, self.dead, self.dropout = [], False, True, False, False
        self._out = b""

    def __call__(self):              # used as the "opener"
        return self

    def reset_input_buffer(self):
        self._out = b""

    def write(self, data):
        if self.dead:
            raise OSError("unplugged")
        for cmd in re.findall(r"[^;]+", data.decode()):
            self.sent.append(cmd + ";")
            if cmd in ("PS0", "PS1"):
                self.off = cmd == "PS0"
            if self.off:
                self._out = b""
                continue
            if cmd.startswith("MD0") and len(cmd) == 4 and cmd[3] != self.v["MD0"]:
                self.modes[self.v["MD0"]] = {k: self.v[k] for k in self.per}
                self.v.update(self.modes.get(cmd[3], {"SH0": "010", "NR0": "0", "NB0": "0", "NA0": "0", "GT0": "4"}))
            on = self.keyed and not self.dropout
            live = {"TX": "2" if on else "0", "RM5": "095" if on and self.rf else "000",
                    "RM4": "110" if on else "000", "RM6": "052" if on else "000"}
            if cmd in live or cmd in self.v:
                self._out += f"{cmd}{live.get(cmd, self.v.get(cmd))};".encode()
                continue
            for key in sorted(self.v, key=len, reverse=True):
                if cmd.startswith(key):
                    if key in self.stuck:
                        break
                    self.v[key] = cmd[len(key):]
                    break
            else:
                self._out += b"?;"

    def read_until(self, _):
        i = self._out.find(b";") + 1
        r, self._out = self._out[:i], self._out[i:]
        return r

    def close(self):
        pass


class SimPtt:
    def __init__(self, radio):
        self.radio, self.opened, self.history = radio, False, []

    def open(self):
        self.opened = True

    def key(self, on):
        self.radio.keyed = bool(on)
        self.history.append(bool(on))

    def close(self):
        self.radio.keyed = False
        self.opened = False


class SimPlayer:
    def __init__(self):
        self.end = 0

    def start(self, y):
        import time
        self.end = time.time() + len(y) / 48000

    def playing(self):
        import time
        return time.time() < self.end

    def stop(self):
        self.end = 0


class SimAir:
    """A made-up band: stations calling CQ, and somebody chatting or sending a picture in the other modes."""
    level_db = -38.0

    def __init__(self, my="KD7XAB"):
        self.my = my
        self.on, self.hint, self.t0, self._loop, self._for, self.op = False, "", time.time(), None, None, None

    def start(self):
        self.on = True

    def stop(self):
        self.on = False

    def alive(self):
        return self.on

    @property
    def count(self):
        return int((time.time() - self.t0) * 12000)

    def _audio(self):
        """A repeating stretch of band noise with one signal in it, for the current mode."""
        import numpy as np
        if self._for != self.hint:
            from . import config, digital
            from .modes import sstv
            y = np.zeros(120000)
            if self.hint in digital.TEXT:
                m = digital.TEXT[self.hint]
                y = m[1]("CQ CQ CQ de N0SIM N0SIM N0SIM pse k   W1AW de N0SIM Good morning, your signal is 579 579. Name is Sam. How copy? k   ", m[4], {**config.DEFAULTS})[::4].astype(float)
            elif self.hint == "SSTV":
                _, w, h = sstv.MODES["Robot 36"][:3]
                a, b = np.mgrid[0:h, 0:w]
                rgb = np.stack([a * 255 // h, b * 255 // w, 255 - a * 255 // h], 2).astype("uint8")
                rgb[h // 3:h // 2, w // 4:3 * w // 4] = 255
                y = np.concatenate([sstv.transmit(rgb, "Robot 36")[::4].astype(float), np.zeros(60000)])
            self._loop = (y * 0.2 + np.random.default_rng(1).normal(0, 120, len(y))).astype("<i2")
            self._for, self._off = self.hint, self.count      # each mode starts from the beginning
        return self._loop

    def fresh(self, pos):
        import numpy as np
        if self.hint == "CW":
            self.op = self.op or SimMorse(self.count, self.my)
            end = self.count
            pos = max(pos, end - 120000)
            return self.op.audio(pos, end), end
        end, a = self.count, self._audio()
        pos = max(pos, end - 120000)
        return a[(np.arange(pos, end) - self._off) % len(a)], end

    def spectrum(self, bins=340):
        import numpy as np
        if self.hint in ("FT8", "FT4", "JT9", "WSPR", ""):
            y = 30 + 6 * np.random.random(bins)
            y[[114, 115, 116, 80, 81, 214, 215]] += 25
            return y.round(1).tolist()
        x = self.fresh(self.count - 4096)[0].astype(float)
        p = np.abs(np.fft.rfft(x[:4096] * np.hanning(len(x[:4096])), 4096))[:1024]
        return (20 * np.log10(p[:bins * 3].reshape(-1, 3).max(1) + 1) - 30).round(1).tolist()

    def since(self, t0):
        import numpy as np
        from . import ft8
        mode = self.hint if self.hint in ("FT4", "JT9") else "FT8"
        slot = {"FT8": 15, "FT4": 7.5, "JT9": 60}[mode]
        x = np.random.default_rng().normal(0, 60, int(slot * 12000))
        msgs = [("CQ N0SIM DM78", 1000), ("W1AW K1ABC -12", 700)] if round(t0 / slot) % 2 else [("CQ POTA W0TST EM17", 1880)]
        for m, f in msgs:
            y = ft8.waveform(ft8.tones(m, mode), f, rate=12000, mode=mode).astype(float) * 0.02
            at = 12000 if mode == "JT9" else 6000
            y = y[:len(x) - at]
            x[at:at + len(y)] += y
        return x.astype("<i2")


class SimMorse:
    """Morse operators who listen. They read the actual sound the app sends, then answer it."""

    SPEED = 18

    def __init__(self, start, my="KD7XAB"):
        self.my = my
        self.queue, self.stage = [], ""                  # [(first sample, sound)]
        self._add(start + 6000, "CQ CQ DE N0SIM N0SIM K", 700, self.SPEED)
        self._add(start + 30000, "CQ POTA DE K1ABC K1ABC K", 1400, 22)
        self.next = start + 12000 * 24

    def _add(self, at, text, tone, wpm):
        from .modes import cw
        self.queue.append((int(at), cw.transmit(text, tone, wpm, fist=cw.Fist(text.split()[-2]))[::4].astype(float) * 0.12))
        self.queue = self.queue[-12:]

    def audio(self, a, b):
        import numpy as np
        if b > self.next and not self.stage:
            self._add(b + 1200, "CQ CQ DE N0SIM N0SIM K", 700, self.SPEED)
            self._add(b + 24000, "CQ POTA DE K1ABC K1ABC K", 1400, 22)
            self.next = b + 12000 * 24
        x = np.random.default_rng(a).normal(0, 120, b - a)
        for at, y in list(self.queue):
            lo, hi = max(a, at), min(b, at + len(y))
            if hi > lo:
                x[lo - a:hi - a] += y[lo - at:hi - at]
        return x.clip(-32000, 32000).astype("<i2")

    def hear(self, samples, now):
        """What the app just sent, as sound at 48 kHz."""
        import numpy as np
        from .modes import cw
        r, x = cw.Reader(), np.concatenate([samples[::4], np.zeros(48000, "<i2")])
        x = x + np.random.default_rng(1).normal(0, 20, len(x)).astype("<i2")
        got = [o for i in range(0, len(x), 6000) for o in r.feed(x[i:i + 6000])]
        if not got:
            return
        text, tone = " ".join(o["text"] for o in got), got[0]["tone"]
        end = now + len(samples) / 4 + 9000
        self.queue = [q for q in self.queue if q[0] <= now]
        who, wpm = ("K1ABC", 22) if tone > 1200 and not self.stage.startswith("cq") else ("N0SIM", self.SPEED)
        if "QRL" in text:
            return
        if text.startswith("CQ"):
            self.stage = "cq"
            return self._add(end, f"{self.my} DE W0TST W0TST K", tone + 20, self.SPEED)
        if self.stage == "cq":
            self.stage = "cq done"
            return self._add(end, f"{self.my} DE W0TST R TU UR 579 579 NAME JO QTH IOWA {self.my} DE W0TST K", tone + 20, self.SPEED)
        if re.search(r"\b5[1-9N]N\b", text):
            self.stage = ""
            self.next = end + 12000 * 40
            return self._add(end, "TU 73 E E" if who == "K1ABC" else f"{self.my} DE N0SIM R TNX 73 SK", tone, wpm)
        if self.my in text and "73" not in text:
            self.stage = "in contact"
            self._add(end, f"{self.my} UR 5NN 5NN CT CT BK" if who == "K1ABC" else f"{self.my} DE N0SIM GM UR RST 579 579 NAME SAM QTH DENVER HW? {self.my} DE N0SIM K", tone, wpm)
        else:
            self.stage = ""


class SimPlayer:
    """Pretends to play for as long as the real sound would last."""

    def __init__(self, air=None):
        self.until, self.air = 0, air

    def start(self, samples):
        if self.air and self.air.hint == "CW" and self.air.op:
            threading.Thread(target=self.air.op.hear, args=(samples, self.air.count), daemon=True).start()
        self.until = time.time() + len(samples) / 48000

    def playing(self):
        return time.time() < self.until

    def stop(self):
        self.until = 0
