"""A pretend Meshtastic device for practice and tests. Speaks the same messages as a real one, and never touches a radio."""
import threading
import time

from . import mesh_wire as wire

ME, PAT, HILL = 0x0A1B2C3D, 0x11111111, 0x22222222


class SimMesh:
    talk = True

    def __init__(self, on_message, on_lost=lambda: None):
        self.on, self.on_lost, self.connected, self.address, self.name = on_message, on_lost, False, "sim", "Pretend device"
        self.got, self.sent, self.editing, self.quiet = [], [], False, False
        self.user = {"id": "!0a1b2c3d", "long_name": "Practice device", "short_name": "PRAC", "hw_model": 43}
        self.conf = {"config": {"device": {"role": 0, "node_info_broadcast_secs": 10800}, "position": {"position_broadcast_secs": 3600, "gps_mode": 1, "position_flags": 811}, "power": {}, "network": {"ntp_server": "meshtastic.pool.ntp.org"}, "display": {"screen_on_secs": 60},
                                "lora": {"use_preset": True, "region": 1, "hop_limit": 3, "tx_enabled": True, "?": b"\xd2\x1f\x01\x07"}, "bluetooth": {"enabled": True, "mode": 0, "fixed_pin": 123456}, "security": {"public_key": b"\5" * 32, "private_key": b"\6" * 32, "serial_enabled": True}},
                     "module": {"mqtt": {"address": "mqtt.meshtastic.org", "root": "msh/US"}, "telemetry": {"device_update_interval": 1800}, "canned_message": {}, "range_test": {}, "neighbor_info": {}, "external_notification": {}}}
        self.channels = [{"index": 0, "role": 1, "settings": {"psk": b"\1", "module_settings": {"position_precision": 13}}}] + [{"index": i, "role": 0, "settings": {}} for i in range(1, 8)]
        self.lock = threading.RLock()

    def say(self, **m):
        if self.connected:
            self.on(wire.encode("FromRadio", m))

    def hear(self, frm, port, payload, to=0xFFFFFFFF, channel=0, **data):
        self.say(packet={"from": frm, "to": to, "channel": channel, "id": int(time.time() * 1e6) & 0xFFFFFFFF, "rx_snr": 6.5, "hop_start": 3, "hop_limit": 2, "decoded": {"portnum": port, "payload": payload, **data}})

    def connect(self, address=None):
        self.connected = True
        return {"address": "sim", "name": self.name}

    def close(self):
        self.connected = False

    def write(self, b):
        m = wire.decode("ToRadio", b)
        self.got.append(m)
        if "want_config_id" in m and not self.quiet:
            threading.Thread(target=self._everything, args=(m["want_config_id"],), daemon=True).start()
        if "packet" in m:
            self._packet(m["packet"])

    def _everything(self, n):
        with self.lock:
            self.say(my_info={"my_node_num": ME})
            self.say(metadata={"firmware_version": "2.7.26.0", "canShutdown": True, "hasBluetooth": True})
            now = int(time.time())
            self.say(node_info={"num": ME, "user": self.user, "device_metrics": {"battery_level": 84, "voltage": 4.02, "channel_utilization": 6.1}})
            self.say(node_info={"num": PAT, "user": {"id": "!11111111", "long_name": "Pat on foot", "short_name": "PAT", "hw_model": 43, "public_key": b"\7" * 32}, "last_heard": now - 120, "snr": 7.25, "hops_away": 0,
                                "position": {"latitude_i": 417450000, "longitude_i": -726900000, "altitude": 20, "time": now - 120}, "device_metrics": {"battery_level": 61}})
            self.say(node_info={"num": HILL, "user": {"id": "!22222222", "long_name": "Hilltop relay", "short_name": "HILL", "hw_model": 9, "role": 2, "is_unmessagable": True}, "last_heard": now - 900, "snr": -4.5, "hops_away": 1,
                                "position": {"latitude_i": 418100000, "longitude_i": -727900000, "altitude": 290, "time": now - 900}})
            for kind, k in (("config", "config"), ("module", "moduleConfig")):
                for s, v in self.conf[kind].items():
                    self.say(**{k: {s: v}})
            for c in self.channels:
                self.say(channel=c)
            self.say(config_complete_id=n)

    def _packet(self, p):
        d = p["decoded"]
        port, body = d["portnum"], d.get("payload", b"")
        if port == 6:
            a = wire.decode("AdminMessage", body)
            self._admin({k: v for k, v in a.items() if k != "session_passkey"})
        if port == 1:
            self.sent.append((p["to"], p.get("channel", 0), body.decode()))
        if not self.talk:
            return
        ok = lambda frm: self.hear(frm, 5, wire.encode("Routing", {"error_reason": 0}), ME, request_id=p["id"])
        if port == 1 and p["to"] == 0xFFFFFFFF:
            threading.Timer(.2, ok, (ME,)).start()
        elif port == 1:
            threading.Timer(.2, ok, (p["to"],)).start()
            threading.Timer(1.2, self.hear, (p["to"], 1, b"Got it, thanks.", ME)).start()
        elif port == 70:
            threading.Timer(.3, self.hear, (p["to"], 70, wire.encode("RouteDiscovery", {"route": [HILL], "snr_towards": [24, -18], "route_back": [HILL], "snr_back": [-20, 26]}), ME), {"request_id": p["id"]}).start()

    def _admin(self, a):
        for k, v in a.items():
            if k in ("set_config", "set_module_config"):
                self.conf["config" if k == "set_config" else "module"].update(v)
            elif k == "set_owner":
                self.user = v
            elif k == "set_channel":
                self.channels[v.get("index", 0)] = v
            elif k == "set_fixed_position":
                self.conf["config"]["position"]["fixed_position"] = True
                self.say(node_info={"num": ME, "user": self.user, "position": v})
