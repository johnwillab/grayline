"""Morse code, sent as a clean keyed tone. In upper sideband that is an ordinary CW signal on the air."""
import random
import re

import numpy as np

from .dsp import RX, TX, Mixer, pcm

CODE = {"A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....", "I": "..",
        "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
        "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-", "Y": "-.--", "Z": "--..",
        "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-", "5": ".....", "6": "-....", "7": "--...",
        "8": "---..", "9": "----.", ".": ".-.-.-", ",": "--..--", "?": "..--..", "/": "-..-.", "=": "-...-",
        "+": ".-.-.", "-": "-....-", "@": ".--.-.", ":": "---...", "'": ".----.", "(": "-.--.", ")": "-.--.-"}
LEAD = re.compile(r"^(?:[ET*] )+(?=\S{2})")                   # clicks before the first real letter
RUN = {"SK": "...-.-", "BK": "-...-.-", "KN": "-.--."}          # sent as one sign, with no gap between the letters
BACK = {**{v: k for k, v in CODE.items()}, **{v: f" {k} " for k, v in RUN.items()}}
EASY = {"CQ", "DE", "TU", "73", "5NN", "K", "BK", "SK", "UR", "R"}   # sent so often that they come out a little quicker


class Fist:
    """How one person sends. The habits belong to the callsign and stay the same; the small unevenness is new every time.

    Kept well inside what people and decoders read easily. It never sends a wrong letter on purpose."""

    def __init__(self, who, rng=None):
        p = random.Random("fist " + who)
        self.dash, self.letter, self.word = p.uniform(2.95, 3.25), p.uniform(3.1, 3.45), p.uniform(7.0, 7.9)
        self.rng, self.drift = rng or random.Random(), 0.0

    def _near(self, sd):
        return 1 + max(-1.9 * sd, min(1.9 * sd, self.rng.gauss(0, sd)))

    def pace(self, word):
        """Speed wanders slowly through a message, and well-worn words go by faster."""
        self.drift = max(-0.045, min(0.045, 0.8 * self.drift + self.rng.gauss(0, 0.018)))
        return (1 + self.drift) * (0.97 if word in EASY else 1.0)

    def mark(self, e):
        return self.dash * self._near(0.05) if e == "-" else self._near(0.055)

    def gap(self, kind, after=""):
        if kind == "in":
            return self._near(0.06)
        if kind == "letter":
            return self.letter * self._near(0.08)
        think = self.rng.uniform(1, 4) if self.rng.random() < (0.3 if any(c.isdigit() for c in after) else 0.12) else 0
        return max(6.4, self.word * self._near(0.09)) + think     # never so tight that two words join; a short breath now and then, more often before figures


class Exact:
    """Textbook timing."""

    def pace(self, word):
        return 1.0

    def mark(self, e):
        return 3.0 if e == "-" else 1.0

    def gap(self, kind, after=""):
        return {"in": 1.0, "letter": 3.0, "word": 7.0}[kind]


def timing(text, wpm, fist=None):
    """[(seconds down, seconds up after it)] for a message."""
    fist, out = fist or Exact(), []
    words = [[RUN[w]] if w in RUN else [CODE[c] for c in w if c in CODE] for w in text.upper().split()]
    names = [w for w, x in zip(text.upper().split(), words) if x]
    words = [x for x in words if x]
    for i, signs in enumerate(words):
        dot = 1.2 / wpm * fist.pace(names[i])
        for j, sign in enumerate(signs):
            for k, e in enumerate(sign):
                kind = "in" if k < len(sign) - 1 else "letter" if j < len(signs) - 1 else "word"
                out.append((dot * fist.mark(e), dot * fist.gap(kind, names[i + 1] if kind == "word" and i + 1 < len(names) else "")))
    return out


def transmit(text, f0, wpm=18, level_db=-1.0, fist=None):
    r = int(TX * 0.006)
    ramp = 0.5 * (1 - np.cos(np.pi * np.arange(r) / r))
    parts = [np.zeros(int(TX * 0.15))]
    for down, up in timing(text, wpm, fist):
        k = np.ones(max(2 * r, int(TX * down)))
        k[:r] *= ramp
        k[-r:] *= ramp[::-1]
        parts += [k, np.zeros(int(TX * up))]
    env = np.concatenate(parts)
    return pcm(env * np.sin(2 * np.pi * f0 * np.arange(len(env)) / TX), level_db)


DEC = 48
RATE = RX / DEC                                              # 250 envelope samples a second
DOTS = 1.2 / np.geomspace(9, 42, 20) * RATE                  # dot lengths to try, in samples


def _smooth(e, n):
    n = max(1, int(round(n)))
    if n < 2:
        return e
    c = np.concatenate([[0.0], np.cumsum(np.concatenate([np.full(n // 2, e[0]), e, np.full(n - n // 2, e[-1])]))])
    return ((c[n:] - c[:-n]) / n)[:len(e)]


def _follow(e, win, *q):
    """Levels that move with fading: percentiles over overlapping windows, joined up."""
    skip, step = max(1, win // 80), max(1, win // 4)
    half = win // 2
    pad = np.concatenate([np.full(half, np.nan), e, np.full(half + 1, np.nan)])
    at = np.arange(0, len(e), step)
    w = np.sort(np.lib.stride_tricks.sliding_window_view(pad, 2 * half + 1)[at][:, ::skip], 1)      # gaps sort to the end
    have = np.maximum(1, (~np.isnan(w)).sum(1))
    x = np.arange(len(e))
    return [np.interp(x, at, w[np.arange(len(at)), ((have - 1) * k / 100).astype(int)]) for k in q]


def _runs(on):
    cut = np.flatnonzero(np.diff(on.astype(np.int8))) + 1
    a = np.concatenate([[0], cut])
    b = np.concatenate([cut, [len(on)]])
    return on[a], b - a


def _key(e, dot, floor):
    """Which samples are key-down for this dot length, with clicks and pinholes removed."""
    s = _smooth(e, 0.6 * dot)
    win = int(max(1.6 * RATE, 22 * dot))
    top, lo = _follow(s, win, 88, 12)
    top = np.maximum(top, 0.12 * np.percentile(s, 95))
    lo = np.minimum(np.maximum(lo, floor * 0.7), top)
    mid = np.maximum(lo + (top - lo) * 0.5, 2.3 * floor)     # plain noise averages 1.9 floors and peaks near 3
    on = (s > mid) & (top > 3.4 * floor)
    st, n = _runs(on)
    for small in (0.3 * dot, 0.42 * dot):                    # drop the shortest first
        keep = n >= small
        keep[0] = True
        on = np.repeat(np.where(keep, st, False), n)
        if not keep.all():                                   # a short run takes its neighbour's state
            idx = np.maximum.accumulate(np.where(keep, np.arange(len(st)), 0))
            on = np.repeat(st[idx], n)
        st, n = _runs(on)
    return st, n


def _fit(st, n, dot):
    """How badly the lengths fit Morse timing at this speed. Smaller is better."""
    marks = n[st].astype(float) / dot
    if len(marks) < 3:
        return 9.0, dot
    gaps = n[1:-1][~st[1:-1]].astype(float) / dot
    m = np.minimum(np.abs(np.log(marks / 1.0)), np.abs(np.log(marks / 3.0)))
    g = np.minimum(np.minimum(np.abs(np.log(gaps)), np.abs(np.log(gaps / 3.0))), np.where(gaps > 5, 0, 9)) if len(gaps) else np.zeros(1)
    dash = marks > 1.75
    cost = np.minimum(m, 1).mean() + 0.6 * np.minimum(g, 1).mean()
    if not dash.any() or dash.all():
        cost += 0.25                                         # all one length: could be any speed
    units = np.where(dash, marks / 3, marks)
    return cost, dot * float(np.median(units))


def decode(env, floor, dot=None):
    """Read a stretch of envelope. Returns text, dot length, and how well it fits (0 to 1)."""
    if len(env) < RATE * 0.3:
        return "", dot or 1.2 / 18 * RATE, 0.0
    best = None
    for d in (DOTS if dot is None else dot * np.array([0.82, 0.91, 1.0, 1.1, 1.21])):
        st, n = _key(env, d, floor)
        c, better = _fit(st, n, d)
        if best is None or c < best[0]:
            best = (c, better)
    cost, d = best
    d = float(np.clip(d, DOTS[-1] * 0.85, DOTS[0] * 1.15))
    st, n = _key(env, d, floor)
    marks = n[st]
    if len(marks) < 2:
        return "", d, 0.0
    gaps = n[1:-1][~st[1:-1]] / d
    letter = gaps[(gaps > 2) & (gaps < 9)]                   # people stretch these: learn how much
    typical = float(np.median(letter[letter < 5])) if (letter < 5).sum() >= 4 else 3.0
    word = max(4.6, min(6.5, typical * 1.6))
    out, cur, k = [], "", 0
    for on, r in zip(st, n):
        if on:
            cur += "-" if r > 1.9 * d else "."
            continue
        if r > 1.95 * d and cur:
            out.append(BACK.get(cur, "*"))
            cur = ""
        if r > word * d and out and out[-1] != " ":
            out.append(" ")
    if cur:
        out.append(BACK.get(cur, "*"))
    return " ".join("".join(out).split()), d, max(0.0, 1 - cost * 1.6)


class Signal:
    """One Morse signal: its envelope, and the text of what is being sent now."""

    def __init__(self, tone, n):
        self.id, self.tone = n, float(tone)
        self.mix = Mixer(tone, 45, DEC)
        self.env = np.zeros(0)
        self.start = 0                                       # sample number of env[0], at RATE
        self.floor, self.dot, self.text, self.fit, self.snr = 0.0, None, "", 0.0, 0.0
        self.last = 0                                        # end of the last mark
        self.t0 = None                                       # when this over began
        self.lost, self.peak = 0, 0.0

    @property
    def wpm(self):
        return 1.2 * RATE / self.dot if self.dot else 0.0

    @property
    def end(self):
        return self.start + len(self.env)


class Reader:
    """Reads every Morse signal between 300 and 2700 Hz. feed() returns the overs that have finished."""
    KEEP = 75                                                # seconds of one over

    def __init__(self, focus=None):
        self.sig, self.n, self.count = [], 0, 0
        self.ring = np.zeros(0, "<i2")
        self.frames = []
        self.focus, self._looked, self._read = focus, 0.0, 0.0
        self.noise, self._at = 1.0, 0

    @property
    def now(self):
        """Seconds of sound heard so far."""
        return self.count / RX

    def feed(self, x):
        self.ring = np.concatenate([self.ring, x])[-RX * 12:]
        self.count += len(x)
        while self._at + 2048 <= self.count:
            i = self._at - (self.count - len(self.ring))
            self._at += 1024
            if i >= 0:
                self.frames.append(np.abs(np.fft.rfft(self.ring[i:i + 2048] * np.hanning(2048))) / 32768 / 512)
        del self.frames[:-140]
        for s in self.sig:
            s.env = np.concatenate([s.env, np.abs(s.mix.feed(x))])
        if self.now - self._looked >= 1.0:
            self._looked = self.now
            self._look()
        done = []
        if self.now - self._read >= 0.5:
            self._read = self.now
            for s in list(self.sig):
                done += self._over(s)
        return done

    def _look(self):
        """Find new signals: tones well above the noise. A steady carrier is found too, but never reads as text."""
        if len(self.frames) < 12:
            return
        f = np.array(self.frames[-45:])
        loud = np.percentile(f, 82, 0)
        a, b = int(250 / 5.859), int(2750 / 5.859)
        self.noise = float(np.median(np.percentile(f, 50, 0)[a:b])) + 1e-7
        for k in np.argsort(loud[a:b])[::-1][:40] + a:
            if len(self.sig) >= 12 or loud[k] < 4.2 * self.noise:
                break
            if loud[k] < loud[k - 1] or loud[k] < loud[k + 1]:
                continue
            p, q, r = np.log(loud[k - 1:k + 2] + 1e-9)
            tone = (k + 0.5 * (p - r) / (p - 2 * q + r - 1e-9)) * RX / 2048
            if any(abs(tone - s.tone) < 48 for s in self.sig):
                continue
            if any(abs(tone - s.tone) < 150 and loud[k] < 0.15 * s.peak for s in self.sig):
                continue                                     # the edge of a strong neighbour
            self.n += 1
            s = Signal(tone, self.n)
            s.peak = loud[k]
            s.start = int((self.count - len(self.ring)) / DEC)
            s.env = np.abs(s.mix.feed(self.ring))            # go back for the beginning
            s.last = s.start
            self.sig.append(s)

    def _over(self, s):
        """Bring one signal's text up to date. An over ends when it goes quiet."""
        floor = self.noise * 0.95
        s.floor = float(np.clip(np.percentile(s.env[-int(RATE * 12):], 20), floor * 0.5, floor * 2.5)) if len(s.env) else floor
        if s.t0 is None and len(s.env) and s.env.max() < 2 * s.floor:      # nothing here to read
            text, d, fit = "", s.dot or DOTS[10], 0.0
        else:
            text, d, fit = decode(s.env, s.floor, s.dot if s.fit > 0.5 and len(s.text) > 10 else None)
        st, n = _key(s.env, d, s.floor) if len(s.env) > 50 else (np.zeros(1, bool), np.array([len(s.env)]))
        ends = np.cumsum(n)
        if st.any():
            s.last = s.start + int(ends[np.flatnonzero(st)[-1]])
            first = int(ends[np.flatnonzero(st)[0]] - n[np.flatnonzero(st)[0]])
            s.t0 = (s.start + first) / RATE
            top = float(np.percentile(s.env[max(0, first):], 88))
            s.snr = 20 * np.log10(max(top, 1e-9) / (s.floor * 1.1 + 1e-9))
        s.text, s.dot, s.fit = text, d, fit = LEAD.sub("", text), d, fit
        idle = (s.end - s.last) / RATE
        gone = max(1.4, 13 * d / RATE)
        out = []
        if st.any() and (idle > gone or len(s.env) > self.KEEP * RATE):
            if sane(text, fit):
                out.append(dict(id=s.id, tone=s.tone, text=text, wpm=s.wpm, snr=s.snr, fit=fit, t0=s.t0, t1=s.last / RATE))
                s.lost = 0
            else:
                s.lost += 1
            keep = int(0.3 * RATE)
            s.start, s.env, s.text = s.end - keep, s.env[-keep:], ""
        elif not st.any() and len(s.env) > 4 * RATE:
            cut = len(s.env) - int(3 * RATE)
            s.start, s.env = s.start + cut, s.env[cut:]
        if s.lost >= 3 or idle > 60:
            self.sig.remove(s)
        return out

    def live(self):
        """What is being received right now, best first."""
        return [dict(id=s.id, tone=s.tone, text=s.text, wpm=s.wpm, snr=s.snr, idle=(s.end - s.last) / RATE)
                for s in sorted(self.sig, key=lambda s: -s.snr) if sane(s.text, s.fit)]

    def busy(self, lo, hi, within=1.0):
        """Is anybody sending between these tones?"""
        return any(lo <= s.tone <= hi and s.fit > 0.3 and s.t0 is not None and (s.end - s.last) / RATE < within for s in self.sig)

    def quiet_tone(self):
        """The clearest place to call, near the usual 700 Hz if that is free."""
        if len(self.frames) < 6:
            return 700
        f = np.percentile(np.array(self.frames[-90:]), 90, 0)
        hz = np.arange(len(f)) * RX / 2048
        worst = [(f[(hz > t - 220) & (hz < t + 220)].max() * (1 + abs(t - 700) / 4000), t) for t in range(600, 2300, 50)]
        return min(worst)[1]

    def forget(self):
        """Start clean after transmitting: the sound from before and after don't join up."""
        for s in self.sig:
            s.start, s.env, s.text, s.last, s.t0 = s.end, np.zeros(0), "", s.end, None
        self.ring = self.ring[:0]
        self.frames.clear()


def sane(text, fit):
    """Noise decodes to a sprinkle of E, T, I and unknowns. Real sending doesn't."""
    t = text.replace(" ", "")
    return len(t) >= 2 and fit > 0.35 and t.count("*") <= 0.25 * len(t) and sum(c in "ETIA*" for c in t) <= 0.7 * len(t) + 1
