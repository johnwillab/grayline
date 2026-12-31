"""A whole Morse contact in real time, sound in both directions, no radio. Argument: answer, park or cq. 60 to 120 s."""
import pathlib, sys, tempfile, time
sys.path[:0] = [str(pathlib.Path(__file__).parent), str(pathlib.Path(__file__).parent.parent)]
import fakes  # noqa: F401
from ham891 import config, station
from ham891.logbook import Logbook
from ham891.radio import Radio
from ham891.sim import SimAir, SimMorse, SimPlayer, SimPtt, SimRadio
from fakes import STATION
what = sys.argv[1] if len(sys.argv) > 1 else "answer"; want = {"answer": "N0SIM", "park": "K1ABC", "cq": "W0TST"}[what]
SimMorse.SPEED = 26
d = pathlib.Path(tempfile.mkdtemp()); config.DIR = d; station.audio.set_levels = lambda: None
s = SimRadio(); r = Radio(s); r.open(); air = SimAir()
x = station.Station({**STATION, "cw_wpm": 25}, r, SimPtt(s), air, SimPlayer(air), Logbook(d / "l.db"), type("W", (), {"close": lambda s: None})()); x.start(); time.sleep(1.2)
x.cw_start("40m"); t0 = time.time(); going = False
while time.time() - t0 < 150 and not (going and not x.tx_on):
    if not going:
        row = next((h for h in x.cw_rows()["heard"] if h["call"] == want and h["cq"]), None)
        if what == "cq" and time.time() - t0 > 3: x.cw_cq(); going = True
        elif row and what != "cq": x.cw_pick(row["hz"], want); x.cw_work(want); going = True
    time.sleep(.05)
q = x.book.recent(); print(*[f"{e['who']}: {e['text']}" for e in x.cw_log], sep="\n")
print("log:", [(i["call"], i["mode"], i["rst_sent"], i["rst_rcvd"], i["name"], i["state"], round(i["freq"], 5)) for i in q], x.cw["note"], "%.0f s" % (time.time() - t0)); x.shutdown()
ok = len(q) == 1 and q[0]["call"] == want and q[0]["mode"] == "CW" and q[0]["rst_rcvd"] and not s.keyed
print("PASS" if ok else "FAIL"); sys.exit(not ok)
