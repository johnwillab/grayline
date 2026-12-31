"""Two real ARDOP modems and two real Pats pass a message over virtual audio cables. No radio."""
import json, os, pathlib, subprocess, sys, tempfile, time
sys.path[:0] = [str(pathlib.Path(__file__).parent), str(pathlib.Path(__file__).parent.parent)]
from ham891 import config, station
from ham891.logbook import Logbook
from ham891.radio import Radio
from ham891.sim import SimPtt, SimRadio
from ham891.winlink import Winlink, stop
from fakes import STATION, FakePlayer, FakeRx
d = pathlib.Path(tempfile.mkdtemp()); config.DIR = d; station.audio.set_levels = lambda: None
base = {"locator": "DN36qt", "service_codes": ["PUBLIC"], "motd": ["test"], "connect_aliases": {}, "telnet": {}, "version_reporting_disabled": True,
        "ardop": {"arq_bandwidth": {"Forced": False, "Max": 500}, "connect_requests": 10, "cwid_enabled": False}}
(d / "a.json").write_text(json.dumps({**base, "mycall": "KD7XAB", "listen": []}))
(d / "b.json").write_text(json.dumps({**base, "mycall": "N0CALL", "listen": ["ardop"]}))
cables = [subprocess.Popen(["pw-loopback", "--channels=1", f"--capture-props=media.class=Audio/Sink node.name=ham_{c}_in priority.session=1",
                            f"--playback-props=media.class=Audio/Source node.name=ham_{c}_out priority.session=1"]) for c in "xy"]
time.sleep(1.5); env = dict(os.environ); ok = False; a = b = x = None
dev = lambda n: f"pipewire:NODE={n}"
try:
    b = Winlink(lambda t: print("  [far end]", t), http=8099, tnc=18517, mbox=d / "mb", source=d / "b.json", env=env,
                ardop_cmd=["ardopcf", "18517", dev("ham_x_out"), dev("ham_y_in"), "-l", str(d)])
    b.start_modem(); b.start_pat(); print("far end listening:", b.api("status")["active_listeners"])
    a = Winlink(lambda t: x.log(t), http=8098, tnc=18515, mbox=d / "ma", source=d / "a.json", env=env,
                ardop_cmd=["ardopcf", "18515", dev("ham_y_out"), dev("ham_x_in"), "-l", str(d)])
    s = SimRadio(); r = Radio(s); r.open()
    x = station.Station(dict(STATION), r, SimPtt(s), FakeRx(), FakePlayer(), Logbook(d / "l.db"), a)
    a.start_pat(); print("compose:", a.compose("N0CALL", "Test from ham891", "Hello over simulated radio.\nLine two."))
    x.winlink_radio([{"call": "N0CALL", "dial": 7095500, "bw": "500MAX", "direct": True}]); t = time.time()
    while x.wl_state["busy"] and time.time() - t < 150: time.sleep(0.5)
    b.pump_log(); print("result after %.0fs:" % (time.time() - t), x.wl_state); time.sleep(1)
    m = b.mailbox("in"); print("far end inbox:", [(i["from"], i["subject"]) for i in m])
    body = b.read("in", m[0]["mid"])["body"] if m else ""; print(repr(body))
    ok = "Hello over simulated radio." in body and a.mailbox("out") == [] and x.activity == "idle" and a.modem is None
    for e in list(x.events)[-14:]: print("  ", e["text"])
finally:
    if x: x.quit.set()
    for w in (a, b):
        if w: w.close()
    for c in cables: stop(c)
print("PASS" if ok else "FAIL"); sys.exit(not ok)
