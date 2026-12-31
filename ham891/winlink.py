"""Runs a private Pat and the ARDOP modem, and drives them. The user's own Pat config is only read."""
import json
import os
import pathlib
import socket
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import audio, config, guard, tools, ws

HOME = pathlib.Path.home()


class WinlinkError(Exception):
    pass


class NoAccount(WinlinkError):
    """Every gateway would say the same, so there's no use trying the next one."""


def port_open(port):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def stop(p, wait=4):
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(wait)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


class Winlink:
    def __init__(self, log, http=8097, tnc=8515, mbox=None, source=None, ardop_cmd=None, env=None, sim=False):
        self.log, self.http, self.tnc, self.env = log, http, tnc, env
        self.mbox = mbox or (config.DIR / "mailbox" if sys.platform == "win32" else HOME / ".local/share/pat/mailbox")
        self.source = source or HOME / ".config/pat/config.json"
        self.ardop_cmd = ardop_cmd              # only the tests and the pretend radio set this
        self._key_args, self.rig, self.who = [], None, None
        self._with = (None, 0)                   # the radio link Pat keys through, when it does the keying
        self.sim = sim
        self.pat = self.modem = None
        self._pos = 0
        self.on_event = lambda m: None      # progress and prompts from Pat
        self._live, self._refused, self.direct = threading.Event(), "", False
        self.radio_only, self.listen = False, False
        self._how = None
        self._start = threading.Lock()

    def wire(self, key_args, rig):
        """How the modem keys the radio: its own arguments, or a Hamlib radio that Pat keys for it."""
        self._key_args, self.rig = key_args, rig

    def identify(self, call, grid):
        self.who = {"mycall": call, "locator": grid}
        self._how = None                        # the next start reads the new details

    def pat_call(self):
        """The callsign in the person's own Pat settings, if there are any."""
        try:
            return str(json.loads(pathlib.Path(self.source).read_text(encoding="utf-8")).get("mycall") or "").upper()
        except (OSError, ValueError, AttributeError):
            return ""

    def settings(self):
        """The person's own Pat settings if they have some, otherwise what Setup knows."""
        try:
            c = json.loads(pathlib.Path(self.source).read_text(encoding="utf-8"))
            if c.get("mycall") and (not self.who or c["mycall"].upper() == self.who["mycall"]):
                return c                        # someone else's settings on this computer would send with their callsign
        except (OSError, ValueError, AttributeError):
            pass
        if not self.who or not self.who["mycall"]:
            raise WinlinkError("Enter your callsign in Settings, Setup to use Winlink.")
        return {**self.who, "secure_login_password": config.winlink().get("password", ""), "auxiliary_addresses": [], "version_reporting_disabled": True,
                "connect_aliases": {"telnet": "telnet://{mycall}:CMSTelnet@cms.winlink.org:8772/wl2k"}, "listen": [], "telnet": {"listen_addr": ":8774", "password": ""}}

    # -- Pat
    def start_pat(self):
        with self._start:
            self._start_pat()

    def _start_pat(self):
        how = (self.radio_only, self.listen, self._with)
        if self.pat and self.pat.poll() is None:
            if how == self._how:
                return
            stop(self.pat)                  # a different way of running was asked for
            for _ in range(30):
                if not port_open(self.http):
                    break
                time.sleep(0.1)
        self._how = how
        c = self.settings()
        keyed = bool(self._with[0])
        c["hamlib_rigs"] = {"grayline": {"address": f"127.0.0.1:{self._with[0]}", "network": "tcp"}} if keyed else {}
        c["listen"] = c.get("listen", []) if self.env else ["ardop"] if self.listen else []     # only when asked
        c["schedule"] = {}
        if self.sim:
            c["secure_login_password"] = ""
        c.setdefault("ardop", {}).update(addr=f"localhost:{self.tnc}", rig="grayline" if keyed else "", ptt_ctrl=keyed, beacon_interval=0)
        cfg = config.DIR / f"pat-config-{self.http}.json"
        config._write(cfg, json.dumps(c, indent=1))
        if port_open(self.http):
            raise WinlinkError(f"Port {self.http} is in use. Is the app already open?")
        self.patlog = config.DIR / f"pat-{self.http}.log"
        if not self.env and not tools.find("pat"):
            raise WinlinkError("Winlink needs the free Pat program. Settings, Setup, Extras has the link.")
        self.pat = tools.popen(["pat", "--config", str(cfg), "--mbox", str(self.mbox), "--log", str(self.patlog),
                                     "--event-log", str(config.DIR / f"pat-events-{self.http}.json"),
                                     *(["--radio-only"] if self.radio_only else []),
                                     "http", "-a", f"localhost:{self.http}"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self.env)
        self._pos = 0
        self._live.clear()
        for _ in range(60):
            if port_open(self.http):
                p = self.pat
                threading.Thread(target=self._watch, args=(p,), daemon=True).start()
                return
            if self.pat.poll() is not None:
                break
            time.sleep(0.1)
        raise WinlinkError("Pat didn't start.")

    def _event(self, m):
        self._live.set()
        p = m.get("Prompt")
        if p and p.get("kind") in ("pre-account-activation", "password"):
            return {"prompt_response": {"id": p.get("id"), "value": self._account(p["kind"])}}
        self.on_event(m)

    def _account(self, kind):
        """Pat asks this when it can't tell whether the callsign has a Winlink account, which includes having no internet.
        Unanswered, it would wait two minutes and then fail without saying why."""
        try:
            password = self.settings().get("secure_login_password") or ""
        except WinlinkError:
            password = ""
        if kind == "password":
            if not password:
                self._refused = "Winlink asked for your password. Enter it in Settings, Setup, Extras."
            return password
        if password or self.direct:             # a password means there's an account, and a direct call to a station needs none
            return "confirmed"
        self._refused = ("Your callsign needs a Winlink account and its password first. See winlink.org to get one, "
                         "then enter the password in Settings, Setup, Extras.")
        return ""

    def _watch(self, p):
        while p.poll() is None and p is self.pat:
            try:
                ws.listen(self.http, self._event, lambda: p.poll() is None)
            except OSError:
                pass
            time.sleep(1)

    def api(self, path, data=None, timeout=20, headers=None, method=None, raw=False):
        req = urllib.request.Request(f"http://localhost:{self.http}/api/{path}", data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
        except urllib.error.HTTPError as e:
            raise WinlinkError(e.read().decode("utf-8", "replace").strip()[:300] or f"Pat error {e.code}") from e
        except OSError as e:
            raise WinlinkError("Pat isn't responding.") from e
        if raw:
            return b
        try:
            return json.loads(b)
        except ValueError:
            return b.decode("utf-8", "replace")

    def pump_log(self):
        """Forward new Pat log lines, without login challenge lines."""
        try:
            with open(self.patlog, encoding="utf-8", errors="replace") as f:
                f.seek(self._pos)
                for line in f:
                    if line.endswith("\n") and ";P" not in line and "pw" not in line.lower():
                        self.log(line.strip()[20:] if line[:2] == "20" else line.strip())
                self._pos = f.tell()
        except (OSError, AttributeError):
            pass

    # -- mail
    def mailbox(self, box):
        if box not in ("in", "out", "sent", "archive"):
            raise WinlinkError("unknown mailbox")
        return [{"mid": m["MID"], "date": m["Date"], "from": m["From"]["Addr"], "subject": m["Subject"], "box": box,
                 "to": ", ".join(a["Addr"] for a in m["To"] or []), "unread": m.get("Unread", False),
                 "files": len(m.get("Files") or []), "p2p": m.get("P2POnly", False),
                 "size": sum(f.get("Size", 0) for f in m.get("Files") or [])}
                for m in self.api(f"mailbox/{box}") or []]

    @staticmethod
    def _path(box, mid, *more):
        if box not in ("in", "out", "sent", "archive") or not re.fullmatch(r"[A-Za-z0-9]{1,24}", mid):
            raise WinlinkError("unknown message")
        return "/".join(["mailbox", box, mid] + [urllib.parse.quote(x, safe="") for x in more])

    def read(self, box, mid, mark=True):
        m = self.api(self._path(box, mid))
        if box == "in" and mark:
            self.mark_read(mid, True)
        files = [{"name": f["Name"], "size": f.get("Size", 0)} for f in m.get("Files") or []]
        form = next((f["name"] for f in files if re.match(r"RMS_Express_Form_.*\.xml$", f["name"], re.I)), "")
        view = f"http://localhost:{self.http}/api/{self._path(box, mid, form)}?rendertohtml=true" if form else ""
        addr = lambda k: ", ".join(a["Addr"] for a in m.get(k) or [])
        return {"mid": mid, "box": box, "subject": m["Subject"], "from": m["From"]["Addr"], "date": m["Date"], "to": addr("To"),
                "cc": addr("Cc"), "body": m.get("Body", ""), "files": files, "form": view, "p2p": m.get("P2POnly", False),
                "form_reply": self._can_reply(box, mid, form) if form else False}

    def _can_reply(self, box, mid, form):
        x = self.api(self._path(box, mid, form), raw=True)
        return bool(re.search(rb"<reply_template>\s*[^<\s]", x))

    def mark_read(self, mid, yes):
        try:
            self.api(self._path("in", mid) + "/read", json.dumps({"Read": bool(yes)}).encode(),
                     headers={"Content-Type": "application/json"})
        except WinlinkError:
            pass

    def attachment(self, box, mid, name):
        return self.api(self._path(box, mid, name), raw=True)

    def move(self, box, mid, to):
        if to not in ("in", "archive"):
            raise WinlinkError("can't move there")
        if box != to:
            self.api(f"mailbox/{to}", b"", headers={"X-Pat-SourcePath": f"/api/{self._path(box, mid)}"})

    def delete(self, box, mid):
        self.api(self._path(box, mid), method="DELETE")

    def compose(self, to, subject, body, cc="", files=(), form="", p2p=False):
        split = lambda s: [x for x in re.split(r"[,;\s]+", s or "") if x]
        to, cc = split(to), split(cc)
        if not to or not subject.strip():
            raise WinlinkError("A message needs an address and a subject.")
        size = sum(len(d) for _, d in files)
        if size > 5_000_000:
            raise WinlinkError("The attachments are over 5 MB. Winlink won't carry that.")
        b, parts = "----ham891" + secrets.token_hex(12), []
        fields = [("to", ",".join(to)), ("cc", ",".join(cc)), ("subject", subject.strip()), ("body", body),
                  ("date", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))]
        if form:
            fields.append(("forminstance", form))
        if p2p:
            fields.append(("p2ponly", "true"))
        for k, v in fields:
            if k != "cc" or v:
                parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        for name, d in files:
            name = re.sub(r'[^\w .()+-]', "_", name)[-80:] or "file"
            parts.append(f'--{b}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                         f"Content-Type: application/octet-stream\r\n\r\n".encode() + d + b"\r\n")
        return self.api("mailbox/out", b"".join(parts) + f"--{b}--\r\n".encode(),
                        headers={"Content-Type": f"multipart/form-data; boundary={b}"})

    def position(self, lat, lon, comment):
        return self.api("posreport", json.dumps({"lat": lat, "lon": lon, "comment": comment[:80]}).encode(),
                        headers={"Content-Type": "application/json"})

    # -- forms
    def forms(self):
        """Every form and template as a flat list of folders."""
        out = []

        def walk(f, name):
            if f.get("forms"):
                out.append({"folder": name or "Other", "forms": [{"name": x["name"], "path": x["template_path"]} for x in f["forms"]]})
            for g in f.get("folders") or []:
                walk(g, g["name"] if not name else f"{name} / {g['name']}")
        c = self.api("formcatalog", timeout=30)
        walk(c, "")
        return {"version": c.get("version", ""), "folders": out}

    def form_open(self, path="", reply=None):
        """A fresh form page, and the key that collects what was filled in."""
        key = secrets.token_urlsafe(16)
        q = {"forminstance": key}
        if reply and not path:
            box, mid = reply
            m = self.read(box, mid, mark=False)
            form = re.search(r"/([^/]+)\?render", m["form"])
            if not form:
                raise WinlinkError("That message has no form to answer.")
            q.update({"rendertohtml": "true", "in-reply-to": f"{box}/{mid}"})
            url = f"{self._path(box, mid)}/{form.group(1)}"
        else:
            q["template"] = path
            url = "forms"
        return {"key": key, "url": f"http://localhost:{self.http}/api/{url}?{urllib.parse.urlencode(q)}"}

    def form_result(self, key):
        """None until the form has been submitted."""
        try:
            m = self.api("form?" + urllib.parse.urlencode({"forminstance": key}))
        except WinlinkError as e:
            if "not found" in str(e).lower():
                return None
            raise
        return {k: m.get("msg_" + k) or "" for k in ("to", "cc", "subject", "body")}

    def forms_update(self):
        return self.api("formsUpdate", b"", timeout=180)

    # -- gateways
    def gateways(self, band):
        out = []
        for g in self.api(f"rmslist?mode=ardop&band={band}", timeout=60) or []:
            dial = g["dial"]["hz"]
            wide = 500 if "500" in g["modes"] else 2000
            try:
                guard.check(dial, 1500 - wide // 2, 1500 + wide // 2)
            except guard.Blocked:
                continue
            out.append({"call": g["callsign"], "grid": g["gridsquare"], "km": round(g["distance"]), "dial": dial,
                        "bw": f"{wide}MAX", "deg": round(g.get("azimuth", 0)), "quality": (g.get("prediction") or {}).get("link_quality", -1)})
        seen, best = set(), []
        for g in sorted(out, key=lambda g: (-g["quality"], g["km"])):
            if (g["call"], g["dial"]) not in seen:
                seen.add((g["call"], g["dial"]))
                best.append(g)
        return best

    # -- on the air
    def for_radio(self, on=True):
        """Pat keys radios that need a command to transmit. It only looks for the radio when it starts."""
        self._with = (self.rig.tcp, self.rig.generation) if on and self.rig else (None, 0)

    def start_modem(self):
        self.stop_modem()
        if port_open(self.tnc):
            raise WinlinkError("Another ARDOP modem is already running. Close it first.")
        if self.ardop_cmd:
            cmd = self.ardop_cmd
        else:
            if not tools.find("ardopcf"):
                raise WinlinkError("Winlink by radio needs the free ardopcf program. Settings, Setup, Extras has the link.")
            cmd = ["ardopcf", str(self.tnc), *audio.ardop_devices(), *(self._key_args() if callable(self._key_args) else self._key_args), "-m"]
        self.modem = tools.popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL, env=self.env)
        for _ in range(100):
            if port_open(self.tnc):
                time.sleep(0.5)
                return
            if self.modem.poll() is not None:
                raise WinlinkError("The ARDOP modem couldn't start. Is the sound interface plugged in?")
            time.sleep(0.1)
        self.stop_modem()
        raise WinlinkError("The ARDOP modem didn't become ready.")

    def stop_modem(self):
        stop(self.modem)            # closing it also drops the PTT line
        self.modem = None

    def connect(self, url):
        """Blocks for the whole session. Returns the number of messages received."""
        if self.sim:
            raise WinlinkError("not available with the simulated radio")
        self._live.wait(3)                      # Pat's questions only reach someone who is already listening
        self._refused = ""
        try:
            r = self.api("connect?url=" + urllib.parse.quote(url, safe=""), data=b"", timeout=3600)
        except WinlinkError:
            if self._refused:
                raise NoAccount(self._refused)
            raise
        return r.get("NumReceived", 0) if isinstance(r, dict) else 0

    def connected(self):
        return bool(self.api("status", timeout=3).get("connected"))

    def disconnect(self):
        try:
            self.api("disconnect?dirty=true", data=b"", timeout=3)
        except WinlinkError:
            pass

    def close(self):
        self.stop_modem()
        stop(self.pat)
        self.pat = None
