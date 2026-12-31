import time
from ham891 import config, station
from ham891.logbook import Logbook
from ham891.radio import Radio
from ham891.sim import SimPtt, SimRadio
from ham891.winlink import NoAccount, Winlink, WinlinkError
from fakes import STATION, FakePlayer, FakeRx


class StuckModem:
    """A session that is transmitting when Stop is pressed, and leaves the PTT line on."""
    def __init__(self, sim): self.sim, self.modem, self.live = sim, None, False
    def start_pat(self): pass
    def pump_log(self): pass
    def for_radio(self, on=True): pass
    def start_modem(self): self.live = True
    def stop_modem(self): self.live = False
    def disconnect(self): pass
    def connect(self, url):
        self.sim.keyed = True
        while self.live: time.sleep(0.02)
        raise WinlinkError("gone")


def test_stop_during_winlink(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(station.audio, "set_levels", lambda: None)
    s = SimRadio(); r = Radio(s); r.open(); w = StuckModem(s)
    x = station.Station(dict(STATION), r, SimPtt(s), FakeRx(), FakePlayer(), Logbook(tmp_path / "l.db"), w)
    x.winlink_radio([{"call": c, "dial": 7_095_500, "bw": "500MAX"} for c in ("A1A", "B1B", "C1C")])
    time.sleep(1.5); assert s.keyed
    t = time.time(); x.stop_tx(); assert time.time() - t < 1 and not s.keyed
    time.sleep(1); assert x.activity == "idle" and not s.keyed and x.wl_state["text"] == "Stopped."
    assert not any("STILL" in e["text"] for e in x.events)


def test_no_winlink_account_is_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path)
    w = Winlink(print, source=tmp_path / "none.json"); w.identify("KD7XAB", "DN36")
    ask = lambda kind: w._event({"Prompt": {"id": "7", "kind": kind}})["prompt_response"]["value"]
    assert ask("pre-account-activation") == "" and "account" in w._refused
    w._refused = ""; w.direct = True; assert ask("pre-account-activation") == "confirmed" and not w._refused      # another station needs no account
    w.direct = False; config.save_json("winlink.json", {"password": "PRETEND1"})
    assert ask("pre-account-activation") == "confirmed" and ask("password") == "PRETEND1" and not w._refused


def test_no_account_stops_at_the_first_gateway(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(station.audio, "set_levels", lambda: None)
    s = SimRadio(); r = Radio(s); r.open(); w = StuckModem(s); tried = []
    def connect(url): tried.append(url); raise NoAccount("Get an account first.")
    w.connect = connect
    x = station.Station(dict(STATION), r, SimPtt(s), FakeRx(), FakePlayer(), Logbook(tmp_path / "l.db"), w)
    x.winlink_radio([{"call": c, "dial": 7_095_500, "bw": "500MAX"} for c in ("A1A", "B1B")])
    for _ in range(60):
        if x.activity == "idle": break
        time.sleep(0.1)
    assert len(tried) == 1 and x.wl_state["text"] == "Get an account first." and not w.direct
