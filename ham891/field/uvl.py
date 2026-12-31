"""TYT UVL-15W programming packets and memory layout.

Written from the protocol facts recorded in CHIRP's GPL driver chirp/drivers/tyt_uvl15w.py and TYT's published documents.
Request FE FE EE EF cmd data lrc FD, answer FE FE EF EE cmd data lrc FD. Data bytes go out as value + 0x80."""
import csv
import io
import queue
import struct
import threading

MODEL = b"UVL-15W"
INFO, INFO_R, READ_START, WRITE_START, BLOCK, FINISH, READ, ERROR = 0xE0, 0xE1, 0xE2, 0xE3, 0xE4, 0xE5, 0xE6, 0xEE


class RadioError(Exception):
    """Shown to the user."""


def escape(data):
    out = bytearray()
    for b in data:
        t = (b + 0x80) & 0xFF
        out += bytes([0xFF, t & 0x0F]) if t > 0xF9 else bytes([t])
    return bytes(out)


def unescape(data):
    out, i = bytearray(), 0
    while i < len(data):
        if data[i] == 0xFF:
            if i + 1 >= len(data):
                raise RadioError("The radio's answer was cut short.")
            out.append((0xF0 + data[i + 1] + 0x80) & 0xFF)
            i += 2
        else:
            out.append((data[i] + 0x80) & 0xFF)
            i += 1
    return bytes(out)


def frame(cmd, data=b""):
    return b"\xFE\xFE\xEE\xEF" + bytes([cmd]) + escape(data + bytes([-sum(data) & 0xFF])) + b"\xFD"


def parse(raw):
    raw = raw.lstrip(b"\xFE")
    if len(raw) < 5 or raw[:2] != b"\xEF\xEE" or raw[-1] != 0xFD:
        raise RadioError("The radio's answer was garbled.")
    p = unescape(raw[3:-1])
    if not p or sum(p) & 0xFF:
        raise RadioError("The radio's answer failed its checksum.")
    return raw[2], p[:-1]


# ---- memory image: the radio's whole read/write window, 0x8000 to 0x21000
START, END, READ_SIZE, WRITE_SIZE, COUNT = 0x8000, 0x21000, 0x800, 0x200, 1000
SIZE, REC = END - START, 48
VALID, SCAN = 0xD000, 0xD080
CTCSS = [67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3,
         131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9, 171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5,
         203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6, 241.8, 250.3, 254.1]
LEVELS, ONOFF = [str(i) for i in range(1, 10)], ["Off", "On"]
# the radio's own menu settings: key: (label, address in the image, choices, bit). Addresses from CHIRP's driver.
SETTINGS = {"dual": ("Listening", 0xD430, ["One side", "Watch both, talk on one", "Hear both, talk on one"], None), "squelch": ("Squelch", 0xD432, LEVELS, None),
            "tot": ("Longest transmission", 0xD433, ["Off"] + [f"{i} min" for i in (*range(1, 11), 15, 20, 25, 30)], None), "vox": ("Voice-operated transmit (VOX)", 0xD40D, ONOFF, None),
            "mic": ("Microphone gain", 0xD41E, ["Low", "Medium", "High"], None), "denoise": ("Noise reduction", 0xD40C, ONOFF, None), "backlight": ("Screen brightness", 0xD407, LEVELS, None),
            "beep": ("Key beep", 0xD41A, ONOFF, None), "lowbat": ("Low battery beep", 0xD41B, ONOFF, None), "roger1": ("Beep when you start talking", 0xD41D, ONOFF, 0), "roger2": ("Beep when you stop talking", 0xD41D, ONOFF, 1),
            "name": ("Show channel names", 0xD405, ONOFF, 1), "freq": ("Show frequencies", 0xD405, ONOFF, 0), "signal": ("Signal display", 0xD42D, ["Off", "dBm", "S-meter and dBm"], None), "scan": ("Scan resumes by", 0xD43D, ["Carrier", "Time", "Search"], None), "theme": ("Screen colors", 0xD425, ["White", "Black"], None)}
POWER, MODES = ["Low 1 W", "Mid 5 W", "High 15 W"], ["FM", "NFM", "AM", "NAM"]


def _name(raw):
    raw = raw.split(b"\0")[0]
    return "" if raw[:1] == b"\xff" else raw.decode("utf-8", "replace").strip()


class Image:
    def __init__(self, data):
        if len(data) != SIZE:
            raise RadioError("That isn't a complete UVL-15W backup.")
        self.d = bytearray(data)
        self.layout = 1 if data[0x13B00:0x13B05] == b"EDG1\x01" else 2 if data[0x16B00:0x16B05] == b"EDG1\x02" else 0

    def used(self, n):
        return bool(self.d[VALID + n // 8] >> (n % 8) & 1)

    def channel(self, n):
        if not self.used(n):
            return None
        r = bytes(self.d[n * REC:(n + 1) * REC])
        rx, tx = struct.unpack(">II", r[:8])
        b36, b37, b38, b39 = r[36:40]
        dup, tt, rt = b36 & 3, b38 >> 5, b39 & 7
        tone = CTCSS[r[40]] if tt in (1, 3) and r[40] < len(CTCSS) else 0
        rtone = CTCSS[r[41]] if (b38 >> 2 & 7) in (1, 3, 4) and rt in (1, 3) and r[41] < len(CTCSS) else 0
        return {"n": n, "name": _name(r[8:32]), "rx": rx, "tx": tx, "rxonly": bool(b37 >> 5 & 1), "dup": ["", "-", "+", "split"][dup],
                "offset": struct.unpack(">I", r[32:36])[0] if dup else 0, "mode": MODES[b37 & 7] if b37 & 7 < 4 else "FM",
                "power": min(b37 >> 3 & 3, 2), "tone": tone, "rtone": rtone, "dcs": tt in (2, 4) or rt in (2, 4)}

    def settings(self):
        out = {}
        for k, (label, a, opts, bit) in SETTINGS.items():
            v = self.d[a] if bit is None else self.d[a] >> bit & 1
            out[k] = {"label": label, "value": v, "options": opts, "known": v < len(opts)}
        return out if self.layout else {}

    def set(self, k, v):
        if k not in SETTINGS or not self.layout:
            raise RadioError("Grayline can't change that setting.")
        _, a, opts, bit = SETTINGS[k]
        if not 0 <= int(v) < len(opts):
            raise RadioError("That isn't one of the choices.")
        self.d[a] = int(v) if bit is None else self.d[a] & ~(1 << bit) & 0xFF | int(v) << bit

    def channels(self):
        return [c for c in map(self.channel, range(COUNT)) if c]

    def zones(self):
        if not self.layout:
            return []
        names, step = (0x13000, 16) if self.layout == 1 else (0x16000, 32)
        fmt, out = "<128H" if self.layout == 1 else ">128H", []
        for z in range(step):
            m = [c for c in struct.unpack(fmt, self.d[0x10000 + z * 256:0x10100 + z * 256]) if c < COUNT]
            if m:
                out.append({"n": z, "name": _name(bytes(self.d[names + z * 24:names + z * 24 + 24])) or f"Zone {z + 1}", "channels": m})
        return out

    def put(self, n, c):
        """Change one channel inside this copy. Fields Grayline doesn't manage keep their value."""
        if not self.layout:
            raise RadioError("This firmware stores channels in a way Grayline doesn't know, so it won't change them.")
        rx, tx = int(c["rx"]), int(c["tx"])
        if not (108_000_000 <= rx < 174_000_000 or 400_000_000 <= rx < 520_000_000):
            raise RadioError(f"{rx / 1e6:.4f} MHz is outside what the radio receives.")
        ham = 144_000_000 <= tx <= 148_000_000 or 420_000_000 <= tx <= 450_000_000
        r = bytearray(self.d[n * REC:(n + 1) * REC]) if self.used(n) else bytearray(REC)
        if not self.used(n):
            r[36], r[37] = 6 << 4, 2 << 3           # 12.5 kHz steps, high power
        off = tx - rx
        dup = 0 if not off else 1 if off < 0 else 2
        r[0:8] = struct.pack(">II", rx, tx)
        r[8:32] = str(c["name"]).encode("ascii", "replace")[:24].ljust(24, b"\0")
        r[32:36] = struct.pack(">I", abs(off) or 600_000)
        r[36] = r[36] & 0xF0 | dup
        power, mode = int(c.get("power", 2)), MODES.index(c.get("mode", "FM"))
        r[37] = r[37] & 0xC0 | (0 if ham and not c.get("rxonly") else 0x20) | power << 3 | mode     # nothing outside the ham bands may transmit
        if not c.get("dcs"):
            tone, rtone = c.get("tone") or 0, c.get("rtone") or 0
            r[38] = r[38] & 3 | (0x20 if tone else 0) | (0x04 if tone or rtone else 0)
            r[39] = r[39] & 0xE0 | (1 if rtone else 0)
            r[40], r[41] = CTCSS.index(tone) if tone else 0, CTCSS.index(rtone) if rtone else 0
        self.d[n * REC:(n + 1) * REC] = r
        if not self.used(n):
            self.d[VALID + n // 8] |= 1 << (n % 8)
            self.d[SCAN + n // 4] &= ~(3 << 2 * (n % 4)) & 0xFF

    def chirp_csv(self):
        f = io.StringIO()
        w = csv.writer(f, lineterminator="\n")
        w.writerow("Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,DtcsCode,DtcsPolarity,RxDtcsCode,CrossMode,Mode,TStep,Skip,Power,Comment".split(","))
        for c in self.channels():
            split = c["dup"] == "split"
            w.writerow([c["n"], c["name"], f"{c['rx'] / 1e6:.6f}", "off" if c["rxonly"] else c["dup"], f"{(c['tx'] if split else c['offset']) / 1e6:.6f}",
                        "TSQL" if c["rtone"] else "Tone" if c["tone"] else "", c["tone"] or 88.5, c["rtone"] or 88.5, "023", "NN", "023", "Tone->Tone",
                        c["mode"], "5.00", "", ["1.0W", "5.0W", "15W"][c["power"]], "DCS tone not shown" if c["dcs"] else ""])
        return f.getvalue()


def from_chirp(text):
    """Channels out of a CHIRP file, such as the YARES one."""
    out, bad = [], []
    for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        try:
            rx, dup, off = round(float(row["Frequency"]) * 1e6), (row.get("Duplex") or "").strip(), round(float(row.get("Offset") or 0) * 1e6)
            kind = (row.get("Tone") or "").strip()
            tone = float(row.get("rToneFreq") or 0) if kind == "Tone" else float(row.get("cToneFreq") or 0) if kind == "TSQL" else 0
            if kind not in ("", "Tone", "TSQL") or tone and tone not in CTCSS:
                raise ValueError
            tx = off if dup == "split" else rx + off if dup == "+" else rx - off if dup == "-" else rx
            out.append({"n": int(row["Location"]), "name": (row.get("Name") or "").strip(), "rx": rx, "tx": tx, "tone": tone, "rtone": tone if kind == "TSQL" else 0,
                        "rxonly": dup == "off", "mode": row.get("Mode") if row.get("Mode") in MODES else "FM", "power": 2, "dcs": False})
        except (KeyError, ValueError, TypeError):
            bad.append(row.get("Name") or row.get("Location") or "a line")
    if not out:
        raise RadioError("No channels were found. Choose a CHIRP file (.csv).")
    return out, bad


class Programmer:
    """Runs the programming conversation over any link that has write(). Bytes come in through feed()."""

    def __init__(self, write, timeout=4):
        self._send, self.timeout = write, timeout
        self._q, self._buf, self.info, self.lock = queue.Queue(), bytearray(), {}, threading.Lock()

    def feed(self, data):
        self._buf += data
        while True:
            i = self._buf.find(b"\xFE\xFE")
            if i < 0:
                del self._buf[:-1]
                return
            j = self._buf.find(b"\xFD", i)
            if j < 0:
                del self._buf[:i]
                return
            self._q.put(bytes(self._buf[i:j + 1]))
            del self._buf[:j + 1]

    def ask(self, cmd, data=b"", expect=None, tries=3):
        err = RadioError("The radio didn't answer.")
        for _ in range(tries):
            while not self._q.empty():
                self._q.get_nowait()
            self._send(frame(cmd, data))
            try:
                rc, rd = parse(self._q.get(timeout=self.timeout))
            except queue.Empty:
                continue
            except RadioError as e:
                err = e
                continue
            if rc == ERROR:
                err = RadioError("The radio refused: " + rd.decode("ascii", "replace"))
                if b"Lrc" in rd or b"Frame" in rd:
                    continue
                raise err
            if expect is not None and rc != expect:
                err = RadioError("The radio gave an unexpected answer.")
                continue
            return rd
        raise err

    def identify(self):
        d = self.ask(INFO, MODEL, INFO_R)
        if not d.startswith(MODEL):
            raise RadioError("This isn't a UVL-15W.")
        self.info = {"firmware": d[12:20].decode("ascii", "replace").strip("\0 "), "read_locked": bool(d[10]), "write_locked": bool(d[11])}
        return self.info

    def _begin(self, cmd, text):
        # The end address is inclusive. One more byte could make the radio erase its menu icons.
        if text not in self.ask(cmd, struct.pack(">II", START, END - 1)):
            raise RadioError("The radio wouldn't start.")

    def _finish(self, text):
        try:
            self.ask(FINISH, text, tries=1)
        except RadioError:
            pass                                    # it restarts here, so a missing answer is normal

    def read(self, progress=lambda f: None):
        with self.lock:
            if self.identify()["read_locked"]:
                raise RadioError("The radio has a read password. Remove it on the radio first.")
            self._begin(READ_START, b"READ START OK")
            out = bytearray()
            try:
                for a in range(START, END, READ_SIZE):
                    head = struct.pack(">IH", a, READ_SIZE)
                    d = self.ask(READ, head, BLOCK)
                    if d[:6] != head or len(d) != 6 + READ_SIZE:
                        raise RadioError("The radio sent the wrong part of its memory. Try again.")
                    out += d[6:]
                    progress(len(out) / SIZE)
            finally:
                self._finish(b"Read Complete")
            return bytes(out)

    def write(self, image, before, progress=lambda f: None):
        """`before` is what was just read from this radio; it must still be the base of the new image."""
        if len(image) != SIZE or len(before) != SIZE or not Image(before).layout or Image(image).layout != Image(before).layout:
            raise RadioError("That image doesn't belong to this radio, so nothing was written.")
        with self.lock:
            if self.identify()["write_locked"]:
                raise RadioError("The radio has a write password. Remove it on the radio first.")
            self._begin(WRITE_START, b"WRITE START OK")
            for o in range(0, SIZE, WRITE_SIZE):
                head = struct.pack(">IH", START + o, WRITE_SIZE)
                d = self.ask(BLOCK, head + image[o:o + WRITE_SIZE])
                if not d.startswith(b"WF OK") or d[5:11] != head:
                    raise RadioError("The radio refused part of the data. Keep it on and restore the backup.")
                progress((o + WRITE_SIZE) / SIZE)
            self._finish(b"Write Complete")
