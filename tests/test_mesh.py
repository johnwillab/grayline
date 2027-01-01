import os, pathlib, shutil, socket, struct, subprocess, sys, threading, time
import pytest
from ham891 import config
from ham891.field import mesh, mesh_links, mesh_wire as wire
from ham891.field.ble import LinkError
from ham891.field.mesh_sim import HILL, ME, PAT, SimMesh
from ham891.field.mesh_table import SECTIONS
from ham891.progress import Tasks


def until(f, s=8):
    end = time.time() + s
    while time.time() < end:
        if f(): return True
        time.sleep(.02)
    return False


@pytest.fixture
def m(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); said = []
    x = mesh.Mesh(tmp_path, lambda: (41.7, -72.7), lambda t, k="": said.append((k, t)), Tasks(), sim=True); x.said = said
    yield x
    x.close()


@pytest.fixture
def on(m): m.connect("usb", "sim", "x"); m.first = list(m.link.got); m.link.got.clear(); return m


def admin(m): return [wire.decode("AdminMessage", g["packet"]["decoded"]["payload"]) for g in m.link.got if g.get("packet", {}).get("decoded", {}).get("portnum") == 6]


# ---- the messages themselves. These bytes were made with Meshtastic's own library.
def test_encoding_matches_meshtastics_own_library():
    q = {"packet": {"to": 0xFFFFFFFF, "id": 7, "want_ack": True, "decoded": {"portnum": 1, "payload": b"hi"}}}
    theirs = bytes.fromhex("0a1415ffffffff220608011202686935070000005001")
    assert wire.decode("ToRadio", theirs) == q == wire.decode("ToRadio", wire.encode("ToRadio", q)) and len(wire.encode("ToRadio", q)) == len(theirs)


def test_negative_numbers_floats_and_unknown_fields_survive():
    p = {"latitude_i": -338600000, "longitude_i": 1512000000, "altitude": -12}
    assert wire.decode("LoRaConfig", wire.encode("LoRaConfig", {"override_frequency": 902.0625})) == {"override_frequency": 902.0625}
    assert wire.decode("Position", wire.encode("Position", p)) == p
    b = wire.encode("LoRaConfig", {"region": 1, "hop_limit": 3}) + b"\xd2\x1f\x01\x07"           # a setting from a newer device
    assert wire.encode("LoRaConfig", wire.decode("LoRaConfig", b)).endswith(b"\xd2\x1f\x01\x07")


def test_frames_survive_noise_and_split_reads():
    f, out = wire.Frames(), []
    for x in b"boot text\x94" + wire.frame(b"one") + b"\x94\xc3\xff\xff" + wire.frame(b"two"): out += f.feed(bytes([x]))
    assert out == [b"one", b"two"]


def test_broken_messages_never_crash(on):
    for b in (b"", b"\xff" * 20, b"\x12\x7f\x01", bytes(range(200)), wire.encode("FromRadio", {"packet": {"from": 5, "decoded": {"portnum": 5, "payload": b"\xff\xff"}}})): on.link.on(b)
    assert on.ready and on.state()["ready"]


# ---- connecting
def test_reads_the_whole_device(on):
    s = on.state()
    assert s["me"]["long"] == "Practice device" and s["region"] == 1 and s["preset"] == "LongFast" and len(on.channels) == 8 and on.nodes[PAT]["km"] < 20
    assert any("set_time_only" in wire.decode("AdminMessage", p["decoded"]["payload"]) for p in [g["packet"] for g in on.first if "packet" in g])


def test_says_so_when_it_is_something_else(m):
    class Mute(SimMesh):
        def __init__(self, *a): super().__init__(*a); self.quiet = True
    m.make, t = lambda k, w, a, b, pin: Mute(a, b), mesh.time.time; m.heard_at = 0
    class Fast:
        def __getattr__(self, k): return getattr(time, k)
        def time(self): return t() * 20
    mesh.time = Fast()
    try:
        with pytest.raises(LinkError, match="doesn't answer like a Meshtastic"): m.connect("usb", "x")
    finally: mesh.time = time
    assert not m.want and not m.ready


def test_comes_back_after_a_restart(on):
    old = on.link; old.connected = False; on._lost(old); on.retry_at = 0
    assert until(lambda: on.ready and on.link is not old)
    on.disconnect(); time.sleep(1.2); assert not on.ready and not on.link                      # and stays away when told to


def test_refuses_the_hf_radios_port(m):
    m.taken = lambda: ["/dev/hf"]
    with pytest.raises(LinkError, match="belongs to your HF"): m.connect("usb", "/dev/hf")
    m.connect("usb", "/dev/other"); assert m.ready


def test_finder_leaves_out_radio_ports_and_names_boards(monkeypatch):
    from types import SimpleNamespace as N
    from serial.tools import list_ports
    from ham891 import detect
    P = [("a", 0x303A, 0x1001, "Heltec"), ("b", 0x10C4, 0xEA60, "CP2102"), ("c", 0x10C4, 0xEA60, "CP2102N"), ("d", 0x10C4, 0xEA70, "CP2105"), ("e", 0x1234, 1, "Mouse")]
    monkeypatch.setattr(list_ports, "comports", lambda: [N(device=d, vid=v, pid=p, product=t, description=t) for d, v, p, t in P])
    monkeypatch.setattr(detect, "ports", lambda: [{"device": d, "stable": "/id/" + d, "text": t} for d, _, _, t in P])
    assert [(x["where"], x["sure"]) for x in mesh_links.usb(["/id/c"])] == [("/id/a", True), ("/id/b", False)]


def test_reads_a_network_answer():
    n = lambda s: b"".join(bytes([len(x)]) + x.encode() for x in s.split(".")) + b"\0"
    rr = lambda who, kind, d: n(who) + struct.pack(">HHIH", kind, 1, 120, len(d)) + d
    b = struct.pack(">6H", 0, 0x8400, 0, 3, 0, 0) + rr("Mesh._meshtastic._tcp.local", 33, struct.pack(">3H", 0, 0, 4403) + n("mesh.local")) + rr("Mesh._meshtastic._tcp.local", 16, b"\x0eshortname=BASE") + rr("mesh.local", 1, bytes([192, 168, 1, 9]))
    assert mesh_links.mdns_answer(b) == {"host": "192.168.1.9", "port": 4403, "name": "BASE"}
    for junk in (b"", b[:40], b"\xc0" * 60, b[:12] + b"\xc0\x0c" * 20): assert mesh_links.mdns_answer(junk) is None


def test_over_the_network(m):
    srv = socket.create_server(("127.0.0.1", 0)); box = {}
    def serve():
        c, _ = srv.accept(); f = wire.Frames(); d = box["d"] = SimMesh(lambda b: c.sendall(wire.frame(b))); d.connect()
        while (b := c.recv(4096)):
            for x in f.feed(b): d.write(x)
    threading.Thread(target=serve, daemon=True).start(); m.make = mesh_links.make
    m.connect("net", f"127.0.0.1:{srv.getsockname()[1]}"); assert m.ready and m.nodes[HILL]["long"] == "Hilltop relay"
    m.send("c0", "Over the wire"); assert until(lambda: box["d"].sent == [(0xFFFFFFFF, 0, "Over the wire")])
    m.close(); srv.close()
    with pytest.raises(LinkError, match="like 192.168"): m.connect("net", "no spaces allowed")


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("dbus-daemon"), reason="BlueZ is Linux only")
def test_over_bluetooth_with_a_pin(m, tmp_path, monkeypatch):
    pytest.importorskip("dbus"); pytest.importorskip("gi")
    bus = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address"], stdout=subprocess.PIPE, text=True); monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", bus.stdout.readline().strip())
    fake = subprocess.Popen([sys.executable, str(pathlib.Path(__file__).parent / "fake_bluez.py")], stdout=subprocess.PIPE, text=True)
    try:
        assert fake.stdout.readline().strip() == "ready"
        L, why = mesh_links.bluetooth(1); assert why == "" and L[0]["name"] == "Meshtastic_1234" and L[0]["where"] == "AA:BB:CC:DD:EE:FF"
        m.make = mesh_links.make
        with pytest.raises(LinkError, match="wants its PIN"): m.connect("ble", L[0]["where"])
        with pytest.raises(LinkError, match="wasn't accepted"): m.connect("ble", L[0]["where"], pin="999999")
        m.connect("ble", L[0]["where"], pin="123456"); assert m.ready and m.nodes[PAT]["short"] == "PAT"
        m.send(f"n{PAT}", "By Bluetooth"); assert until(lambda: m.q("SELECT state FROM msg WHERE text='By Bluetooth'")[0]["state"] == "Delivered")
        m.disconnect(); m.connect("ble", L[0]["where"]); assert m.ready                          # the PIN is only needed once
    finally: m.close(); fake.kill(); bus.kill()


# ---- messages
def test_send_and_answers(on):
    on.send("c0", "Hi all"); assert until(lambda: on.q("SELECT state FROM msg")[0]["state"] == "Passed on")
    on.send(f"n{PAT}", "Hi Pat"); assert until(lambda: on.unread() == 1)
    assert on.q("SELECT state FROM msg WHERE text='Hi Pat'")[0]["state"] == "Delivered" and ("alert", "Mesh message from Pat on foot: Got it, thanks.") in on.said
    c = on.get("mesh_chat", {"conv": f"n{PAT}"}); assert [x["text"] for x in c["messages"]] == ["Hi Pat", "Got it, thanks."] and c["talks"][-1]["new"] == 1
    on.act("mesh_seen", {"conv": f"n{PAT}"}); assert on.unread() == 0


def test_refusals(on):
    for conv, text, why in (("c0", "", "Write a message"), ("c0", "x" * 201, "too long"), ("c0", "\u2713" * 67, "too long"), ("c5", "x", "isn't on this device"), ("zz", "x", "who it's for"), (f"n{ME}", "x", "this device")):
        with pytest.raises(LinkError, match=why): on.send(conv, text)
    on.conf["config"]["lora"]["region"] = 0
    with pytest.raises(LinkError, match="region"): on.send("c0", "x")
    on.disconnect()
    with pytest.raises(LinkError, match="Connect"): on.send("c0", "x")
    assert not on.q("SELECT * FROM msg")


def test_nothing_goes_out_without_a_press(on):
    time.sleep(.3); on.get("mesh_nodes", {}); on.get("mesh_set", {}); on.state(); on._again(); time.sleep(.3)
    assert not [g for g in on.link.got if g.get("packet", {}).get("to") not in (None, ME)]


def test_same_message_twice_is_kept_once_and_channel_alerts_are_a_choice(on):
    p = {"from": PAT, "to": 0xFFFFFFFF, "id": 99, "decoded": {"portnum": 1, "payload": b"Hello"}}
    for _ in range(2): on.link.say(packet=p)
    assert len(on.q("SELECT * FROM msg")) == 1 and not [s for s in on.said if s[0] == "alert"]
    on.act("mesh_app", {"tell": True}); on.link.say(packet={**p, "id": 100}); assert [s for s in on.said if s[0] == "alert"]


def test_errors_are_plain_words(on):
    on.link.talk = False; on.send(f"n{PAT}", "x"); pid = next(iter(on.pending))
    on.link.say(packet={"from": ME, "to": ME, "decoded": {"portnum": 5, "payload": wire.encode("Routing", {"error_reason": 5}), "request_id": pid}})
    r = on.q("SELECT * FROM msg")[0]; assert r["state"] == "No answer" and "antenna" in r["info"]


def test_route_check(on):
    on.node(PAT, "trace"); assert until(lambda: list(on.traces.values())[0]["done"]); t = list(on.traces.values())[0]
    assert t["there"] == "Practice device to Hilltop relay (6 dB) to Pat on foot (-4.5 dB)" and t["back"].startswith("Pat on foot to Hilltop relay (-5 dB)")
    with pytest.raises(LinkError, match="every 30 seconds"): on.node(PAT, "trace")


# ---- settings
def test_numbers_are_unique_and_every_setting_can_be_shown(on):
    N = [r["n"] for s in SECTIONS for r in s["rows"]]; assert len(N) == len(set(N)) and min(N) > 5002
    named = {r["key"]: r["n"] for s in SECTIONS if s["key"] == "lora" for r in s["rows"]}; assert (named["region"], named["modem_preset"], named["hop_limit"]) == (5607, 5602, 5608)     # people write these down
    assert all(r["label"] and ("options" in r) == (r["kind"] == "enum") for s in SECTIONS for r in s["rows"])


def test_change_sends_whole_sections_once(on):
    on.change({5608: 5, 5607: 3, 5501: 45, 5001: "Base camp"}); A = admin(on)
    assert list(A[0]) == ["begin_edit_settings"] and "commit_edit_settings" in A[-1]
    lora = next(a["set_config"]["lora"] for a in A if "lora" in a.get("set_config", {}))
    assert lora["hop_limit"] == 5 and lora["region"] == 3 and lora["use_preset"] and lora["tx_enabled"] and lora["?"] == b"\xd2\x1f\x01\x07"           # the rest stays as it was
    assert sum("set_config" in a for a in A) == 2 and next(a for a in A if "set_owner" in a)["set_owner"]["short_name"] == "PRAC"
    assert until(lambda: on.region() == 3 and on.nodes[ME]["long"] == "Base camp")


def test_bad_values_change_nothing(on):
    for n, v, why in ((5608, 9, "0 to 7"), (5607, 999, "doesn't have that choice"), (5608, "x", "can't be set"), (5111, "x" * 65, "64 letters"), (5002, "ABCDE", "1 to 4"), (5001, " ", "1 to 39"), (5801, "x", "its own keys"), (4999, 1, "no setting 4999")):
        with pytest.raises(LinkError, match=why): on.change({5501: 45, n: v})
    assert not admin(on)


def test_wont_lock_you_out(on):
    n = next(r["n"] for s in SECTIONS if s["key"] == "security" for r in s["rows"] if r["key"] == "is_managed")
    with pytest.raises(LinkError, match="lock yourself out"): on.change({n: True})


def test_secrets_never_reach_the_page(on):
    import json
    on.conf["module"]["mqtt"]["password"] = "hunter2-mqtt"; on.conf["config"]["network"]["wifi_psk"] = "hunter2-wifi"
    t = json.dumps([on.get(w, {}) for w in ("mesh", "mesh_set", "mesh_channels", "mesh_nodes", "mesh_chat")]); assert "hunter2" not in t and "BgYGBg" not in t and "123456" not in t
    assert [r["saved"] for s in on.settings() for r in s["rows"] if r.get("key") == "wifi_psk"] == [True]


def test_parts_the_firmware_left_out_are_hidden(on):
    assert any(s["key"] == "mqtt" for s in on.settings()); on.meta["excluded_modules"] = 1; assert not any(s["key"] == "mqtt" for s in on.settings())


# ---- channels
def test_channels(on):
    on.channel(None, "Family"); L = on.channel_list(); assert [c["name"] for c in L] == ["LongFast", "Family"] and L[1]["lock"] == "Private" and len(on.channels[1]["settings"]["psk"]) == 32
    on.channel(None, "Work", "open"); on.channel_remove(1); assert [c["name"] for c in on.channel_list()] == ["LongFast", "Work"] and on.channels[2]["role"] == 0      # no gap is left
    for a, why in (((None, "Much too long name"), "11 letters"), ((None, ""), "a name"), ((1, "Work", "abc"), "isn't complete")):
        with pytest.raises(LinkError, match=why): on.channel(*a)
    with pytest.raises(LinkError, match="main channel"): on.channel_remove(0)


def test_share_and_join(on):
    on.channel(None, "Family"); key = on.channels[1]["settings"]["psk"]; one, every = on.share(1), on.share()
    assert one.startswith("https://meshtastic.org/e/#") and one.endswith("?add=true")
    with pytest.raises(LinkError, match="already"): on.join(one)
    on.channel_remove(1); on.join(one); assert on.channels[1]["settings"]["psk"] == key
    on.conf["config"]["lora"].update(region=3, hop_limit=6); on.join(every, True); lora = on.conf["config"]["lora"]
    assert len(on.channel_list()) == 2 and lora["region"] == 3 and lora["hop_limit"] == 6                       # their preset, my region
    for bad in ("", "https://example.com", "https://meshtastic.org/e/#!!!!", one[:40]):
        with pytest.raises(LinkError, match="complete Meshtastic"): on.join(bad)
