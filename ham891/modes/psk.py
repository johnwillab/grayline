"""BPSK31 and BPSK63 with varicode."""
import numpy as np

from .dsp import RX, TX, Mixer, pcm
from .varicode import DECODE, ENCODE


def transmit(text, f0, baud=31.25, level_db=-1.0):
    bits = [0] * int(baud) + [int(b) for c in text.encode("latin-1", "replace") for b in ENCODE[c & 127] + "00"]
    bits += [1] * int(baud * 0.8)
    n = int(TX / baud)
    sym = np.ones(len(bits) + 1)
    for i, b in enumerate(bits):
        sym[i + 1] = sym[i] if b else -sym[i]
    w = 0.5 * (1 + np.cos(np.pi * np.arange(n) / n))          # cosine move from one symbol to the next
    env = (sym[:-1, None] * w + sym[1:, None] * (1 - w)).ravel()
    env[:n] *= 1 - w
    env[-n:] *= w
    return pcm(env * np.sin(2 * np.pi * f0 * np.arange(len(env)) / TX), level_db)


class Receiver:
    def __init__(self, f0, baud=31.25):
        self.baud, self.f0 = baud, f0
        self.mix = Mixer(f0, baud * 0.95, int(RX / baud / 16))
        self.sync, self.clk = np.zeros(16), 0.0
        self.prev, self.sh, self.q = 1 + 0j, 0, 0j

    @property
    def quality(self):
        return min(1.0, abs(self.q))

    @property
    def tuned(self):
        return self.mix.f0

    def feed(self, x):
        out = []
        for z in self.mix.feed(x):
            i = int(self.clk)
            self.sync[i] = 0.8 * self.sync[i] + 0.2 * abs(z)
            s = self.sync.sum()
            self.clk -= ((self.sync[:8].sum() - self.sync[8:].sum()) / s if s > 1e-12 else 0) / 5
            self.clk += 1
            if self.clk < 0:
                self.clk += 16
            elif self.clk >= 16:
                self.clk -= 16
                self._symbol(z, out)
        return "".join(out)

    def _symbol(self, z, out):
        ph = np.angle(np.conj(self.prev) * z)
        self.prev = z
        bit = abs(ph) < np.pi / 2
        self.q = self.q * 0.95 + 0.05 * np.exp(2j * ph)
        err = ph if bit else ph - np.copysign(np.pi, ph)
        if self.quality > 0.35:                               # follow a drifting signal, within 10 Hz
            f = self.mix.f0 + err * self.baud / (2 * np.pi) * 0.04
            self.mix.f0 = min(self.f0 + 10, max(self.f0 - 10, f))
        self.sh = ((self.sh << 1) | bit) & 0xFFFF
        if self.sh & 3 == 0:
            c = DECODE.get(self.sh >> 2)
            self.sh = 0
            if c is not None and self.quality > 0.42 and (c >= 32 or c in (10, 13, 8)):
                out.append("\n" if c == 13 else "" if c == 10 else chr(c))
