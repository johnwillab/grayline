"""KISS framing, AX.25 UI packets and APRS: reading what is heard and making what is sent."""
import math
import re

FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD
TOCALL = "APZGRY"           # APZ is the range set aside for experimental programs
SYMBOLS = {"/>": "Car", "/-": "House", "/[": "Person", "/k": "Truck", "/j": "Jeep", "/v": "Van", "/u": "Semi truck", "/_": "Weather station", "/#": "Digipeater",
           "/&": "Gateway", "/a": "Ambulance", "/f": "Fire truck", "/r": "Repeater", "/O": "Balloon", "/'": "Aircraft", "/^": "Aircraft", "/b": "Bicycle",
           "/;": "Campsite", "/R": "RV", "/<": "Motorcycle", "/y": "House with antenna", "/K": "School", "/h": "Hospital", "/X": "Helicopter", "/Y": "Sailboat", "/s": "Boat",
           "/o": "Emergency center", "\\o": "Emergency center", "/n": "Node", "/\\": "Direction finding", "/$": "Phone", "/l": "Laptop"}


# ---- KISS
def kiss(packet):
    out = bytearray([FEND, 0])
    for b in packet:
        out += bytes([FESC, TFEND]) if b == FEND else bytes([FESC, TFESC]) if b == FESC else bytes([b])
    return bytes(out) + bytes([FEND])


class Kiss:
    """Feed it bytes in any size pieces; it returns whole packets."""
    def __init__(self):
        self.buf, self.on, self.esc = bytearray(), False, False

    def feed(self, data):
        out = []
        for b in data:
            if b == FEND:
                if self.on and len(self.buf) > 15 and self.buf[0] & 0x0F == 0:
                    out.append(bytes(self.buf[1:]))
                self.buf, self.on, self.esc = bytearray(), True, False
            elif not self.on:
                continue
            elif self.esc:
                self.buf.append({TFEND: FEND, TFESC: FESC}.get(b, b))
                self.esc = False
            elif b == FESC:
                self.esc = True
            else:
                self.buf.append(b)
                if len(self.buf) > 1000:
                    self.buf, self.on = bytearray(), False
        return out


# ---- AX.25
def good_call(c):
    return bool(re.fullmatch(r"[A-Z0-9]{1,6}(-(\d|1[0-5]))?", c))


def _addr(call, last=False, bit=0):
    if not good_call(call):
        raise ValueError(f"{call} isn't a callsign APRS can send.")
    c, _, s = call.partition("-")
    return bytes(ord(x) << 1 for x in c.ljust(6)) + bytes([bit | 0x60 | int(s or 0) << 1 | last])


def ax25(src, info, path=("WIDE1-1", "WIDE2-1"), dst=TOCALL):
    a = [_addr(dst, bit=0x80), _addr(src, not path)] + [_addr(p, i == len(path) - 1) for i, p in enumerate(path)]
    return b"".join(a) + b"\x03\xf0" + info.encode("utf-8")


def unax25(p):
    """{src, dst, path, info} or None when it isn't an ordinary APRS packet."""
    a, i = [], 0
    while i + 7 <= len(p) and len(a) < 10:
        f = p[i:i + 7]
        c, s = "".join(chr(b >> 1) for b in f[:6]).strip(), f[6] >> 1 & 15
        if not re.fullmatch(r"[A-Z0-9]{1,6}", c):
            return None
        a.append((c + (f"-{s}" if s else ""), bool(f[6] & 0x80)))
        i += 7
        if f[6] & 1:
            break
    else:
        return None
    if len(a) < 2 or p[i:i + 2] != b"\x03\xf0":
        return None
    path = [c + ("*" if used else "") for c, used in a[2:]]
    return {"src": a[1][0], "dst": a[0][0], "path": path, "info": p[i + 2:]}


def from_text(line):
    """The same thing from an internet (APRS-IS) line."""
    m = re.match(rb"([A-Za-z0-9-]{1,9})>([^:,]+)((?:,[^:]*)?):(.*)", line.rstrip(b"\r\n"), re.S)
    return m and {"src": m[1].decode().upper(), "dst": m[2].decode("latin1"), "path": [x for x in m[3].decode("latin1").split(",") if x], "info": m[4]}


# ---- positions
def _plain(s):
    m = re.match(r"(\d\d)([\d ]{2}\.[\d ]{2})([NSns])(.)(\d{3})([\d ]{2}\.[\d ]{2})([EWew])(.)", s, re.S)
    if not m:
        return None
    n = lambda d, x: int(d) + float(x.replace(" ", "5", 1).replace(" ", "0")) / 60
    lat, lon = n(m[1], m[2]) * (-1 if m[3] in "Ss" else 1), n(m[5], m[6]) * (-1 if m[7] in "Ww" else 1)
    return (lat, lon, m[4] + m[8], s[19:]) if abs(lat) <= 90 and abs(lon) <= 180 else None


def _packed(s):
    if len(s) < 13 or not re.match(r"[/\\A-Za-j][!-{]{8}[!-~]", s):
        return None
    n = lambda t: sum((ord(c) - 33) * 91 ** (3 - i) for i, c in enumerate(t))
    out = {}
    if s[10] != " " and "!" <= s[10] <= "z" and (ord(s[12]) - 33) & 0x18 != 0x10:
        out = {"course": (ord(s[10]) - 33) * 4, "mph": round((1.08 ** (ord(s[11]) - 33) - 1) * 1.1508)}
    return 90 - n(s[1:5]) / 380926, -180 + n(s[5:9]) / 190463, s[0] + s[9], s[13:], out


def _mice(dst, b):
    d = dst.partition("-")[0]
    if len(d) != 6 or len(b) < 9:
        return None
    dig, north, plus, west = "", True, 0, False
    for i, c in enumerate(d):
        if c.isdigit():
            v, hi = c, False
        elif "A" <= c <= "J":
            v, hi = str(ord(c) - 65), True
        elif "P" <= c <= "Y":
            v, hi = str(ord(c) - 80), True
        elif c in "KLZ":
            v, hi = "5" if i == 5 else "0", c != "L"
        else:
            return None
        dig += v
        if i == 3: north = hi
        if i == 4: plus = 100 if hi else 0
        if i == 5: west = hi
    lat = int(dig[:2]) + int(dig[2:4] + dig[4:]) / 6000
    lo = b[1] - 28 + plus
    lo = lo - 80 if 180 <= lo <= 189 else lo - 190 if 190 <= lo <= 199 else lo
    mi = b[2] - 28
    lon = lo + ((mi - 60 if mi >= 60 else mi) + (b[3] - 28) / 100) / 60
    sp, dc, se = b[4] - 28, b[5] - 28, b[6] - 28
    knots, course = sp * 10 + dc // 10, dc % 10 * 100 + se
    knots, course = knots - 800 if knots >= 800 else knots, course - 400 if course >= 400 else course
    if lat > 90 or not 0 <= lon <= 180:
        return None
    return (lat if north else -lat, -lon if west else lon, chr(b[8]) + chr(b[7]), b[9:].decode("utf-8", "replace"), {"course": course, "mph": round(knots * 1.1508)})


def _weather(t):
    w, g = {}, lambda k: (lambda m: m and int(m[1]))(re.search(k + r"(-?\d{2,3})", t))
    m = re.match(r"_?(\d{3})/(\d{3})", t)
    if m:
        w["wind_from"], w["wind"] = int(m[1]), int(m[2])
    for k, name in (("g", "gust"), ("t", "temp"), ("h", "humidity"), ("P", "rain_today")):
        v = g(k)
        if v is not None:
            w[name] = v / 100 if name == "rain_today" else 100 if name == "humidity" and v == 0 else v
    m = re.search(r"b(\d{5})", t)
    if m:
        w["pressure"] = int(m[1]) / 10
    return w


def parse(p):
    """A packet in plain terms: kind, position, symbol, comment, message."""
    b, src = p["info"], p["src"]
    t = b.decode("utf-8", "replace")
    out = {"call": src, "kind": "other", "text": "", "raw": t[:300], "path": ",".join(p["path"]), "direct": not any(x.endswith("*") for x in p["path"])}
    if not t:
        return out
    c, pos, extra = t[0], None, {}
    if c == "}":                                     # passed on by someone else
        q = from_text(b[1:])
        return {**parse(q), "path": out["path"], "direct": False} if q and q["info"][:1] != b"}" else out
    if c == ":" and len(t) > 10 and t[10] == ":":
        m = re.match(r"(.*?)(?:\{([A-Za-z0-9]{1,5})(?:\}.*)?)?$", t[11:].rstrip("\r\n"), re.S)
        to, body, num = t[1:10].strip(), m[1], m[2] or ""
        a = re.fullmatch(r"(ack|rej)([A-Za-z0-9]{1,5}).*", body.strip(), re.I)
        return {**out, "kind": "ack" if a and a[1].lower() == "ack" else "rej" if a else "message", "to": to, "text": body, "num": a[2] if a else num}
    if c == ">":
        return {**out, "kind": "status", "text": re.sub(r"^\d{6}z", "", t[1:]).strip()}
    if c in "`'":
        r = _mice(p["dst"], b)
        if r:
            *pos, extra = r
            pos[3] = re.sub(r"^[`'>\]T]?(.{3}\})?", "", pos[3])
            pos[3] = re.sub(r"(_.|=|\"|\^|~)?\r?$", "", pos[3])
    else:
        body, name = None, ""
        if c in "!=":
            body = t[1:]
        elif c in "/@":
            body = t[8:]
        elif c == ";" and len(t) > 18:
            name, body = t[1:10].strip(), t[18:]
            out["gone"] = t[10] == "_"
        elif c == ")":
            m = re.match(r"\)([^!_]{3,9})([!_])(.*)", t, re.S)
            if m:
                name, body, out["gone"] = m[1], m[3], m[2] == "_"
        if body is not None:
            pos = _plain(body)
            if not pos:
                k = _packed(body)
                if k:
                    *pos, extra = k
            if name:
                out.update(kind="object", name=name, by=src, call=name)
    if not pos:
        return out
    lat, lon, sym, more = pos
    m = re.match(r"(\d{3})/(\d{3})", more)
    if sym[1] == "_":
        out["weather"] = _weather(more)
    elif m:
        extra = {"course": int(m[1]) % 360, "mph": round(int(m[2]) * 1.1508)}
        more = more[7:]
    a = re.search(r"/A=(-?\d{5,6})", more)
    if a:
        out["feet"], more = int(a[1]), more.replace(a[0], "")
    if out["kind"] != "object":
        out["kind"] = "position"
    return {**out, "ll": [round(lat, 5), round(lon, 5)], "symbol": SYMBOLS.get(sym, SYMBOLS.get("/" + sym[1], "Station")), "sym": sym,
            "text": "" if "weather" in out else more.strip()[:120], **extra}


# ---- making packets
def position(lat, lon, sym="/[", comment="", messages=True):
    if not (abs(lat) <= 90 and abs(lon) <= 180) or len(sym) != 2:
        raise ValueError("Set your position first.")
    def dm(v, w):
        h = round(abs(v) * 6000)
        return f"{h // 6000:0{w}d}{h % 6000 / 100:05.2f}"
    return ("=" if messages else "!") + dm(lat, 2) + ("N" if lat >= 0 else "S") + sym[0] + dm(lon, 3) + ("E" if lon >= 0 else "W") + sym[1] + clean(comment, 43)


def clean(t, n):
    """Printable text only, and none of the marks APRS uses itself."""
    return re.sub(r"[^ -~]", "", str(t))[:n]


def message(to, text, num=""):
    to = to.strip().upper()
    if not re.fullmatch(r"[A-Z0-9-]{1,9}", to):
        raise ValueError("Write who it's for, like W1AW-7.")
    t = re.sub(r"[|~{]", "", clean(text, 500)).strip()
    if not t:
        raise ValueError("Write a message first.")
    if len(t) > 67:
        raise ValueError(f"APRS messages hold 67 characters. This one has {len(t)}.")
    return f":{to:<9}:{t}" + (f"{{{num}" if num else "")
