"""Transmit rules. Every transmit path must call check() first. Nothing may transmit until use() has been given a station."""
from . import bands

DATA, PHONE, CW = {}, {}, {}            # this person's segments on the bands their antenna covers, in Hz
_now = {"why": "Finish Setup before transmitting.", "region": 2, "license": ""}


class Blocked(Exception):
    """Transmitting here is not allowed. The message is shown to the user."""


def use(cfg):
    """Take the rules from the settings. Called at start and whenever Setup changes."""
    lic, region, mine = cfg["license"], cfg["region"], cfg["bands"]
    seg = bands.segments(lic, region)
    for table, kind in ((DATA, "data"), (PHONE, "phone"), (CW, "cw")):
        table.clear()
        table.update({b: r for b, r in seg[kind].items() if b in mine})
    bands.fill(seg if lic != "none" else bands.segments("other", region), region, mine)      # a listener may tune anywhere
    _now.update(region=region, license=lic, why="Finish Setup before transmitting." if not lic else
                "You chose listening only, so transmitting is off. Change it in Setup when you have your license." if lic == "none" else
                "Enter your callsign in Setup before transmitting." if not cfg["mycall"] else "")


def band_of(hz):
    return bands.band_of(hz, _now["region"])


def in_phone(hz):
    return any(a <= hz <= b for a, b in PHONE.values())


def check(dial_hz, audio_lo=200, audio_hi=2800, kind="data"):
    """Allow a USB signal occupying dial+audio_lo .. dial+audio_hi. Pictures go in the phone segments."""
    if _now["why"]:
        raise Blocked(_now["why"])
    lo, hi = dial_hz + audio_lo, dial_hz + audio_hi
    band, table = band_of(dial_hz), {"image": PHONE, "cw": CW}.get(kind, DATA)
    if band is None or not any(band in t for t in (DATA, PHONE, CW)):
        raise Blocked(f"{dial_hz/1e6:.4f} MHz isn't on a band you've set up, so transmit is blocked.")
    what = {"image": "phone and picture", "cw": "Morse"}.get(kind, "data")
    who = bands.LICENSES[_now["license"]] if _now["license"] != "other" else "ham"
    if band not in table:
        raise Blocked(f"A {who} license doesn't cover {what} on {bands.nice(band)}." if who != "ham" else f"There's no {what} segment on {bands.nice(band)}.")
    a, b = table[band]
    if lo < a or hi > b:
        raise Blocked(f"The signal would fall outside the {who} {what} segment ({a/1e6:.3f}-{b/1e6:.3f} MHz).")
    if any(lo < f + 500 and hi > f - 500 for f in bands.BEACONS):
        raise Blocked("Too close to the beacons that share this band.")
    return band
