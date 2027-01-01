"""Settings, private to this user and never in git: ~/.config/ham891 on Linux, %APPDATA%\\Grayline on Windows."""
import json
import os
import pathlib
import re
import sys
import threading
import time

ROOT = pathlib.Path(os.environ.get("HAM891_DIR") or (pathlib.Path(os.environ.get("APPDATA", pathlib.Path.home())) / "Grayline" if sys.platform == "win32"
                                                     else pathlib.Path.home() / ".config/ham891"))
DIR = ROOT
TESTING = False
RIG = {"kind": "", "model": 0, "name": "", "port": "", "baud": 0, "host": "", "civ": "", "data": "auto", "watts": 100,
       "ptt": "", "ptt_port": "", "in": "", "out": "", "mixer": 0}
DEFAULTS = {"mycall": "", "grid": "", "setup": 0, "first_station": False, "toured": [], "license": "", "region": 2, "bands": [], "rig": RIG, "digital_top": 50, "group": "",
            "power_digital": 25, "power_voice": 50,
            "audio_db": -8.0, "wrl_enabled": True, "ft8_tone": 1500, "cw_wpm": 18, "cw_human": True, "name": "", "qth": "",
            "signature": "", "theme": "auto", "units": "mi", "radio_only": False, "poll_minutes": 0, "cluster": False,
            "cluster_host": "dxc.nc7j.com:7373", "rbn": False, "macros": None, "favourites": [], "notify": True,
            "marks": [], "recent_forms": [], "watch": "",
            "my_park": "", "fill_log": True, "alert_country": True, "alert_state": False, "wwff": True, "wrl_logbook": "", "keys": {}, "quick": None, "home": "Station", "cover": "live", "size": 100, "wrl_pull": True, "known": {}, "state": "",
            "contest": {"name": "", "send": "", "serial": False, "next": 1}, "nets": [], "off": [], "bar": {}}
# Parts a person can turn off. Everything starts on, so a new part shows up for people who already use Grayline.
FEATURES = ("hf", "ft8", "text", "morse", "pictures", "wspr", "winlink", "spots", "tools", "aprs", "nets", "deploy", "binder", "mesh")
# Settings saved before there was a Setup page came from one station: an FT-891 with a separate sound interface.
BEFORE_SETUP = {"setup": 1, "first_station": True, "toured": ["hf", "field"], "license": "G", "region": 2, "bands": ["40m", "20m"], "digital_top": 30, "group": "YARES",
                "rig": {**RIG, "kind": "ft891", "name": "Yaesu FT-891", "port": "auto", "baud": 38400, "ptt": "rts", "ptt_port": "auto",
                        "in": "plughw:CARD=Device,DEV=0", "out": "plughw:CARD=Device,DEV=0", "mixer": 17}}
LIMITS = {"power_digital": (1, 100), "power_voice": (1, 1500), "audio_db": (-25.0, -1.0), "ft8_tone": (300, 2600),
          "cw_wpm": (5, 40), "poll_minutes": (0, 720)}
TEXTS = {"name": 40, "qth": 60, "signature": 500, "watch": 300}
CHOICES = {"theme": ("auto", "light", "dark"), "units": ("mi", "km")}


def _write(path, text):
    DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    for i in range(20):
        try:
            return os.replace(tmp, path)
        except PermissionError:             # Windows won't replace a file while something is reading it
            if sys.platform != "win32" or i == 19:
                raise
            time.sleep(0.05)


def load():
    try:
        saved = json.loads((DIR / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    old = BEFORE_SETUP if saved.get("mycall") and "setup" not in saved else {}
    cfg = json.loads(json.dumps({**DEFAULTS, **old, **{k: v for k, v in saved.items() if k in DEFAULTS}}))      # a copy, so lists aren't shared
    cfg["rig"] = {**RIG, **cfg["rig"]}
    return cfg


def check_off(v):
    off = [f for f in FEATURES if f in (v or [])]
    if "hf" in off and all(f in off for f in FEATURES[9:]):
        raise ValueError("Leave at least one part on.")
    return off


KINDS, PTTS = ("ft891", "hamlib", "network", "manual", "none"), ("rts", "dtr", "cat", "vox", "cm108", "none")


def check_setup(p):
    """The Setup page's answers, tidied, or a plain-words error. Returns the settings to change."""
    from . import bands
    out, lic = {}, p.get("license")
    if lic not in bands.LICENSES:
        raise ValueError("Choose your license.")
    call = str(p.get("mycall", "")).strip().upper()
    if call and not re.fullmatch(r"(?=.*\d)(?=.*[A-Z])[A-Z0-9]{3,8}", call):
        raise ValueError("That doesn't look like a callsign. Leave off endings like /P.")
    if not call and lic != "none":
        raise ValueError("Enter your callsign, or choose listening only.")
    grid = str(p.get("grid", "")).strip()
    if not re.fullmatch(r"[A-Ra-r]{2}\d\d([A-Xa-x]{2})?", grid):
        raise ValueError("Enter your grid square, like DN36 or DN36qt.")
    if p.get("region") not in bands.REGIONS:
        raise ValueError("Choose where in the world you are.")
    mine = [b for b in bands.ORDER if b in (p.get("bands") or [])]
    r = {**RIG, **{k: v for k, v in (p.get("rig") or {}).items() if k in RIG}}
    if r["kind"] not in KINDS:
        raise ValueError("Choose your radio.")
    if r["kind"] != "none" and not mine:
        raise ValueError("Choose at least one band your antenna covers.")
    if r["ptt"] not in PTTS:
        raise ValueError("Choose how the computer makes the radio transmit.")
    if r["kind"] == "ft891" and r["ptt"] == "cat":
        raise ValueError("The FT-891 driver doesn't key by command. Choose the USB port's RTS line.")
    if r["kind"] in ("hamlib", "network") and not int(r["model"] or 0):
        raise ValueError("Choose your radio's model.")
    if r["kind"] in ("ft891", "hamlib") and not r["port"]:
        raise ValueError("Choose the port your radio is on.")
    if r["kind"] == "network" and not re.fullmatch(r"[\w.-]+:\d{2,5}", r["host"]):
        raise ValueError("Write the address like localhost:4532.")
    if r["ptt"] in ("rts", "dtr", "cm108") and not r["ptt_port"]:
        raise ValueError("Choose the port that makes the radio transmit.")
    if r["civ"] and not re.fullmatch(r"(0x)?[0-9A-Fa-f]{2}", r["civ"]):
        raise ValueError("An Icom address is two characters, like 94.")
    for k in ("model", "baud", "mixer"):
        r[k] = int(r[k] or 0)
    for k in ("name", "port", "ptt_port", "in", "out", "host", "civ"):
        r[k] = str(r[k]).strip()[:200]
        if r[k].startswith("-"):
            raise ValueError("That doesn't look right.")
    r["data"] = "usb" if r["data"] == "usb" else "auto"
    r["watts"] = max(1, min(1500, int(float(r["watts"] or 100))))
    top = max(1, min(r["watts"], int(float(p.get("digital_top") or 50))))
    out.update(mycall=call, grid=grid[:4].upper() + grid[4:].lower(), license=lic, region=p["region"], bands=mine, rig=r, digital_top=top, setup=1,
               name=str(p.get("name", ""))[:40].strip(), qth=str(p.get("qth", ""))[:60].strip(), group=str(p.get("group", ""))[:40].strip())
    if "off" in p:
        out["off"] = check_off(p["off"])
    st = str(p.get("state", "")).strip().upper()
    if st and not re.fullmatch(r"[A-Z]{2}", st):
        raise ValueError("Write your state as two letters.")
    out["state"] = st
    return out


def apply_setup(cfg, changes):
    """Only for answers that check_setup has passed."""
    if changes["rig"]["kind"] != "ft891":
        cfg["first_station"] = False
    cfg.update(changes)
    cfg["power_digital"] = min(cfg["power_digital"], cfg["digital_top"])
    cfg["power_voice"] = min(cfg["power_voice"], cfg["rig"]["watts"])
    save_json("config.json", cfg)


def winlink():
    """What Setup saved for Winlink: {"password": ...}. Never sent to the page."""
    return load_json("winlink.json", {})


def update(cfg, changes):
    for k, v in changes.items():
        if k in LIMITS:
            lo, hi = LIMITS[k]
            hi = {"power_digital": cfg["digital_top"], "power_voice": cfg["rig"]["watts"]}.get(k, hi)
            cfg[k] = type(DEFAULTS[k])(max(lo, min(hi, float(v))))
        elif k in ("wrl_enabled", "radio_only", "cluster", "rbn", "notify", "fill_log", "alert_country", "alert_state", "wwff", "wrl_pull", "cw_human"):
            cfg[k] = bool(v)
        elif k == "state":
            if str(v).strip() and not re.fullmatch(r"[A-Za-z]{2}", str(v).strip()):
                raise ValueError("Write your state as two letters.")
            cfg[k] = v.strip().upper()
        elif k == "cluster_host":
            v = str(v).strip() or DEFAULTS[k]
            if not re.fullmatch(r"[\w.-]{1,70}(:\d{1,5})?", v):
                raise ValueError("Write the address like dxc.nc7j.com:7373.")
            cfg[k] = v
        elif k == "off" and isinstance(v, list):
            cfg[k] = check_off(v)
        elif k in TEXTS:
            cfg[k] = str(v)[:TEXTS[k]]
        elif k in CHOICES and v in CHOICES[k]:
            cfg[k] = v
        elif k == "macros" and isinstance(v, list):
            cfg[k] = [{"name": str(m["name"])[:20], "text": str(m["text"])[:400]} for m in v[:24]]
        elif k == "my_park":
            v = str(v).strip().upper()
            if v and not all(re.fullmatch(r"[A-Z0-9]{1,3}-\d{4,5}", p) for p in v.split(",")):
                raise ValueError("A park number looks like US-1234.")
            cfg[k] = v
        elif k == "toured" and isinstance(v, list):
            cfg[k] = [x for x in ("hf", "field") if x in v]
        elif k == "keys" and isinstance(v, dict):
            cfg[k] = {str(a)[:20]: str(b)[:24] for a, b in list(v.items())[:80]}
        elif k == "bar" and isinstance(v, dict):              # which radio controls show at the top for each kind of operating
            cfg[k] = {n: [str(x)[:20] for x in v[n][:30]] for n in ("winlink", "digital", "morse", "ssb", "cw", "fm", "am") if isinstance(v.get(n), list)}
        elif k == "quick" and isinstance(v, list):
            cfg[k] = [str(x)[:20] for x in v[:30]]
        elif k == "home" and v in ("Station", "Digital", "Winlink", "Radio", "Spots", "Log", "Tools", "Settings"):
            cfg[k] = v
        elif k == "cover" and v in ("live", "mountains", "photo"):
            cfg[k] = v
        elif k == "size":
            cfg[k] = max(80, min(140, int(v)))
        elif k == "wrl_logbook":
            if v and not re.fullmatch(r"[0-9a-fA-F-]{36}", str(v)):
                raise ValueError("Choose a logbook from the list.")
            cfg[k] = str(v or "")
        elif k == "known" and isinstance(v, dict):            # grids the operator has corrected by hand
            for call, g in v.items():
                if g and not re.fullmatch(r"[A-Ra-r]{2}\d\d([A-Xa-x]{2}(\d\d)?)?", str(g)):
                    raise ValueError("A grid square looks like DN36 or DN36qt.")
            cfg[k] = {str(c).upper()[:12]: str(g) for c, g in list(v.items())[:500] if g}
        elif k == "contest" and isinstance(v, dict):
            cfg[k] = {"name": str(v.get("name", ""))[:40], "send": str(v.get("send", ""))[:40], "serial": bool(v.get("serial")),
                      "next": max(1, int(v.get("next") or 1))}
        elif k == "nets" and isinstance(v, list):
            cfg[k] = [{"name": str(n["name"])[:60], "khz": float(n["khz"]), "mode": str(n["mode"])[:8], "days": str(n.get("days", ""))[:30],
                       "time": str(n.get("time", ""))[:5]} for n in v[:60]]
        elif k == "marks" and isinstance(v, list):
            cfg[k] = [{"name": str(m["name"])[:40], "hz": int(m["hz"]), "mode": str(m["mode"])[:8]} for m in v[:100]]
        elif k == "recent_forms" and isinstance(v, list):
            cfg[k] = [{"name": str(m["name"])[:100], "path": str(m["path"])[:300]} for m in v[:8]]
        elif k == "favourites" and isinstance(v, list):
            cfg[k] = [str(x)[:200] for x in v[:200]]
    _write(DIR / "config.json", json.dumps(cfg, indent=1))


def load_json(name, default):
    try:
        return json.loads((DIR / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(name, value):
    _write(DIR / name, json.dumps(value, indent=1))


def wrl_key():
    try:
        return (DIR / "wrl_key").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def set_wrl_key(k):
    _write(DIR / "wrl_key", k.strip())
