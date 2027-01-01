"""Meshtastic: small LoRa radios that pass short messages along to each other. Grayline works one over USB, Bluetooth or the network.
No ham license is needed on its usual bands. Grayline sends a message only when someone presses Send; the device also announces itself on its own schedule."""
import base64
import collections
import os
import random
import re
import sqlite3
import threading
import time

from .. import config
from ..places import ll_to_grid, path
from . import mesh_links, mesh_wire as wire
from .ble import LinkError
from .mesh_table import ENUMS, MESSAGES, SECTIONS

ALL, LINK_URL, MOST = 0xFFFFFFFF, "https://meshtastic.org/e/#", 200
DEFAULTS = {"devices": [], "last": "", "auto": True, "tell": False}
TEXT, POSITION, NODEINFO, ROUTING, ADMIN, TELEMETRY, TRACE = 1, 3, 4, 5, 6, 67, 70
ROWS = {r["n"]: (s, r) for s in SECTIONS for r in s["rows"]}
# Bits a build sets when it was made without a part. Those settings would do nothing.
LEFT_OUT = {k: 1 << i for i, k in enumerate(("mqtt", "serial", "external_notification", "store_forward", "range_test", "telemetry", "canned_message", "audio", "remote_hardware", "neighbor_info",
                                             "ambient_lighting", "detection_sensor", "paxcounter", "bluetooth", "network", "statusmessage", "traffic_management", "tak", "mesh_beacon"))}
OWNER = {5001: ("long_name", "Name", "What other people see", 39), 5002: ("short_name", "Short name", "Up to four letters, shown on small screens and maps", 4)}
WHY = {1: "No way there was found.", 3: "No answer.", 5: "Nobody nearby repeated it. Check the antenna and region.", 6: "They don't share that channel.", 7: "It's too long.", 8: "No answer.",
       9: "This region's airtime limit was reached. Try again later.", 34: "Their key has changed, so it couldn't be encrypted for them.", 35: "They don't have your device's key yet. Try again after they've heard it.",
       38: "Too many messages at once. Wait a moment.", 39: "Your device doesn't have their key yet, so it can't send privately."}
version = lambda s: tuple(int(x) for x in re.findall(r"\d+", s or "")[:3])
nid = lambda n: f"!{n:08x}"


class Mesh:
    def __init__(self, folder, here, log, tasks, sim=False, taken=lambda: (), make=None):
        self.here, self.log, self.tasks, self.sim, self.taken = here, log, tasks, sim, taken
        kept = config.load_json("mesh.json", {})
        self.set = {**DEFAULTS, **{k: v for k, v in kept.items() if k in DEFAULTS}}
        if make is None and sim:
            from .mesh_sim import SimMesh
            make = lambda kind, where, a, b, pin: SimMesh(a, b)
            self.set = {**DEFAULTS, "devices": [{"id": "sim", "kind": "usb", "where": "sim", "name": "Pretend device"}]}
        self.make = make or mesh_links.make
        self.db = sqlite3.connect(folder / "mesh.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE IF NOT EXISTS msg(id INTEGER PRIMARY KEY, t REAL, mine INT, conv TEXT, frm INT, name TEXT, text TEXT, pid INT, state TEXT, info TEXT, seen INT, emoji INT DEFAULT 0, reply INT DEFAULT 0)")
        self.lock, self._say, self._work, self.quit = threading.RLock(), threading.Lock(), threading.Lock(), threading.Event()
        self.link = self.device = None
        self.want, self.busy, self.msg, self.retry_at, self.heard_at, self.beat = False, False, "", 0.0, 0.0, 0.0
        self.pin, self.pending, self.traces, self.found, self.notes = None, {}, {}, None, collections.deque(maxlen=12)
        self._blank()
        threading.Thread(target=self._loop, daemon=True).start()
        if self.set["auto"] and self.set["last"] and not sim and any(d["id"] == self.set["last"] for d in self.set["devices"]):
            self.device, self.want = self._device(self.set["last"]), True

    def _blank(self):
        self.ready, self.me, self.meta, self.nodes, self.channels, self.conf, self._wanted = False, 0, {}, {}, {}, {"config": {}, "module": {}}, 0
        self.key = b""

    def save(self, **v):
        self.set.update(v)
        if not self.sim:
            config.save_json("mesh.json", self.set)

    def q(self, sql, *a):
        with self.lock, self.db:
            return [dict(r) for r in self.db.execute(sql, a)]

    # ---- finding and connecting
    def find(self):
        """Looks on USB, the network and Bluetooth at once."""
        if self.sim:
            self.found = {"devices": [{"kind": "usb", "where": "sim", "name": "Pretend device", "sure": True}], "ble": ""}
            return self.found
        self.tasks.set("mesh", "Meshtastic", "Looking for devices on USB, Bluetooth and the network")
        net, ble = [], [([], "")]
        T = [threading.Thread(target=lambda: net.extend(mesh_links.network())), threading.Thread(target=lambda: ble.append(mesh_links.bluetooth()))]
        try:
            for t in T: t.start()
            usb = mesh_links.usb(self.taken())
            for t in T: t.join(30)
            L = usb + net + ble[-1][0]
            self.found = {"devices": L, "ble": ble[-1][1]}
            return self.found
        finally:
            n = len(self.found["devices"]) if self.found else 0
            self.tasks.end("mesh", f"Found {n}." if n else "No devices were found.", ok=bool(n))

    def _device(self, i):
        d = next((d for d in self.set["devices"] if d["id"] == i), None)
        if not d:
            raise LinkError("That device isn't saved any more.")
        return d

    def connect(self, kind="", where="", name="", pin=None, id=""):
        """A saved device by id, or a new one by where it is. Only one at a time."""
        if id:
            d = self._device(id)
        else:
            where = str(where).strip()
            if kind not in ("usb", "ble", "net") or not where or kind == "net" and not re.fullmatch(r"[\w.-]+(:\d{1,5})?", where):
                raise LinkError("Write the address like 192.168.1.50 or meshtastic.local.")
            d = {"id": "sim" if self.sim else f"{kind} {where}", "kind": kind, "where": where, "name": str(name)[:60] or where}
        if pin and not re.fullmatch(r"\d{4,6}", str(pin)):
            raise LinkError("The PIN is up to six digits.")
        if self.link and self.device and (self.device["id"] != d["id"] or not self.link.connected):
            self.disconnect()
        self.device, self.pin = d, pin or None
        self._open()

    def _open(self):
        if self.ready and self.link and self.link.connected:
            return
        if not self._work.acquire(blocking=False):
            raise LinkError("Already connecting. One moment.")
        d = self.device
        if d["kind"] == "usb" and d["where"] in self.taken():
            self._work.release()
            raise LinkError("That port belongs to your HF or VHF radio, so Grayline won't open it for Meshtastic.")
        self.want, self.busy, self.msg = True, True, f"Connecting to {d['name']}"
        self.tasks.set("mesh", "Meshtastic", self.msg)
        try:
            self._blank()
            self.link = link = self.make(d["kind"], d["where"], lambda b: self._from(link, b), lambda: self._lost(link), self.pin)
            link.connect(d["where"] if d["kind"] == "ble" else None)
            self._ask_all()
            while not self.ready:
                if time.time() - self.heard_at > (20 if self.me else 10):
                    raise LinkError("It connected, but it doesn't answer like a Meshtastic device. Check that Meshtastic is on it, and close other programs that use it." if not self.me else "The device stopped before it sent everything. Try again.")
                if not link.connected or not self.want:
                    raise LinkError("The connection closed. Another app may be using the device." if self.want else "Stopped.")
                time.sleep(.05)
            self._admin(set_time_only=int(time.time()))             # many have no clock of their own
            me = self.nodes.get(self.me, {})
            d = {**d, "name": me.get("long") or d["name"]}
            self.device = d
            self.save(devices=[d] + [x for x in self.set["devices"] if x["id"] != d["id"]], last=d["id"])
            self.msg, self.pin = "", None
            self.tasks.end("mesh", f"Connected to {d['name']}.")
        except LinkError as e:
            self._shut()
            self.want, self.msg = False, str(e)
            self.tasks.end("mesh", str(e), ok=False)
            raise
        finally:
            self.busy = False
            self._work.release()

    def _ask_all(self):
        self._wanted, self.heard_at = random.randrange(1000, 1 << 31), time.time()
        self._put(want_config_id=self._wanted)

    def _shut(self):
        link, self.link = self.link, None
        self.ready = False
        if link:
            link.close()

    def disconnect(self):
        self.want = False
        if self.link and self.ready:
            try:
                self._put(disconnect=True)
            except LinkError:
                pass
        self._shut()
        self.msg = ""
        for i, _ in self.pending.values():
            self._state(i, "Unknown", "Disconnected before an answer came.")
        self.pending.clear()

    def forget(self, i):
        if self.device and self.device["id"] == i:
            self.disconnect()
            self.device = None
        self.save(devices=[d for d in self.set["devices"] if d["id"] != i], last="" if self.set["last"] == i else self.set["last"])

    def close(self):
        self.quit.set()
        self.disconnect()

    def _lost(self, link):
        if link is self.link and self.want:
            self.ready, self.retry_at = False, time.time() + 4
            self.msg = "The device disconnected or is restarting. Trying again."

    def _loop(self):
        while not self.quit.wait(1):
            try:
                self._turn(time.time())
            except LinkError as e:
                self.msg = str(e)
            except Exception as e:
                self.log(f"Meshtastic: {type(e).__name__}: {e}", "error")
                self.quit.wait(5)

    def _turn(self, t):
        if self.want and not self.busy and self.device and not (self.link and self.link.connected) and t >= self.retry_at:
            self.retry_at = t + 15
            try:
                self._open()
            except LinkError:
                self.want = True                        # keep trying until they press Disconnect
            return
        if self.ready and t - self.beat > 240:
            self.beat = t
            self._put(heartbeat={})
        for pid, (i, until) in list(self.pending.items()):
            if t > until:
                self.pending.pop(pid, None)
                self._state(i, "No answer", "")

    # ---- talking to the device
    def _put(self, **m):
        link = self.link
        if not link or not link.connected:
            raise LinkError("Connect a Meshtastic device first.")
        with self._say:
            link.write(wire.encode("ToRadio", m))

    def _need(self):
        if not self.ready:
            raise LinkError("Connect a Meshtastic device first.")

    def _packet(self, to, port, payload=b"", channel=0, answer=False, ack=False, **data):
        pid = random.randrange(1, 1 << 32)
        self._put(packet={"to": to, "id": pid, **({"channel": channel} if channel else {}), **({"want_ack": True} if ack else {}),
                          "decoded": {"portnum": port, "payload": payload, **({"want_response": True} if answer else {}), **data}})
        return pid

    def _admin(self, **m):
        return self._packet(self.me, ADMIN, wire.encode("AdminMessage", {**m, **({"session_passkey": self.key} if self.key else {})}), ack=True)

    def _from(self, link, b):
        if link is not self.link:
            return
        self.heard_at = time.time()
        try:
            m = wire.decode("FromRadio", b)
            with self.lock:
                self._take(m)
        except (wire.WireError, KeyError, TypeError, AttributeError) as e:
            self.log(f"Meshtastic: part of a message from the device couldn't be read ({type(e).__name__}).", "warn")

    def _take(self, m):
        if "my_info" in m: self.me = m["my_info"]["my_node_num"]
        elif "metadata" in m: self.meta = m["metadata"]
        elif "node_info" in m: self._node(m["node_info"])
        elif "config" in m: self.conf["config"].update({k: v for k, v in m["config"].items() if k != "?"})
        elif "moduleConfig" in m: self.conf["module"].update({k: v for k, v in m["moduleConfig"].items() if k != "?"})
        elif "channel" in m: self.channels[m["channel"].get("index", 0)] = m["channel"]
        elif "config_complete_id" in m:
            if m["config_complete_id"] == self._wanted: self.ready, self.msg = True, ""
        elif "packet" in m: self._heard(m["packet"])
        elif m.get("rebooted"):
            threading.Thread(target=self._again, daemon=True).start()           # USB adapters stay connected while the board restarts
        elif "clientNotification" in m:
            n = m["clientNotification"]
            t = n.get("message") or ENUMS["note"].get(n.get("type"), "")
            if t:
                self.notes.append({"t": time.time(), "text": t[:300]})
                self.log(f"Meshtastic device: {t[:300]}", "warn")

    def _again(self):
        time.sleep(.5)
        try:
            self._ask_all()
        except LinkError:
            pass

    def _node(self, d):
        n = self.nodes.setdefault(d["num"], {"num": d["num"], "id": nid(d["num"])})
        if "user" in d: self._user(n, d["user"])
        if "position" in d: self._place(n, d["position"])
        if "device_metrics" in d: self._metrics(n, {"device_metrics": d["device_metrics"]})
        for a, b in (("snr", "snr"), ("last_heard", "last"), ("hops_away", "hops"), ("is_favorite", "fav"), ("is_ignored", "ignored"), ("via_mqtt", "mqtt"), ("channel", "ch")):
            if a in d: n[b] = d[a]
        return n

    def _user(self, n, u):
        n.update(long=u.get("long_name", ""), short=u.get("short_name", ""), hw=ENUMS["hardware"].get(u.get("hw_model", 0), "A newer model"), role=ENUMS["role"].get(u.get("role", 0), ""),
                 key=bool(u.get("public_key")), silent=bool(u.get("is_unmessagable")), user=u)

    def _place(self, n, p):
        la, lo = p.get("latitude_i"), p.get("longitude_i")
        if la is None or lo is None or not la and not lo:
            return
        n["ll"] = [round(la / 1e7, 6), round(lo / 1e7, 6)]
        n["grid"], n["placed"], n["alt"] = ll_to_grid(*n["ll"]), p.get("time") or time.time(), p.get("altitude")
        h = self.here()
        if h:
            n["km"], n["deg"] = path(h, n["ll"])

    def _metrics(self, n, t):
        d, e = t.get("device_metrics", {}), t.get("environment_metrics", {})
        for a, b in (("battery_level", "battery"), ("voltage", "volts"), ("channel_utilization", "busy"), ("air_util_tx", "air"), ("uptime_seconds", "up")):
            if a in d: n[b] = d[a]
        for a, b in (("temperature", "temp"), ("relative_humidity", "humidity"), ("barometric_pressure", "pressure")):
            if a in e: n[b] = round(e[a], 1)

    def _heard(self, p):
        d, frm = p.get("decoded"), p.get("from", 0) or self.me
        if not d:
            return                                      # encrypted for somebody else
        port, body = d.get("portnum", 0), d.get("payload", b"")
        n = self.nodes.setdefault(frm, {"num": frm, "id": nid(frm)})
        if frm != self.me:
            n["last"] = time.time()
            if "rx_snr" in p: n["snr"] = p["rx_snr"]
            if p.get("hop_start"): n["hops"] = max(0, p["hop_start"] - p.get("hop_limit", 0))
            n["mqtt"] = bool(p.get("via_mqtt"))
        if port == ROUTING: self._answer(p, frm, wire.decode("Routing", body), d.get("request_id", 0))
        elif port == TEXT and frm != self.me: self._text(p, d, n, body.decode("utf-8", "replace"))
        elif port == NODEINFO: self._user(n, wire.decode("User", body))
        elif port == POSITION: self._place(n, wire.decode("Position", body))
        elif port == TELEMETRY: self._metrics(n, wire.decode("Telemetry", body))
        elif port == TRACE and d.get("request_id"): self._route(frm, wire.decode("RouteDiscovery", body))
        elif port == ADMIN:
            a = wire.decode("AdminMessage", body)
            if a.get("session_passkey"): self.key = a["session_passkey"]

    def _answer(self, p, frm, r, pid):
        err, at = r.get("error_reason", 0), self.pending.get(pid)
        if pid in self.traces and err:
            self.traces[pid].update(done=True, text=WHY.get(err, ENUMS["error"].get(err, "")))
        if not at or "route_request" in r or "route_reply" in r:
            return
        i, to = at[0], self.q("SELECT conv FROM msg WHERE id=?", at[0])[0]["conv"]
        if err:
            self._state(i, "Not sent" if err != 5 else "No answer", WHY.get(err, ENUMS["error"].get(err, f"Error {err}.")))
        elif to[0] == "c":
            self._state(i, "Passed on", "")             # someone else's device repeated it
        elif frm != self.me:
            self._state(i, "Delivered", "")
        else:
            return self._state(i, "Passed on", "")      # a neighbor has it; their own answer may still come
        self.pending.pop(pid, None)

    def _state(self, i, s, info):
        self.q("UPDATE msg SET state=?, info=? WHERE id=?", s, info, i)

    def _text(self, p, d, n, text):
        to = p.get("to", ALL)
        conv = f"c{p.get('channel', 0)}" if to == ALL else f"n{n['num']}"
        if self.q("SELECT id FROM msg WHERE mine=? AND frm=? AND pid=?", self.me, n["num"], p.get("id", 0)):
            return
        who = n.get("long") or n["id"]
        self.q("INSERT INTO msg(t,mine,conv,frm,name,text,pid,state,info,seen,emoji,reply) VALUES(?,?,?,?,?,?,?,?,?,0,?,?)", time.time(), self.me, conv, n["num"], who, text[:600], p.get("id", 0), "Received", "", int(bool(d.get("emoji"))), d.get("reply_id", 0))
        if conv[0] == "n" or self.set["tell"]:
            self.log(f"Mesh message from {who}: {text}", "alert")

    def _route(self, frm, r):
        """The way there and back, with how well each hop was heard."""
        name = lambda x: self.nodes.get(x, {}).get("long") or (nid(x) if x != ALL else "one that didn't say")
        def line(a, mid, b, snr):
            out = [name(a)]
            for i, x in enumerate([*mid, b]):
                s = snr[i] if i < len(snr) else -128
                out.append(name(x) + (f" ({s / 4:g} dB)" if s != -128 else ""))
            return " to ".join(out)
        t = next((t for t in reversed(list(self.traces.values())) if t["num"] == frm and not t["done"]), None)
        if t:
            t.update(done=True, there=line(self.me, r.get("route", []), frm, r.get("snr_towards", [])), back=line(frm, r.get("route_back", []), self.me, r.get("snr_back", [])) if r.get("snr_back") else "", text="")

    # ---- what the person does
    def send(self, conv, text, reply=0):
        self._need()
        text, m = str(text).strip(), re.fullmatch(r"([cn])(\d+)", str(conv))
        if not text:
            raise LinkError("Write a message first.")
        if len(text.encode()) > MOST:
            raise LinkError(f"That's too long. Meshtastic messages hold {MOST} letters, and fewer with emoji or accents.")
        if not m:
            raise LinkError("Choose who it's for.")
        if not self.region():
            raise LinkError("Choose the device's region first. It can't transmit without one.")
        n, direct = int(m[2]), m[1] == "n"
        if not direct and not self.channels.get(n, {}).get("role"):
            raise LinkError("That channel isn't on this device.")
        if direct and n == self.me:
            raise LinkError("That's this device.")
        with self.lock:                                 # so an instant answer finds the message already listed
            pid = self._packet(n if direct else ALL, TEXT, text.encode(), self.nodes.get(n, {}).get("ch", 0) if direct else n, ack=True, **({"reply_id": int(reply)} if reply else {}))
            me = self.nodes.get(self.me, {})
            self.q("INSERT INTO msg(t,mine,conv,frm,name,text,pid,state,info,seen,reply) VALUES(?,?,?,?,?,?,?,?,?,1,?)", time.time(), self.me, conv, self.me, me.get("long", ""), text, pid, "Sending", "", int(reply))
            self.pending[pid] = (self.q("SELECT MAX(id) AS i FROM msg")[0]["i"], time.time() + 180)

    def node(self, n, do):
        """One thing about one station."""
        self._need()
        n = int(n)
        if n not in self.nodes:
            raise LinkError("That station isn't in the list any more.")
        N = self.nodes[n]
        if do in ("trace", "where", "who") and not self.region():
            raise LinkError("Choose the device's region first. It can't transmit without one.")
        if do == "trace":
            last = max([t["t"] for t in self.traces.values()], default=0)
            if time.time() - last < 30:
                raise LinkError(f"The mesh allows one route check every 30 seconds. Wait {round(30 - time.time() + last) or 1} more.")
            pid = self._packet(n, TRACE, b"", N.get("ch", 0), answer=True)
            self.traces = {**dict(list(self.traces.items())[-20:]), pid: {"num": n, "t": time.time(), "done": False, "text": "", "there": "", "back": ""}}
        elif do == "where": self._packet(n, POSITION, b"", N.get("ch", 0), answer=True)
        elif do == "who": self._packet(n, NODEINFO, wire.encode("User", self.nodes.get(self.me, {}).get("user", {})), N.get("ch", 0), answer=True)
        elif do in ("fav", "unfav"): self._admin(**{"set_favorite_node" if do == "fav" else "remove_favorite_node": n}); N["fav"] = do == "fav"
        elif do in ("ignore", "unignore"): self._admin(**{"set_ignored_node" if do == "ignore" else "remove_ignored_node": n}); N["ignored"] = do == "ignore"
        elif do == "remove":
            if n == self.me: raise LinkError("That's this device.")
            self._admin(remove_by_nodenum=n); self.nodes.pop(n, None)
        else: raise LinkError("Unknown.")

    def power(self, do):
        self._need()
        if do == "restart": self._admin(reboot_seconds=3)
        elif do == "off":
            if not self.meta.get("canShutdown"): raise LinkError("This device can't turn itself off. Use its switch.")
            self._admin(shutdown_seconds=3); self.want = False
        elif do == "forget_nodes": self._admin(nodedb_reset=True)
        elif do == "reset": self._admin(factory_reset_config=1)
        else: raise LinkError("Unknown.")
        self.log({"restart": "The Meshtastic device is restarting.", "off": "The Meshtastic device is turning off.", "forget_nodes": "The device is clearing its list of stations.", "reset": "The device is going back to factory settings."}[do], "warn")

    # ---- its settings, each with a number that never changes
    def region(self):
        return self.conf["config"].get("lora", {}).get("region", 0)

    def _have(self, s, r):
        fw = version(self.meta.get("firmware_version"))
        return s["key"] in self.conf[s["kind"]] and not self.meta.get("excluded_modules", 0) & LEFT_OUT.get(s["key"], 0) and not (r.get("since") and fw < version(r["since"]))

    def settings(self):
        if not self.ready:
            return []
        me = self.nodes.get(self.me, {}).get("user", {})
        out = [{"key": "owner", "name": "Name", "rows": [{"n": n, "label": a, "more": b, "kind": "text", "max": c, "value": me.get(k, "")} for n, (k, a, b, c) in OWNER.items()]}]
        for s in SECTIONS:
            have, rows = self.conf[s["kind"]].get(s["key"], {}), []
            for r in s["rows"]:
                if not self._have(s, r): continue
                v = have.get(r["key"])
                if r["kind"] == "bytes": v = ", ".join(base64.b64encode(x).decode() for x in (v if r.get("many") else [v] if v else []) or [])
                elif r.get("many"): v = ", ".join(map(str, v or []))
                elif v is None: v = {"bool": False, "text": ""}.get(r["kind"], 0)
                if r.get("secret"): r, v = {**r, "saved": bool(v)}, ""
                rows.append({**r, "value": v, **({"fixed": 1} if r["key"] in ("public_key", "private_key") else {})})
            if rows: out.append({"key": s["key"], "name": s["name"], "rows": rows})
        return out

    def _check(self, r, v):
        k, name = r["kind"], r["label"]
        try:
            if r.get("many"):
                L = [x for x in re.split(r"[,\s]+", str(v)) if x]
                if len(L) > r["many"]: raise LinkError(f"{name} holds {r['many']} at most.")
                if k != "bytes": return [int(x) for x in L]
                L = [base64.b64decode(x, validate=True) for x in L]
                if any(len(x) != 32 for x in L): raise ValueError
                return L
            if k == "bool": return bool(v)
            if k == "text":
                if len(str(v).encode()) > r["max"]: raise LinkError(f"{name} holds {r['max']} letters at most.")
                return str(v)
            x = float(v) if k == "float" else int(float(v))
        except (ValueError, OverflowError):
            raise LinkError(f"{name} can't be set to that.") from None
        if k == "enum" and x not in [o[0] for o in r["options"]]: raise LinkError(f"{name} doesn't have that choice.")
        if x and not r.get("lo", x) <= x <= r.get("hi", x): raise LinkError(f"{name} goes from {r.get('lo', 0):g} to {r.get('hi', 0):g}{' ' + r['unit'] if r.get('unit') else ''}.")
        return x

    def change(self, changes):
        """{number: value}. Checked together first, then sent as one change, because the device restarts to use it."""
        self._need()
        new, user = {}, {}
        for n, v in changes.items():
            n = int(n)
            if n in OWNER:
                k, label, _, most = OWNER[n]
                if not str(v).strip() or len(str(v).strip().encode()) > most: raise LinkError(f"{label} needs 1 to {most} letters.")
                user[k] = str(v).strip()
                continue
            s, r = ROWS.get(n, (None, None))
            if not r or not self._have(s, r): raise LinkError(f"This device has no setting {n}.")
            if r["key"] in ("public_key", "private_key"): raise LinkError("The device makes its own keys.")
            new.setdefault((s["kind"], s["key"]), {})[r["key"]] = self._check(r, v)
        if new.get(("config", "security"), {}).get("is_managed") and not (new["config", "security"].get("admin_key") or self.conf["config"]["security"].get("admin_key")):
            raise LinkError("A managed device ignores this app. Save an admin key first, or you'd lock yourself out.")
        self._admin(begin_edit_settings=True)
        for (kind, key), v in new.items():
            whole = {**self.conf[kind][key], **v}
            self._admin(**{"set_config" if kind == "config" else "set_module_config": {key: whole}})
            self.conf[kind][key] = whole
        if user:
            n = self.nodes[self.me]
            whole = {**n.get("user", {}), **user}
            self._admin(set_owner={k: x for k, x in whole.items() if k != "macaddr"})
            self._user(n, whole)
        self._admin(commit_edit_settings=True)
        self.log(f"Saved {len(changes)} setting{'s' * (len(changes) != 1)} to the Meshtastic device.", "good")
        self._settle()

    def _settle(self):
        """Read everything back a little later, in case the device kept something else."""
        def f():
            time.sleep(.3 if self.sim else 6)
            if self.ready: self._again()
        threading.Thread(target=f, daemon=True).start()

    def place(self, ll):
        self._need()
        if ll is None: self._admin(remove_fixed_position=True)
        else:
            la, lo = max(-90.0, min(90.0, float(ll[0]))), max(-180.0, min(180.0, float(ll[1])))
            self._admin(set_fixed_position={"latitude_i": round(la * 1e7), "longitude_i": round(lo * 1e7), "time": int(time.time())})
        self._settle()

    # ---- channels
    def _preset(self):
        lora = self.conf["config"].get("lora", {})
        name = next((o[1] for o in ROWS[5602][1]["options"] if o[0] == lora.get("modem_preset", 0)), "")
        return re.sub(r" Range - | - ", "", name) if lora.get("use_preset") else "Custom"

    def _title(self, c):
        return c.get("settings", {}).get("name") or (self._preset() if c.get("role") == 1 else f"Channel {c.get('index', 0)}")

    def channel_list(self):
        def lock(k): return "None" if not k or k == b"\0" else "Shared by everyone" if len(k) == 1 else "Private"
        return [{"i": i, "name": self._title(c), "own": c.get("settings", {}).get("name", ""), "main": c["role"] == 1, "lock": lock(c.get("settings", {}).get("psk", b"")), "up": bool(c.get("settings", {}).get("uplink_enabled")),
                 "down": bool(c.get("settings", {}).get("downlink_enabled")), "where": c.get("settings", {}).get("module_settings", {}).get("position_precision", 0)} for i, c in sorted(self.channels.items()) if c.get("role")]

    def _write_channels(self, L):
        """L: the settings of each channel in order, the main one first. The rest are cleared."""
        self._admin(begin_edit_settings=True)
        for i in range(max(8, len(self.channels))):
            c = {"index": i, "role": (1 if i == 0 else 2) if i < len(L) else 0, "settings": L[i] if i < len(L) else {}}
            if i < len(L) or self.channels.get(i, {}).get("role"):
                self._admin(set_channel=c)
            self.channels[i] = c
        self._admin(commit_edit_settings=True)
        self._settle()

    def _used(self):
        return [c.get("settings", {}) for _, c in sorted(self.channels.items()) if c.get("role")]

    def channel(self, i, name, key="", up=False, down=False, where=0):
        """key: "" keeps it, "new" makes a private one, "open" is the one everyone has, or base64 text from someone else. i None adds one."""
        self._need()
        L, name = self._used(), str(name).strip()
        if len(name.encode()) > 11: raise LinkError("A channel name holds 11 letters at most.")
        if i is None:
            if len(L) >= 8: raise LinkError("The device holds 8 channels. Remove one first.")
            if not name: raise LinkError("Give the channel a name.")
            i, key = len(L), key or "new"
            L.append({})
        i = int(i)
        if not 0 <= i < len(L): raise LinkError("That channel isn't on this device.")
        s = {**L[i], "name": name, "uplink_enabled": bool(up), "downlink_enabled": bool(down), "module_settings": {**L[i].get("module_settings", {}), "position_precision": max(0, min(32, int(where)))}}
        if key == "new": s["psk"] = os.urandom(32)
        elif key == "open": s["psk"] = b"\1"
        elif key:
            try:
                s["psk"] = base64.b64decode(key.strip(), validate=True)
                if len(s["psk"]) not in (1, 16, 32): raise ValueError
            except ValueError: raise LinkError("That key isn't complete. Copy the whole thing, including any = at the end.") from None
        L[i] = s
        self._write_channels(L)

    def channel_remove(self, i):
        self._need()
        L = self._used()
        if int(i) == 0: raise LinkError("The main channel can't be removed. Change it instead.")
        if not 0 < int(i) < len(L): raise LinkError("That channel isn't on this device.")
        del L[int(i)]
        self._write_channels(L)

    def share(self, only=None):
        """The link the phone apps use. It holds the channels' keys."""
        self._need()
        L = self._used() if only is None else [self._used()[int(only)]]
        b = wire.encode("ChannelSet", {"settings": L, **({"lora_config": self.conf["config"]["lora"]} if only is None else {})})
        return LINK_URL + base64.urlsafe_b64encode(b).decode().rstrip("=") + ("?add=true" if only is not None else "")

    def read_link(self, url):
        x = re.sub(r"\?.*$", "", str(url).strip().split("#", 1)[-1])
        try:
            d = wire.decode("ChannelSet", base64.urlsafe_b64decode(x + "=" * (-len(x) % 4)))
            if "#" not in str(url) or not d.get("settings") or len(d["settings"]) > 8: raise ValueError
        except (ValueError, IndexError):
            raise LinkError("That isn't a complete Meshtastic channel link. It starts with https://meshtastic.org/e/") from None
        return d

    def join(self, url, replace=False):
        """Adds someone's channels, or takes theirs in place of this device's. The region, power and hops stay as they are."""
        self._need()
        d, L = self.read_link(url), self._used()
        if not replace:
            new = [s for s in d["settings"] if not any((s.get("name"), s.get("psk")) == (x.get("name"), x.get("psk")) for x in L)]
            if not new: raise LinkError("Those channels are already on this device.")
            if len(L) + len(new) > 8: raise LinkError(f"The device holds 8 channels and has {len(L)}. Remove some first.")
            return self._write_channels(L + new)
        lora = d.get("lora_config")
        if lora:
            keep = {**self.conf["config"]["lora"], **{k: lora.get(k, 0) for k in ("use_preset", "modem_preset", "bandwidth", "spread_factor", "coding_rate", "channel_num")}}
            self._admin(set_config={"lora": keep})
            self.conf["config"]["lora"] = keep
        self._write_channels(d["settings"])

    # ---- for the page
    def unread(self):
        return self.q("SELECT COUNT(*) AS n FROM msg WHERE seen=0 AND mine=?", self.me)[0]["n"] if self.me else 0

    def state(self):
        me = self.nodes.get(self.me, {})
        return {"ready": self.ready, "want": self.want, "busy": self.busy, "msg": self.msg, "devices": self.set["devices"], "now": self.device and self.device["id"], "auto": self.set["auto"], "tell": self.set["tell"],
                "me": {k: me.get(k) for k in ("num", "id", "long", "short", "hw", "battery", "volts", "busy", "air", "ll", "grid")}, "fw": self.meta.get("firmware_version", ""), "can_off": bool(self.meta.get("canShutdown")),
                "region": self.region(), "regions": ROWS[5607][1]["options"], "send": self.conf["config"].get("lora", {}).get("tx_enabled", False), "preset": self._preset() if self.ready else "", "unread": self.unread(), "nodes": len(self.nodes), "notes": list(self.notes)}

    def get(self, what, q):
        if what == "mesh": return self.state()
        if what == "mesh_found": return self.found or {"devices": [], "ble": ""}
        if what == "mesh_set": return {"ready": self.ready, "sections": self.settings()}
        if what == "mesh_channels": return {"channels": self.channel_list() if self.ready else []}
        if what == "mesh_nodes":
            with self.lock:
                L = [{k: v for k, v in n.items() if k != "user"} for n in self.nodes.values() if n["num"] != self.me]
            return {"nodes": sorted(L, key=lambda n: (not n.get("fav"), -(n.get("last") or 0))), "traces": list(self.traces.values())[-20:][::-1]}
        if what == "mesh_chat":
            conv = q.get("conv", "c0")
            new = {r["conv"]: r["n"] for r in self.q("SELECT conv, COUNT(*) AS n FROM msg WHERE seen=0 AND mine=? GROUP BY conv", self.me)}
            last = {r["conv"]: r["t"] for r in self.q("SELECT conv, MAX(t) AS t FROM msg WHERE mine=? GROUP BY conv", self.me)}
            L = [{"id": f"c{c['i']}", "name": c["name"], "lock": c["lock"], "new": new.get(f"c{c['i']}", 0)} for c in (self.channel_list() if self.ready else [])]
            L += [{"id": k, "name": self.nodes.get(int(k[1:]), {}).get("long") or nid(int(k[1:])), "new": new.get(k, 0), "t": t} for k, t in sorted(last.items(), key=lambda x: -x[1]) if k[0] == "n"]
            return {"talks": L, "messages": self.q("SELECT * FROM msg WHERE mine=? AND conv=? ORDER BY id DESC LIMIT 300", self.me, conv)[::-1]}
        raise ValueError("not found")

    def act(self, a, p):
        if a == "mesh_find": return self.find()
        elif a == "mesh_connect": self.connect(p.get("kind", ""), p.get("where", ""), p.get("name", ""), p.get("pin"), p.get("id", ""))
        elif a == "mesh_disconnect": self.disconnect()
        elif a == "mesh_forget": self.forget(p["id"])
        elif a == "mesh_send": self.send(p["conv"], p["text"], p.get("reply", 0))
        elif a == "mesh_seen": self.q("UPDATE msg SET seen=1 WHERE mine=? AND conv=? AND seen=0", self.me, str(p["conv"]))
        elif a == "mesh_clear": self.q("DELETE FROM msg WHERE mine=? AND conv=?", self.me, str(p["conv"]))
        elif a == "mesh_node": self.node(p["num"], p["do"])
        elif a == "mesh_power": self.power(p["do"])
        elif a == "mesh_change": self.change(p["changes"])
        elif a == "mesh_place": self.place(p.get("ll"))
        elif a == "mesh_channel": self.channel(p.get("i"), p.get("name", ""), p.get("key", ""), p.get("up"), p.get("down"), p.get("where", 0))
        elif a == "mesh_channel_remove": self.channel_remove(p["i"])
        elif a == "mesh_share": return {"url": self.share(p.get("only"))}
        elif a == "mesh_read": return {"names": [s.get("name") or "The main channel" for s in self.read_link(p["url"])["settings"]]}
        elif a == "mesh_join": self.join(p["url"], bool(p.get("replace")))
        elif a == "mesh_app": self.save(**{k: bool(p[k]) for k in ("auto", "tell") if k in p})
        else: raise ValueError("unknown action")
        return {}
