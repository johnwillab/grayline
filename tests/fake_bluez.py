"""A pretend Bluetooth system with one Meshtastic device behind it, on a private message bus. Run with the bus address in DBUS_SYSTEM_BUS_ADDRESS."""
import collections, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import dbus, dbus.mainloop.glib, dbus.service
from gi.repository import GLib
from ham891.field.mesh_links import FROM, READY, SERVICE, TO
from ham891.field.mesh_sim import SimMesh

dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
bus, ROOT, PIN = dbus.SystemBus(), "/org/bluez/hci0", 123456
DEVICE, PROPS = ROOT + "/dev_AA", "org.freedesktop.DBus.Properties"
state = {"Address": "AA:BB:CC:DD:EE:FF", "Name": "Meshtastic_1234", "UUIDs": dbus.Array([SERVICE], "s"), "RSSI": dbus.Int16(-50), "Paired": False, "Trusted": False, "Connected": False, "ServicesResolved": False}
waiting, agent = collections.deque(), {}


class Root(dbus.service.Object):
    @dbus.service.method("org.freedesktop.DBus.ObjectManager", out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        out = {ROOT: {"org.bluez.Adapter1": {"Powered": True}}, DEVICE: {"org.bluez.Device1": state}}
        if state["ServicesResolved"]: out.update({c.path: {"org.bluez.GattCharacteristic1": {"UUID": c.uuid, "Flags": dbus.Array(["read"], "s")}} for c in CHARS})
        return out


class Manager(dbus.service.Object):
    @dbus.service.method("org.bluez.AgentManager1", in_signature="os", sender_keyword="who")
    def RegisterAgent(self, path, kind, who=None): agent.update(who=who, path=path)

    @dbus.service.method("org.bluez.AgentManager1", in_signature="o")
    def UnregisterAgent(self, path): agent.clear()


class Adapter(dbus.service.Object):
    @dbus.service.method("org.bluez.Adapter1", in_signature="a{sv}")
    def SetDiscoveryFilter(self, f): pass

    @dbus.service.method("org.bluez.Adapter1")
    def StartDiscovery(self): pass

    @dbus.service.method("org.bluez.Adapter1")
    def StopDiscovery(self): pass


class Device(dbus.service.Object):
    @dbus.service.method(PROPS, in_signature="ss", out_signature="v")
    def Get(self, i, k): return state[k]

    @dbus.service.method(PROPS, in_signature="ssv")
    def Set(self, i, k, v): state[k] = v

    @dbus.service.signal(PROPS, signature="sa{sv}as")
    def PropertiesChanged(self, i, c, x): pass

    @dbus.service.method("org.bluez.Device1", async_callbacks=("ok", "bad"))
    def Pair(self, ok, bad):
        def got(n):
            if int(n) != PIN: return bad(dbus.DBusException("wrong", name="org.bluez.Error.AuthenticationFailed"))
            state["Paired"] = True; ok()
        a = dbus.Interface(bus.get_object(agent["who"], agent["path"]), "org.bluez.Agent1")
        a.RequestPasskey(DEVICE, reply_handler=got, error_handler=lambda e: bad(dbus.DBusException("no", name="org.bluez.Error.AuthenticationCanceled")))

    @dbus.service.method("org.bluez.Device1")
    def Connect(self):
        if not state["Paired"]: raise dbus.DBusException("not paired", name="org.bluez.Error.Failed")
        state.update(Connected=True, ServicesResolved=True); mesh.connect()

    @dbus.service.method("org.bluez.Device1")
    def Disconnect(self): state.update(Connected=False, ServicesResolved=False); mesh.close(); waiting.clear()


class Char(dbus.service.Object):
    def __init__(self, n, uuid): self.path, self.uuid = f"{DEVICE}/c{n}", uuid; super().__init__(bus, self.path)

    @dbus.service.signal(PROPS, signature="sa{sv}as")
    def PropertiesChanged(self, i, c, x): pass

    @dbus.service.method("org.bluez.GattCharacteristic1")
    def StartNotify(self): pass

    @dbus.service.method("org.bluez.GattCharacteristic1")
    def StopNotify(self): pass

    @dbus.service.method("org.bluez.GattCharacteristic1", in_signature="a{sv}", out_signature="ay")
    def ReadValue(self, o): return dbus.ByteArray(waiting.popleft() if waiting else b"")

    @dbus.service.method("org.bluez.GattCharacteristic1", in_signature="aya{sv}")
    def WriteValue(self, b, o): mesh.write(bytes(b))


def heard(b):
    waiting.append(b); GLib.idle_add(lambda: CHARS[2].PropertiesChanged("org.bluez.GattCharacteristic1", {"Value": dbus.ByteArray(b"\1\0\0\0")}, []) and False)


mesh = SimMesh(heard); name = dbus.service.BusName("org.bluez", bus)
KEEP = [Root(bus, "/"), Manager(bus, "/org/bluez"), Adapter(bus, ROOT), Device(bus, DEVICE)]; CHARS = [Char(1, TO), Char(2, FROM), Char(3, READY)]
print("ready", flush=True); GLib.MainLoop().run()
