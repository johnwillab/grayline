"""Callsign prefixes to countries, and grid square geometry."""
import math
import re

from . import tools

# Too big for "the middle of the country" to say anything about where someone is.
BIG = {"United States", "Canada", "Alaska", "European Russia", "Asiatic Russia", "China", "Australia", "Brazil", "India", "Argentina", "Kazakhstan"}


def grid_to_ll(g):
    g = (g or "").strip().upper()
    if not re.fullmatch(r"[A-R]{2}\d\d([A-X]{2}(\d\d)?)?", g):
        return None
    lon, lat = (ord(g[0]) - 65) * 20 - 180 + int(g[2]) * 2, (ord(g[1]) - 65) * 10 - 90 + int(g[3])
    if len(g) == 6:
        return lat + (ord(g[5]) - 65) / 24 + 1 / 48, lon + (ord(g[4]) - 65) / 12 + 1 / 24
    if len(g) == 8:
        return (lat + (ord(g[5]) - 65) / 24 + (int(g[7]) + 0.5) / 240, lon + (ord(g[4]) - 65) / 12 + (int(g[6]) + 0.5) / 120)
    return lat + 0.5, lon + 1.0


def ll_to_grid(lat, lon):
    lon, lat = min(359.9999, max(0, lon + 180)), min(179.9999, max(0, lat + 90))
    return (chr(65 + int(lon // 20)) + chr(65 + int(lat // 10)) + str(int(lon % 20 // 2)) + str(int(lat % 10 // 1))
            + chr(97 + int(lon % 2 * 12)) + chr(97 + int(lat % 1 * 24)))


def path(a, b):
    """(kilometres, bearing in degrees) from a to b, each (lat, lon)."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    d = 2 * math.asin(min(1, math.sqrt(math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)))
    y = math.sin(lo2 - lo1) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return round(d * 6371), round(math.degrees(math.atan2(y, x)) % 360)


class Places:
    def __init__(self, home):
        self.home = grid_to_ll(home)
        self.prefix, self.exact, self.cache = {}, {}, {}
        for f in tools.country_file():
            try:
                text = open(f, encoding="latin-1").read()
            except OSError:
                continue
            for rec in text.split(";"):
                head, _, rest = rec.strip().partition("\n")
                p = [x.strip() for x in head.split(":")]
                if len(p) < 8:
                    continue
                info = {"country": p[0], "cont": p[3], "lat": float(p[4]), "lon": -float(p[5])}
                for a in re.sub(r"\s", "", rest).split(","):
                    k = re.sub(r"[(\[<{~].*", "", a)
                    if k.startswith("="):
                        self.exact[k[1:]] = info
                    elif k:
                        self.prefix[k] = info
            break

    def country(self, call):
        call = call.upper()
        if call in self.cache:
            return self.cache[call]
        r = self.exact.get(call)
        if not r and call:
            parts = [p for p in call.split("/") if p not in ("P", "M", "MM", "AM", "QRP", "R", "A") and not p.isdigit()]
            base = min(parts, key=len) if len(parts) > 1 and len(min(parts, key=len)) >= 1 else (parts or [call])[0]
            for n in range(len(base), 0, -1):
                r = self.prefix.get(base[:n])
                if r:
                    break
        self.cache[call] = r
        return r

    def describe(self, call, grid=""):
        """Country, distance and bearing. Without a grid, a small country's centre is used and marked as not exact.
        In a big country the distance is left out: the middle of the US is a thousand miles from most of it."""
        c = self.country(call) if call else None
        ll = grid_to_ll(grid)
        near = bool(ll)
        ll = ll or ((c["lat"], c["lon"]) if c and c["country"] not in BIG else None)
        out = {"country": c["country"] if c else "", "cont": c["cont"] if c else "", "km": None, "deg": None, "exact": near}
        if ll and self.home:
            out["km"], out["deg"] = path(self.home, ll)
            out["ll"] = [round(ll[0], 2), round(ll[1], 2)]
        return out
