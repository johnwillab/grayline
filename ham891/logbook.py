"""Local contact log (SQLite) with ADIF export. Nothing is lost if WRL is unreachable."""
import calendar
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone

from .online import FIELDS, exchange, from_wrl, kind_of, wrl_contact

COLS = ("ts", "call", "freq", "band", "mode", "rst_sent", "rst_rcvd", "grid", "power", "comment", "park", "state", "name", "my_park", "contest", "exch_sent", "exch_rcvd", "filled", "wrl_id",
        "my_call", "my_grid", "changed")
# wrl: pending (to be sent), sent, edited (on WRL, with changes to send), failed (refused), imported (from a file, so only sent when asked)
MODES = {"USB": "SSB", "LSB": "SSB", "CW-R": "CW", "CWR": "CW", "RTTY-L": "RTTY", "RTTY-U": "RTTY", "FM-N": "FM", "AM-N": "AM"}      # what radios call them
PARENT = {"USB": "SSB", "LSB": "SSB", "FT4": "MFSK", "JS8": "MFSK", "FST4": "MFSK", "PSK31": "PSK", "PSK63": "PSK", "PSK125": "PSK"}


def _secs(ts):
    return calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))


def mode_name(m):
    """The mode as a log should have it. A radio in its data mode can't say which one it was, so that is asked."""
    m = " ".join(m.split())
    if not m or m.upper().startswith(("DATA", "PKT")):
        raise ValueError("Which mode was it? Write SSB, CW, FM, FT8 or another.")
    return MODES.get(m.upper(), m if " " in m else m.upper())


def alike(a, b):
    """Whether two modes could be the same contact, by WRL's rule: SSB matches USB and LSB, and FT4 matches MFSK but not JS8."""
    a, b = a.upper(), b.upper()
    p, q = PARENT.get(a, a), PARENT.get(b, b)
    return a == b or p == q and (p == "SSB" or p in (a, b))


def _same(x, y):
    """Two values that mean the same: None and "", or 25 and "25"."""
    return x == y or str("" if x is None else x) == str("" if y is None else y)


class Logbook:
    def __init__(self, path):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock, self._tally = threading.Lock(), (-1, {})
        with self._lock, self._db:
            self._db.execute("""CREATE TABLE IF NOT EXISTS qso(id INTEGER PRIMARY KEY, ts TEXT, call TEXT,
                freq REAL, band TEXT, mode TEXT, rst_sent TEXT, rst_rcvd TEXT, grid TEXT, power INTEGER,
                comment TEXT, park TEXT, wrl TEXT DEFAULT 'pending', wrl_note TEXT DEFAULT '')""")
            have = {r[1] for r in self._db.execute("PRAGMA table_info(qso)")}
            for c in COLS:                                     # columns added since the first version
                if c not in have:
                    self._db.execute(f"ALTER TABLE qso ADD COLUMN {c} TEXT DEFAULT ''")
            if "changed" not in have:                          # changes from before this was kept: all of the contact goes
                self._db.execute("UPDATE qso SET changed='*' WHERE wrl IN ('edited', 'failed') AND wrl_id != ''")
                self._db.execute("UPDATE qso SET band='70cm' WHERE band='0.7m'")
            # Per WRL contact: how it was at the last look, and whether it was deleted here ('here', or 'both' while it still has to go from WRL)
            self._db.execute("CREATE TABLE IF NOT EXISTS wrl(id TEXT PRIMARY KEY, seen TEXT DEFAULT '', gone TEXT DEFAULT '')")
            self._db.execute("CREATE INDEX IF NOT EXISTS qso_wrl ON qso(wrl_id)")

    def _insert(self, q, wrl="pending"):
        cols = [c for c in COLS if c in q]
        return self._db.execute(f"INSERT INTO qso({','.join(cols)}, wrl) VALUES({','.join('?' * len(cols))}, ?)", [*(q[c] for c in cols), wrl]).lastrowid

    def _set(self, i, q):
        self._db.execute(f"UPDATE qso SET {','.join(k + '=?' for k in q)} WHERE id=?", (*q.values(), i))

    def _row(self, i, by="id"):
        r = self._db.execute(f"SELECT * FROM qso WHERE {by}=?", (i,)).fetchone()
        return dict(r) if r else None

    def add(self, **q):
        q["call"] = q["call"].strip().upper()
        if not q["call"]:
            raise ValueError("A contact needs a callsign.")
        q.setdefault("ts", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        with self._lock, self._db:
            return self._insert({**dict.fromkeys(COLS, ""), **q})

    def unfilled(self):
        """The newest contact whose name or state hasn't been looked up. 'wrl' means it was logged on WRL, not here."""
        with self._lock:
            r = self._db.execute("SELECT * FROM qso WHERE filled IN ('', 'wrl') AND (state='' OR name='') ORDER BY id DESC LIMIT 1").fetchone()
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

    @property
    def rev(self):
        """A number that changes whenever the log does, so a page knows when to read it again."""
        return self._db.total_changes

    def _match(self, text, band, mode, wrl):
        """Each word may be part of a call, name, park, note or grid, or a state, a band, a mode or a date like 2026-12."""
        q, a = " FROM qso WHERE 1=1", []
        for w in text.split():
            q += (" AND (call LIKE ? OR name LIKE ? OR park LIKE ? OR my_park LIKE ? OR comment LIKE ? OR grid LIKE ? OR contest LIKE ? OR upper(mode) LIKE ?"
                  " OR state=? OR band=?" + (" OR ts LIKE ?" if "-" in w else "") + ")")
            a += [*[f"%{w}%"] * 7, f"{w.upper()}%", w.upper(), w.lower(), *([f"{w}%"] if "-" in w else [])]
        for col, v in (("band", band), ("mode", mode), ("wrl", wrl)):
            if v:
                q += f" AND {col}=?"
                a.append(v)
        return q, a

    def search(self, text="", band="", mode="", n=500, wrl="", skip=0):
        """Newest first."""
        q, a = self._match(text, band, mode, wrl)
        with self._lock:
            return [dict(r) for r in self._db.execute("SELECT *" + q + " ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?", (*a, n, skip))]

    def count(self, text="", band="", mode="", wrl=""):
        q, a = self._match(text, band, mode, wrl)
        with self._lock:
            return self._db.execute("SELECT count(*)" + q, a).fetchone()[0]

    def activation(self, park, day):
        """How many contacts made from a park on one UTC day count there. A station counts again on another band or in another mode."""
        with self._lock:
            return self._db.execute("SELECT count(*) FROM (SELECT DISTINCT call, band, mode FROM qso WHERE ts LIKE ? AND ',' || my_park || ',' LIKE ?)", (day + "%", f"%,{park},%")).fetchone()[0]

    def edit(self, i, quiet=False, **q):
        """Save an edit. WRL is told only what really changed, so a correction made there isn't put back. quiet keeps it to this computer."""
        q = {k: v for k, v in q.items() if k in COLS}
        if "call" in q:
            q["call"] = q["call"].strip().upper()
            if not q["call"]:
                raise ValueError("A contact needs a callsign.")
        with self._lock, self._db:
            old = self._row(i)
            if not old:
                raise ValueError("That contact isn't in the log any more.")
            new = [k for k in q if k in FIELDS and not _same(old[k], q[k])]
            if "call" in new:
                q["filled"] = ""                              # someone else, so their name and state are looked up
            if new and not quiet and old["wrl"] in ("sent", "edited", "failed"):
                q.update(changed=self._more(old["changed"], new), wrl="edited" if old["wrl_id"] else "pending", wrl_note="" if old["wrl"] == "failed" else old["wrl_note"])
            if q:
                self._set(i, q)

    @staticmethod
    def _more(had, new):
        return ",".join(dict.fromkeys([c for c in (had or "").split(",") if c] + list(new)))

    def delete(self, i, there=False):
        """One that is on WRL is remembered, so reading that logbook doesn't bring it back. there=True also takes it off WRL, when that can be reached."""
        with self._lock, self._db:
            r = self._row(i)
            if r and r["wrl_id"] and not self._db.execute("SELECT 1 FROM qso WHERE wrl_id=? AND id!=?", (r["wrl_id"], i)).fetchone():      # not while its twin is here
                self._gone(r["wrl_id"], "both" if there else "here")
            self._db.execute("DELETE FROM qso WHERE id=?", (i,))

    def _gone(self, wid, where):
        self._db.execute("INSERT INTO wrl(id, gone) VALUES(?, ?) ON CONFLICT(id) DO UPDATE SET gone=excluded.gone, seen=''", (wid, where))

    def doomed(self):
        """Contacts deleted here that still have to go from WRL."""
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT id FROM wrl WHERE gone='both' LIMIT 25")]

    def gone(self, wid):
        with self._lock, self._db:
            self._gone(wid, "here")

    # -- other programs' files
    def import_adif(self, text):
        """Add contacts from another program's ADIF file. Ones already here are skipped. They go to WRL only when asked."""
        body, rows, skipped, have = re.split(r"<eoh>", text, maxsplit=1, flags=re.I)[-1], [], 0, {}
        for r in self.search(n=1_000_000):
            have.setdefault((r["call"], r["band"]), []).append((_secs(r["ts"]), r["mode"]))
        for rec in re.split(r"<eor>", body, flags=re.I):
            q = _from_adif(rec)
            if not q:
                skipped += bool(rec.strip())
                continue
            at, near = _secs(q["ts"]), have.setdefault((q["call"], q["band"]), [])
            if any(abs(at - t) <= 900 and alike(q["mode"], m) for t, m in near):
                skipped += 1
                continue
            near.append((at, q["mode"]))
            rows.append(q)
        with self._lock, self._db:
            for q in rows:
                self._insert({**dict.fromkeys(COLS, ""), **q}, "imported")
        return len(rows), skipped

    def adif(self, mycall, mygrid, park="", day=""):
        """The whole log, or one activation the way Parks on the Air wants it: one park, one UTC day, and a contact with someone in two parks given once for each."""
        def f(k, v):
            v = str(v)
            return f"<{k}:{len(v.encode())}>{v} " if v else ""

        def place(q, my, ref):
            kind = kind_of(ref.split(",")[0])
            return f(my + "SIG", kind) + f(my + "SIG_INFO", ref) + (f(my + "POTA_REF", ref) if kind == "POTA" else "")
        out, rows = ["Grayline log\n<ADIF_VER:5>3.1.4 <PROGRAMID:8>Grayline <EOH>\n"], self.recent(1_000_000)[::-1]
        if park:
            rows = [{**q, "my_park": park, "park": r} for q in rows if q["ts"][:10] == day and park in q["my_park"].split(",")
                    for r in [r for r in q["park"].split(",") if kind_of(r) == "POTA"] or [""]]
        for q in rows:
            t, m = q["ts"], q["mode"].upper()
            main = PARENT.get(m, m.split()[0].replace("CONTESTIA", "CONTESTI") if m else "")
            out.append(f("CALL", q["call"]) + f("QSO_DATE", t[:10].replace("-", "")) + f("TIME_ON", t[11:19].replace(":", ""))
                       + f("BAND", q["band"]) + (f("FREQ", f"{q['freq']:.6f}") if q["freq"] else "") + f("MODE", main) + (f("SUBMODE", m) if m != main and main != "CONTESTI" else "")
                       + f("RST_SENT", q["rst_sent"]) + f("RST_RCVD", q["rst_rcvd"]) + f("GRIDSQUARE", q["grid"])
                       + f("STATE", q["state"]) + f("NAME", q["name"]) + f("TX_PWR", q["power"]) + f("STATION_CALLSIGN", q["my_call"] or mycall) + f("MY_GRIDSQUARE", q["my_grid"] or mygrid)
                       + (place(q, "", q["park"]) if q["park"] else "") + (place(q, "MY_", q["my_park"]) if q["my_park"] else "")
                       + f("CONTEST_ID", q["contest"]) + f("STX_STRING", q["exch_sent"]) + f("SRX_STRING", q["exch_rcvd"]) + f("COMMENT", q["comment"]) + "<EOR>\n")
        return "".join(out)

    # -- World Radio League
    def pending(self):
        with self._lock:
            return [dict(r) for r in self._db.execute("SELECT * FROM qso WHERE wrl IN ('pending', 'edited') ORDER BY id LIMIT 25")]

    def tally(self):
        """How many contacts are in each state, for the page. Counted again only after something was written."""
        with self._lock:
            if self._tally[0] != self._db.total_changes:
                self._tally = self._db.total_changes, {**dict(self._db.execute("SELECT wrl, count(*) FROM qso GROUP BY wrl").fetchall()), "lacking": len(self._lacking())}
            return self._tally[1]

    def _lacking(self):
        """Contacts whose copy on WRL is missing something known here, like a name found after it was sent, and what that is."""
        out, keys = [], ("name", "state", "grid", "park", "my_park")
        some = " OR ".join(f"qso.{k} != '' AND instr(seen, '\"{k}\": \"\"')" for k in keys)          # a quick look first: it was stored by json.dumps
        for r in self._db.execute(f"SELECT qso.*, seen FROM qso JOIN wrl ON wrl.id = qso.wrl_id WHERE qso.wrl = 'sent' AND ({some})"):
            there, full = json.loads(r["seen"]), wrl_contact(dict(r))
            more = [k for k in keys if not there.get(k) and full.get(FIELDS[k]) and not (r["wrl_note"] and "park" in k)]     # a park it doesn't know is in the notes
            if more:
                out.append((r["id"], more))
        return out

    def fill_there(self):
        """Send WRL what its copies are missing. What is already written there stays."""
        with self._lock, self._db:
            todo = self._lacking()
            for i, more in todo:
                self._set(i, {"wrl": "edited", "changed": ",".join(more)})
            return len(todo)

    def mark(self, i, state, note="", wrl_id=None):
        with self._lock, self._db:
            self._db.execute("UPDATE qso SET wrl=?, wrl_note=?, wrl_id=coalesce(?, wrl_id) WHERE id=?", (state, note[:200], wrl_id, i))

    def taken(self, q, answer):
        """WRL has the contact as it was in q. Whatever was changed here while it was on its way still has to go."""
        with self._lock, self._db:
            now, wid = self._row(q["id"]), answer.get("id") or q["wrl_id"]
            if not now:                                       # deleted here meanwhile. The delete button knew nothing of a contact that was only now stored
                if not q["wrl_id"]:
                    self._gone(wid, "both")
                return
            late = [k for k in FIELDS if not _same(now[k], q[k])]
            self._set(q["id"], {"wrl": "edited" if late else "sent", "wrl_note": answer.get("told", "")[:200], "wrl_id": wid, "changed": ",".join(late)})
            if answer.get("timestamp"):
                self._saw(wid, from_wrl(answer))

    def refused(self, q, why, lost=False):
        """WRL won't take it, so it waits for the operator, unless it was already changed here meanwhile. lost: it isn't on WRL any more."""
        with self._lock, self._db:
            now, wid = self._row(q["id"]), "" if lost else q["wrl_id"]
            if now:
                late = [k for k in FIELDS if not _same(now[k], q[k])]
                self._set(q["id"], {"wrl": ("edited" if wid else "pending") if late else "failed", "wrl_note": "" if late else why[:200], "wrl_id": wid,
                                    "changed": self._more(q["changed"], late) if wid else ""})

    def link(self, i, c):
        """The same contact is on WRL already, logged from somewhere else. Each side keeps what it has and gets what it lacks."""
        with self._lock, self._db:
            mine = self._row(i)
            if mine:
                self._link(mine, c["id"], from_wrl(c))

    def _link(self, mine, wid, there):
        extra = ("grid", "name", "state", "park", "my_park", "comment", "power", "rst_sent", "rst_rcvd")
        more = [k for k in extra if mine[k] and not there[k]] if mine["wrl"] != "imported" else []
        self._set(mine["id"], {**{k: there[k] for k in (*extra, "my_call", "my_grid") if there[k] and not mine[k]}, "wrl": "edited" if more else "sent", "wrl_note": "", "wrl_id": wid, "changed": ",".join(more)})
        self._saw(wid, there)

    def _saw(self, wid, there):
        self._db.execute("INSERT INTO wrl(id, seen) VALUES(?, ?) ON CONFLICT(id) DO UPDATE SET seen=excluded.seen", (wid, json.dumps(there)))

    def merge_wrl(self, rows):
        """Contacts read back from World Radio League. The same station, band and mode within 15 minutes is the same contact.
        Returns how many were added, and the calls of those corrected there since the last look."""
        added, fixed = 0, []
        with self._lock, self._db:
            for c in rows:
                if not c.get("call") or not c.get("timestamp"):
                    continue
                there, w = from_wrl(c), self._db.execute("SELECT * FROM wrl WHERE id=?", (c["id"],)).fetchone()
                if w and w["gone"]:
                    continue
                mine = self._row(c["id"], "wrl_id")
                if mine:
                    if w and w["seen"] and self._corrected(mine, json.loads(w["seen"]), there):
                        fixed.append(there["call"])
                    if there["my_call"] and not mine["my_call"]:      # logged before this was kept here
                        self._set(mine["id"], {"my_call": there["my_call"], "my_grid": there["my_grid"]})
                    self._saw(c["id"], there)
                    continue
                same = next((r for r in self._db.execute("SELECT * FROM qso WHERE wrl_id='' AND call=? AND band=?", (there["call"], there["band"])).fetchall()
                             if alike(r["mode"], there["mode"]) and abs(_secs(r["ts"]) - _secs(there["ts"])) <= 900), None)
                if same:
                    self._link(same, c["id"], there)
                else:
                    self._insert({**dict.fromkeys(COLS, ""), **there, "filled": "wrl", "wrl_id": c["id"]}, "sent")
                    self._saw(c["id"], there)
                    added += 1
        return added, fixed

    def _corrected(self, mine, seen, there):
        """Take over what was changed there. A blank there never erases what is here, and a change waiting here wins."""
        if "comment" in there and exchange(mine):
            there = {**there, "comment": there["comment"].removesuffix(exchange(mine)).rstrip("; ")}
            seen = {**seen, "comment": seen.get("comment", "").removesuffix(exchange(mine)).rstrip("; ")}
        busy = (mine["changed"] or "").split(",")
        new = {k: v for k, v in there.items() if v and v != seen.get(k) and k not in busy and "*" not in busy and not _same(mine[k], v)}
        if new:
            self._set(mine["id"], new)
        return bool(new)

    def retry_failed(self):
        with self._lock, self._db:
            self._db.execute("UPDATE qso SET wrl=CASE WHEN wrl_id != '' THEN 'edited' ELSE 'pending' END, wrl_note='' WHERE wrl='failed'")

    def send_imported(self):
        """Contacts that came from a file, now wanted on WRL too. It skips the ones it already has."""
        with self._lock, self._db:
            return self._db.execute("UPDATE qso SET wrl='pending', filled=1 WHERE wrl='imported'").rowcount

    def one(self, i):
        with self._lock:
            return self._row(i)

    def worked(self):
        with self._lock:
            return {r[0] for r in self._db.execute("SELECT DISTINCT call || '|' || band FROM qso")}


def _from_adif(rec):
    """One contact from an ADIF record, or None if it has no callsign or no real date."""
    from .spots import band_name
    f, pos, tag = {}, 0, re.compile(r"<(\w+):(\d+)(?::\w+)?>")
    while m := tag.search(rec, pos):
        n, at = int(m[2]), m.end()
        v = rec[at:at + n]
        if not v.isascii() and rec[at + n:].lstrip()[:1] not in ("", "<"):      # some programs count bytes, not characters
            v = rec[at:].encode()[:n].decode(errors="ignore")
        f[m[1].upper()], pos = v.strip(), at + len(v)
    d, t = f.get("QSO_DATE", ""), (f.get("TIME_ON", "") + "000000")[:6]
    ts = f"{d[:4]}-{d[4:6]}-{d[6:]}T{t[:2]}:{t[2:4]}:{t[4:]}Z"
    try:
        mhz = float(f.get("FREQ") or 0)
        _secs(ts)
    except ValueError:
        return None
    if not f.get("CALL"):
        return None

    def place(my):
        kinds = [f.get(f"{my}{k}") for k in ("POTA_REF", "WWFF_REF", "SOTA_REF", "IOTA")]
        return next((x.upper().replace(" ", "") for x in [f.get(my + "SIG_INFO") if f.get(my + "SIG", "").upper() in ("POTA", "WWFF", "SOTA", "IOTA") else "", *kinds] if x), "")
    return {"call": f["CALL"].upper(), "ts": ts, "freq": mhz, "band": f.get("BAND", "").lower() or band_name(mhz * 1000), "mode": MODES.get(f.get("SUBMODE") or f.get("MODE", ""), f.get("SUBMODE") or f.get("MODE", "")),
            "rst_sent": f.get("RST_SENT", ""), "rst_rcvd": f.get("RST_RCVD", ""), "grid": f.get("GRIDSQUARE", "").upper(), "power": f.get("TX_PWR", ""),
            "comment": "; ".join(dict.fromkeys(x for x in (f.get("COMMENT"), f.get("NOTES")) if x)), "name": f.get("NAME", ""), "state": f.get("STATE", "").upper(),
            "park": place(""), "my_park": place("MY_"), "contest": f.get("CONTEST_ID", ""), "exch_sent": f.get("STX_STRING") or f.get("STX", ""), "exch_rcvd": f.get("SRX_STRING") or f.get("SRX", ""),
            "my_call": f.get("STATION_CALLSIGN", "").upper(), "my_grid": f.get("MY_GRIDSQUARE", "")}
