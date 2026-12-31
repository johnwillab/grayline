"""Real-time simulated contact: answer a CQ, exchange reports, log it. About 80 s."""
import pathlib, sys, tempfile, time
sys.path[:0] = [str(pathlib.Path(__file__).parent), str(pathlib.Path(__file__).parent.parent)]
from ham891 import config, station
from ham891.logbook import Logbook
from ham891.radio import Radio
from ham891.sim import SimPtt, SimRadio
from fakes import STATION, FakePlayer, FakeRx
d = pathlib.Path(tempfile.mkdtemp()); config.DIR = d; station.audio.set_levels = lambda: None
s = SimRadio(); r = Radio(s); r.open(); rx = FakeRx(); p = SimPtt(s)
x = station.Station(dict(STATION), r, p, rx, FakePlayer(), Logbook(d / "l.db"), type("W", (), {"close": lambda s: None})()); x.start()
time.sleep((13.5 - time.time()) % 15)
n = int(time.time() // 15) + 1
rx.air = {n: [("CQ K5KEB EM12", 1000), ("W1AW N4IP -12", 700)], n + 2: [("KD7XAB K5KEB -12", 1000)], n + 4: [("KD7XAB K5KEB RR73", 1000)]}
x.ft8_start("40m"); keyed = []
while time.time() < (n + 6) * 15:
    if not x.tx_on and x.qso.state == "idle":
        c = [i for i in x.decodes if i.get("cq")]
        if c: x.ft8_answer(c[0]); print("answered in slot +%d at %.1fs" % (time.time() // 15 - n, time.time() % 15))
    if s.keyed and (not keyed or time.time() // 15 != keyed[-1][0]): keyed.append((time.time() // 15, round(time.time() % 15, 2)))
    time.sleep(0.02)
q = x.book.recent(); print("sent:", [i["text"] for i in x.decodes if i.get("tx")]); print("keyed (slot,sec):", [(int(a) - n, b) for a, b in keyed])
print("log:", [(i["call"], i["rst_sent"], i["rst_rcvd"], i["grid"], round(i["freq"], 4)) for i in q]); print([e["text"] for e in x.events][-4:])
x.shutdown()
ok = len(q) == 1 and [int(a) - n for a, _ in keyed] == [1, 3, 5] and not s.keyed and all(b < 1.5 for _, b in keyed)
print("PASS" if ok else "FAIL"); sys.exit(not ok)
