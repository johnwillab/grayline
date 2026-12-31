"""Local contact log (SQLite) with ADIF export. Nothing is lost if WRL is unreachable."""
import calendar
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone

COLS = ("ts", "call", "freq", "band", "mode", "rst_sent", "rst_rcvd", "grid", "power", "comment", "park", "state", "name", "my_park", "contest", "exch_sent", "exch_rcvd", "filled", "wrl_id")


def _secs(ts):
    return calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))


class Logbook:
    def __init__(self, path):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.execute("""CREATE TABLE IF NOT EXISTS qso(id INTEGER PRIMARY KEY, ts TEXT, call TEXT,
                freq REAL, band TEXT, mode TEXT, rst_sent TEXT, rst_rcvd TEXT, grid TEXT, power INTEGER,
                comment TEXT, park TEXT, wrl TEXT DEFAULT 'pending', wrl_note TEXT DEFAULT '')""")
            have = {r[1] for r in self._db.execute("PRAGMA table_info(qso)")}
            for c in COLS:                                     # columns added since the first version
                if c not in have:
                    self._db.execute(f"ALTER TABLE qso ADD COLUMN {c} TEXT DEFAULT ''")

    def add(self, **q):
        q["call"] = q["call"].strip().upper()
        if not q["call"]:
            raise ValueError("A contact needs a callsign.")
        q.setdefault("ts", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        with self._lock, self._db:
            return self._db.execute(f"INSERT INTO qso({','.join(COLS)}) VALUES({','.join('?' * len(COLS))})",
                                    [q.get(c, "") for c in COLS]).lastrowid

    def unfilled(self):
        with self._lock:
            r = self._db.execute("SELECT * FROM qso WHERE filled='' AND (state='' OR name='') ORDER BY id DESC LIMIT 1").fetchone()
            return dict(r) if r else None

    def cabrillo(self, my, contest, state=""):
        """The file contest sponsors ask for."""
        q = [x for x in reversed(self.search(n=100000)) if x["contest"] == contest]
        kind = {"SSB": "PH", "USB": "PH", "LSB": "PH", "AM": "PH", "FM": "FM", "CW": "CW", "RTTY": "RY"}
        L = ["START-OF-LOG: 3.0", f"CONTEST: {contest}", f"CALLSIGN: {my}", "CATEGORY-OPERATOR: SINGLE-OP", "CATEGORY-TRANSMITTER: ONE",
             f"LOCATION: {state}", "CREATED-BY: Grayline"]
        for x in q:
            L.append(f"QSO: {round(x['freq'] * 1000):>5} {kind.get(x['mode'], 'DG')} {x['ts'][:10]} {x['ts'][11:13]}{x['ts'][14:16]} "
                     f"{my:<13} {x['rst_sent']:<3} {x['exch_sent']:<8} {x['call']:<13} {x['rst_rcvd']:<3} {x['exch_rcvd']}")
        return "\n".join([*L, "END-OF-LOG:"]) + "\n", len(q)

    def recent(self, n=100):
        with self._lock:
            return [dict(r) for r in self._db.execute("SELECT * FROM qso ORDER BY ts DESC, id DESC LIMIT ?", (n,))]

    def search(self, text="", band="", mode="", n=500):
        q, a = "SELECT * FROM qso WHERE 1=1", []
        for w in text.split():
            q += " AND (call LIKE ? OR park LIKE ? OR comment LIKE ? OR grid LIKE ?)"
            a += [f"%{w}%"] * 4
        for col, v in (("band", band), ("mode", mode)):
            if v:
                q += f" AND {col}=?"
                a.append(v)
        with self._lock:
            return [dict(r) for r in self._db.execute(q + " ORDER BY ts DESC, id DESC LIMIT ?", (*a, n))]

    def edit(self, i, **q):
        q = {k: v for k, v in q.items() if k in COLS}
        if "call" in q:
            q["call"] = q["call"].strip().upper()
            if not q["call"]:
                raise ValueError("A contact needs a callsign.")
        with self._lock, self._db:
            self._db.execute(f"UPDATE qso SET {','.join(k + '=?' for k in q)} WHERE id=?", (*q.values(), i))

    def delete(self, i):
        with self._lock, self._db:
            self._db.execute("DELETE FROM qso WHERE id=?", (i,))

    def import_adif(self, text):
        """Add contacts from another program's ADIF file. Ones already here are skipped. Never re-sent to WRL."""
        body = re.split(r"<eoh>", text, maxsplit=1, flags=re.I)[-1]
        with self._lock:
            have = {(r[0], r[1][:16], r[2]) for r in self._db.execute("SELECT call, ts, band FROM qso")}
        added = skipped = 0
        for rec in re.split(r"<eor>", body, flags=re.I):
            f, pos = {}, 0
            while m := re.compile(r"<(\w+):(\d+)(?::\w)?>").search(rec, pos):
                f[m[1].upper()] = rec[m.end():m.end() + int(m[2])]
                pos = m.end() + int(m[2])
            if not f.get("CALL") or not re.fullmatch(r"\d{8}", f.get("QSO_DATE", "")):
                skipped += bool(rec.strip())
                continue
            d, t = f["QSO_DATE"], (f.get("TIME_ON", "") + "000000")[:6]
            ts = f"{d[:4]}-{d[4:6]}-{d[6:]}T{t[:2]}:{t[2:4]}:{t[4:]}Z"
            key = (f["CALL"].strip().upper(), ts[:16], f.get("BAND", "").lower())
            if key in have:
                skipped += 1
                continue
            have.add(key)
            try:
                mhz = float(f.get("FREQ") or 0)
            except ValueError:
                mhz = 0.0
            i = self.add(call=f["CALL"], ts=ts, freq=mhz, band=key[2], mode=f.get("SUBMODE") or f.get("MODE", ""),
                         rst_sent=f.get("RST_SENT", ""), rst_rcvd=f.get("RST_RCVD", ""), grid=f.get("GRIDSQUARE", ""),
                         power=f.get("TX_PWR", ""), comment=f.get("COMMENT", ""),
                         park=f.get("SIG_INFO", "") if f.get("SIG", "").upper() == "POTA" else f.get("POTA_REF", ""))
            self.mark(i, "imported")
            added += 1
        return added, skipped

    def pending(self):
        with self._lock:
            return [dict(r) for r in self._db.execute("SELECT * FROM qso WHERE wrl IN ('pending', 'edited') ORDER BY id LIMIT 25")]

    def mark(self, i, state, note="", wrl_id=None):
        with self._lock, self._db:
            self._db.execute("UPDATE qso SET wrl=?, wrl_note=?, wrl_id=coalesce(?, wrl_id) WHERE id=?", (state, note[:200], wrl_id, i))

    def one(self, i):
        with self._lock:
            r = self._db.execute("SELECT * FROM qso WHERE id=?", (i,)).fetchone()
            return dict(r) if r else None

    def merge_wrl(self, rows):
        """Contacts read back from World Radio League. The same station and band within 15 minutes is the same contact."""
        added = 0
        with self._lock:
            have, known = {}, {r[0] for r in self._db.execute("SELECT wrl_id FROM qso WHERE wrl_id != ''")}
            for r in self._db.execute("SELECT id, call, band, ts, wrl_id FROM qso"):
                have.setdefault((r["call"], r["band"]), []).append([r["id"], _secs(r["ts"]), r["wrl_id"]])
        for c in rows:
            if c["id"] in known or not c.get("call"):
                continue
            call, band, ts = c["call"].upper(), f"{c['band']:g}m" if c.get("band") else "", c["timestamp"][:19] + "Z"
            same = next((x for x in have.get((call, band), []) if not x[2] and abs(x[1] - _secs(ts)) <= 900), None)
            refs = lambda k: ",".join(a["ref"] for a in c.get(k) or [] if a.get("ref"))   # noqa: E731
            if same:
                same[2] = c["id"]
                self.mark(same[0], "sent", "", c["id"])
                continue
            i = self.add(call=call, ts=ts, freq=c.get("freq") or 0, band=band, mode=c.get("mode") or "", rst_sent=c.get("rstSent") or "", rst_rcvd=c.get("rstRcvd") or "",
                         grid=(c.get("gridsquare") or "").upper(), power=c.get("txPwr") or "", comment=c.get("notes") or "", state=c.get("state") or "", name=c.get("name") or "",
                         park=refs("theirActivities"), my_park=refs("myActivities"))
            self.mark(i, "sent", "", c["id"])
            have.setdefault((call, band), []).append([i, _secs(ts), c["id"]])
            added += 1
        return added

    def retry_failed(self):
        with self._lock, self._db:
            self._db.execute("UPDATE qso SET wrl=CASE WHEN wrl_id != '' THEN 'edited' ELSE 'pending' END WHERE wrl='failed'")

    def worked(self):
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT DISTINCT call || '|' || band FROM qso")}

    def adif(self, mycall, mygrid):
        def f(k, v):
            v = str(v)
            return f"<{k}:{len(v.encode())}>{v} " if v else ""
        out = "Grayline log\n<ADIF_VER:5>3.1.4 <PROGRAMID:8>Grayline <EOH>\n"
        for q in reversed(self.recent(1_000_000)):
            t = q["ts"]
            out += (f("CALL", q["call"]) + f("QSO_DATE", t[:10].replace("-", "")) + f("TIME_ON", t[11:19].replace(":", ""))
                    + f("BAND", q["band"]) + f("FREQ", f"{q['freq']:.6f}") + (f("MODE", "MFSK") + f("SUBMODE", "FT4") if q["mode"] == "FT4" else
                       f("MODE", "PSK") + f("SUBMODE", q["mode"]) if q["mode"].startswith("PSK") else
                       f("MODE", q["mode"].split()[0].upper()))
                    + f("RST_SENT", q["rst_sent"]) + f("RST_RCVD", q["rst_rcvd"]) + f("GRIDSQUARE", q["grid"])
                    + f("STATE", q["state"]) + f("NAME", q["name"]) + f("TX_PWR", q["power"]) + f("STATION_CALLSIGN", mycall) + f("MY_GRIDSQUARE", mygrid)
                    + (f("SIG", "POTA") + f("SIG_INFO", q["park"]) if q["park"] else "")
                    + (f("MY_SIG", "POTA") + f("MY_SIG_INFO", q["my_park"]) if q["my_park"] else "")
                    + f("CONTEST_ID", q["contest"]) + f("STX_STRING", q["exch_sent"]) + f("SRX_STRING", q["exch_rcvd"]) + f("COMMENT", q["comment"]) + "<EOR>\n")
        return out
