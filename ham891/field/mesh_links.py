"""Ways to reach a Meshtastic device: USB, the network and Bluetooth, and finding them. Looking never opens or changes anything.
Each link has connect, write and close, and hands over one whole message at a time."""
import re
import socket
import struct
import sys
import threading
import time

from . import mesh_wire as wire
from .ble import CHAR, DEV, PROPS, BleLink, LinkError
from .links import BleakLink, KissSerial, KissTcp

SERVICE, TO, FROM, READY = ("6ba1b218-15a8-461f-9fa8-5dcae273eafd", "f75c76d2-129e-4dad-a1dd-7866124401e7", "2c55e69e-4993-11ed-b878-0242ac120002", "ed9da18c-a800-4f66-a670-aa7547e34453")
PORT = 4403
SURE = {0x239A: "Meshtastic-type board (nRF52)", 0x303A: "Meshtastic-type board (ESP32)", 0x2886: "Seeed board", 0x2E8A: "Meshtastic-type board (RP2040)"}
MAYBE = {(0x10C4, 0xEA60): "USB adapter used by Heltec, LilyGO and other boards", (0x1A86, 0x7523): "USB adapter used by many boards", (0x1A86, 0x55D4): "USB adapter used by LilyGO and other boards",
         (0x1A86, 0x55D3): "USB adapter used by many boards"}


class _Stream:
    """USB and network share the same framing."""
    def _begin(self, on_message, on_lost):
        frames = wire.Frames()

        def take(b):
            for m in frames.feed(b):
                on_message(m)
        super().__init__(take, on_lost)

    def connect(self, address=None):
        try:
            r = super().connect(address)
        except LinkError as e:
            raise LinkError(self.sorry(str(e))) from e
        super().write(b"\xc3" * 32)                     # wakes a sleeping device and clears half a message
        time.sleep(.1)
        return r

    def write(self, b):
        try:
            super().write(wire.frame(b))
        except LinkError as e:
            raise LinkError("The Meshtastic device isn't answering.") from e


class MeshTcp(_Stream, KissTcp):
    def __init__(self, on_message, on_lost, where):
        self._begin(on_message, on_lost)
        self.where = where if ":" in where else f"{where}:{PORT}"

    def sorry(self, e):
        return f"Nothing answered at {self.where}. Is the device on, and on the same network?"


class MeshSerial(_Stream, KissSerial):
    def __init__(self, on_message, on_lost, port):
        self._begin(on_message, on_lost)
        self.port, self.baud = port, 115200
        self.lines = True                               # these boards only talk, and only stay out of reset, with both lines on

    def sorry(self, e):
        return e if "dialout" in e else "The device's USB port couldn't be opened. Check the cable, and close any other Meshtastic program."


class MeshBle(BleLink):
    """Bluetooth on Linux. The device asks for a PIN the first time; after that the computer remembers it."""
    service = SERVICE

    def __init__(self, on_message, on_lost, pin=None):
        super().__init__(None, on_lost)
        self.on_message, self.pin, self._wake, self._io = on_message, pin, threading.Event(), threading.Lock()

    def _pair(self, dev):
        """BlueZ asks whoever started the pairing for the PIN, so a helper object here answers it."""
        import dbus.service
        pin, asked, done, out = self.pin, [], threading.Event(), []
        path = f"/org/grayline/agent{id(self)}{int(time.time())}"

        class Agent(dbus.service.Object):
            @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="u")
            def RequestPasskey(self, d):
                asked.append(1)
                if not str(pin or "").isdigit():
                    raise dbus.DBusException("no PIN", name="org.bluez.Error.Rejected")
                return dbus.UInt32(int(pin))

            @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="s")
            def RequestPinCode(self, d):
                asked.append(1)
                return str(pin or "")

            @dbus.service.method("org.bluez.Agent1", in_signature="ou", out_signature="")
            def RequestConfirmation(self, d, n): pass

            @dbus.service.method("org.bluez.Agent1", in_signature="o", out_signature="")
            def RequestAuthorization(self, d): pass

            @dbus.service.method("org.bluez.Agent1", in_signature="", out_signature="")
            def Cancel(self): pass

            @dbus.service.method("org.bluez.Agent1", in_signature="", out_signature="")
            def Release(self): pass
        agent, mgr = Agent(self._bus, path), self._if("/org/bluez", "org.bluez.AgentManager1")
        try:
            mgr.RegisterAgent(path, "KeyboardOnly")
            dev.Pair(timeout=60, reply_handler=lambda *a: done.set(), error_handler=lambda e: (out.append(e), done.set()))      # not a waiting call, or the PIN question couldn't arrive
            done.wait(65)
        except self._dbus.DBusException as e:
            out.append(e)
        finally:
            self._quiet(mgr.UnregisterAgent, path)
            self._quiet(agent.remove_from_connection)
        if out and "AlreadyExists" not in str(getattr(out[0], "get_dbus_name", str)()):
            raise LinkError("The device wants its PIN. It shows one on its screen when you connect; a device with no screen usually uses 123456." if asked and not pin else
                            "The PIN wasn't accepted. Use the one on the device's screen now, or 123456 if it has no screen." if asked else "The device was found but wouldn't pair. Turn its Bluetooth off and on, then try again.")
        if not done.is_set():
            raise LinkError("Pairing took too long. Try again with the device close by.")

    def connect(self, address=None):
        self._start()
        near = [f for f in self._known() if f["address"] == address] or [f for f in self.scan(12, address) if not address or f["address"] == address]
        if not near:
            raise LinkError("The Meshtastic device wasn't found over Bluetooth. Turn it on, bring it close, and close the phone app: it takes one connection at a time.")
        f = near[0]
        dev, props = self._if(f["path"], DEV), self._if(f["path"], PROPS)
        try:
            if not props.Get(DEV, "Paired"):
                self._pair(dev)
                self._quiet(props.Set, DEV, "Trusted", True)
            for i in range(3):
                try:
                    dev.Connect(timeout=25)
                    break
                except self._dbus.DBusException:
                    if i == 2:
                        raise
                    time.sleep(1.5)
            end = time.time() + 15
            while not props.Get(DEV, "ServicesResolved"):
                if time.time() > end:
                    raise LinkError("The device connected but didn't list its services.")
                time.sleep(.2)
            at = {str(i[CHAR]["UUID"]): str(p) for p, i in self._objects().items() if CHAR in i and str(p).startswith(f["path"] + "/")}
            if not {TO, FROM, READY} <= set(at):
                raise LinkError("This device doesn't offer Meshtastic's data service.")
            self._dev, self._tx, self._from, self._rx = dev, self._if(at[TO], CHAR), self._if(at[FROM], CHAR), self._if(at[READY], CHAR)
            self._sig = [self._bus.add_signal_receiver(lambda i, c, _: "Value" in c and self._wake.set(), "PropertiesChanged", PROPS, "org.bluez", at[READY]),
                         self._bus.add_signal_receiver(self._dev_changed, "PropertiesChanged", PROPS, "org.bluez", f["path"])]
            self._rx.StartNotify()
        except self._dbus.DBusException as e:
            self.close()
            raise LinkError(f"The device was found but wouldn't connect ({e.get_dbus_message() or 'no reason given'}).") from e
        except LinkError:
            self.close()
            raise
        self.connected, self.address, self.name = True, f["address"], f["name"]
        threading.Thread(target=self._drain, args=(self._from,), daemon=True).start()
        return f

    def _drain(self, ch):
        """The device says when something is ready. Read until it has nothing more."""
        while self.connected and self._from is ch:
            self._wake.wait(5)
            self._wake.clear()
            try:
                while self.connected:
                    with self._io:
                        b = bytes(ch.ReadValue({}))
                    if not b:
                        break
                    self.on_message(b)
            except self._dbus.DBusException:
                if self.connected:
                    time.sleep(.5)

    def write(self, b):
        if not self.connected:
            raise LinkError("The Meshtastic device isn't connected.")
        try:
            with self._io:
                self._tx.WriteValue(self._dbus.ByteArray(b), {"type": "request"})
        except self._dbus.DBusException as e:
            raise LinkError(f"Sending to the device failed ({e.get_dbus_message()}).") from e
        self._wake.set()

    def close(self):
        super().close()
        self._from = None
        self._wake.set()


class MeshBleak(BleakLink):
    """Bluetooth on Windows. Windows itself asks for the PIN, in its Bluetooth settings."""
    def __init__(self, on_message, on_lost, pin=None):
        super().__init__(None, on_lost)
        self.on_message = on_message

    async def _connect(self, bleak, address):
        d = address and await bleak.BleakScanner.find_device_by_address(address, 12) or None
        if not d:
            raise LinkError("The Meshtastic device wasn't found over Bluetooth. Turn it on, bring it close, and close the phone app: it takes one connection at a time.")
        c = bleak.BleakClient(d, disconnected_callback=self._gone)
        await c.connect()
        try:
            await c.start_notify(READY, lambda *_: self._loop.create_task(self._drain(c)))
        except Exception as e:
            await c.disconnect()
            raise LinkError("Pair the device in Windows first: Settings, Bluetooth, Add device. It shows a PIN on its screen, or uses 123456.") from e
        import asyncio
        self._c, self._tx, self._busy = c, TO, asyncio.Lock()
        self.connected, self.address, self.name = True, d.address, d.name or "Meshtastic"
        return {"address": d.address, "name": self.name}

    async def _drain(self, c):
        async with self._busy:
            while self.connected and (b := bytes(await c.read_gatt_char(FROM))):
                self.on_message(b)

    def write(self, b):
        if not self.connected:
            raise LinkError("The Meshtastic device isn't connected.")

        async def go():
            await self._c.write_gatt_char(TO, b, response=True)
            self._loop.create_task(self._drain(self._c))
        with self._lock:
            self._do(go(), 8)


def make(kind, where, on_message, on_lost, pin=None):
    if kind == "net":
        return MeshTcp(on_message, on_lost, where)
    if kind == "usb":
        return MeshSerial(on_message, on_lost, where)
    return (MeshBleak if sys.platform == "win32" else MeshBle)(on_message, on_lost, pin)


# ---- finding them
def usb(taken=()):
    """USB ports that could be a Meshtastic device. Ports the HF or VHF radio uses are left out, so nothing is sent to those."""
    from serial.tools import list_ports
    from .. import detect
    nums, out = {p.device: (p.vid, p.pid, p.product or p.description or "") for p in list_ports.comports()}, []
    for p in detect.ports():
        vid, pid, text = nums.get(p["device"], (None, None, ""))
        if {p["device"], p["stable"]} & set(taken) or vid is None or (vid, pid) == (0x10C4, 0xEA70):
            continue
        sure, maybe = SURE.get(vid), MAYBE.get((vid, pid))
        if sure or maybe:
            out.append({"kind": "usb", "where": p["stable"], "name": text if sure and text and text != "n/a" else maybe or sure, "sure": bool(sure)})
    return sorted(out, key=lambda d: not d["sure"])


def _name(b, i):
    out, jumped = [], None
    for _ in range(40):
        n = b[i]
        if n >= 0xC0:
            jumped, i = jumped or i + 2, (n & 63) << 8 | b[i + 1]
        elif n == 0:
            return ".".join(out), jumped or i + 1
        else:
            out.append(b[i + 1:i + 1 + n].decode("utf-8", "replace"))
            i += n + 1
    raise ValueError("loop")


def mdns_answer(b):
    """{host, port, name} from one mDNS answer about Meshtastic, or None."""
    try:
        qd, an, ns, ar = struct.unpack(">4H", b[4:12])
        i, srv, ips, short = 12, None, {}, ""
        for _ in range(qd):
            i = _name(b, i)[1] + 4
        for _ in range(an + ns + ar):
            who, i = _name(b, i)
            kind, _, _, n = struct.unpack(">HHIH", b[i:i + 10])
            i += 10
            if kind == 33 and "_meshtastic._tcp" in who:
                srv = (_name(b, i + 6)[0], struct.unpack(">H", b[i + 4:i + 6])[0])
            elif kind == 1:
                ips[who] = socket.inet_ntoa(b[i:i + 4])
            elif kind == 16 and "_meshtastic._tcp" in who:
                m = re.search(rb"shortname=([^\x00-\x1f]{1,8})", b[i:i + n])
                short = m[1].decode("utf-8", "replace") if m else ""
            i += n
        return srv and {"host": ips.get(srv[0], ""), "port": srv[1], "name": short or srv[0].split(".")[0]}
    except (struct.error, ValueError, IndexError, OSError):
        return None


def network(seconds=3, group=("224.0.0.251", 5353)):
    """Devices on the same network answer this one question about themselves."""
    q = struct.pack(">6H", 0, 0, 1, 0, 0, 0) + b"".join(bytes([len(x)]) + x for x in (b"_meshtastic", b"_tcp", b"local")) + b"\0" + struct.pack(">HH", 12, 0x8001)
    found, end = {}, time.time() + seconds
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            s.settimeout(.4)
            s.sendto(q, group)
            while time.time() < end:
                try:
                    b, who = s.recvfrom(9000)
                except TimeoutError:
                    continue
                a = mdns_answer(b)
                if a:
                    where = f"{a['host'] or who[0]}:{a['port']}"
                    found[where] = {"kind": "net", "where": where, "name": a["name"], "sure": True}
    except OSError:
        pass                                            # no network is normal in the field
    return list(found.values())


def bluetooth(seconds=8):
    """([devices], why not)."""
    try:
        if sys.platform == "win32":
            import asyncio

            import bleak
            L = asyncio.run(bleak.BleakScanner.discover(seconds, service_uuids=[SERVICE]))
            L = [{"address": d.address, "name": d.name or ""} for d in L]
        else:
            b = MeshBle(None, lambda: None)
            L = b.scan(seconds)
        return [{"kind": "ble", "where": d["address"], "name": d["name"] or d["address"], "sure": True} for d in L], ""
    except Exception as e:
        return [], str(e) if isinstance(e, LinkError) else "Bluetooth couldn't be searched."
