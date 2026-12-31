"""45.45 baud RTTY, 170 Hz shift, audio FSK. Mark is the higher tone, as on the air."""
import numpy as np

from .dsp import RX, TX, Mixer, edges, pcm

BAUD, SHIFT = 45.45, 170.0
LTRS = "\0E\nA SIU\rDRJNFCKTZLWHYPQOBG\x0eMXV\x0f"
FIGS = "\x003\n- \a87\r$4',!:(5\")2#6019?&\x0e./;\x0f"


def encode(text):
    out, figs = [31, 31], False
    for c in text.upper().replace("\n", "\r\n"):
        if c in LTRS and c not in "\0\x0e\x0f":
            both = c in FIGS
            if figs and not both:
                out.append(31)
                figs = False
            out.append(LTRS.index(c))
            if c == " ":
                figs = False                                  # unshift on space, the usual convention
        elif c in FIGS and c not in "\0\a\x0e\x0f":
            if not figs:
                out.append(27)
                figs = True
            out.append(FIGS.index(c))
    return out + [31]


def transmit(text, f0, level_db=-1.0):
    bits = [(1, 0.4)]                                         # steady mark to let the other end lock
    for c in encode(text):
        bits += [(0, 1 / BAUD)] + [((c >> i) & 1, 1 / BAUD) for i in range(5)] + [(1, 1.5 / BAUD)]
    bits.append((1, 0.2))
    t = np.round(np.cumsum([0] + [d for _, d in bits]) * TX).astype(int)
    f = np.empty(t[-1])
    for (b, _), a, z in zip(bits, t[:-1], t[1:]):
        f[a:z] = f0 + (SHIFT / 2 if b else -SHIFT / 2)
    return pcm(edges(np.sin(2 * np.pi * np.cumsum(f) / TX)), level_db)


class Receiver:
    def __init__(self, f0):
        self.f0 = self.tuned = f0
        dec = 24                                              # 500 samples a second, 11 per bit
        self.m = Mixer(f0 + SHIFT / 2, 32, dec)
        self.s = Mixer(f0 - SHIFT / 2, 32, dec)
        self.rate = RX / dec
        self.buf = np.zeros(0)
        self.em = self.es = 1e-4
        self.figs, self.quality = False, 0.0

    def feed(self, x):
        a, b = np.abs(self.m.feed(x)), np.abs(self.s.feed(x))
        d = np.empty(len(a))
        for i, (p, q) in enumerate(zip(a, b)):                # even out selective fading between the tones
            self.em = max(p, self.em * 0.997)
            self.es = max(q, self.es * 0.997)
            d[i] = p / (self.em + 1e-9) - q / (self.es + 1e-9)
        self.buf = np.concatenate([self.buf, d])
        spb, out, i = self.rate / BAUD, [], 1
        while i + spb * 7.2 < len(self.buf):
            if not (self.buf[i - 1] > 0 >= self.buf[i]):
                i += 1
                continue
            at = lambda k: self.buf[int(i + spb * (k + 0.25)):int(i + spb * (k + 0.75)) + 1].mean()
            v = [at(k) for k in range(7)]
            if v[0] > -0.15 or v[6] < 0.15:
                i += 1
                self.quality *= 0.95
                continue
            self.quality = 0.65 * self.quality + 0.35 * min(1, float(np.mean(np.abs(v))) * 1.4)
            c = sum(1 << k for k in range(5) if v[k + 1] > 0)
            if self.quality > 0.4:
                self._char(c, out)
            i += int(spb * 6.4)
        self.buf = self.buf[max(0, i - 1):]
        return "".join(out)

    def _char(self, c, out):
        if c == 31:
            self.figs = False
        elif c == 27:
            self.figs = True
        else:
            ch = (FIGS if self.figs else LTRS)[c]
            if ch == " ":
                self.figs = False
            if ch not in "\0\a\r":
                out.append(ch)
