"""Small streaming building blocks shared by the keyboard modes."""
import numpy as np

RX, TX = 12000, 48000


def lowpass(cut, rate, n):
    t = np.arange(n) - (n - 1) / 2
    h = np.sinc(2 * cut / rate * t) * np.blackman(n)
    return h / h.sum()


class Mixer:
    """Shift f0 to zero, low-pass and decimate, keeping state between blocks."""

    def __init__(self, f0, cut, dec, rate=RX, taps=None):
        self.f0, self.dec, self.rate = float(f0), dec, rate
        self.h = lowpass(cut, rate, taps or int(3.2 * rate / cut) | 1)
        self.tail = np.zeros(len(self.h) - 1, complex)
        self.ph, self.skip = 0.0, 0

    def feed(self, x):
        n = np.arange(len(x))
        w = 2 * np.pi * self.f0 / self.rate
        z = np.asarray(x, float) / 32768 * np.exp(-1j * (self.ph + w * n))
        self.ph = (self.ph + w * len(x)) % (2 * np.pi)
        buf = np.concatenate([self.tail, z])
        self.tail = buf[len(buf) - len(self.h) + 1:]
        m = len(self.h)
        starts = np.arange(self.skip, len(buf) - m + 1, self.dec)
        self.skip = (starts[-1] + self.dec if len(starts) else self.skip) - len(x)
        if not len(starts):
            return np.zeros(0, complex)
        view = np.lib.stride_tricks.sliding_window_view(buf, m)[starts]
        return view @ self.h[::-1]


def pcm(y, level_db):
    return (np.clip(y, -1, 1) * 32767 * 10 ** (level_db / 20)).astype("<i2")


def edges(y, rate=TX, ms=5):
    """Raised-cosine start and end, so keying doesn't click."""
    n = min(len(y) // 2, int(rate * ms / 1000))
    w = 0.5 * (1 - np.cos(np.pi * np.arange(n) / n))
    y[:n] *= w
    y[-n:] *= w[::-1]
    return y
