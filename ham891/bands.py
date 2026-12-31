"""Bands, who may transmit where, and the usual frequency for each mode.

United States segments follow FCC part 97.301 and 97.305. Elsewhere the ITU region's band edges are used, because the
rules differ by country: the person confirms in Setup that they'll follow their own. 60 m is left out on purpose, since
its channels and power limits differ almost everywhere. Nothing here is a legal reference."""

ORDER = ["160m", "80m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "2m", "70cm"]
LICENSES = {"T": "Technician", "G": "General", "A": "Advanced", "E": "Amateur Extra", "other": "Licensed outside the US", "none": "No license yet, listening only"}
REGIONS = {1: "Europe, Africa, Middle East, northern Asia", 2: "North and South America", 3: "South and East Asia, Australia, Pacific"}
BEACONS = (14_100_000, 18_110_000, 21_150_000, 24_930_000, 28_200_000)      # NCDXF: never transmit within 500 Hz

k = 1000
_same = {"30m": (10_100 * k, 10_150 * k), "20m": (14_000 * k, 14_350 * k), "17m": (18_068 * k, 18_168 * k), "15m": (21_000 * k, 21_450 * k),
         "12m": (24_890 * k, 24_990 * k), "10m": (28_000 * k, 29_700 * k)}
EDGES = {1: {"160m": (1_810 * k, 2_000 * k), "80m": (3_500 * k, 3_800 * k), "40m": (7_000 * k, 7_200 * k), **_same,
             "6m": (50_000 * k, 52_000 * k), "2m": (144_000 * k, 146_000 * k), "70cm": (430_000 * k, 440_000 * k)},
         2: {"160m": (1_800 * k, 2_000 * k), "80m": (3_500 * k, 4_000 * k), "40m": (7_000 * k, 7_300 * k), **_same,
             "6m": (50_000 * k, 54_000 * k), "2m": (144_000 * k, 148_000 * k), "70cm": (420_000 * k, 450_000 * k)},
         3: {"160m": (1_800 * k, 2_000 * k), "80m": (3_500 * k, 3_900 * k), "40m": (7_000 * k, 7_200 * k), **_same,
             "6m": (50_000 * k, 54_000 * k), "2m": (144_000 * k, 148_000 * k), "70cm": (430_000 * k, 440_000 * k)}}

# United States, kHz: data, then phone and pictures, then Morse
_vhf = {"6m": ((50_100, 54_000), (50_100, 54_000), (50_000, 50_100)), "2m": ((144_100, 148_000), (144_100, 148_000), (144_000, 144_100)),
        "70cm": ((420_000, 450_000), (420_000, 450_000), (432_000, 432_100))}
_all = {"30m": ((10_100, 10_150), None, (10_100, 10_150)), "17m": ((18_068, 18_110), (18_110, 18_168), (18_068, 18_110)),
        "12m": ((24_890, 24_930), (24_930, 24_990), (24_890, 24_930)), "10m": ((28_000, 28_300), (28_300, 29_700), (28_000, 28_300)),
        "160m": ((1_800, 2_000), (1_800, 2_000), (1_800, 2_000)), **_vhf}
_low = {"80m": (3_525, 3_600), "40m": (7_025, 7_125), "20m": (14_025, 14_150), "15m": (21_025, 21_200)}
_ga = lambda phone: {**_all, **{b: (d, phone[b], d) for b, d in _low.items()}}
US = {"T": {"80m": (None, None, (3_525, 3_600)), "40m": (None, None, (7_025, 7_125)), "15m": (None, None, (21_025, 21_200)),
            "10m": ((28_000, 28_300), (28_300, 28_500), (28_000, 28_300)), **_vhf},
      "G": _ga({"80m": (3_800, 4_000), "40m": (7_175, 7_300), "20m": (14_225, 14_350), "15m": (21_275, 21_450)}),
      "A": _ga({"80m": (3_700, 4_000), "40m": (7_125, 7_300), "20m": (14_175, 14_350), "15m": (21_225, 21_450)}),
      "E": {**_all, "80m": ((3_500, 3_600), (3_600, 4_000), (3_500, 3_600)), "40m": ((7_000, 7_125), (7_125, 7_300), (7_000, 7_125)),
            "20m": ((14_000, 14_150), (14_150, 14_350), (14_000, 14_150)), "15m": ((21_000, 21_200), (21_200, 21_450), (21_000, 21_200))}}
_phone_from = {"160m": 1_843, "80m": 3_600, "40m": 7_060, "20m": 14_112, "17m": 18_120, "15m": 21_151, "12m": 24_940, "10m": 28_320,
               "6m": 50_100, "2m": 144_150, "70cm": 432_100}


def segments(license, region):
    """{"data": {band: (lo, hi)}, "phone": ..., "cw": ...} in Hz."""
    out = {"data": {}, "phone": {}, "cw": {}}
    if license in US:
        for b, parts in US[license].items():
            for kind, p in zip(("data", "phone", "cw"), parts):
                if p:
                    out[kind][b] = (p[0] * k, p[1] * k)
    elif license == "other":
        for b, (lo, hi) in EDGES[region].items():
            out["data"][b] = out["cw"][b] = (lo, hi)
            if b in _phone_from:
                out["phone"][b] = (_phone_from[b] * k, hi)
    return out


_f = lambda *a: dict(zip(("160m", "80m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "2m", "70cm"), a))
USUAL = {
    "FT8": _f(1_840_000, 3_573_000, 7_074_000, 10_136_000, 14_074_000, 18_100_000, 21_074_000, 24_915_000, 28_074_000, 50_313_000, 144_174_000, 432_174_000),
    "FT4": _f(None, 3_575_000, 7_047_500, 10_140_000, 14_080_000, 18_104_000, 21_140_000, 24_919_000, 28_180_000, 50_318_000, 144_170_000),
    "JT9": _f(1_839_000, 3_572_000, 7_078_000, 10_140_000, 14_078_000, 18_104_000, 21_078_000, 24_919_000, 28_078_000, 50_312_000),
    "WSPR": _f(1_836_600, 3_568_600, 7_038_600, 10_138_700, 14_095_600, 18_104_600, 21_094_600, 24_924_600, 28_124_600, 50_293_000, 144_489_000),
    "PSK": _f(1_838_000, 3_580_000, 7_070_000, 10_142_000, 14_070_000, 18_100_000, 21_070_000, 24_920_000, 28_120_000, 50_290_000),
    "RTTY": _f(None, 3_582_000, 7_082_000, 10_142_000, 14_082_000, 18_102_000, 21_082_000, 24_922_000, 28_082_000),
    "Olivia": _f(None, 3_582_000, 7_071_000, 10_141_000, 14_071_000, 18_102_000, 21_071_000, 24_922_000, 28_121_000),
    "SSTV": _f(None, 3_845_000, 7_180_000, None, 14_230_000, None, 21_340_000, None, 28_680_000, 50_680_000),
    "Voice": _f((1_900_000, "LSB"), (3_900_000, "LSB"), (7_200_000, "LSB"), None, (14_250_000, "USB"), (18_140_000, "USB"), (21_300_000, "USB"),
                (24_950_000, "USB"), (28_400_000, "USB"), (50_150_000, "USB"), (146_520_000, "FM"), (446_000_000, "FM")),
}
ELSEWHERE = {1: {"WSPR": {"80m": 3_592_600}, "PSK": {"40m": 7_040_000}, "RTTY": {"40m": 7_043_000}, "Olivia": {"40m": 7_043_000},
                 "SSTV": {"80m": 3_730_000, "40m": 7_165_000},
                 "Voice": {"80m": (3_700_000, "LSB"), "40m": (7_120_000, "LSB"), "2m": (145_500_000, "FM"), "70cm": (433_500_000, "FM")}},
             3: {"SSTV": {"80m": 3_730_000, "40m": 7_165_000}, "Voice": {"80m": (3_700_000, "LSB"), "40m": (7_120_000, "LSB"), "70cm": (439_000_000, "FM")}}}
# How far up the band to look for Morse
_cw_top = _f(1_835_000, 3_560_000, 7_060_000, 10_130_000, 14_062_000, 18_090_000, 21_060_000, 24_910_000, 28_060_000, 50_099_000, 144_099_000, 432_099_000)


class NoBand(Exception):
    pass


class Table(dict):
    """{band: dial} for one mode, holding only the bands this person may use. Filled in place when Setup changes."""
    what = "That mode"

    def __missing__(self, band):
        raise NoBand(f"{self.what} isn't available on {nice(str(band))}. Check your bands and license in Setup.")


T = {}
for _m in USUAL:
    T[_m] = Table()
    T[_m].what = {"Voice": "Talking", "PSK": "PSK"}.get(_m, _m)
SEARCH = Table()
SEARCH.what = "Morse"


def fill(seg, region, mine):
    """Refill every table from the segments, for the bands this station covers."""
    def ok(kind, b, lo, hi):
        r = seg[kind].get(b)
        return b in mine and r and r[0] <= lo and hi <= r[1]
    for m, t in T.items():
        new = {}
        for b in ORDER:
            v = ELSEWHERE.get(region, {}).get(m, {}).get(b) or USUAL[m].get(b)
            if not v:
                continue
            f = v[0] if m == "Voice" else v
            side = {"Voice": (-3000, 0) if m == "Voice" and v[1] == "LSB" else (0, 3000), "SSTV": (1100, 2350)}.get(m, (200, 2800))
            if ok("phone" if m in ("Voice", "SSTV") else "data", b, f + side[0], f + side[1]):
                new[b] = v
        t.clear()
        t.update(new)
    SEARCH.clear()
    for b in ORDER:
        r = seg["cw"].get(b)
        if b in mine and r:
            SEARCH[b] = range(r[0] + 300, min(_cw_top[b], r[1] - 1000), 2_300)


def band_of(hz, region=2):
    return next((b for b, (lo, hi) in EDGES[region].items() if lo <= hz <= hi), None)


def nice(b):
    return b[:-2] + " cm" if b.endswith("cm") else b[:-1] + " m"
