"""A pretend UVL-15W: answers programming packets and passes APRS both ways. Never touches Bluetooth."""
import struct
import threading
import time

from . import aprs, civ, uvl


def blank():
    d = bytearray(b"\xff" * uvl.SIZE)
    d[uvl.VALID:uvl.VALID + 128] = bytes(128)
    d[:uvl.COUNT * uvl.REC] = bytes(uvl.COUNT * uvl.REC)
    d[0x16B00:0x16B05] = b"EDG1\x02"
    d[0xD528:0xD52C] = (144_390_000).to_bytes(4, "big")
    im = uvl.Image(d)
    for n, name, rx, tx, tone in ((1, "Local Simplex 1", 146.46, 146.46, 0), (15, "APRS", 144.39, 144.39, 0), (24, "N0RPT Airport", 147.24, 147.84, 100.0), (27, "N0RPT RL", 447.5, 442.5, 100.0), (33, "Weather", 162.55, 162.55, 0)):
        im.put(n, {"name": name, "rx": round(rx * 1e6), "tx": round(tx * 1e6), "tone": tone, "power": 0})
    im.d[0x10000:0x10100] = struct.pack(">128H", 1, 24, 27, *[0xFFFF] * 125)
    im.d[0x16000:0x16018] = b"YARES".ljust(24, b"\0")
    return bytes(im.d)


class SimLink:
    talk = True

    def __init__(self, on_bytes, on_lost=lambda: None):
        self.on_bytes, self.on_lost, self.connected, self.address = on_bytes, on_lost, False, "SIM"
        self.mem, self.sent, self.buf, self.writes = bytearray(blank()), [], bytearray(), 0
        self.kiss = aprs.Kiss()

    def connect(self, address=None):
        self.connected = True
        if self.talk:
            threading.Thread(target=self._air, daemon=True).start()
        return {"address": "SIM", "name": "Pretend UVL-15W"}

    def close(self):
        self.connected = False

    def hear(self, src, info, path=("WIDE1-1",)):
        self.on_bytes(aprs.kiss(aprs.ax25(src, info, path)))

    def _air(self):
        k = 0
        while self.connected:
            for call, la, lo, sym, text in (("N0CALL-9", 45.78 + k * .004, -108.5 + k * .006, "/>", "On the way"), ("N0CALL-1", 45.93, -108.42, "/#", "Test digipeater"), ("N0CALL-5", 45.65, -108.77, "/k", "SAG 1")):
                if self.connected:
                    self.hear(call, aprs.position(la, lo, sym, text))
            k += 1
            time.sleep(8)

    def write(self, b):
        self.sent.append(b)
        for p in self.kiss.feed(b):
            q = aprs.unax25(p)
            q = q and aprs.parse(q)
            if q and q["kind"] == "message" and q["num"]:
                threading.Timer(.3, self.hear, (q["to"], aprs.message(q["call"], "ack" + q["num"]))).start()
        self.buf += b
        while b"\xfd" in self.buf and b"\xfe\xfe" in self.buf:
            i = self.buf.index(b"\xfe\xfe"); j = self.buf.find(b"\xfd", i)
            if j < 0:
                break
            raw = bytes(self.buf[i:j + 1]); del self.buf[:j + 1]
            self._answer(raw.replace(b"\xee\xef", b"\xef\xee", 1))

    def _answer(self, raw):
        cmd, d = uvl.parse(raw)
        def say(c, x): self.on_bytes(uvl.frame(c, x).replace(b"\xee\xef", b"\xef\xee", 1))
        if cmd == uvl.INFO: say(uvl.INFO_R, b"UVL-15W_\x01_\0\x003.12.02 " + bytes(20))
        elif cmd == uvl.READ_START: say(cmd, b"READ START OK")
        elif cmd == uvl.WRITE_START: say(cmd, b"WRITE START OK")
        elif cmd == uvl.READ:
            a, n = struct.unpack(">IH", d); say(uvl.BLOCK, d + bytes(self.mem[a - uvl.START:a - uvl.START + n]))
        elif cmd == uvl.BLOCK:
            a, n = struct.unpack(">IH", d[:6]); self.mem[a - uvl.START:a - uvl.START + n] = d[6:]; self.writes += 1; say(cmd, b"WF OK" + d[:6])
        elif cmd == uvl.FINISH: say(cmd, b"OK")


class SimCiv:
    """The control half: two sides, each on a memory channel or a frequency."""
    memory_works = True

    def __init__(self, radio):
        self.radio, self.connected, self.f, self.on, self.asked = radio, False, [147_240_000, 146_520_000], 0, []

    def connect(self, address): self.connected = True
    def close(self): self.connected = False

    def ask(self, b, timeout=0):
        b = bytes(b); self.asked.append(b)
        yes, no = bytes([civ.OK]), bytes([civ.NO])
        if b[0] == 0x25 and len(b) == 2: return b + civ.bcd(self.f[self.on ^ b[1]])
        if b[0] == 0x25: self.f[self.on ^ b[1]] = civ.unbcd(b[2:7]); return yes
        if b[0] == 0x07 and b[1] < 2: self.on = b[1]; return yes
        if b[0] == 0x08 and self.memory_works:
            c = uvl.Image(self.radio.mem).channel(int(b[1:3].hex()))
            if c: self.f[self.on] = c["rx"]; return yes
        return no
