"""Olivia and Contestia: slow, rugged text modes that spread each letter over many tones."""
import numpy as np

from .dsp import RX, TX, pcm

FAMILY = {"olivia": (64, 0xE257E6D0291574EC, 13), "contestia": (32, 0xEDB88320, 5)}


def _hadamard(n):
    h = np.ones((1, 1))
    while len(h) < n:
        h = np.block([[h, h], [-h, h]])
    return h


def _gray(v):
    return v ^ (v >> 1)


class Code:
    def __init__(self, family, tones):
        self.n, code, self.shift = FAMILY[family]
        self.family, self.bits, self.tones = family, int(np.log2(tones)), tones
        self.had = _hadamard(self.n)                  # row c is the +-1 pattern for character c
        self.scr = np.array([[-1 if code >> ((t + b * self.shift) % self.n) & 1 else 1 for t in range(self.n)]
                             for b in range(self.bits)])
        t = np.arange(self.n)
        self.where = np.array([(b + t) % self.bits for b in range(self.bits)])
        g = np.array([_gray(s) for s in range(tones)])
        self.gray = g                                 # tone for each symbol value
        self.val = np.argsort(g)                      # symbol value for each tone
        self.sign = np.array([[-1 if (self.val[k] >> b) & 1 else 1 for k in range(tones)] for b in range(self.bits)])

    def to_code(self, c):
        if self.family == "olivia":
            return ord(c) & 127
        c = c.upper()
        return {" ": 59, "\r": 60, "\n": 0, "\b": 61, "\0": 0}.get(c, ord(c) - 32 if 33 <= ord(c) <= 90 else 31)

    def from_code(self, v):
        if self.family == "olivia":
            return chr(v)
        return {59: " ", 60: "\r", 0: "\0", 61: "\b"}.get(v, chr(v + 32) if v + 32 <= 90 else "")

    def block(self, chars):
        """One block of letters to a list of tones."""
        sym = np.zeros(self.n, int)
        for b, ch in enumerate(chars):
            v = self.to_code(ch)
            pat = self.had[v % self.n] * (1 if v < self.n else -1) * self.scr[b]
            sym |= np.where(pat < 0, 1, 0) << self.where[b]
        return self.gray[sym]

    def decode(self, mag):
        """mag: (n symbols, tones). Returns (letters, signal to noise)."""
        p = mag / (mag.sum(1, keepdims=True) + 1e-12)
        soft = p @ self.sign.T                                             # (n, bits)
        out, sig, noise = [], 0.0, 0.0
        t = np.arange(self.n)
        for b in range(self.bits):
            c = self.had @ (soft[t, self.where[b]] * self.scr[b])
            k = int(np.argmax(np.abs(c)))
            out.append(self.from_code(k if c[k] > 0 else k + self.n))
            sig += abs(c[k])
            noise += (np.sum(c ** 2) - c[k] ** 2) / (self.n - 1)
        return out, sig / self.bits / (np.sqrt(noise / self.bits) + 1e-9)


SHAPE = (1.0, 1.1913785723, -0.0793018558, -0.2171442026, -0.0014526076)


def _pulse(n):
    x = np.linspace(-np.pi, np.pi, n, endpoint=False)
    return sum(a * np.cos(k * x) for k, a in enumerate(SHAPE))


def transmit(text, f0, family="olivia", tones=8, bw=500, level_db=-1.0):
    c = Code(family, tones)
    text = text.replace("\n", "\r")
    text += "\0" * (-len(text) % c.bits + c.bits)            # one empty block, so the last letters are never cut
    seq = np.concatenate([c.block(text[i:i + c.bits]) for i in range(0, len(text), c.bits)])
    sp = bw / tones
    n = int(TX / sp)
    pulse = _pulse(2 * n)
    y = np.zeros((len(seq) + 1) * n)
    base = f0 - bw / 2 + sp / 2
    rng = np.random.default_rng(1)
    t = np.arange(2 * n) / TX
    for i, k in enumerate(seq):
        y[i * n:(i + 2) * n] += pulse * np.cos(2 * np.pi * (base + k * sp) * t + rng.uniform(0, 2 * np.pi))
    y /= np.abs(y).max()
    r = int(TX * 0.02)
    y[:r] *= np.linspace(0, 1, r)
    y[-r:] *= np.linspace(1, 0, r)
    return pcm(y, level_db)


class Receiver:
    OVER = 4                                          # timing steps per symbol

    def __init__(self, f0, family="olivia", tones=8, bw=500):
        self.f0 = self.tuned = f0
        self.c, self.sp, self.bw = Code(family, tones), bw / tones, bw
        self.n = int(RX / self.sp)                    # samples per symbol
        self.win = _pulse(2 * self.n)
        self.hop = self.n / self.OVER
        self.buf, self.pos = np.zeros(0), 0.0
        self.shifts = [k * self.sp / 4 for k in range(-8, 9)]          # tolerate being off by up to 2 tones
        t = np.arange(2 * self.n) / RX
        base = f0 - bw / 2 + self.sp / 2
        f = base + np.arange(tones)[None] * self.sp + np.array(self.shifts)[:, None]
        self.bank = (np.exp(-2j * np.pi * f[..., None] * t) * self.win).reshape(-1, 2 * self.n).T
        self.mags, self.step, self.quality = [], 0, 0.0
        self.best = None

    def feed(self, x):
        self.buf = np.concatenate([self.buf, np.asarray(x, float) / 32768])
        out = []
        while int(self.pos) + 2 * self.n <= len(self.buf):
            a = int(self.pos)
            m = np.abs(self.buf[a:a + 2 * self.n] @ self.bank).reshape(len(self.shifts), self.c.tones)
            self.mags.append(m)
            self.pos += self.hop
            self.step += 1
            need = self.c.n * self.OVER
            if len(self.mags) > need:
                self.mags.pop(0)
            if len(self.mags) >= need - self.OVER + 1:
                self._try(out)
        cut = int(self.pos)
        self.buf, self.pos = self.buf[cut:], self.pos - cut
        return "".join(out)

    def _try(self, out):
        w = np.array(self.mags[-(self.c.n - 1) * self.OVER - 1::self.OVER])     # (n, shifts, tones)
        lock = self.best and self.best[1]
        for k in ([lock[1]] if lock and self.step % 4 else range(len(self.shifts))):
            letters, snr = self.c.decode(w[:, k])
            if snr > 4.2 and (self.best is None or snr > self.best[0]):
                self.best = (snr, (self.step, k), letters)
        # a block is final once no better alignment turned up within 60% of a block
        if self.best and self.best[2] and self.step - self.best[1][0] > self.c.n * self.OVER * 6 // 10:
            snr, (at, k), letters = self.best
            self.quality = min(1.0, snr / 14)
            self.tuned = self.f0 + self.shifts[k]
            out.extend("\n" if ch == "\r" else ch for ch in letters if ch == "\r" or 32 <= ord(ch or "\0") < 127)
            self.best = None
            self.hold = at
            self.mags = self.mags[-(self.step - at):]           # the next block starts after this one
        elif not self.best:
            self.quality *= 0.99
