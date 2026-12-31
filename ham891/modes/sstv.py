"""Slow-scan TV pictures: Martin M1/M2, Scottie S1/S2 and Robot 36."""
import numpy as np

from .dsp import RX, TX, edges, lowpass, pcm

# name: (VIS code, width, height, sync ms, porch ms, separator ms, one colour scan ms)
MODES = {"Martin M1": (44, 320, 256, 4.862, 0.572, 0.572, 146.432),
         "Martin M2": (40, 320, 256, 4.862, 0.572, 0.572, 73.216),
         "Scottie S1": (60, 320, 256, 9.0, 1.5, 1.5, 138.240),
         "Scottie S2": (56, 320, 256, 9.0, 1.5, 1.5, 88.064),
         "Robot 36": (8, 320, 240, 9.0, 3.0, 4.5, 88.0)}
BY_VIS = {v[0]: k for k, v in MODES.items()}


def line_ms(mode):
    _, _, _, sync, porch, sep, scan = MODES[mode]
    if mode.startswith("Martin"):
        return sync + porch + 3 * (scan + sep)
    if mode.startswith("Scottie"):
        return 2 * sep + 3 * scan + sync + porch
    return 150.0


def seconds(mode):
    return line_ms(mode) * MODES[mode][2] / 1000 + 0.95 + (0.009 if mode.startswith("Scottie") else 0)


def _ycc(rgb):
    r, g, b = (rgb[..., i].astype(float) for i in range(3))
    return (16 + 0.257 * r + 0.504 * g + 0.098 * b, 128 + 0.439 * r - 0.368 * g - 0.071 * b,
            128 - 0.148 * r - 0.291 * g + 0.439 * b)


def segments(rgb, mode):
    """List of (milliseconds, tone in Hz or a row of tones)."""
    vis, w, h, sync, porch, sep, scan = MODES[mode]
    tone = lambda row: 1500 + row.astype(float) * 800 / 255
    out = [(300, 1900), (10, 1200), (300, 1900), (30, 1200)]
    bits = [(vis >> i) & 1 for i in range(7)]
    bits.append(sum(bits) % 2)
    out += [(30, 1100 if b else 1300) for b in bits] + [(30, 1200)]
    if mode.startswith("Martin"):
        for y in range(h):
            out += [(sync, 1200), (porch, 1500)]
            for c in (1, 2, 0):
                out += [(scan, tone(rgb[y, :, c])), (sep, 1500)]
    elif mode.startswith("Scottie"):
        out.append((sync, 1200))
        for y in range(h):
            out += [(sep, 1500), (scan, tone(rgb[y, :, 1])), (sep, 1500), (scan, tone(rgb[y, :, 2])),
                    (sync, 1200), (porch, 1500), (scan, tone(rgb[y, :, 0]))]
    else:
        Y, cr, cb = _ycc(rgb)
        for y in range(h):
            even = y % 2 == 0
            pair = slice(y - y % 2, y - y % 2 + 2)
            c = (cr if even else cb)[pair].mean(0)
            out += [(sync, 1200), (porch, 1500), (scan, tone(Y[y])), (sep, 1500 if even else 2300),
                    (1.5, 1900), (scan / 2, tone(c))]
    return out


def transmit(rgb, mode, level_db=-1.0, shift=0):
    segs = segments(rgb, mode)
    ends = np.round(np.cumsum([0.0] + [ms for ms, _ in segs]) * TX / 1000).astype(int)
    f = np.empty(ends[-1])
    for (_, v), a, b in zip(segs, ends[:-1], ends[1:]):
        f[a:b] = v if np.isscalar(v) else v[np.arange(b - a) * len(v) // (b - a)]
    return pcm(edges(np.sin(2 * np.pi * np.cumsum(f + shift) / TX)), level_db)


class Receiver:
    """Feed 12 kHz audio. `rgb` fills in as lines arrive."""

    def __init__(self):
        self.h1 = lowpass(900, RX, 41) * np.exp(2j * np.pi * 1750 / RX * np.arange(41))      # 850-2650 Hz, one-sided
        self.reset()
        self.tail = np.zeros(41)

    def reset(self):
        self.mode, self.rgb, self.line, self.quality = "", None, 0, 0.0
        self.f, self.base = np.zeros(0), 0
        self.done = False

    @property
    def progress(self):
        return self.line / MODES[self.mode][2] if self.mode else 0

    def feed(self, x):
        buf = np.concatenate([self.tail, np.asarray(x, float)])
        self.tail = buf[-41:]
        z = np.convolve(buf, self.h1, "valid")
        f = np.angle(z[1:] * np.conj(z[:-1])) * RX / (2 * np.pi)
        self.f = np.concatenate([self.f, f])
        if not self.mode or self.done:
            self._find_vis()
        if self.mode and not self.done:
            self._lines()
        if (not self.mode or self.done) and len(self.f) > RX * 3:
            self.f = self.f[-RX * 2:]

    def start(self, mode):
        """Begin without the header, for a picture that is already under way."""
        self.mode, self.line, self.done, self.off = mode, 0, False, 0.0
        self.rgb = np.zeros((MODES[mode][2], MODES[mode][1], 3), np.uint8)
        self.cr = self.cb = None
        self.pos, self.rate = 0.0, 1.0

    def _find_vis(self):
        ms = RX / 1000
        need = int(925 * ms)
        if len(self.f) < need:
            return
        step = int(5 * ms)
        sm = np.convolve(self.f, np.ones(step * 2) / (step * 2), "same")
        for a in range(0, len(sm) - need, step):
            lead = sm[a + int(20 * ms):a + int(280 * ms):step]
            off = np.median(lead) - 1900
            if abs(off) > 120 or np.mean(np.abs(lead - 1900 - off) < 60) < 0.8:
                continue
            brk = sm[a + int(301 * ms):a + int(311 * ms)]
            if brk.min() > 1550 + off:
                continue
            lead2 = sm[a + int(330 * ms):a + int(590 * ms):step]
            if np.mean(np.abs(lead2 - 1900 - off) < 60) < 0.8:
                continue
            # the exact start: where the second leader drops to the 1200 Hz start bit
            region = sm[a + int(580 * ms):a + int(660 * ms)]
            drop = np.nonzero(region < 1550 + off)[0]
            if not len(drop):
                continue
            s = a + int(580 * ms) + drop[0]
            if len(self.f) < s + int(305 * ms):
                return
            bit = [np.median(self.f[s + int((30 * i + 8) * ms):s + int((30 * i + 22) * ms)]) - off for i in range(1, 10)]
            v = [1 if b < 1200 else 0 for b in bit[:8]]
            code = sum(b << i for i, b in enumerate(v[:7]))
            if sum(v) % 2 or code not in BY_VIS:
                continue
            self.start(BY_VIS[code])
            self.off = off
            self.f = self.f[s + int(300 * ms):]
            if self.mode.startswith("Scottie"):
                self.pos = 9.0 * ms
            return

    def _lines(self):
        _, w, h, sync, porch, sep, scan = MODES[self.mode]
        ms = RX / 1000
        L = line_ms(self.mode) * ms
        sync_at = (2 * sep + 2 * scan) * ms if self.mode.startswith("Scottie") else 0.0
        while self.line < h and self.pos + L + 30 * ms < len(self.f):
            # nudge timing to the sync pulse, so a slightly slow sound card doesn't slant the picture
            want = self.pos + sync_at
            wide = 14 if self.line < 3 else 5             # some senders leave out Scottie's opening sync
            a = int(max(0, want - wide * ms))
            seg = (self.f[a:int(want + (sync + wide) * ms)] - self.off < 1350).astype(float)
            n = int(sync * ms)
            if len(seg) > n:
                c = np.convolve(seg, np.ones(n) / n, "valid")
                hit = np.nonzero(c >= c.max() - 1e-9)[0].mean()
                self.quality = 0.9 * self.quality + 0.1 * c.max()
                if c.max() > 0.7:
                    move = a + hit - want
                    self.pos += move if self.line < 3 else np.clip(move, -2 * ms, 2 * ms) * (0.5 if self.line < 6 else 0.12)
                    self.pos = max(self.pos, 1.0)

            def row(t0, dur, count=w):
                e = self.pos + (t0 + np.arange(count + 1) * dur / count) * ms
                cs = np.concatenate([[0], np.cumsum(self.f[int(e[0]) - 1:int(e[-1]) + 3])])
                q = np.interp(e - (int(e[0]) - 1), np.arange(len(cs)), cs)
                v = (q[1:] - q[:-1]) / (e[1:] - e[:-1]) - self.off
                return np.clip((v - 1500) * 255 / 800, 0, 255)
            y = self.line
            if self.mode.startswith("Martin"):
                for i, c in enumerate((1, 2, 0)):
                    self.rgb[y, :, c] = row(sync + porch + i * (scan + sep), scan)
            elif self.mode.startswith("Scottie"):
                self.rgb[y, :, 1] = row(sep, scan)
                self.rgb[y, :, 2] = row(2 * sep + scan, scan)
                self.rgb[y, :, 0] = row(2 * sep + 2 * scan + sync + porch, scan)
            else:
                Y, c = row(12, 88), row(106, 44)
                if y % 2 == 0:
                    self.cr, self.y0 = c, Y
                    self.rgb[y] = np.clip(Y, 0, 255)[:, None]
                else:
                    for k, yy in ((y - 1, self.y0), (y, Y)):
                        l, r, b = 1.164 * (yy - 16), self.cr - 128.0, c - 128.0
                        self.rgb[k] = np.clip(np.stack([l + 1.596 * r, l - 0.813 * r - 0.391 * b, l + 2.018 * b], 1), 0, 255)
            self.pos += L
            self.line += 1
        if self.line >= h:
            self.done = True
        cut = int(max(0, self.pos - 20 * ms))
        self.f, self.pos = self.f[cut:], self.pos - cut
