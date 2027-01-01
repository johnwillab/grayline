"""Local-only web server behind the app window. Every API call needs the per-run token."""
import base64
import json
import pathlib
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import audio, awards, bands, config, detect, digital, feeds, guard, online, morse, tiles, tools
from .logbook import _secs, mode_name
from .modes import sstv
from .places import grid_to_ll
from .radio import RadioError
from .spots import Spots, band_name
from .station import DIALS, Busy
from .winlink import WinlinkError
from .field.core import ERRORS, Field

UI = tools.HERE / "ui"
KINDS = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".json": "application/json", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".ttf": "font/ttf", ".png": "image/png"}
SAVE_TO = pathlib.Path.home() / "Downloads"


def save_file(name, data):
    """Into Downloads, never over an existing file."""
    name = re.sub(r"[^\w .()+@-]", "_", name).lstrip(".")[-100:] or "file"
    SAVE_TO.mkdir(exist_ok=True)
    f, n = SAVE_TO / name, 1
    while f.exists():
        f = SAVE_TO / f"{pathlib.Path(name).stem}-{n}{pathlib.Path(name).suffix}"
        n += 1
    f.write_bytes(data)
    return str(f)


def practice():
    """A second window with a pretend radio, and its own log and settings."""
    import sys
    tools.popen([sys.executable, "--sim"] if getattr(sys, "frozen", False) else [sys.executable, "-m", "ham891", "--sim"], cwd=str(tools.HERE))


def contact_row(p, old=None):
    """What was typed in a log form, checked and in the log's own terms. For an edit, old is the contact as it was."""
    call, grid = re.sub(r"\s", "", p["call"]).upper(), p.get("grid", "").strip().upper()
    if not online.base_call(call) and not (old and call == old["call"]): raise ValueError("That doesn't look like a callsign.")
    if old and not old["freq"] and not str(p["mhz"]).strip(): mhz, band = 0, old["band"]      # another program's log gave only the band
    else:
        try: mhz = float(p["mhz"])
        except ValueError: raise ValueError("Write the frequency in MHz, like 14.26.") from None
        band = band_name(mhz * 1000)
    if not band: raise ValueError("That frequency isn't in a ham band.")
    if grid and not grid_to_ll(grid) and not (old and grid == old["grid"]): raise ValueError("A grid square looks like DN36 or DN36qt.")
    refs = lambda v: ",".join(re.split(r"[\s,;]+", v.strip().upper()))          # noqa: E731
    row = dict(call=call, freq=mhz, band=band, mode=mode_name(p["mode"]), rst_sent=p.get("sent", ""), rst_rcvd=p.get("rcvd", ""), grid=grid,
               comment=p.get("comment", ""), park=refs(p.get("park", "")))
    row.update({k: p[k].strip() for k in ("state", "name", "contest", "exch_sent", "exch_rcvd") if p.get(k) or old and k in p})
    if "my_park" in p: row["my_park"] = refs(p["my_park"])
    if len(row.get("state", "")) == 2: row["state"] = row["state"].upper()
    if p.get("ts"):
        try: at = _secs(p["ts"])
        except ValueError: raise ValueError("Write the time like 2026-12-28 17:05.") from None
        if at > time.time() + 600: raise ValueError("That time hasn't come yet. The log uses UTC.")
        row["ts"] = p["ts"]
    return row


def about(st, call, grid=""):
    """What this computer knows about a station without asking the internet. W1AW/7 counts as W1AW."""
    c, home = call.strip().upper(), online.base_call(call)
    w = [x for x in st.book.search(home or c, n=200) if (online.base_call(x["call"]) or x["call"]) == (home or c)]
    return {"call": c, "home": home, "listed": st.listed(c), **st.locate(c, grid), "before": w[:5], "times": len(w), "heard": st.heard.get(c)}


def make(station, port=0, sim=False):
    st, token = station, secrets.token_urlsafe(24)
    spots = Spots(st.cfg, st.places, st.log, st.whats_new, st.consider_alert, st.locate)
    st.spots = spots
    st.field = field = Field(st.cfg, st.log, st.tasks, save_file, sim=sim)
    files = {f.name: f for f in UI.rglob("*") if f.is_file()}

    starts = {"ft8_start", "text_start", "sstv_start", "wspr_start", "cw_start", "voice", "wl_radio", "wl_listen", "carrier", "resume"}

    def may_turn_off(off):
        """A radio that's in use has to be finished with first, so it gets its settings back."""
        now = st.cfg["off"]
        if "hf" in off and "hf" not in now and (st.radio.connected and not sim or st.activity != "idle"):
            raise Busy("Press Power off or Finish first, so the radio gets its settings back. Then turn the HF station off.")
        if "winlink" in off and st.activity == "winlink" or "aprs" in off and "aprs" not in now and field.busy:
            raise Busy("That part is busy. Let it finish, then turn it off.")

    def act(a, p):
        if a in starts and st.activity in ("ft8", "text", "cw", "sstv", "wspr") and not st.keyed_at and not st.tx_on:
            st.stop_all()                   # only listening, so switching over needs no extra step
        if a.startswith("f/"): return field.act(a[2:], p)
        if a == "stop": field.stop(); st.stop_tx()
        elif a == "ft8_start": st.ft8_start(p["band"], p.get("mode", "FT8"), p.get("dial"))
        elif a == "ft8_stop": st.ft8_stop()
        elif a == "ft8_cq": st.ft8_cq(p.get("tag", "").strip().upper())
        elif a == "ft8_free": st.ft8_free(p["text"])
        elif a == "hunt": st.hunt_add(p["call"], p.get("first", True))
        elif a == "hunt_drop": st.hunt_drop(p.get("call", ""))
        elif a == "clear_spot": return {"tone": st.clear_spot()}
        elif a == "recorder": st.recorder(bool(p["on"]))
        elif a == "record_save": return st.record_save(int(p.get("seconds", 60)))
        elif a == "pota_spot":
            feeds.post_spot(st.cfg["mycall"], p["call"].strip().upper(), float(p["khz"]), p["park"].strip().upper(), p["mode"], p.get("note", ""))
            st.log(f"Spotted {p['call'].upper()} at {p['park'].upper()} on the POTA site.", "good")
        elif a == "ft8_answer": st.ft8_answer(p["d"])
        elif a == "voice": st.voice(p["band"])
        elif a == "tune": st.tune_to(int(p["hz"]), p.get("mode"))
        elif a == "power": st.set_power(int(p["watts"]))
        elif a == "finish": st.finish_start(bool(p.get("off", True)), bool(p.get("anyway")))
        elif a == "radio_on": st.radio_on()
        elif a == "resume": st.resume()
        elif a == "dial_ok": st.dial_set()
        elif a == "setup_test":
            r = {**config.RIG, **{k: v for k, v in p["rig"].items() if k in config.RIG}}
            for k in ("model", "baud"): r[k] = int(r[k] or 0)
            return st.try_radio(r, [int(b) for b in p.get("bauds", [])][:8])
        elif a == "setup_save":
            new = config.check_setup(p); pw = p.get("winlink"); may_turn_off(new.get("off", []))
            if pw: config.save_json("winlink.json", {"password": str(pw)[:60]})
            st.setup_save(new); field.cfg = st.cfg; field.settings_changed(); spots.sync()
        elif a == "setup_key": return st.try_keying()
        elif a == "setup_listen":
            if st.fixed: return {"db": -30}
            if st.rx.alive(): raise Busy("Stop the digital mode first.")
            return {"db": round(audio.listen(str(p["device"])))}
        elif a == "practice": practice()
        elif a == "quit": st.close_window()
        elif a == "ft8_message": st.ft8_message(p["state"])
        elif a == "control": return {"value": st.set_control(p["name"], p["value"])}
        elif a == "vfo": st.vfo(p["do"])
        elif a == "memories": st._need_idle(); st._need_radio(); return {"memories": read_memories()}
        elif a == "carrier": st.tune_carrier(float(p.get("seconds", 6)))
        elif a == "text_start": st.text_start(p["mode"], p["band"], p.get("dial"))
        elif a == "text_tone": st.text_tone(float(p["hz"]))
        elif a == "text_send": return st.text_send(p["text"])
        elif a == "text_clear": st.txt_log.clear()
        elif a == "cw_start": st.cw_start(p["band"], p.get("dial"), call=p.get("call", ""), search=bool(p.get("search")))
        elif a == "cw_search": st.cw_search(p["on"])
        elif a == "cw_pick": st.cw_pick(float(p["hz"]), p.get("call", ""))
        elif a == "cw_work": st.cw_work(p["call"], p.get("park", ""))
        elif a == "cw_cq": st.cw_cq()
        elif a == "cw_send": return st.cw_send(p.get("text", ""), p.get("say", ""))
        elif a == "cw_drop": st.stop_tx("Morse contact stopped")
        elif a == "sstv_start": st.sstv_start(p["band"])
        elif a == "sstv_now": st.sstv_now(p["mode"])
        elif a == "sstv_send": return st.sstv_send(p["image"], p["mode"])
        elif a == "wspr_start": st.wspr_start(p["band"], bool(p.get("tx")))
        elif a == "digital_stop": st.stop_all()
        elif a == "wl_listen": st.winlink_listen(int(p["dial"]))
        elif a == "mail_move": st.mail_move(p["items"], p["to"])
        elif a == "mail_delete": st.mail_delete(p["items"])
        elif a == "mail_unread": st.wl.mark_read(p["mid"], False)
        elif a == "mail_folder": st.mail_folder(p["name"], bool(p.get("remove")))
        elif a == "book": st.book_put(p["kind"], p["rows"])
        elif a == "form_open":
            st.wl.start_pat(); m = p.get("reply")
            return st.wl.form_open(p.get("path", ""), (m["box"], m["mid"]) if m else None)
        elif a == "forms_update":
            st.wl.start_pat(); st.tasks.set("forms", "Winlink forms", "Downloading the latest forms", None, None)
            try: r = st.wl.forms_update()
            finally: st.tasks.end("forms")
            return {"version": r.get("newestVersion", r.get("NewestVersion", "")) if isinstance(r, dict) else ""}
        elif a == "catalog_request": st.request_catalog(p["ids"])
        elif a == "grib": return st.request_grib(p)
        elif a == "position":
            st.wl.start_pat(); st.wl.position(float(p["lat"]), float(p["lon"]), p.get("comment", ""))
        elif a == "attachment_save":
            return {"path": save_file(p["name"], st.wl.attachment(p["box"], p["mid"], p["name"]))}
        elif a == "message_save":
            m = st.wl.read(p["box"], p["mid"], mark=False)
            t = f"From: {m['from']}\nTo: {m['to']}\nCc: {m['cc']}\nDate: {m['date']}\nSubject: {m['subject']}\n\n{m['body']}\n"
            return {"path": save_file(f"{m['subject'][:60]}.txt", t.encode())}
        elif a == "wl_radio": st.winlink_radio(p["gateways"])
        elif a == "wl_internet": st.winlink_internet()
        elif a == "compose":
            st.wl.start_pat()
            st.wl.compose(st.expand(p["to"]), p["subject"], p["body"], st.expand(p.get("cc", "")),
                          [(f["name"], base64.b64decode(f["data"])) for f in p.get("files", [])]
                          + [(n["name"], st.wl.attachment(n["box"], n["mid"], n["name"])) for n in p.get("forward", [])],
                          p.get("form", ""), bool(p.get("p2p")))
        elif a == "log_edit":
            st.book.edit(int(p["id"]), **contact_row(p, st.book.one(int(p["id"])))); st._needs = None
        elif a == "log_add":
            row, c = contact_row(p), st.cfg["contest"]
            if row.get("contest") and c["serial"]:
                config.update(st.cfg, {"contest": {**c, "next": c["next"] + 1}})
            here = st.st["radio"] and band_name(st.st["freq"] / 1000) == row["band"] and time.time() - _secs(row.get("ts") or "2999-01-01T00:00:00") < 900      # made on this radio, just now
            return {"id": st.log_contact(**row, power=p.get("power") or here and st.st["power"] or "")}
        elif a == "log_delete": st.book.delete(int(p["id"]), bool(p.get("wrl"))); st._needs = None
        elif a == "wrl_pull": return st.wrl_pull(everything=True)
        elif a == "wrl_imported": return {"n": st.book.send_imported()}
        elif a == "wrl_fill": st.wrl_pull(everything=True); return {"n": st.book.fill_there()}      # read first, so nothing written there meanwhile is replaced
        elif a == "log_import":
            n, skipped = st.book.import_adif(p["text"]); return {"added": n, "skipped": skipped}
        elif a == "log_retry": st.book.retry_failed()
        elif a == "part":                                    # one part on or off, so two changes at once can't undo each other
            if p["name"] not in config.FEATURES: raise ValueError("There's no such part.")
            act("settings", {"changes": {"off": [f for f in config.FEATURES if (not p["on"] if f == p["name"] else f in st.cfg["off"])]}})
            return {"off": st.cfg["off"]}
        elif a == "settings":
            c, was = p["changes"], "hf" in st.cfg["off"]
            if "off" in c: may_turn_off(c["off"])
            config.update(st.cfg, c)
            if "off" in c:
                if "hf" in st.cfg["off"]: st.want_radio = False
                elif was: st.want_radio = bool(st.cfg["setup"])
                field.features(); spots.sync()
        elif a == "cover":
            data = base64.b64decode(p["image"].split(",", 1)[1])
            if data[:3] != b"\xff\xd8\xff": raise ValueError("That picture couldn't be read.")
            (config.DIR / "cover.jpg").write_bytes(data); config.update(st.cfg, {"cover": "photo"})
        elif a == "wrl_key":
            if st.fixed: raise ValueError("Practice contacts stay on this computer. Save your key in the real window.")
            me = online.wrl_check(p["key"].strip()); config.set_wrl_key(p["key"]); st._wrl_wait = 0
            st.log("WRL key saved and working.", "good"); return {"default": (me or {}).get("defaultLogbook")}
        elif a == "cabrillo":
            t, n = st.book.cabrillo(st.cfg["mycall"], p["contest"], st.cfg["state"])
            if not n: raise ValueError("No contacts are logged for that contest yet.")
            return {"path": save_file(f"{st.cfg['mycall']}-{p['contest']}.log", t.encode()), "n": n}
        elif a == "adif":
            park, day = p.get("park", ""), p.get("day", "")
            name = f"{st.cfg['mycall'].replace('/', '-')}@{park}-{day.replace('-', '')}.adi" if park else f"grayline-{time.strftime('%Y%m%d')}.adi"
            return {"path": save_file(name, st.book.adif(st.cfg["mycall"], st.cfg["grid"], park, day).encode())}
        else: raise ValueError("unknown action")
        return {}

    def read_memories():
        try:
            return st.radio.memories(lambda f: st.tasks.set("mem", "Radio memories", "Reading stored channels", f, None))
        finally:
            st.tasks.end("mem")

    def get(path, q):
        if path.startswith("f/"): return field.get(path[2:], q)
        if path == "state": return {**st.snapshot(), "events": [e for e in list(st.events) if e["n"] > int(q.get("since", 0))]}
        if path == "ft8": return {"decodes": list(st.decodes)[-250:]}
        if path == "spectrum": return {"s": st.rx.spectrum() if st.rx.alive() and st.activity != "winlink" and not st.keyed_at else []}
        if path == "text": return {"log": [m for m in list(st.txt_log) if m["id"] >= int(q.get("since", 0))]}
        if path == "cw": return st.cw_rows()
        if path == "wspr": return {"spots": st.wspr_spots[-200:]}
        if path == "heard": return {"stations": list(st.heard.values())}
        if path == "log":
            find, park = {k: q.get(v, "") for k, v in (("text", "q"), ("band", "band"), ("mode", "mode"), ("wrl", "wrl"))}, st.cfg["my_park"].split(",")[0]
            rows = st.book.search(**find, n=int(q.get("n", 100000)), skip=int(q.get("skip", 0)))
            return {"found": st.book.count(**find), "qsos": [dict(x, **st.places.describe(x["call"], x["grid"])) for x in rows], "today": st.book.activation(park, time.strftime("%Y-%m-%d", time.gmtime())) if park else 0}
        if path == "spots": return spots.get(st.book.worked())
        if path == "heard_me": return spots.heard_me(st.cfg["mycall"])
        if path == "solar": return online.solar()
        if path == "outlook": return feeds.outlook()
        if path == "contests": return feeds.contests()
        if path == "warnings": return feeds.warnings(st.cfg["state"])
        if path == "park": return feeds.park(q["ref"].strip().upper())
        if path == "awards": return awards.progress([dict(x, **st.places.describe(x["call"], x["grid"])) for x in st.book.search(n=100000)])
        if path == "station":
            return about(st, q["call"], q.get("grid", ""))
        if path == "wrl":
            key = config.wrl_key()
            if not key: raise ValueError("Save your WRL key first.")
            me = online.wrl_check(key) or {}
            return {"books": online.wrl_logbooks(key), "default": (me.get("defaultLogbook") or {}).get("logbookId"), "how": (me.get("defaultLogbook") or {}).get("resolution")}
        if path == "lookup":
            c, home = q["call"].strip().upper(), online.base_call(q["call"])
            try: r = online.lookup(c) if not home or st.listed(c) else {"found": False}
            except ValueError:
                if not home: raise
                r = {"found": False, "down": True}            # no internet, but the log and the map still know something
            return {**r, **about(st, c)}
        if path == "mail": st.wl.start_pat(); return st.mail_list(q["box"])
        if path == "mail_search": return {"mail": st.mail_search(q["q"])}
        if path == "message": st.wl.start_pat(); return st.wl.read(q["box"], q["mid"])
        if path == "gateways": return {"gateways": st.gateway_list(q["band"])[:60]}
        if path == "book": return st.book_get()
        if path == "sessions": return {"sessions": config.load_json("winlink-sessions.json", [])[::-1]}
        if path == "forms": st.wl.start_pat(); return st.wl.forms()
        if path == "form_result": return {"form": st.wl.form_result(q["key"])}
        if path == "catalog": return st.catalog()
        if path == "attachment": st.wl.start_pat(); return st.wl.attachment(q["box"], q["mid"], q["name"])
        if path == "pictures":
            f = sorted((x for x in digital.pictures().glob("*.png")), reverse=True)[:60]
            return {"pictures": [x.name for x in f]}
        if path == "picture":
            if not re.fullmatch(r"[\w-]+\.png", q["name"]): raise ValueError("not found")
            return (digital.pictures() / q["name"]).read_bytes()
        if path == "live_picture": return st.sstv_live()
        if path == "tiles": return tiles.want(q["layer"], q["want"])
        if path == "tile": return tiles.tile(q["layer"], q["z"], q["x"], q["y"])
        if path == "cover": return (config.DIR / "cover.jpg").read_bytes()
        if path == "setup":
            return {"ports": detect.ports(), "sounds": detect.sounds(), "cm108": [] if tools.WINDOWS else detect.cm108(), "engines": tools.engines(), "windows": tools.WINDOWS,
                    "licenses": bands.LICENSES, "regions": bands.REGIONS, "bands": bands.ORDER, "winlink": bool(config.winlink().get("password")), "own_pat": st.wl.pat_call() if st.wl else ""}
        if path == "models": return {"models": detect.models()}
        if path == "about":
            return {"controls": st.radio.controls, "bands": st.cfg["bands"], "voice": bands.T["Voice"], "gate_bands": [b for b in st.cfg["bands"] if b in guard.DATA and b not in ("6m", "2m", "70cm")], "cw": guard.CW, "search": list(bands.SEARCH),
                    "edges": bands.EDGES[st.cfg["region"]], "license": bands.LICENSES.get(st.cfg["license"], ""), "windows": tools.WINDOWS, "say": {k: v[0] for k, v in morse.SAY.items()}, "text": {k: {"half": v[0], "dials": v[3], "tone": v[4], "about": v[5]} for k, v in digital.TEXT.items()},
                    "sstv": {k: {"w": v[1], "h": v[2], "seconds": round(sstv.seconds(k))} for k, v in sstv.MODES.items()},
                    "dials": DIALS, "sstv_dial": digital.SSTV_DIAL, "data": guard.DATA, "phone": guard.PHONE,
                    "home": st.places.home, "pat": st.wl.http if st.wl else 0}
        raise ValueError("not found")

    class H(BaseHTTPRequestHandler):
        protocol_version, disable_nagle_algorithm = "HTTP/1.1", True         # without the second, every small answer waits 40 ms

        def _out(self, code, body, kind="application/json"):
            b = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(b))), ("Cache-Control", "no-store"),
                         ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                         ("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
                          f"frame-src http://localhost:{st.wl.http if st.wl else 1}; object-src 'none'; base-uri 'none'")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def _ok(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}" and \
                secrets.compare_digest(self.headers.get("X-Token", ""), token)

        def _run(self, f):
            try:
                r = f()
                self._out(200, r, "application/octet-stream" if isinstance(r, bytes) else "application/json")
            except (BrokenPipeError, ConnectionResetError):
                pass
            except (*ERRORS, Busy, bands.NoBand, guard.Blocked, RadioError, WinlinkError, online.WrlError, ValueError, KeyError, OSError) as e:
                self._out(400, {"error": str(e) if not isinstance(e, KeyError) else "Something was left blank."})
            except Exception as e:
                st.log(f"{type(e).__name__}: {e}", "error")
                self._out(500, {"error": f"{type(e).__name__}: {e}"})

        def do_GET(self):
            from urllib.parse import parse_qsl, urlsplit
            u = urlsplit(self.path)
            if u.path == "/" and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}":
                if dict(parse_qsl(u.query)).get("t") != token:
                    return self._out(403, b"Open Grayline from its icon.", "text/plain")
                return self._out(200, (UI / "index.html").read_bytes(), KINDS[".html"])
            name = u.path.lstrip("/")
            if name in files and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}":
                return self._out(200, files[name].read_bytes(), KINDS.get(files[name].suffix, "application/octet-stream"))
            if not u.path.startswith("/api/") or not self._ok():
                return self._out(403, {"error": "forbidden"})
            self._run(lambda: get(u.path[5:], dict(parse_qsl(u.query))))

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not self._ok() or n > 12_000_000:
                self.close_connection = True
                return self._out(403, {"error": "forbidden"})
            body = self.rfile.read(n)
            self._run(lambda: act(self.path.removeprefix("/api/"), json.loads(body or b"{}")))

        def log_message(self, *a):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", port), H)
    s.daemon_threads = True
    return s, f"http://127.0.0.1:{s.server_port}/?t={token}", token
