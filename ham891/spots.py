"""Who is on the air: POTA, a DX cluster, the Reverse Beacon Network and PSK Reporter, merged into one list."""
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import feeds, online

LINE = re.compile(r"^DX de\s+([A-Z0-9/#-]+?):?\s+(\d+\.\d)\s+([A-Z0-9/]+)\s+(.*?)\s+(\d{4})Z", re.I)


def band_name(khz):
    for lo, hi, n in ((1800, 2000, "160m"), (3500, 4000, "80m"), (5330, 5410, "60m"), (7000, 7300, "40m"), (10100, 10150, "30m"),
                      (14000, 14350, "20m"), (18068, 18168, "17m"), (21000, 21450, "15m"), (24890, 24990, "12m"),
                      (28000, 29700, "10m"), (50000, 54000, "6m"),
                      (144000, 148000, "2m"), (222000, 225000, "1.25m"), (420000, 450000, "70cm")):
        if lo <= khz <= hi:
            return n
    return ""


def guess_mode(khz, comment):
    m = re.search(r"\b(FT8|FT4|CW|SSB|RTTY|PSK\d*|JS8|SSTV|AM|FM|DIGI)\b", comment.upper())
    if m:
        return m[1]
    f = khz % 1000 if khz < 10000 else khz - 14000
    if 7000 <= khz <= 7300:
        return "FT8" if 74 <= f < 77 else "FT4" if 47 <= f < 50.5 else "CW" if f < 70 else "SSB" if f >= 125 else "Data"
    if 14000 <= khz <= 14350:
        return "FT8" if 74 <= f < 77 else "FT4" if 80 <= f < 83 else "CW" if f < 70 else "SSB" if f >= 150 else "Data"
    return ""


class Cluster:
    """Reads spots from one telnet node. It logs in with the callsign and sends nothing else."""

    def __init__(self, name, host, call, log, keep=400):
        self.name, self.call, self.log = name, call, log
        h, _, p = host.partition(":")
        self.host, self.port = h, int(p or 23)
        self.spots, self.status, self.keep = {}, "Connecting", keep
        self.quit = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        wait = 5
        while not self.quit.is_set():
            try:
                with socket.create_connection((self.host, self.port), 15) as s:
                    self.sock = s
                    s.settimeout(300)
                    s.sendall(f"{self.call}\r\n".encode())
                    self.status, wait, buf = "Connected", 5, b""
                    while not self.quit.is_set():
                        b = s.recv(4096)
                        if not b:
                            break
                        buf = (buf + b)[-65536:]
                        *lines, buf = buf.split(b"\n")
                        for x in lines:
                            self.line(x.decode("latin-1").strip())
            except (OSError, ValueError) as e:
                self.status = f"Not connected: {e}"
            self.quit.wait(wait)
            wait = min(300, wait * 2)

    def line(self, x):
        m = LINE.match(x)
        if not m:
            return
        by, khz, call, note = m[1], float(m[2]), m[3].upper(), m[4]
        snr = re.search(r"(-?\d+)\s*dB", note)
        self.spots[(call, round(khz))] = {"src": self.name, "call": call, "khz": khz, "mode": guess_mode(khz, note), "by": by,
                                          "note": note[:60], "t": time.time(), "park": "", "name": "", "loc": "",
                                          "snr": int(snr[1]) if snr else None}
        while len(self.spots) > self.keep:
            del self.spots[next(iter(self.spots))]

    def close(self):
        self.quit.set()
        try:
            self.sock.close()
        except (AttributeError, OSError):
            pass


class Spots:
    def __init__(self, cfg, places, log, whats_new=lambda s: "", alert=lambda s, w: None, locate=None):
        self.whats_new, self.alert, self.locate = whats_new, alert, locate or places.describe
        self.cfg, self.places, self.log = cfg, places, log
        self.nodes = {}
        self.psk_at, self.psk = 0, []

    def sync(self):
        """Match the connections to the settings."""
        want = {}
        if self.cfg["cluster"]:
            want["Cluster"] = self.cfg["cluster_host"]
        if self.cfg["rbn"]:
            want["RBN"] = "telnet.reversebeacon.net:7000"
        for k in list(self.nodes):
            if k not in want or f"{self.nodes[k].host}:{self.nodes[k].port}" != want[k]:
                self.nodes.pop(k).close()
        for k, h in want.items():
            if k not in self.nodes:
                self.nodes[k] = Cluster(k, h, self.cfg["mycall"], self.log)

    def get(self, worked):
        self.sync()
        p = online.pota_spots()
        rows = [dict(s, src="POTA", t=online.utc(s["time"]), by="", note=s.get("note", ""), snr=None) for s in p["spots"]]
        w = feeds.wwff() if self.cfg["wwff"] else {"v": [], "error": ""}
        rows += [dict(s, src="WWFF") for s in w["v"] or []]
        for n in self.nodes.values():
            rows += [dict(s) for s in list(n.spots.values()) if time.time() - s["t"] < 1800]
        seen, out = set(), []
        for s in rows:                                             # POTA first, so a park isn't hidden by a plain spot
            k = (s["call"], round(s["khz"]))
            if k in seen:
                continue
            seen.add(k)
            s["band"] = band_name(s["khz"])
            s.update(self.locate(s["call"], s.get("grid", "")), worked=f"{s['call']}|{s['band']}" in worked)
            s["new"] = self.whats_new(s)
            if s["band"] in self.cfg["bands"]:
                self.alert(s, f"on {s['khz'] / 1000:.4f} {s['mode']}")
            out.append(s)
        return {"spots": out, "error": p["error"], "nodes": {k: n.status for k, n in self.nodes.items()}}

    def heard_me(self, call, base="https://retrieve.pskreporter.info/query"):
        """Stations that reported hearing `call` in the last hour. PSK Reporter asks for at most one query in five minutes."""
        if time.time() - self.psk_at > 300:
            self.psk_at = time.time()
            q = urllib.parse.urlencode({"senderCallsign": call, "flowStartSeconds": -3600, "rronly": 1})
            try:
                with urllib.request.urlopen(urllib.request.Request(f"{base}?{q}", headers={"User-Agent": "ham891"}), timeout=20) as r:
                    root = ET.fromstring(r.read(3_000_000))
            except Exception as e:
                self.psk_at = time.time() - 240
                raise online.WrlError("PSK Reporter didn't answer. Try again in a minute.") from e
            best = {}
            for x in root.iter("receptionReport"):
                g = x.get
                khz = int(g("frequency") or 0) / 1000
                s = {"call": g("receiverCallsign") or "", "grid": (g("receiverLocator") or "")[:6], "khz": khz, "mode": g("mode") or "",
                     "t": int(g("flowStartSeconds") or 0), "snr": int(g("sNR")) if g("sNR") else None, "band": band_name(khz)}
                if s["call"] and (s["call"], s["band"]) not in best:
                    best[(s["call"], s["band"])] = {**s, **self.locate(s["call"], s["grid"])}
            self.psk = sorted(best.values(), key=lambda s: -(s["km"] or 0))
        return {"spots": self.psk, "next": round(300 - (time.time() - self.psk_at))}

    def close(self):
        for n in self.nodes.values():
            n.close()
