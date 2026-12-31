"""FT8, FT4, JT9 and WSPR: tones from the WSJT-X encoders, audio shaped here, decoded by jt9 and wsprd."""
import os
import re
import subprocess
import tempfile
import threading
import wave

import numpy as np

from . import tools

RATE, SPS_S, SLOT = 12000, 0.16, 15.0
# slot length, start of transmission, when to decode, seconds per symbol, tone spacing, smoothing, symbols
MODES = {"FT8": dict(slot=15.0, start=0.5, listen=13.6, sps=0.16, space=6.25, bt=2.0, n=79, late=4, width=50),
         "FT4": dict(slot=7.5, start=0.5, listen=6.2, sps=0.048, space=20.8333, bt=1.0, n=105, late=1.5, width=84),
         "JT9": dict(slot=60.0, start=1.0, listen=51.0, sps=0.576, space=12000 / 6912, bt=0, n=85, late=8, width=16),
         "WSPR": dict(slot=120.0, start=1.0, listen=114.0, sps=8192 / 12000, space=12000 / 8192, bt=0, n=162, late=3, width=6)}


def airtime(mode):
    return MODES[mode]["n"] * MODES[mode]["sps"]
CALL = re.compile(r"^(?=[A-Z0-9/]*\d)(?=[A-Z0-9/]*[A-Z])[A-Z0-9/]{3,11}$")
GRID = re.compile(r"^[A-R]{2}\d\d$")
REPORT = re.compile(r"^R?[+-]\d\d$")


def tones(msg, mode="FT8"):
    tool = {"FT8": "ft8code", "FT4": "ft4code", "JT9": "jt9code", "WSPR": "wsprcode"}[mode]
    out = tools.run([tool, msg], capture_output=True, text=True, timeout=5).stdout
    if mode == "WSPR":
        m = re.search(r"Channel symbols:([\d\s]+)", out)
        syms = [int(c) for c in m.group(1).split()] if m else []
        if len(syms) != 162 or re.sub(r"\s+", " ", out).find(f"Decoded message: {msg}") < 0:
            raise ValueError(f"WSPR can't send this: {msg}")
        return syms
    m = re.search(r"^\s*1\.\s+(.+?)\s{2,}(.+?)\s{2,}", out, re.M)
    if not m or m.group(2).strip().strip("*").strip() != msg:
        raise ValueError(f"{mode} can't send this message exactly: {msg}")
    tail = out[out.index("Channel symbols"):].split("\n", 1)[1]
    if mode == "FT8":
        tail = tail.split("\n", 1)[1]
    elif mode == "FT4":
        tail = tail.strip().splitlines()[-1]
    syms = re.sub(r"\D", "", tail)
    if len(syms) != MODES[mode]["n"]:
        raise ValueError(f"unexpected {tool} output")
    return [int(c) for c in syms]


def waveform(syms, f0, rate=48000, level_db=-1.0, mode="FT8"):
    """Gaussian-smoothed FSK as in the published FT8 and FT4 protocols; plain FSK for JT9 and WSPR."""
    M = MODES[mode]
    if not M["bt"]:
        at = np.round(np.arange(len(syms) + 1) * M["sps"] * rate).astype(int)
        f = np.repeat(np.asarray(syms, float), np.diff(at))
        y = np.sin(2 * np.pi * np.cumsum(f0 + M["space"] * f) / rate)
        r = rate // 50
        w = 0.5 * (1 - np.cos(np.pi * np.arange(r) / r))
        y[:r] *= w
        y[-r:] *= w[::-1]
        return (y * 32767 * 10 ** (level_db / 20)).astype("<i2")
    from math import erf, log, pi, sqrt
    n = int(round(rate * M["sps"]))
    k = pi * sqrt(2 / log(2)) * M["bt"]
    t = (np.arange(3 * n) - 1.5 * n) / n
    e = np.vectorize(erf)
    pulse = 0.5 * (e(k * (t + 0.5)) - e(k * (t - 0.5)))
    ext = [syms[0]] + list(syms) + [syms[-1]]
    f = np.zeros((len(syms) + 4) * n)
    for i, s in enumerate(ext):
        f[i * n:i * n + 3 * n] += s * pulse
    f = f[2 * n:2 * n + len(syms) * n]
    y = np.sin(2 * pi * np.cumsum(f0 + M["space"] * f) / rate)
    r = n // 8
    w = 0.5 * (1 - np.cos(pi * np.arange(r) / r))
    y[:r] *= w
    y[-r:] *= w[::-1]
    return (y * 32767 * 10 ** (level_db / 20)).astype("<i2")


_dir = None


_one = threading.Lock()


def _workdir():
    global _dir
    if _dir is None:
        _dir = tempfile.TemporaryDirectory(prefix="ham891-")
    return _dir.name


def write_wav(path, samples, rate):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(samples.tobytes())


def decode(samples, mycall="", depth=2, mode="FT8"):
    """Decode one slot of 12 kHz audio. Returns a list of dicts."""
    slot = MODES[mode]["slot"]
    buf = np.zeros(int(RATE * slot), "<i2")
    buf[:min(len(samples), len(buf))] = samples[:len(buf)]
    d = _workdir()                  # kept between slots: jt9 stores its FFT plans here
    name = "0000.wav" if mode == "JT9" else "000000_000000.wav"
    with _one:                      # the folder holds one recording at a time
        write_wav(os.path.join(d, name), buf, RATE)
        flag, per = {"FT8": ("-8", "15"), "FT4": ("-5", "7"), "JT9": ("-9", "60")}[mode]
        out = tools.run(["jt9", flag, "-d", str(depth), "-p", per, "-a", d, "-t", d, name],
                             cwd=d, capture_output=True, text=True, timeout=max(6, slot - 1)).stdout
    return parse(out, mycall)


def warm_up(mode):
    """The decoder's first run is slow while it plans. Do that on plain noise, before it matters."""
    try:
        decode(np.random.default_rng(1).normal(0, 60, int(RATE * MODES[mode]["slot"])).astype("<i2"), "", mode=mode)
    except (OSError, subprocess.SubprocessError):
        pass


def decode_wspr(samples, dial_hz, when):
    """Returns [{snr, dt, mhz, drift, call, grid, dbm}] for one two-minute slot."""
    d = _workdir()
    buf = np.zeros(RATE * 120, "<i2")
    buf[:min(len(samples), len(buf))] = samples[:len(buf)]
    name = when.strftime("%y%m%d_%H%M.wav")
    write_wav(os.path.join(d, name), buf, RATE)
    try:
        out = tools.run(["wsprd", "-f", f"{dial_hz / 1e6:.6f}", name], cwd=d, capture_output=True, text=True,
                             timeout=60).stdout
    finally:
        os.unlink(os.path.join(d, name))
    res = []
    for line in out.splitlines():
        m = re.match(r"^\d{4}\s+(-?\d+)\s+(-?[\d.]+)\s+([\d.]+)\s+(-?\d+)\s+<?([A-Z0-9/]+)>?\s+(\S+)?\s*(\d+)\s*$", line)
        if m:
            res.append({"snr": int(m[1]), "dt": float(m[2]), "mhz": float(m[3]), "drift": int(m[4]), "call": m[5],
                        "grid": m[6] or "", "dbm": int(m[7])})
    return res


def parse(out, mycall=""):
    res, seen = [], set()
    for line in out.splitlines():
        m = re.match(r"^\s*\d{4,6}\s+(-?\d+)\s+(-?\d+\.\d+)\s+(\d+)\s+[~+@]\s+(.*?)\s*$", line)
        if not m:
            continue
        text = re.sub(r"\s+(\?\s*)?(a\d)?$", "", m.group(4)).strip()
        if text in seen:
            continue
        seen.add(text)
        d = {"snr": int(m.group(1)), "dt": float(m.group(2)), "freq": int(m.group(3)), "text": text}
        w = text.replace("<", "").replace(">", "").split()
        d["to_me"] = bool(mycall) and bool(w) and w[0] == mycall
        d["cq"] = bool(w) and w[0] == "CQ"
        if d["cq"]:
            c = [x for x in w[1:] if CALL.match(x) and not GRID.match(x)]
            d["call"] = c[0] if c else ""
        else:
            d["call"] = w[1] if len(w) > 1 and CALL.match(w[1]) else ""
        d["grid"] = w[-1] if len(w) > 2 and GRID.match(w[-1]) and w[-1] != "RR73" else ""
        res.append(d)
    return res


class Qso:
    """Auto-sequencer for one contact. Feed it decodes; it says what to send next."""
    MAX_REPEATS = 6

    def __init__(self, mycall, mygrid):
        self.roger = "RR73"                  # JT9 has no RR73, so it uses RRR
        self.my, self.grid = mycall, mygrid[:4].upper()
        self.reset()

    def reset(self):
        self.dx = self.dxgrid = ""
        self.state, self.sent, self.rcvd, self.repeats = "idle", "", "", 0
        self.cqing, self.tag, self.free = False, "", ""
        self.logged = False

    def call_cq(self, tag=""):
        self.reset()
        self.cqing, self.state, self.tag = True, "cq", tag

    def say(self, text):
        """Send one message of the operator's own."""
        self.state, self.free, self.repeats = "free", text, 0

    def answer(self, d):
        """Start a contact from a decode the user clicked."""
        self.reset()
        self.dx, self.dxgrid, self.report = d["call"], d.get("grid", ""), d["snr"]
        if d.get("to_me"):
            self.feed([d])
        else:
            self.state = "grid"

    @staticmethod
    def _fmt(n):
        return f"{max(-30, min(49, n)):+03d}"

    def message(self):
        return {"free": self.free, "cq": " ".join(x for x in ("CQ", self.tag, self.my, self.grid) if x), "grid": f"{self.dx} {self.my} {self.grid}",
                "report": f"{self.dx} {self.my} {self.sent}", "rreport": f"{self.dx} {self.my} R{self.sent}",
                "rr73": f"{self.dx} {self.my} {self.roger}", "73": f"{self.dx} {self.my} 73"}.get(self.state, "")

    def feed(self, decodes):
        """Advance on messages addressed to me. Returns True if the contact is complete."""
        for d in decodes:
            if not d["to_me"] or not d["call"]:
                continue
            if self.state == "cq":
                self.dx, self.dxgrid = d["call"], d["grid"]
            elif d["call"] != self.dx:
                continue
            last = d["text"].split()[-1]
            old = self.state
            if GRID.match(last) and last != "RR73":
                self.dxgrid = last
                self.sent = self.sent or self._fmt(d["snr"])
                self.state = "report"
            elif REPORT.match(last):
                self.rcvd = last.lstrip("R")
                self.sent = self.sent or self._fmt(d["snr"])
                self.state = "rr73" if last.startswith("R") else "rreport"
            elif last in ("RR73", "RRR", "73"):
                self.state = "done" if last == "73" or old == "73" else "73"
            if self.state != old:
                self.repeats = 0
            return self.complete()
        return False

    def complete(self):
        """Both reports exchanged and confirmed: time to log, once."""
        if not self.logged and self.sent and self.rcvd and self.state in ("rr73", "73", "done"):
            self.logged = True
            return True
        return False

    def after_tx(self):
        """Called after each transmission. Returns False when transmitting should stop."""
        if self.state == "cq":
            self.repeats += 1
            return self.repeats < 20
        self.repeats += 1
        if self.state == "73":
            self.state = "done"
            return False
        return self.state != "done" and self.repeats < (3 if self.state == "rr73" else self.MAX_REPEATS)
