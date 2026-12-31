"""What's plugged in: serial ports, sound devices and the radios Hamlib knows. Only looks; never opens a port."""
import re
import subprocess

from . import tools

# USB numbers seen inside radios and common interfaces: what they usually are
KNOWN = {(0x10C4, 0xEA70): "Two-port adapter built into many Yaesu radios (FT-891, FT-991, FTDX10)", (0x10C4, 0xEA60): "Silicon Labs adapter: many Icom and Kenwood radios, and cables",
         (0x0403, 0x6001): "FTDI cable or interface", (0x0403, 0x6010): "FTDI two-port interface", (0x0403, 0x6015): "FTDI cable or interface", (0x067B, 0x2303): "Prolific cable",
         (0x1A86, 0x7523): "CH340 cable", (0x0C26, 0x0036): "Icom radio", (0x0483, 0x5740): "Radio or kit with its own USB port", (0x1209, 0x7388): "All-in-one cable (AIOC)"}


def ports():
    """[{device, stable, text, about}]. `stable` still names the same adapter after it is replugged or the laptop restarts."""
    from serial.tools import list_ports
    import glob
    import os
    names = {os.path.realpath(p): p for p in glob.glob("/dev/serial/by-id/*")}
    out = []
    for p in sorted(list_ports.comports(), key=lambda p: p.device):
        if p.vid is None and p.device.startswith("/dev/ttyS"):
            continue                                    # motherboard ports that usually aren't there
        text = " ".join(x for x in (p.description, p.interface) if x and x != "n/a") or p.device
        icom = re.search(r"IC-\w+", f"{p.serial_number or ''} {p.product or ''}")
        out.append({"device": p.device, "stable": names.get(os.path.realpath(p.device), p.device), "text": text[:90],
                    "about": f"{icom[0]}" if icom else KNOWN.get((p.vid, p.pid), "Bluetooth or built-in port" if p.vid is None else "")})
    return out


def ft891_ports():
    """(CAT port, PTT port) for an FT-891 plugged in by USB, or raises LookupError with a plain reason."""
    L = ports()
    dual = [p for p in L if "CP2105" in p["text"] + p["stable"] or "two-port adapter" in p["about"].lower()]
    cat = [p for p in dual if "-if00" in p["stable"] or "Enhanced" in p["text"]]
    if not cat:
        raise LookupError("Radio not found. Check the USB cable and that the radio is on.")
    if len(cat) > 1:
        raise LookupError("More than one Yaesu radio is plugged in. Choose the port in Settings, Setup.")
    return cat[0]["stable"]


def interface_port():
    """The separate sound interface's serial port, used for keying."""
    near = [p for p in ports() if "CP2102N" in p["stable"] + p["text"]]
    if len(near) != 1:
        raise LookupError("The sound interface's port wasn't found." if not near else "Two similar adapters are plugged in. Choose the transmit port in Settings, Setup.")
    return near[0]["stable"]


def cm108():
    """Sound adapters that can key a radio from their own pin (DRA, Digirig Lite, AIOC). Linux only."""
    import glob
    import pathlib
    out = []
    for d in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            u = dict(x.split("=", 1) for x in pathlib.Path(d, "device/uevent").read_text(encoding="utf-8").splitlines() if "=" in x)
            vid, pid = (int(x, 16) for x in u["HID_ID"].split(":")[1:3])
        except (OSError, ValueError, KeyError):
            continue
        if vid == 0x0D8C or (vid, pid) in ((0x1209, 0x7388), (0x0C76, 0x1605), (0x0C76, 0x1607), (0x0C76, 0x160B)):
            out.append({"device": "/dev/" + d.rsplit("/", 1)[1], "text": u.get("HID_NAME", "USB sound adapter"), "id": f"{vid:04X}:{pid:04X}"})
    return out


def sounds():
    """{"in": [{id, name}], "out": [...]}, USB devices first."""
    if tools.WINDOWS:
        import sounddevice as sd
        out = {"in": [], "out": []}
        try:
            sd._terminate(); sd._initialize()               # notice devices plugged in since the last look
            for way, i, name in windows_sounds(sd):
                out[way].append({"id": name, "name": name})
        except Exception:
            pass
    else:
        out = {}
        for way, cmd in (("in", "arecord"), ("out", "aplay")):
            try:
                t = tools.run([cmd, "-l"], capture_output=True, text=True, timeout=5, env={**__import__("os").environ, "LC_ALL": "C"}).stdout
            except (OSError, subprocess.SubprocessError):
                t = ""
            out[way] = [{"id": f"plughw:CARD={m[1]},DEV={m[3]}", "name": f"{m[2]} ({m[1]}{', ' + m[3] if m[3] != '0' else ''})"}
                        for m in re.finditer(r"^card \d+: (\S+) \[(.*?)\], device (\d+)", t, re.M)]
    for L in out.values():
        L.sort(key=lambda d: "usb" not in d["name"].lower())
        L.append({"id": "default", "name": "The computer's own default"})
    return out


def windows_sounds(sd):
    """(way, number among real devices, name) for the classic Windows sound system, in the order ardopcf numbers them."""
    api = next(i for i, a in enumerate(sd.query_hostapis()) if a["name"] == "MME")
    n = {"in": 0, "out": 0}
    for i, d in enumerate(sd.query_devices()):
        for way, key in (("in", "max_input_channels"), ("out", "max_output_channels")):
            if d["hostapi"] == api and d[key] > 0 and "Sound Mapper" not in d["name"] and "Microsoft Sound" not in d["name"]:
                yield way, (i, n[way]), d["name"]
                n[way] += 1


_models = []


def models():
    """Every radio Hamlib can control: [{id, make, model, status}]."""
    if not _models:
        try:
            t = tools.run(["rigctl", "-l"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        for line in t.splitlines()[1:]:
            m = re.match(r"\s*(\d+)\s{2}(.{23})(.{24})(\S+)\s+(\S+)", line)
            if m and int(m[1]) not in (1, 6):
                _models.append({"id": int(m[1]), "make": m[2].strip(), "model": m[3].strip(), "status": m[5]})
    return _models
