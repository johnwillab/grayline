"""Remembers how the radio was set before this app touched it, and puts it back.

base  how the radio was when it was plugged in: what "put it back" means
left  how the app last saw it, so a save missed last time can be told apart from someone turning a knob since
"""
import copy
import time

from . import config
from .radio import CONTROLS, FIRST_KEPT, DIGITAL, MENUS, NEVER, RadioError

FILE, SAVES = "radio-session.json", "radio-saves.json"
GLOBALS = ("FA", "FB", "MD0", "PC")
KNOWN = {k: v for k, v in FIRST_KEPT}                                 # the values, written down before anything was changed
MINE = {k: v for k, v in DIGITAL if KNOWN[k] != v}            # what this app leaves behind when it isn't put back
MARKS = [k for k in MINE if k.startswith("EX")]
SHARED = [k for k, c in CONTROLS.items() if c["group"] in ("Transmit audio", "CW and dial")] + ["af", "squelch"]   # not kept per mode
PLAIN = {"FA": "Main dial", "FB": "Second dial", "MD0": "Mode", "PC": "Power", "SH0": "Filter width", "NR0": "Noise reduction"}


def name_of(k):
    return PLAIN.get(k) or (CONTROLS[k]["label"] if k in CONTROLS else f"Menu {k[2:4]}-{k[4:]}")


def merge(base, left, now):
    """Three-way: undo what the app left, keep what somebody changed by hand since."""
    out = dict(base)
    for k, n in now.items():
        if k in base and (k in MINE and n == MINE[k] or k == "MD0" and n == "C"):
            continue                       # only this app sets that, even if the write was never recorded
        if k not in base or (k in left and left[k] != n) or (k not in left and base[k] != n):
            out[k] = n
    return out


class Session:
    def __init__(self, radio, log, tasks, cfg):
        self.radio, self.log, self.tasks, self.cfg = radio, log, tasks, cfg
        self.d = config.load_json(FILE, {})
        self.ready, self.recovered, self._saved, self.again = False, "", 0.0, False

    # -- reading
    def panel(self):
        out = {"SH0": self.radio.value("SH0")}
        for k in CONTROLS:
            try:
                out[k] = self.radio.get_control(k)
            except RadioError:
                if not self.radio.connected:
                    raise
        return out

    def menus(self, title="Saving how the radio is set"):
        out = {}
        for i, m in enumerate(MENUS):
            try:
                out[m] = self.radio.value(m)
            except RadioError:
                if not self.radio.connected:
                    raise
            if i % 8 == 0:
                self.tasks.set("save", title, "Reading its settings. Nothing is being changed", i / len(MENUS), (len(MENUS) - i) * 0.02)
        return out

    def begin(self):
        """Once per connection, before the app writes anything."""
        self.ready, self.radio.before, self.radio.after = False, None, None
        try:
            now = {"globals": {k: self.radio.value(k) for k in GLOBALS}, "menus": self.menus()}
            mode, panel = now["globals"]["MD0"], self.panel()
        finally:
            self.tasks.end("save")
        old, self.recovered = self.d, ""
        if old.get("open"):
            b, l = old["base"], old["left"]
            base = {g: merge(b[g], l.get(g, {}), now[g]) for g in ("globals", "menus")}
            base["modes"] = copy.deepcopy(b["modes"])
            old_panel, seen = b["modes"].get(mode, {}), dict(l.get("modes", {}).get(mode, {}))
            for k in SHARED:                    # the app may have set these while in another mode
                if any(p.get(k) == panel.get(k) for p in l.get("modes", {}).values()):
                    seen[k] = panel.get(k)
            base["modes"][mode] = merge(old_panel, seen, panel)
            for k in SHARED:                    # changed by hand since: true in every mode
                if k in old_panel and base["modes"][mode].get(k) != old_panel[k]:
                    for p in base["modes"].values():
                        p[k] = base["modes"][mode][k]
            if not self.again and base != {**now, "modes": base["modes"]}:
                self.recovered = "Last time ended without the power-off button. The settings from before that are still saved."
        else:
            base = {**now, "modes": {mode: panel}}
        self.d = {"open": True, "began": time.time(), "base": base, "masked": False,
                  "left": {**copy.deepcopy(now), "modes": {**old.get("left", {}).get("modes", {}), mode: dict(panel)}}}
        self._unmask()
        self._write(True)
        self._history(base)
        self.radio.before, self.radio.after = self._before, self._after
        self.ready = self.again = True
        if self.recovered:
            self.log(self.recovered + " They go back on when you power off.", "warn")
        else:
            self.log("Saved how the radio is set. It goes back to this when you power off.", "good")

    def looks_mine(self, menus):
        """The app's digital menu values are an unusual set. Nearly all of them together means they were left on."""
        return sum(menus.get(k) == MINE[k] for k in MARKS) >= len(MARKS) - 1

    def _good(self):
        """The newest earlier save that isn't the app's own settings."""
        for s in reversed(config.load_json(SAVES, [])):
            if not self.looks_mine(s["base"]["menus"]):
                return s
        return None

    def _unmask(self):
        b = self.d["base"]
        if not self.looks_mine(b["menus"]):
            return
        good = self._good()
        if not good and not self.cfg.get("first_station"):
            return                              # no earlier save, so these may well be this owner's own settings
        self.d["masked"] = True
        src = good["base"] if good else {"menus": KNOWN, "globals": {}, "modes": {}}
        for k in MARKS:
            if b["menus"].get(k) == MINE[k]:
                b["menus"][k] = src["menus"].get(k, KNOWN[k])
        g = b["globals"]
        if g["MD0"] == "C":                                    # DATA is this app's mode, not his
            g["MD0"] = src["globals"].get("MD0", "C") if src["globals"].get("MD0", "C") != "C" else \
                ("1" if int(g["FA"]) < 10_000_000 else "2")
        if int(g["PC"]) <= 30:
            old = src["globals"].get("PC", "")
            g["PC"] = old if old and int(old) > 30 else f"{self.cfg['power_voice']:03d}"
        if "C" in b["modes"]:
            self._unmask_panel(b["modes"]["C"], src["modes"].get("C", {}))
        when = time.strftime("%B %d", time.localtime(good["t"])).replace(" 0", " ") if good else "December 27, before anything was changed"
        self.recovered = f"The radio still had this app's settings on it, so the save from {when} is being used."

    @staticmethod
    def _unmask_panel(p, src):
        if p.get("SH0") == MINE["SH0"]:
            p["SH0"] = src.get("SH0", KNOWN["SH0"])
        if p.get("dnr") == MINE["NR0"]:
            p["dnr"] = src.get("dnr", KNOWN["NR0"])

    # -- watching the app's own writes
    def _before(self, key):
        """The radio keeps separate filter settings for each mode, so save a mode's the first time it's about to change."""
        mode = self.radio.value("MD0")
        if mode in self.d["base"]["modes"]:
            return
        p = self.panel()
        self.d["left"]["modes"][mode] = dict(p)
        if mode == "C" and (self.d["masked"] or (p.get("SH0"), p.get("dnr")) == (MINE["SH0"], MINE["NR0"])):
            good = self._good()
            self._unmask_panel(p, good["base"]["modes"].get("C", {}) if good else {})
        self.d["base"]["modes"][mode] = p
        self._write(True)

    def _after(self, key, val):
        l = self.d["left"]
        if key in GLOBALS:
            l["globals"][key] = val
        elif key.startswith("EX"):
            l["menus"][key] = val
        else:
            mode, name = self.radio.value("MD0"), next((n for n, c in CONTROLS.items() if c["q"] == key), key)
            if name == "SH0":
                l["modes"].setdefault(mode, {})[name] = val
            elif name in CONTROLS:
                l["modes"].setdefault(mode, {})[name] = self.radio.get_control(name)
        self._write(True)

    def seen(self, freq, mode, power, controls):
        """What the poll loop reads, including knobs turned by hand."""
        if not self.ready:
            return
        l = self.d["left"]
        l["globals"].update(FA=f"{freq:09d}", MD0=mode, PC=f"{power:03d}")
        l["modes"].setdefault(mode, {}).update({k: v for k, v in controls.items() if v is not None})
        self._write()

    def _write(self, now=False):
        if now or time.time() - self._saved > 4:
            self._saved = time.time()
            config.save_json(FILE, self.d)

    def _history(self, base):
        h = config.load_json(SAVES, [])
        if not self.looks_mine(base["menus"]) and (not h or h[-1]["base"] != base):
            h.append({"t": time.time(), "base": base})
            config.save_json(SAVES, h[-40:])

    # -- putting it back
    def differences(self, menus, modes):
        """[(kind, mode, key, now, wanted)] for everything not as it was."""
        out, b = [], self.d["base"]
        for k, v in b["menus"].items():
            if k in menus and menus[k] != v and k not in NEVER:
                out.append(("menu", "", k, menus[k], v))
        for m, p in b["modes"].items():
            for k, v in p.items():
                if k in modes.get(m, {}) and modes[m][k] != v:
                    out.append(("panel", m, k, modes[m][k], v))
        return out

    def restore(self):
        """Returns (what was put back, what would not go). Reads everything again at the end to be sure.

        Some controls are kept for each mode and some are shared by all of them, and the manual doesn't say which.
        So the mode he left it in goes last and wins, and the numbered menus are checked again after that.
        """
        r, b, title = self.radio, self.d["base"], "Putting the radio back"
        g, home, done, failed = b["globals"], b["globals"]["MD0"], [], []
        r.before = r.after = None

        def fix(todo):
            for i, (kind, mode, k, now, want) in enumerate(todo):
                self.tasks.set("save", title, name_of(k), i / len(todo), (len(todo) - i) * 0.1)
                try:
                    if kind == "menu":
                        r.restore_menu(k, now, want)
                    elif k == "SH0":
                        r.put(k, want)
                    else:
                        r.set_control(k, want)
                    done.append((name_of(k), str(now), str(want)))
                except (RadioError, ValueError):
                    if not r.connected:
                        raise
                    if mode != home:
                        failed.append(name_of(k))
        try:
            fix(self.differences(self.menus(title), {}))
            for m in [*(x for x in b["modes"] if x != home), *([home] if home in b["modes"] else [])]:
                if r.value("MD0") != m:
                    r.put("MD0", m)
                fix(sorted(self.differences({}, {m: self.panel()}), key=lambda x: x[2] == "lock"))
            for k in ("MD0", "FB", "FA", "PC"):
                now = r.value(k)
                if now != g[k]:
                    r.put(k, g[k])
                    done.append((name_of(k), now, g[k]))
            fix(self.differences(self.menus("Checking the radio"), {}))
            menus, panel = self.menus("Checking the radio"), self.panel()
            bad = failed + [name_of(x[2]) for x in self.differences(menus, {home: panel})]
            bad += [name_of(k) for k in GLOBALS if r.value(k) != g[k]]
            return done, list(dict.fromkeys(x for x in bad))
        finally:
            r.before, r.after = self._before, self._after
            self.tasks.end("save")

    def close(self):
        self.radio.before = self.radio.after = None
        self.d["open"], self.ready = False, False
        self._write(True)


class HamSession:
    """The same job for a radio driven by Hamlib: frequency, mode, filter, power and the front-panel controls it can read."""
    FILE = "radio-session-hamlib.json"

    def __init__(self, radio, log, tasks, cfg):
        self.radio, self.log, self.tasks, self.cfg = radio, log, tasks, cfg
        self.d, self.ready, self.recovered, self._saved = config.load_json(self.FILE, {}), False, "", 0.0

    def _who(self):
        r = self.cfg["rig"]
        return f"{r['kind']}/{r['model']}/{r['port'] or r['host']}"

    def _read(self):
        r = self.radio
        mode, width = r._mode()
        out = {"freq": r.freq(), "mode": mode, "width": width, "power": r.power(), "controls": {}}
        for i, k in enumerate(r.controls):
            self.tasks.set("save", "Reading the radio", r.controls[k]["label"], i / len(r.controls), None)
            try:
                out["controls"][k] = r.get_control(k)
            except (RadioError, ValueError):
                if not r.connected:
                    raise
        return out

    def begin(self):
        self.ready, self.recovered = False, ""
        if self.radio.manual:
            self.ready = True
            return
        try:
            now = self._read()
        finally:
            self.tasks.end("save")
        old = self.d
        if old.get("open") and old.get("who") == self._who():
            base, left = old["base"], old["left"]       # keep the earlier save, plus whatever was changed by hand since
            new = {k: base[k] if now[k] == left.get(k) else now[k] for k in ("freq", "mode", "width", "power")}
            new["controls"] = {k: base["controls"].get(k, v) if v == left["controls"].get(k) else v for k, v in now["controls"].items()}
            if new != now:
                self.recovered = "Last time ended without the power-off button. The settings from before that are still saved."
            now_base = new
        else:
            now_base = now
        self.d = {"open": True, "who": self._who(), "base": now_base, "left": copy.deepcopy(now)}
        self.ready, self.radio.after = True, self._after
        self._write(True)
        self.log(self.recovered + " They go back on when you finish." if self.recovered else "Saved how the radio is set. It goes back to this when you finish.", "warn" if self.recovered else "good")

    def seen(self, freq, mode, power, controls):
        if not self.ready or self.radio.manual:
            return
        l = self.d["left"]
        m, w = self.radio._mode()
        l.update(freq=freq, mode=m, width=w, power=power)
        l["controls"].update({k: v for k, v in controls.items() if v is not None})
        self._write()

    def _after(self, what, value):
        l = self.d["left"]
        (l if what in l else l["controls"])[what] = value
        self._write(True)

    def _write(self, now=False):
        if now or time.time() - self._saved > 4:
            self._saved = time.time()
            config.save_json(self.FILE, self.d)

    def restore(self):
        if self.radio.manual:
            return [], []
        r, b, done, bad = self.radio, self.d["base"], [], []
        r.after = None

        def put(name, now, want, f):
            if want is None or now == want:
                return
            try:
                f()
                done.append((name, str(now), str(want)))
            except (RadioError, ValueError):
                if not r.connected:
                    raise
                bad.append(name)
        mode, width = r._mode()
        put("Mode", f"{mode} {width}", f"{b['mode']} {b['width']}", lambda: r.set_mode(b["mode"], b["width"]))
        for k, v in b["controls"].items():
            if k in r.controls and k != "lock":
                put(r.controls[k]["label"], r.get_control(k), v, lambda k=k, v=v: r.set_control(k, v))
        put("Main dial", r.freq(), b["freq"], lambda: r.set_freq(b["freq"]))
        put("Power", r.power(), b["power"], lambda: r.set_power(b["power"]))
        if "lock" in r.controls and "lock" in b["controls"]:
            put("Dial lock", r.get_control("lock"), b["controls"]["lock"], lambda: r.set_control("lock", b["controls"]["lock"]))
        r.after = self._after
        return done, bad

    def close(self):
        self.ready, self.radio.after = False, None
        self.d["open"] = False
        self._write(True)


def session_for(radio, log, tasks, cfg):
    from .rigs import HamlibRadio
    return (HamSession if isinstance(radio, HamlibRadio) else Session)(radio, log, tasks, cfg)
