"""Nets, regulars and deployments. Everything is saved the moment it happens, so a crash or dead battery loses nothing."""
import csv
import io
import json
import re
import sqlite3
import threading
import time

from . import jobs, script

PRECEDENCE = {"E": "Emergency", "P": "Priority", "W": "Welfare", "R": "Routine"}
STAGES = ["Request", "Planning", "Call-out", "Staging", "Operations", "Shift change", "Demobilization", "After action"]
CALL = re.compile(r"[A-Z0-9]{1,3}\d[A-Z]{1,4}(/[A-Z0-9]+)?")
TABLES = """
CREATE TABLE IF NOT EXISTS people(call TEXT PRIMARY KEY, name TEXT DEFAULT '', town TEXT DEFAULT '', notes TEXT DEFAULT '', regular INTEGER DEFAULT 0, nets INTEGER DEFAULT 0, last REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS net(id INTEGER PRIMARY KEY, name TEXT, freq TEXT, ncs TEXT, backup TEXT DEFAULT '', kind TEXT DEFAULT 'Directed', dep INTEGER DEFAULT 0, opened REAL, closed REAL DEFAULT 0, called REAL DEFAULT 0, ident REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS checkin(id INTEGER PRIMARY KEY, net INTEGER, call TEXT, name TEXT DEFAULT '', place TEXT DEFAULT '', tactical TEXT DEFAULT '', traffic TEXT DEFAULT '', notes TEXT DEFAULT '', status TEXT DEFAULT 'In', t_in REAL, t_out REAL DEFAULT 0, turn INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS message(id INTEGER PRIMARY KEY, net INTEGER DEFAULT 0, dep INTEGER DEFAULT 0, t REAL, frm TEXT, too TEXT, prec TEXT DEFAULT 'R', text TEXT, done REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS dep(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, agency TEXT DEFAULT '', place TEXT DEFAULT '', mycall TEXT DEFAULT '', tactical TEXT DEFAULT '', stage INTEGER DEFAULT 0, opened REAL, closed REAL DEFAULT 0, forms TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS tick(dep INTEGER, key TEXT, t REAL, PRIMARY KEY(dep, key));
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, dep INTEGER, t REAL, text TEXT);
CREATE TABLE IF NOT EXISTS post(id INTEGER PRIMARY KEY, dep INTEGER, call TEXT, name TEXT DEFAULT '', tactical TEXT DEFAULT '', place TEXT DEFAULT '', boss TEXT DEFAULT '', every INTEGER DEFAULT 60, seen REAL, status TEXT DEFAULT 'On post', t_in REAL, t_out REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS aprs(id INTEGER PRIMARY KEY, t REAL, frm TEXT, too TEXT, text TEXT, num TEXT DEFAULT '', state TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS script(id INTEGER PRIMARY KEY, name TEXT, steps TEXT, t REAL);
CREATE TABLE IF NOT EXISTS trash(id INTEGER PRIMARY KEY, t REAL, name TEXT, rows TEXT);
"""
ADDED = (("net", "script", "TEXT DEFAULT ''"), ("net", "step", "INTEGER DEFAULT 0"), ("dep", "role", "TEXT DEFAULT 'lead'"), ("dep", "job", "TEXT DEFAULT ''"), ("post", "job", "TEXT DEFAULT ''"))
# what can be corrected afterwards, and how each value is checked: t time, 0 time or empty, c callsign, s text, l long text
FIELDS = {"net": {"name": "s", "freq": "s", "ncs": "c", "backup": "c", "kind": "s", "opened": "t", "closed": "t"},
          "checkin": {"call": "c", "name": "s", "place": "s", "tactical": "s", "traffic": "p", "notes": "l", "t_in": "t", "t_out": "0"},
          "message": {"t": "t", "frm": "c", "too": "c", "prec": "p", "text": "l"},
          "dep": {"name": "s", "kind": "s", "agency": "s", "place": "s", "tactical": "s", "role": "r", "job": "j", "opened": "t", "closed": "t"},
          "activity": {"t": "t", "text": "l"},
          "post": {"call": "c", "name": "s", "tactical": "s", "place": "s", "boss": "s", "job": "j", "t_in": "t", "t_out": "0"},
          "aprs": {}, "script": {}}
CHILDREN = {"net": (("checkin", "net"), ("message", "net")), "dep": (("activity", "dep"), ("post", "dep"), ("tick", "dep"), ("message", "dep"))}


def _s(v, n=80):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


class Desk:
    def __init__(self, path, now=time.time):
        self.now, self._lock = now, threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(TABLES)
            for t, c, kind in ADDED:                    # records made by an earlier version keep working
                if c not in {r["name"] for r in self._db.execute(f"PRAGMA table_info({t})")}:
                    self._db.execute(f"ALTER TABLE {t} ADD COLUMN {c} {kind}")

    def q(self, sql, *a):
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, a)]

    def run(self, sql, *a):
        with self._lock, self._db:
            return self._db.execute(sql, a).lastrowid

    def one(self, table, i):
        r = self.q(f"SELECT * FROM {table} WHERE id=?", int(i))
        if not r:
            raise ValueError("That was already removed.")
        return r[0]

    def _set(self, table, i, allowed, v):
        self.one(table, i)
        for k in allowed:
            if k in v:
                self.run(f"UPDATE {table} SET {k}=? WHERE id=?", v[k] if isinstance(v[k], (int, float)) else _s(v[k], 300), int(i))

    # ---- correcting, adding and removing records, open or finished
    def _clean(self, table, v, new=False):
        out = {}
        for k, how in FIELDS[table].items():
            if k not in v:
                continue
            x = v[k]
            if how in "t0":
                x = float(x or 0)
                if x and not 946684800 < x < self.now() + 366 * 86400 or not x and how == "t":
                    raise ValueError("That date or time isn't right.")
            elif how == "p":
                x = _s(x, 1).upper()
                if x and x not in PRECEDENCE or not x and table == "message":
                    raise ValueError("Traffic is E, P, W or R.")
            elif how == "r": x = "member" if x == "member" else "lead"
            elif how == "j": x = x if x in jobs.JOBS else ""
            else: x = _s(x, 1000 if how == "l" else 120)
            if how == "c": x = x.upper()
            if not x and (table, k) in (("net", "name"), ("dep", "name"), ("checkin", "call"), ("post", "call"), ("message", "text"), ("activity", "text")):
                raise ValueError("That can't be left blank.")
            out[k] = x
        a, b = ("opened", "closed") if table in ("net", "dep") else ("t_in", "t_out")
        if out.get(b) and out.get(a) and out[b] < out[a]:
            raise ValueError("The end is before the start.")
        return out

    def edit(self, table, i, v):
        if table not in FIELDS or table in ("aprs", "script"):
            raise ValueError("That can't be edited.")
        old = self.one(table, i)
        c = self._clean(table, v)
        if table in ("net", "dep") and not old["closed"]:
            c.pop("closed", None)                       # closing has its own button
        a, b = ("opened", "closed") if table in ("net", "dep") else ("t_in", "t_out")
        if (c.get(b, old.get(b)) or 9e12) < (c.get(a, old.get(a)) or 0):
            raise ValueError("The end is before the start.")
        with self._lock:
            for k, x in c.items():
                self.run(f"UPDATE {table} SET {k}=? WHERE id=?", x, int(i))

    def add(self, table, parent, v):
        """A line added to a past net or deployment."""
        where = {"checkin": "net", "message": "net", "activity": "dep", "post": "dep"}
        if table not in where:
            raise ValueError("That can't be added.")
        up = v.get("under") if table == "message" and v.get("under") in ("net", "dep") else where[table]
        n = self.one(up, parent)
        blank = {"checkin": {"call": "", "t_in": n["opened"], "t_out": n["closed"]}, "message": {"t": n["opened"], "prec": "R", "text": ""}, "activity": {"t": n["opened"], "text": ""}, "post": {"call": "", "t_in": n["opened"], "t_out": n["closed"]}}[table]
        c = {**self._clean(table, {**blank, **v}), up: int(parent)}
        if table == "message" and up == "net": c["dep"] = n["dep"]
        if table == "checkin":
            c["turn"] = self.q("SELECT COALESCE(MAX(turn),0)+1 AS t FROM checkin WHERE net=?", int(parent))[0]["t"]
            if CALL.fullmatch(c["call"]): self.person(c["call"])
        if table == "post": c["seen"], c["status"] = c["t_out"] or c["t_in"], "Released" if c["t_out"] else "On post"
        return self.run(f"INSERT INTO {table}({','.join(c)}) VALUES({','.join('?' * len(c))})", *c.values())

    def remove(self, table, i):
        """Moves it, with everything under it, to the trash. Returns what undo needs."""
        if table not in FIELDS:
            raise ValueError("That can't be deleted.")
        r = self.one(table, i)
        if table in ("net", "dep") and not r["closed"]:
            raise ValueError("Close it first.")
        with self._lock:
            keep = [[table, r]]
            for t, k in CHILDREN.get(table, ()):
                other = " AND net=0" if t == "message" and table == "dep" else ""    # a net's messages stay with the net
                keep += [[t, x] for x in self.q(f"SELECT * FROM {t} WHERE {k}=?{other}", int(i))]
                self.run(f"DELETE FROM {t} WHERE {k}=?{other}", int(i))
            self.run(f"DELETE FROM {table} WHERE id=?", int(i))
            return self.run("INSERT INTO trash(t,name,rows) VALUES(?,?,?)", self.now(), _s(r.get("name") or r.get("call") or r.get("text"), 60), json.dumps(keep))

    def restore(self, i):
        r = self.one("trash", i)
        with self._lock:
            for t, x in json.loads(r["rows"]):
                self.run(f"INSERT OR REPLACE INTO {t}({','.join(x)}) VALUES({','.join('?' * len(x))})", *x.values())
            self.run("DELETE FROM trash WHERE id=?", int(i))

    def trash(self):
        return self.q("SELECT id,t,name FROM trash ORDER BY id DESC LIMIT 30")

    def reopen(self, table, i):
        if table not in ("net", "dep"):
            raise ValueError("That can't be reopened.")
        r = self.one(table, i)
        if self.net_now() if table == "net" else self.dep_now():
            raise ValueError("Close the net that's open first." if table == "net" else "Finish the deployment that's open first.")
        self.run(f"UPDATE {table} SET closed=0 WHERE id=?", int(i))
        if table == "net":
            self.run("UPDATE checkin SET t_out=0, status='In' WHERE net=? AND t_out=?", int(i), r["closed"])

    # ---- scripts
    def scripts(self):
        return [{**r, "steps": json.loads(r["steps"])} for r in self.q("SELECT * FROM script ORDER BY name")]

    def script_save(self, name, steps, i=0):
        name = _s(name, 60)
        S = [script.step(_s(x.get("head"), 60), str(x.get("text", "")).strip()[:3000], x.get("do") if x.get("do") in ("open", "backup", "checkins", "traffic", "close") else "") for x in steps[:80] if str(x.get("text", "")).strip()]
        if not name or not S:
            raise ValueError("Give the script a name and at least one part.")
        if i:
            self.one("script", i)
            self.run("UPDATE script SET name=?, steps=?, t=? WHERE id=?", name, json.dumps(S), self.now(), int(i))
            return int(i)
        return self.run("INSERT INTO script(name,steps,t) VALUES(?,?,?)", name, json.dumps(S), self.now())

    def net_script(self, steps):
        self.run("UPDATE net SET script=?, step=0 WHERE id=?", json.dumps(steps), self._open()["id"])

    def net_step(self, n):
        """Moves through the script, and keeps the clocks right as it does."""
        o = self._open()
        S = json.loads(o["script"]) if o["script"] else script.GENERIC
        n = max(0, min(len(S) - 1, int(n)))
        self.run("UPDATE net SET step=? WHERE id=?", n, o["id"])

    def net_said(self):
        """The operator read this part on the air: note the time, then go on."""
        o = self._open()
        S = json.loads(o["script"]) if o["script"] else script.GENERIC
        x = S[min(o["step"], len(S) - 1)]
        if "{ncs}" in x["text"]: self.mark("ident")
        if x["do"] == "checkins": self.mark("called")
        self.net_step(o["step"] + 1)

    # ---- people
    def people(self):
        return self.q("SELECT call,name,town,notes,regular,last,(SELECT COUNT(DISTINCT net) FROM checkin WHERE call=people.call) AS nets FROM people ORDER BY regular DESC, nets DESC, call")

    def person(self, call, **v):
        call = _s(call, 12).upper()
        if not call:
            raise ValueError("Write a callsign first.")
        self.run("INSERT OR IGNORE INTO people(call) VALUES(?)", call)
        for k in ("name", "town", "notes", "regular"):
            if k in v:
                self.run(f"UPDATE people SET {k}=? WHERE call=?", int(bool(v[k])) if k == "regular" else _s(v[k], 200), call)

    def fill(self, call, name, town):
        """What a lookup found. Never replaces something typed by hand."""
        self.run("UPDATE people SET name=? WHERE call=? AND name=''", _s(name), call)
        self.run("UPDATE people SET town=? WHERE call=? AND town=''", _s(town), call)
        self.run("UPDATE checkin SET name=? WHERE call=? AND name='' AND net IN (SELECT id FROM net WHERE closed=0)", _s(name), call)

    def forget(self, call):
        self.run("DELETE FROM people WHERE call=?", _s(call).upper())

    def import_people(self, text):
        """A list with calls first, commas or tabs between: call, name, town, notes."""
        n = 0
        for row in csv.reader(io.StringIO(text.replace("\t", ",").lstrip("\ufeff"))):
            r = [_s(x) for x in row] + ["", "", "", ""]
            if CALL.fullmatch(r[0].upper()):
                self.person(r[0], regular=1, **{k: v for k, v in zip(("name", "town", "notes"), r[1:4]) if v})
                n += 1
        if not n:
            raise ValueError("No callsigns were found. Put one on each line, like W1AW, Hiram, Newington.")
        return n

    def match(self, text):
        """Who that could be from any part of a call or a name; calls that end with it come first."""
        t = _s(text).upper()
        if not t:
            return []
        L = [p for p in self.people() if t in p["call"] or t in p["name"].upper()]
        return sorted(L, key=lambda p: (not p["call"].endswith(t), not p["call"].startswith(t), -p["regular"], -p["nets"], p["call"]))[:8]

    # ---- nets
    def open_net(self, name, freq="", ncs="", backup="", kind="Directed", dep=0, steps=None):
        if self.net_now():
            raise ValueError("Close the net that's open first.")
        name, t = _s(name) or "Net", self.now()
        i = self.run("INSERT INTO net(name,freq,ncs,backup,kind,dep,opened,called,ident,script) VALUES(?,?,?,?,?,?,?,?,?,?)", name, _s(freq), _s(ncs, 12).upper(), _s(backup, 12).upper(), _s(kind), int(dep or 0), t, t, t, json.dumps(steps) if steps else "")
        self.activity(dep, f"Opened the {name}" + (f" on {freq}." if freq else "."))
        return i

    def net_now(self):
        r = self.q("SELECT * FROM net WHERE closed=0 ORDER BY id DESC LIMIT 1")
        return r[0] if r else None

    def _open(self):
        n = self.net_now()
        if not n:
            raise ValueError("Open a net first.")
        return n

    def check_in(self, call, place="", tactical="", traffic="", notes="", name=""):
        n, call = self._open(), _s(call, 12).upper()
        if not re.fullmatch(r"[A-Z0-9/ -]{2,12}", call):
            raise ValueError("Write a callsign first.")
        if traffic and traffic not in PRECEDENCE:
            raise ValueError("Traffic is E, P, W or R.")
        old = self.q("SELECT * FROM checkin WHERE net=? AND call=? AND t_out=0", n["id"], call)
        if old:
            v = {k: x for k, x in (("place", place), ("tactical", tactical), ("traffic", traffic), ("notes", notes)) if x}
            self._set("checkin", old[0]["id"], v, v)
            return {"id": old[0]["id"], "again": True}
        if CALL.fullmatch(call):
            self.person(call)
            self.run("UPDATE people SET last=? WHERE call=?", self.now(), call)
        p = (self.q("SELECT * FROM people WHERE call=?", call) or [{"name": "", "town": ""}])[0]
        turn = self.q("SELECT COALESCE(MAX(turn),0)+1 AS t FROM checkin WHERE net=?", n["id"])[0]["t"]
        i = self.run("INSERT INTO checkin(net,call,name,place,tactical,traffic,notes,t_in,turn) VALUES(?,?,?,?,?,?,?,?,?)", n["id"], call, _s(name) or p["name"], _s(place) or p["town"], _s(tactical), traffic, _s(notes, 300), self.now(), turn)
        return {"id": i, "again": False, "lookup": CALL.fullmatch(call) is not None and not p["name"]}

    def edit_in(self, i, v):
        if v.get("traffic") and v["traffic"] not in PRECEDENCE:
            raise ValueError("Traffic is E, P, W or R.")
        self._set("checkin", i, ("name", "place", "tactical", "traffic", "notes", "status"), v)

    def check_out(self, i, back=False):
        self.one("checkin", i)
        self.run("UPDATE checkin SET t_out=?, status=? WHERE id=?", 0 if back else self.now(), "In" if back else "Out", int(i))

    def remove_in(self, i):
        return self.remove("checkin", i)

    def mark(self, what):
        if what not in ("called", "ident"):
            raise ValueError("unknown timer")
        self.run(f"UPDATE net SET {what}=? WHERE id=?", self.now(), self._open()["id"])

    def net_edit(self, v):
        self._set("net", self._open()["id"], ("name", "freq", "ncs", "backup", "kind"), {k: str(x).upper() if k in ("ncs", "backup") else x for k, x in v.items()})

    def message(self, frm, too, text, prec="R", dep=0):
        if not _s(text):
            raise ValueError("Write what the message was about.")
        if prec not in PRECEDENCE:
            raise ValueError("Traffic is E, P, W or R.")
        n = self.net_now()
        d = int(dep or (n or {}).get("dep") or (self.dep_now() or {}).get("id") or 0)
        return self.run("INSERT INTO message(net,dep,t,frm,too,prec,text) VALUES(?,?,?,?,?,?,?)", n["id"] if n else 0, d, self.now(), _s(frm, 30).upper(), _s(too, 30).upper(), prec, _s(text, 600))

    def message_done(self, i, undo=False):
        self.one("message", i)
        self.run("UPDATE message SET done=? WHERE id=?", 0 if undo else self.now(), int(i))

    def close_net(self):
        n, t = self._open(), self.now()
        self.run("UPDATE checkin SET t_out=? WHERE net=? AND t_out=0", t, n["id"])
        self.run("UPDATE net SET closed=? WHERE id=?", t, n["id"])
        r = self.net_view(n["id"])
        self.activity(n["dep"], f"Closed the {n['name']}: {r['count']} stations, {len(r['messages'])} messages.")
        return n["id"]

    def net_view(self, i=None):
        n = self.one("net", i) if i else self.net_now()
        if not n:
            return None
        L = self.q("SELECT c.*, p.regular AS regular FROM checkin c LEFT JOIN people p ON p.call=c.call WHERE net=? ORDER BY turn", n["id"])
        n.update(stations=L, count=len({x["call"] for x in L}), messages=self.q("SELECT * FROM message WHERE net=? ORDER BY t", n["id"]))
        here = {x["call"] for x in L}
        n["missing"] = [p for p in self.people() if p["regular"] and p["call"] not in here]
        waiting = sorted((x for x in L if x["traffic"] and not x["t_out"]), key=lambda x: ("EPWR".index(x["traffic"]), x["turn"]))
        n["waiting"] = [x["id"] for x in waiting]
        fresh = [x["call"] for x in L if not x["t_out"] and x["t_in"] >= n["called"]] or [x["call"] for x in L if not x["t_out"]][-3:]
        now = time.localtime(self.now())
        v = {"ncs": n["ncs"], "net": n["name"], "freq": n["freq"] or "this frequency", "backup": n["backup"] or "nobody yet", "last": ", ".join(fresh) or "no stations yet", "missing": ", ".join(p["call"] for p in n["missing"][:8]) or "anyone else", "time": time.strftime("%H:%M", now), "date": time.strftime("%A, %B ", now) + str(now.tm_mday), "count": n["count"],
             "traffic": f"{waiting[0]['tactical'] or waiting[0]['call']}, go ahead with your {PRECEDENCE[waiting[0]['traffic']].lower()} traffic." if waiting else "No traffic is listed. Any station with traffic, call now."}
        S = json.loads(n["script"]) if n["script"] else script.GENERIC
        n["script"], n["step"] = [{"head": x["head"], "do": x["do"], "text": script.fill(x["text"], v)} for x in S], min(n["step"], len(S) - 1)
        return n

    def nets(self):
        return self.q("SELECT n.*, (SELECT COUNT(DISTINCT call) FROM checkin WHERE net=n.id) AS count, (SELECT COUNT(*) FROM message WHERE net=n.id) AS traffic FROM net n WHERE closed>0 ORDER BY id DESC LIMIT 200")

    # ---- deployments
    def dep_now(self):
        r = self.q("SELECT * FROM dep WHERE closed=0 ORDER BY id DESC LIMIT 1")
        return r[0] if r else None

    def dep_open(self, name, kind="Emergency", agency="", place="", mycall="", tactical="", role="lead", job="", boss=""):
        if self.dep_now():
            raise ValueError("Finish the deployment that's open first.")
        if not _s(name):
            raise ValueError("Give the deployment a name.")
        i = self.run("INSERT INTO dep(name,kind,agency,place,mycall,tactical,opened,role,job) VALUES(?,?,?,?,?,?,?,?,?)", _s(name), "Event" if kind == "Event" else "Drill" if kind == "Drill" else "Emergency", _s(agency), _s(place), _s(mycall, 12), _s(tactical), self.now(), "member" if role == "member" else "lead", job if job in jobs.JOBS else jobs.guess(tactical) if role == "member" else "")
        self.activity(i, f"Started: {_s(name)}." if role != "member" else f"Checked in as {_s(tactical) or 'an operator'}" + (f", reporting to {_s(boss)}." if _s(boss) else "."))
        return i

    def _dep(self):
        d = self.dep_now()
        if not d:
            raise ValueError("Start a deployment first.")
        return d

    def activity(self, dep, text):
        if dep and _s(text):
            self.run("INSERT INTO activity(dep,t,text) VALUES(?,?,?)", int(dep), self.now(), _s(text, 400))

    def my_job(self, tactical="", job=""):
        """A new assignment during a deployment."""
        d = self._dep()
        job = job if job in jobs.JOBS else jobs.guess(tactical)
        self.run("UPDATE dep SET tactical=?, job=?, role='member' WHERE id=?", _s(tactical) or d["tactical"], job, d["id"])
        self.activity(d["id"], f"New assignment: {_s(tactical) or jobs.JOBS[job]['name']}.")

    def note(self, text):
        if not _s(text):
            raise ValueError("Write what happened first.")
        self.activity(self._dep()["id"], text)

    def stage(self, n):
        d, n = self._dep(), max(0, min(len(STAGES) - 1, int(n)))
        self.run("UPDATE dep SET stage=? WHERE id=?", n, d["id"])
        self.activity(d["id"], f"Stage: {STAGES[n]}.")

    def tick(self, key, on, text=""):
        d = self._dep()
        if on:
            self.run("INSERT OR IGNORE INTO tick VALUES(?,?,?)", d["id"], _s(key, 200), self.now())
            self.activity(d["id"], "Done: " + _s(text, 200)) if text else None
        else:
            self.run("DELETE FROM tick WHERE dep=? AND key=?", d["id"], _s(key, 200))

    def post(self, v):
        d, call = self._dep(), _s(v.get("call"), 12).upper()
        every = max(5, min(720, int(v.get("every") or 60)))
        if v.get("id"):
            self._set("post", v["id"], ("name", "tactical", "place", "boss", "every", "job"), {**v, "every": every, "job": v.get("job") if v.get("job") in jobs.JOBS else jobs.guess(v.get("tactical"))})
            return
        if not call:
            raise ValueError("Write their callsign first.")
        p = (self.q("SELECT * FROM people WHERE call=?", call) or [{"name": ""}])[0]
        t = self.now()
        self.run("INSERT INTO post(dep,call,name,tactical,place,boss,every,seen,t_in,job) VALUES(?,?,?,?,?,?,?,?,?,?)", d["id"], call, _s(v.get("name")) or p["name"], _s(v.get("tactical")), _s(v.get("place")), _s(v.get("boss")), every, t, t, v.get("job") if v.get("job") in jobs.JOBS else jobs.guess(v.get("tactical")))
        self.activity(d["id"], f"{call} assigned to {_s(v.get('tactical')) or _s(v.get('place')) or 'a post'}.")

    def post_seen(self, i, status="On post"):
        p, t = self.one("post", i), self.now()
        if status not in ("On post", "Moving", "Resting", "Released"):
            raise ValueError("unknown status")
        self.run("UPDATE post SET seen=?, status=?, t_out=? WHERE id=?", t, status, t if status == "Released" else 0, int(i))
        if status != p["status"]:
            self.activity(p["dep"], f"{p['tactical'] or p['call']}: {status.lower()}.")

    def form_save(self, name, values, dep=None):
        d = self.one("dep", dep) if dep else self._dep()
        f = json.loads(d["forms"])
        f[_s(name, 20)] = values
        self.run("UPDATE dep SET forms=? WHERE id=?", json.dumps(f)[:400000], d["id"])

    def dep_close(self):
        d = self._dep()
        out = [p["tactical"] or p["call"] for p in self.q("SELECT * FROM post WHERE dep=? AND t_out=0", d["id"])]
        if out:
            raise ValueError("Still in the field: " + ", ".join(out) + ". Release everyone first.")
        if self.net_now():
            raise ValueError("Close the net first.")
        self.activity(d["id"], "Deployment finished.")
        self.run("UPDATE dep SET closed=? WHERE id=?", self.now(), d["id"])
        return d["id"]

    def dep_view(self, i=None):
        d = self.one("dep", i) if i else self.dep_now()
        if not d:
            return None
        a = d["id"]
        d["forms"] = json.loads(d["forms"])
        d.update(ticks={r["key"]: r["t"] for r in self.q("SELECT * FROM tick WHERE dep=?", a)}, log=self.q("SELECT * FROM activity WHERE dep=? ORDER BY t,id", a),
                 posts=self.q("SELECT * FROM post WHERE dep=? ORDER BY t_out>0, tactical, call", a), messages=self.q("SELECT * FROM message WHERE dep=? ORDER BY t", a), stages=STAGES)
        t = self.now()
        for p in d["posts"]:
            p["due"] = p["seen"] + p["every"] * 60
            p["late"] = not p["t_out"] and t > p["due"]
        return d

    def deps(self):
        return self.q("SELECT id,name,kind,agency,place,tactical,role,job,opened,closed FROM dep WHERE closed>0 ORDER BY id DESC LIMIT 100")

    # ---- APRS messages
    def aprs_add(self, frm, too, text, num="", state=""):
        return self.run("INSERT INTO aprs(t,frm,too,text,num,state) VALUES(?,?,?,?,?,?)", self.now(), frm, too, text[:200], num, state)

    def aprs_state(self, i, state):
        self.run("UPDATE aprs SET state=? WHERE id=?", state, i)

    def aprs_all(self):
        return self.q("SELECT * FROM aprs ORDER BY id DESC LIMIT 300")[::-1]
