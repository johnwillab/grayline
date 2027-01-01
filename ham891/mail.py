"""Winlink sessions with live progress, plus the address book, folders, drafts and requests around the mail."""
import json
import re
import threading
import time

from . import audio, config, guard, tools
from .errors import Busy
from .winlink import NoAccount, WinlinkError

CALL_SECONDS = 38          # how long ARDOP keeps calling one gateway
CATALOG = [["Propagation", "PROP_3DAY", "Three-day propagation forecast"], ["Propagation", "PROP_WWV", "WWV solar and geomagnetic report"],
           ["Gateways", "PUB_ARDOP", "ARDOP gateways and frequencies"], ["Gateways", "PUB_PACKET", "Packet gateways (large)"],
           ["Stations", "WL2K_NEARBY", "Stations near your last position report"],
           ["Stations", "WL2K_MOBILES", "Stations that reported a position in the last 30 days"],
           ["Help", "DIDUNO", "Winlink hints and tips"], ["Help", "USER.OPTIONS", "Account options you can set by message"]]


def nice_size(n):
    return f"{n} bytes" if n < 1000 else f"{n / 1000:.1f} KB"


class Mail:
    _speed = None

    # -- sessions
    def winlink_internet(self):
        self._need_idle()
        self._session([{"url": "telnet", "label": "the internet"}], radio=False)

    def winlink_radio(self, gateways):
        """Try each gateway once until one answers. Always started by the user."""
        self._need_idle(); self._need_radio()
        if self.no_winlink:
            raise Busy(self.no_winlink)
        if not gateways:
            raise Busy("No gateways to call.")
        for g in gateways:
            guard.check(int(g["dial"]), 1500, 1500)
            if not re.fullmatch(r"[A-Z0-9]{3,8}(-\d{1,2})?", g["call"]) or not re.fullmatch(r"\d{3,4}(MAX|FORCED)", g["bw"]):
                raise Busy("That callsign or bandwidth doesn't look right.")
            half = int(re.sub(r"\D", "", g["bw"])) // 2
            guard.check(int(g["dial"]), 1500 - half, 1500 + half)
        if self.radio.manual:
            gateways = gateways[:1]                      # someone has to turn the dial, so one at a time
            self.prepare_digital(int(gateways[0]["dial"]), self.cfg["power_digital"])
            self.need_dial()
        self._session([{"url": f"ardop:///{g['call']}?bw={g['bw']}", "label": g["call"], "dial": int(g["dial"])}
                       for g in gateways[:6]], radio=True, direct=all(g.get("direct") for g in gateways))

    def _session(self, targets, radio, direct=False):
        self.wl.direct = direct                 # straight to another station, not through the Winlink system
        self.activity = "winlink"
        self.abort.clear()
        self.wl_state = {"busy": True, "text": "Starting", "tries": [], "session": [], "listening": False}
        self._xfer = {}
        self.wl.on_event = self._pat_event
        self.tasks.set("wl", "Winlink", "Starting", 0, None)
        threading.Thread(target=self._session_run, args=(targets, radio), daemon=True).start()

    def _pat_event(self, m):
        """Byte counts from Pat, turned into plain words and a time left."""
        p = m.get("Prompt")
        if p and p.get("kind") == "busy-channel" and self.wl_state["busy"]:
            self.tasks.set("wl", "Winlink", "Someone is using the frequency. Waiting for it to clear", None, None)
        p = m.get("Progress")
        if not p or not self.wl_state["busy"] or not p.get("mid"):
            return
        x = self._xfer.get(p["mid"])
        if not x:
            x = self._xfer[p["mid"]] = {"t0": time.time(), "b0": p["bytes_transferred"], "n": len(self._xfer) + 1}
        done, total = p["bytes_transferred"], max(1, p["bytes_total"])
        gone, moved = time.time() - x["t0"], done - x["b0"]
        rate = moved / gone if gone > 4 and moved > 0 else self._speed
        left = (total - done) / rate if rate else None
        name = p.get("subject") or "a message"
        verb = "Sending" if p.get("sending") else "Receiving"
        if p.get("done"):
            x["done"] = True
            x["dir"] = verb
            if gone > 5 and moved > 200:
                self._speed = moved / gone
            self.tasks.set("wl", "Winlink", f"{verb} \"{name}\": done", 1, None)
        else:
            self.tasks.set("wl", "Winlink", f"{verb} \"{name}\", {nice_size(done)} of {nice_size(total)}", done / total, left)

    def _session_run(self, targets, radio):
        done, t0 = threading.Event(), time.time()
        calling = {}

        def pump():
            while not done.wait(0.5):
                self.wl.pump_log()
                if calling and not self._xfer:
                    gone = time.time() - calling["t"]
                    if self._linked():
                        calling["linked"] = True
                        self.tasks.set("wl", "Winlink", f"Connected to {calling['who']}. Exchanging message lists", None, None)
                    elif calling.get("linked"):
                        self.tasks.set("wl", "Winlink", f"Finishing with {calling.get('who', '')}", None, None)
                    elif gone < CALL_SECONDS or not radio:
                        self.tasks.set("wl", "Winlink", calling["text"], gone / (CALL_SECONDS if radio else 12), max(0, (CALL_SECONDS if radio else 12) - gone))
                    else:
                        self.tasks.set("wl", "Winlink", calling["text"] + ". Still trying", None, None)
            self.wl.pump_log()
        threading.Thread(target=pump, daemon=True).start()
        ok, who, got = False, "", 0
        try:
            self.wl.radio_only, self.wl.listen = bool(self.cfg.get("radio_only")) and radio, False
            self.wl.for_radio(radio)
            self.wl.start_pat()
            if radio:
                self.ptt.close()
                audio.set_levels()
            for i, t in enumerate(targets):
                if self.abort.is_set():
                    break
                if radio:
                    self.tasks.set("wl", "Winlink", f"Tuning to {t['label']} on {t['dial'] / 1e6:.4f} MHz", 0, None)
                    self.prepare_digital(t["dial"], self.cfg["power_digital"])
                    if not self.wl.modem or self.wl.modem.poll() is not None:
                        self.wl.start_modem()
                self.wl_state["text"] = f"Calling {t['label']}"
                many = f" (gateway {i + 1} of {len(targets)})" if len(targets) > 1 else ""
                calling.update(t=time.time(), linked=False, who=t["label"], text=f"Calling {t['label']}{many}")
                try:
                    got = self.wl.connect(t["url"])
                    ok, who = True, t["label"]
                    sent = sum(1 for x in self._xfer.values() if x.get("dir") == "Sending")
                    self.wl_state["tries"].append({"call": who, "ok": True})
                    self.wl_state["text"] = (f"Done through {who}. {got} new message{'s' if got != 1 else ''}"
                                             + (f", {sent} sent" if sent else "") + ".")
                    self.log("Winlink: " + self.wl_state["text"], "good")
                    self._gateway_note(t, True)
                    return
                except NoAccount:
                    raise
                except WinlinkError as e:
                    if self.abort.is_set():
                        break
                    self.wl_state["tries"].append({"call": t["label"], "ok": False, "why": str(e)})
                    self.log(f"{t['label']}: {e}", "warn")
                    self._gateway_note(t, False)
                calling.clear()
                self._xfer = {}
            self.wl_state["text"] = "Stopped." if self.abort.is_set() else (
                "Nobody answered. Try the other band, or again at a different time of day." if radio
                else "Couldn't connect. Check the internet connection and Winlink password.")
        except Exception as e:
            self.wl_state["text"] = str(e)
            self.log(f"Winlink: {e}", "error")
        finally:
            calling.clear()
            done.set()
            self.wl.stop_modem()
            self.tasks.end("wl", self.wl_state["text"], ok)
            hist = config.load_json("winlink-sessions.json", [])
            hist.append({"t": t0, "how": "radio" if radio else "internet", "who": who or ", ".join(x["label"] for x in targets[:6]),
                         "ok": ok, "got": got, "seconds": round(time.time() - t0), "note": self.wl_state["text"]})
            config.save_json("winlink-sessions.json", hist[-300:])
            self.wl_state["busy"] = False
            self.activity = "idle"
            if got:
                self.notify("New Winlink mail", f"{got} new message{'s' if got != 1 else ''}")

    def _linked(self):
        try:
            return self.wl.connected()
        except (WinlinkError, AttributeError):
            return False

    def _gateway_note(self, t, ok):
        if "dial" not in t:
            return
        h = config.load_json("gateways.json", {})
        g = h.setdefault(f"{t['label']}|{t['dial']}", {"tries": 0, "ok": 0, "last": 0})
        g["tries"] += 1
        if ok:
            g["ok"] += 1
            g["last"] = time.time()
        config.save_json("gateways.json", h)

    def gateway_list(self, band):
        self.wl.start_pat()
        h, fav = config.load_json("gateways.json", {}), set(self.cfg["favourites"])
        out = self.wl.gateways(band)
        for g in out:
            k = f"{g['call']}|{g['dial']}"
            g.update(hist=h.get(k), fav=k in fav, ll=self.places.describe("", g["grid"]).get("ll"))
        # a gateway that has answered before is worth more than a prediction
        return sorted(out, key=lambda g: (-g["fav"], -bool(g["hist"] and g["hist"]["ok"]), -g["quality"], g["km"]))

    # -- waiting for a direct call from another station
    def winlink_listen(self, dial, minutes=30):
        self._need_idle(); self._need_radio()
        guard.check(dial, 1250, 1750)
        if self.no_winlink:
            raise Busy(self.no_winlink)
        if self.radio.manual:
            self.prepare_digital(dial, self.cfg["power_digital"])
            self.need_dial()
        self.activity = "winlink"
        self.abort.clear()
        self.wl_state = {"busy": True, "text": "Starting", "tries": [], "session": [], "listening": True}
        self._xfer = {}
        self.wl.on_event = self._pat_event

        def run():
            end, ok = time.time() + minutes * 60, True
            try:
                self.ptt.close()
                audio.set_levels()
                self.prepare_digital(dial, self.cfg["power_digital"])
                self.wl.start_modem()
                self.wl.for_radio()
                self.wl.radio_only, self.wl.listen = False, True
                self.wl.start_pat()
                self.wl_state["text"] = f"Waiting for a call on {dial / 1e6:.4f} MHz"
                self.log(self.wl_state["text"] + ". The radio will answer by itself, so stay near it.", "good")
                while time.time() < end and not self.abort.is_set():
                    self.wl.pump_log()
                    left = end - time.time()
                    if self._linked():
                        end = max(end, time.time() + 60)
                        if not self._xfer:
                            self.tasks.set("wl", "Winlink", "A station is connected", None, None)
                    else:
                        self._xfer = {}
                        self.tasks.set("wl", "Winlink", self.wl_state["text"], 1 - left / (minutes * 60), left)
                    self.abort.wait(0.7)
                self.wl_state["text"] = "Stopped waiting for calls."
            except Exception as e:
                ok, self.wl_state["text"] = False, str(e)
                self.log(f"Winlink: {e}", "error")
            finally:
                self.wl.stop_modem()
                self.wl.listen = False
                self.tasks.end("wl", self.wl_state["text"], ok)
                self.wl_state.update(busy=False, listening=False)
                self.activity = "idle"
        threading.Thread(target=run, daemon=True).start()

    # -- collecting mail over the internet on a timer
    def _mail_timer(self):
        last = time.time()
        while not self.quit.wait(5):
            every = 0 if "winlink" in self.cfg["off"] else self.cfg["poll_minutes"]
            if every and time.time() - last >= every * 60 and self.activity == "idle":
                last = time.time()
                self.winlink_internet()

    # -- folders (kept beside Pat's own mailbox, which only has four)
    def mail_list(self, box):
        self.wl.start_pat()
        tags = config.load_json("folders.json", {"names": [], "in": {}})
        if box in ("in", "out", "sent"):
            m = self.wl.mailbox(box)
        else:
            m = [x for x in self.wl.mailbox("archive") if tags["in"].get(x["mid"], "archive") == box]
        inbox = m if box == "in" else self.wl.mailbox("in")
        return {"mail": sorted(m, key=lambda x: x["date"], reverse=True), "folders": tags["names"],
                "unread": sum(x["unread"] for x in inbox), "waiting": len(m if box == "out" else self.wl.mailbox("out")),
                "drafts": len(config.load_json("drafts.json", []))}

    def mail_move(self, items, folder):
        tags = config.load_json("folders.json", {"names": [], "in": {}})
        if folder not in ("in", "archive", "trash") and folder not in tags["names"]:
            raise WinlinkError("That folder doesn't exist.")
        for m in items:
            if m["box"] == "out" and folder == "in":
                raise WinlinkError("Messages waiting to be sent can't go to the inbox.")
            self.wl.move(m["box"], m["mid"], "in" if folder == "in" else "archive")
            if folder in ("in", "archive"):
                tags["in"].pop(m["mid"], None)
            else:
                tags["in"][m["mid"]] = folder
        config.save_json("folders.json", tags)

    def mail_folder(self, name, remove=False):
        name = re.sub(r"[^\w &+-]", "", name).strip()[:30]
        tags = config.load_json("folders.json", {"names": [], "in": {}})
        if remove:
            tags["names"] = [n for n in tags["names"] if n != name]
            tags["in"] = {k: v for k, v in tags["in"].items() if v != name}      # its mail goes back to Archive
        elif not name or name.lower() in ("in", "out", "sent", "archive", "trash", "drafts"):
            raise WinlinkError("Pick a different folder name.")
        elif name not in tags["names"]:
            tags["names"].append(name)
        config.save_json("folders.json", tags)

    def mail_delete(self, items):
        """For good. Only from the trash."""
        tags = config.load_json("folders.json", {"names": [], "in": {}})
        for m in items:
            if tags["in"].get(m["mid"]) != "trash":
                raise WinlinkError("Only messages in the trash can be deleted for good.")
            self.wl.delete("archive", m["mid"])
            tags["in"].pop(m["mid"], None)
        config.save_json("folders.json", tags)

    def mail_search(self, text):
        self.wl.start_pat()
        words, out = text.lower().split(), []
        for box in ("in", "out", "sent", "archive"):
            for m in self.wl.mailbox(box):
                hay = f"{m['from']} {m['to']} {m['subject']}".lower()
                if not all(w in hay for w in words):
                    try:
                        hay += " " + self.wl.read(box, m["mid"], mark=False)["body"].lower()
                    except WinlinkError:
                        continue
                if all(w in hay for w in words):
                    out.append(m)
        return sorted(out, key=lambda x: x["date"], reverse=True)

    # -- address book, drafts, saved texts
    def book_get(self):
        return {"contacts": config.load_json("contacts.json", []), "drafts": config.load_json("drafts.json", []),
                "texts": config.load_json("texts.json", [])}

    def book_put(self, kind, rows):
        name = {"contacts": "contacts.json", "drafts": "drafts.json", "texts": "texts.json"}[kind]
        if not isinstance(rows, list) or len(json.dumps(rows)) > 2_000_000:
            raise ValueError("That's too much to save.")
        config.save_json(name, rows)

    def expand(self, addresses):
        """Turn contact names and @groups into addresses."""
        book, out = config.load_json("contacts.json", []), []
        for a in re.split(r"[,;]+", addresses or ""):
            a = a.strip()
            if a.startswith("@"):
                hit = [c["address"] for c in book if a[1:].lower() in [g.strip().lower() for g in c.get("groups", "").split(",")]]
                if not hit:
                    raise WinlinkError(f"There's no group called {a[1:]}.")
                out += hit
            else:
                hit = [c["address"] for c in book if c["name"].lower() == a.lower()]
                out += hit or a.split()
        return ", ".join(dict.fromkeys(out))

    # -- requests that come back as mail
    def request_catalog(self, ids):
        ids = [i for i in dict.fromkeys(ids) if re.fullmatch(r"[A-Za-z0-9._-]{1,40}", i)]
        if not ids:
            raise WinlinkError("Pick at least one item.")
        self.wl.start_pat()
        for i in range(0, len(ids), 10):
            self.wl.compose("INQUIRY", "REQUEST", "\n".join(ids[i:i + 10]))

    def catalog(self):
        """The short list, or the full one if Winlink has mailed it."""
        self.wl.start_pat()
        for box in ("in", "archive"):
            for m in sorted(self.wl.mailbox(box), key=lambda x: x["date"], reverse=True):
                if "SERVICE" in m["from"].upper() or "INQUIRY" in m["subject"].upper():
                    rows = parse_catalog(self.wl.read(box, m["mid"], mark=False)["body"])
                    if len(rows) > 20:
                        return {"items": rows, "full": True, "date": m["date"]}
        return {"items": CATALOG, "full": False, "date": ""}

    def request_grib(self, p):
        """Saildocs turns a line of text into a small weather file by return mail."""
        n = {k: float(p[k]) for k in ("north", "south", "west", "east")}
        if not (-90 <= n["south"] < n["north"] <= 90 and -180 <= n["west"] < n["east"] <= 180):
            raise WinlinkError("Check the area: north above south, west left of east.")
        ns = lambda v: f"{abs(round(v))}{'N' if v >= 0 else 'S'}"
        ew = lambda v: f"{abs(round(v))}{'E' if v >= 0 else 'W'}"
        step, hours = max(0.25, min(5, float(p["step"]))), max(6, min(192, int(p["hours"])))
        items = [i for i in p["items"] if i in ("PRMSL", "WIND", "RAIN", "AIRTMP", "HGT500", "WAVES")] or ["PRMSL", "WIND"]
        line = (f"send GFS:{ns(n['north'])},{ns(n['south'])},{ew(n['west'])},{ew(n['east'])}|{step:g},{step:g}|"
                f"0,6..{hours}|{','.join(items)}")
        pts = ((n["north"] - n["south"]) / step + 1) * ((n["east"] - n["west"]) / step + 1) * (hours / 6 + 1) * len(items)
        if not p.get("preview"):
            self.wl.start_pat()
            self.wl.compose("query@saildocs.com", "GRIB request", line)
        return {"line": line, "bytes": round(pts * 1.3)}

    def notify(self, title, text):
        if self.cfg["notify"] and not config.TESTING:
            tools.notify(title, text)


def parse_catalog(text):
    """Winlink's LIST reply: a table with CATEGORY, INQUIRY_ID, sizes or dates, then SUBJECT."""
    rows, on = [], False
    for line in text.splitlines()[:6000]:
        u = line.upper()
        if "CATEGORY" in u and "INQUIRY_ID" in u:
            on = True
            continue
        w = line.replace("|", " ").replace("\t", " ").split()
        if not on or len(w) < 3 or not all(re.fullmatch(r"[A-Za-z0-9._-]{2,40}", x) for x in w[:2]):
            continue
        rest = [x for i, x in enumerate(w[2:]) if not (i < 3 and re.fullmatch(r"[\d,]+|\d{4}/\d\d/\d\d|\d\d:\d\d(:\d\d)?", x))]
        rows.append([w[0], w[1], " ".join(rest)[:120]])
    return rows
