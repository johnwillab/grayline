"""Meshtastic's messages as plain dicts. A small protobuf reader and writer, so no extra library is needed.
Anything a newer firmware adds is kept under "?" and written back unchanged, so saving one setting can't wipe another."""
import math
import struct

from .mesh_table import MESSAGES

NUM = {m: {f[0]: (n, f[1], len(f) > 2) for n, f in t.items()} for m, t in MESSAGES.items()}
WIRE = {"double": 1, "fixed": 5, "sfixed": 5, "float": 5, "text": 2, "bytes": 2}
PACK = {"double": "<d", "fixed": "<I", "sfixed": "<i", "float": "<f"}


class WireError(ValueError):
    pass


def varint(n):
    n &= 0xFFFFFFFFFFFFFFFF
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def _read(b, i):
    n = shift = 0
    while True:
        if i >= len(b) or shift > 63:
            raise WireError("cut short")
        n |= (b[i] & 127) << shift
        i, shift = i + 1, shift + 7
        if b[i - 1] < 128:
            return n, i


def _one(kind, v):
    if kind[:2] == "m:":
        v = encode(kind[2:], v)
    elif kind == "text":
        v = str(v).encode()
    if kind in ("text", "bytes") or kind[:2] == "m:":
        return varint(len(v)) + bytes(v)
    if kind in PACK:
        return struct.pack(PACK[kind], v)
    v = int(v)
    return varint((v << 1) ^ (v >> 63) if kind == "sint" else v)


def encode(name, d):
    out, known = bytearray(), NUM[name]
    for k, v in d.items():
        if k == "?" or v is None:
            continue
        n, kind, many = known[k]
        w = 2 if kind[:2] == "m:" else WIRE.get(kind, 0)
        if many and w != 2:
            if v:
                b = b"".join(_one(kind, x) for x in v)
                out += varint(n << 3 | 2) + varint(len(b)) + b
            continue
        for x in v if many else [v]:
            out += varint(n << 3 | w) + _one(kind, x)
    return bytes(out) + d.get("?", b"")


def _value(kind, x):
    if kind[:2] == "m:":
        return decode(kind[2:], x)
    if kind == "text":
        return x.decode("utf-8", "replace")
    if kind == "bytes":
        return bytes(x)
    if kind in PACK:
        v = struct.unpack(PACK[kind], x)[0]
        return next(x for n in range(6, 18) if struct.pack(PACK[kind], x := float(f"{v:.{n}g}")) == struct.pack(PACK[kind], v)) if kind in ("float", "double") and math.isfinite(v) else v      # 906.875, not 906.8749999
    if kind == "bool":
        return bool(x)
    if kind == "sint":
        return x >> 1 ^ -(x & 1)
    if kind in ("int", "enum"):
        return x - (1 << 64) if x >> 63 else x
    return x


def decode(name, b):
    out, rest, i, known = {}, bytearray(), 0, MESSAGES[name]
    while i < len(b):
        start = i
        tag, i = _read(b, i)
        w = tag & 7
        if w == 0:
            x, i = _read(b, i)
        elif w in (1, 5, 2):
            if w == 2:
                size, i = _read(b, i)
            else:
                size = 8 if w == 1 else 4
            x, i = b[i:i + size], i + size
            if i > len(b):
                raise WireError("cut short")
        else:
            raise WireError("unknown wire type")
        f = known.get(tag >> 3)
        want = 2 if f and f[1][:2] == "m:" else f and WIRE.get(f[1], 0)
        if not f or w != want and not (len(f) > 2 and w == 2):
            rest += b[start:i]
            continue
        if len(f) > 2:
            L = out.setdefault(f[0], [])
            if w == want:
                L.append(_value(f[1], x))
            elif want == 0:                             # packed numbers
                j = 0
                while j < len(x):
                    y, j = _read(x, j)
                    L.append(_value(f[1], y))
            else:
                step = 8 if want == 1 else 4
                L += [_value(f[1], x[j:j + step]) for j in range(0, len(x) - step + 1, step)]
        else:
            out[f[0]] = _value(f[1], x)
    if rest:
        out["?"] = bytes(rest)
    return out


class Frames:
    """USB and network links carry each message as 94 C3, two length bytes, then the message. Anything else is the device's own log text."""
    def __init__(self):
        self.buf = bytearray()

    def feed(self, b):
        self.buf += b
        out = []
        while True:
            i = self.buf.find(b"\x94")
            if i < 0:
                self.buf.clear()
                return out
            del self.buf[:i]
            if len(self.buf) < 4:
                return out
            n = self.buf[2] << 8 | self.buf[3]
            if self.buf[1] != 0xC3 or n > 512:
                del self.buf[:1]
                continue
            if len(self.buf) < 4 + n:
                return out
            out.append(bytes(self.buf[4:4 + n]))
            del self.buf[:4 + n]


def frame(b):
    return b"\x94\xc3" + len(b).to_bytes(2, "big") + b
