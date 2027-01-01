"""Bluetooth LE link to the UVL-15W through BlueZ. No pairing is needed. One link, one reader thread.

The radio offers the common "KISS over BLE" service. APRS packets (KISS, C0 framed) and TYT's
programming packets (FE framed) share it, so the caller sorts the incoming bytes."""
import threading
import time

SERVICE = "00000001-ba2a-46c9-ae49-01b0961f68bb"
NAME = "ET25SE"             # TYT's Bluetooth module; its own app looks for this name
BLUEZ, DEV, ADAPTER = "org.bluez", "org.bluez.Device1", "org.bluez.Adapter1"
CHAR = "org.bluez.GattCharacteristic1"
PROPS, OM = "org.freedesktop.DBus.Properties", "org.freedesktop.DBus.ObjectManager"


class LinkError(Exception):
    """Shown to the user."""


class BleLink:
    service = SERVICE                               # what to look for; a Meshtastic device offers a different one

    def __init__(self, on_bytes, on_lost=lambda: None):
        self.on_bytes, self.on_lost = on_bytes, on_lost
        self.connected, self.address, self.name = False, "", ""
        self._loop = self._bus = self._dev = self._tx = self._rx = None
        self._lock, self._sig = threading.Lock(), []
        self.mtu = 20

    # -- D-Bus plumbing
    def _start(self):
        if self._bus:
            return
        try:
            import dbus
            import dbus.mainloop.glib
            from gi.repository import GLib
        except ImportError:
            raise LinkError("Python's Bluetooth support (python3-dbus) is missing.")
        dbus.mainloop.glib.threads_init()
        self._dbus = dbus
        ctx = GLib.MainContext.default()
        self._bus = dbus.SystemBus(private=True, mainloop=dbus.mainloop.glib.DBusGMainLoop())
        self._bus.set_exit_on_disconnect(False)     # or the whole app would close if the bus restarted
        if not getattr(BleLink, "external_loop", False) and ctx.acquire():
            ctx.release()                           # no window is running the main loop, so run it here
            self._loop = GLib.MainLoop()
            threading.Thread(target=self._loop.run, daemon=True).start()

    def _if(self, path, iface):
        return self._dbus.Interface(self._bus.get_object(BLUEZ, path), iface)

    def _objects(self):
        try:
            return self._if("/", OM).GetManagedObjects()
        except self._dbus.DBusException:
            raise LinkError("Bluetooth isn't running on this laptop.")

    def scan(self, seconds=10, stop_on=None):
        """Radios in range: [{address, name, signal}]. Nothing is sent to them."""
        self._start()
        obj = self._objects()
        ad = next((p for p, i in obj.items() if ADAPTER in i), None)
        if not ad:
            raise LinkError("This laptop has no Bluetooth adapter.")
        if not obj[ad][ADAPTER].get("Powered"):
            raise LinkError("Bluetooth is off. Turn it on in the laptop's settings.")
        a = self._if(ad, ADAPTER)
        started = False
        for _ in range(6):                          # BlueZ needs a moment between two scans
            try:
                a.SetDiscoveryFilter({"Transport": "le"})
                a.StartDiscovery()
                started = True
                break
            except self._dbus.DBusException:
                time.sleep(.7)
        found, end = [], time.time() + seconds
        try:
            while time.time() < end:
                time.sleep(.5)
                found = []
                for p, i in self._objects().items():
                    d = i.get(DEV)
                    if d and self.service in [str(u) for u in d.get("UUIDs", [])] and ("RSSI" in d or d.get("Connected")):
                        found.append({"address": str(d["Address"]), "name": str(d.get("Name", "")), "path": str(p),
                                      "signal": int(d.get("RSSI", 0))})
                if stop_on and any(f["address"] == stop_on for f in found) or not stop_on and found and time.time() > end - seconds + 4:
                    break
        finally:
            if started:
                try:
                    a.StopDiscovery()
                except self._dbus.DBusException:
                    pass
        return sorted(found, key=lambda f: (NAME not in f["name"], -f["signal"]))

    def classic(self, seconds=11):
        """The address of the radio's other Bluetooth half, the one that takes control commands."""
        self._start()
        def look():
            return [str(i[DEV]["Address"]) for i in self._objects().values() if DEV in i and str(i[DEV].get("Name", "")).startswith(NAME) and SERVICE not in [str(u) for u in i[DEV].get("UUIDs", [])] and "BLE" not in str(i[DEV].get("Name", ""))]
        ad = next((p for p, i in self._objects().items() if ADAPTER in i), None)
        found, end, a = look(), time.time() + seconds, self._if(ad, ADAPTER) if ad else None
        if found or not a:
            return found[0] if found else ""
        try:
            a.SetDiscoveryFilter({"Transport": "bredr"})
            a.StartDiscovery()
            while time.time() < end and not found:
                time.sleep(.6)
                found = look()
        except self._dbus.DBusException:
            pass
        finally:
            self._quiet(a.StopDiscovery)
            self._quiet(a.SetDiscoveryFilter, {})
        return found[0] if found else ""

    def _known(self):
        """Radios BlueZ still remembers from a scan a moment ago."""
        return [{"address": str(i[DEV]["Address"]), "name": str(i[DEV].get("Name", "")), "path": str(p), "signal": int(i[DEV].get("RSSI", 0))}
                for p, i in self._objects().items() if DEV in i and self.service in [str(u) for u in i[DEV].get("UUIDs", [])]]

    def connect(self, address=None):
        self._start()
        near = [f for f in self._known() if not address or f["address"] == address] or \
            [f for f in self.scan(12, address) if not address or f["address"] == address]
        if not near:
            raise LinkError("The UVL-15W wasn't found. Turn it on, turn on its Bluetooth, and close the phone app if it's connected.")
        f = near[0]
        dev = self._if(f["path"], DEV)
        for attempt in range(3):
            try:
                dev.Connect(timeout=25)
                break
            except self._dbus.DBusException as e:
                if attempt == 2:
                    raise LinkError(f"The radio was found but wouldn't connect ({e.get_dbus_message() or 'no reason given'}).")
                time.sleep(1.5)
        end = time.time() + 15
        props = self._if(f["path"], PROPS)
        while not props.Get(DEV, "ServicesResolved"):
            if time.time() > end:
                self._quiet(dev.Disconnect)
                raise LinkError("The radio connected but didn't list its services.")
            time.sleep(.2)
        tx = rx = None
        for p, i in self._objects().items():
            c = i.get(CHAR)
            if not c or not str(p).startswith(f["path"]):
                continue
            uuid, flags = str(c["UUID"]), [str(x) for x in c["Flags"]]
            if uuid.endswith("-ba2a-46c9-ae49-01b0961f68bb"):
                if "notify" in flags or "indicate" in flags:
                    rx = str(p)
                if "write" in flags or "write-without-response" in flags:
                    tx, self._flags, self.mtu = str(p), flags, max(20, int(c.get("MTU", 23)) - 3)
        if not tx or not rx:
            self._quiet(dev.Disconnect)
            raise LinkError("This device doesn't offer the radio's data service.")
        self._dev, self._tx, self._rx = dev, self._if(tx, CHAR), self._if(rx, CHAR)
        self._sig = [self._bus.add_signal_receiver(self._changed, "PropertiesChanged", PROPS, BLUEZ, rx),
                     self._bus.add_signal_receiver(self._dev_changed, "PropertiesChanged", PROPS, BLUEZ, f["path"])]
        try:
            self._rx.StartNotify()
        except self._dbus.DBusException as e:
            self.close()
            raise LinkError(f"The radio wouldn't start sending data ({e.get_dbus_message()}).")
        self.connected, self.address, self.name = True, f["address"], f["name"]
        return f

    @staticmethod
    def _quiet(f, *a):
        try:
            return f(*a)
        except Exception:
            return None

    def _changed(self, iface, ch, _):
        if "Value" in ch:
            self.on_bytes(bytes(ch["Value"]))

    def _dev_changed(self, iface, ch, _):
        if iface == DEV and "Connected" in ch and not ch["Connected"] and self.connected:
            self.connected = False
            threading.Thread(target=self.on_lost, daemon=True).start()

    def write(self, data):
        if not self.connected:
            raise LinkError("The UVL-15W isn't connected.")
        kind = "command" if "write-without-response" in self._flags else "request"
        with self._lock:
            try:
                for i in range(0, len(data), self.mtu):
                    self._tx.WriteValue(self._dbus.ByteArray(data[i:i + self.mtu]), {"type": kind})
            except self._dbus.DBusException as e:
                raise LinkError(f"Sending to the radio failed ({e.get_dbus_message()}).")

    def close(self):
        self.connected = False
        for s in self._sig:
            self._quiet(s.remove)
        self._sig = []
        if self._rx:
            self._quiet(self._rx.StopNotify)
        if self._dev:
            self._quiet(self._dev.Disconnect)
        self._dev = self._tx = self._rx = None
