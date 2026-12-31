import threading, time
import pytest
from ham891 import config, guard, station
from ham891.logbook import Logbook
from ham891.radio import Radio, RadioError
from ham891.sim import SimPtt, SimRadio
from fakes import STATION, FakePlayer, FakeRx


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(station.audio, "set_levels", lambda: None)
    s = SimRadio(); r = Radio(s); r.open()
    x = station.Station(dict(STATION), r, SimPtt(s), FakeRx(), FakePlayer(), Logbook(tmp_path / "l.db"), None)
    x.sim = s; x.activity = "ft8"; x.st["freq"] = 7074000; r.set_freq(7074000); x.qso.call_cq(); x.tx_on = True
    yield x
    x.quit.set()


def tx(x):
    x._ft8_tx((time.time() - 0.4) / 15)          # a "slot" that starts right now


def test_tx_keys_and_unkeys(st, monkeypatch):
    monkeypatch.setattr(station.ft8, "waveform", lambda *a, **k: __import__("numpy").zeros(48000, "<i2"))
    tx(st); assert st.ptt.history == [True, False] and not st.sim.keyed and st.player.n == 1


@pytest.mark.parametrize("hz", [14_098_600, 7_200_000, 21_074_000, 3_573_000])
def test_never_keys_out_of_band(st, hz):
    st.radio.set_freq(hz)
    with pytest.raises(guard.Blocked): tx(st)
    assert True not in st.ptt.history


def test_wrong_mode_never_keys(st):
    st.radio.set_mode("USB")
    with pytest.raises(station.Busy): tx(st)
    assert True not in st.ptt.history


def test_high_swr_and_no_power_abort(st):
    st.sim.rf = False
    with pytest.raises(station.Busy, match="No power"): tx(st)
    assert not st.sim.keyed
    st.sim.rf = True; st.radio.meters = lambda: {"po": 90, "alc": 50, "swr": 200}
    with pytest.raises(station.Busy, match="SWR"): tx(st)
    assert not st.sim.keyed


def test_unplug_during_tx_unkeys(st):
    threading.Timer(1.0, lambda: setattr(st.sim, "dead", True)).start()
    with pytest.raises(RadioError): tx(st)
    assert st.ptt.history[-1] is False


def test_stop_button_mid_tx(st):
    threading.Timer(1.0, st.stop_tx).start(); t = time.time(); tx(st)
    assert time.time() - t < 2.5 and not st.sim.keyed and not st.tx_on
    with pytest.raises(station.Busy): st._key(True)
    assert not st.sim.keyed


def test_watchdog(st, monkeypatch):
    monkeypatch.setattr(station, "MAX_KEY", 0.5)
    threading.Thread(target=st._watchdog, daemon=True).start(); st._key(True); time.sleep(1.2)
    assert not st.sim.keyed and not st.tx_on


def test_one_thing_at_a_time(st):
    with pytest.raises(station.Busy): st.winlink_internet()
    with pytest.raises(station.Busy): st.voice("40m")


def test_gateway_out_of_band_refused(st):
    st.activity = "idle"
    with pytest.raises(guard.Blocked): st.winlink_radio([{"call": "X", "dial": 10_145_000, "bw": "500MAX"}])
    assert st.activity == "idle"


def test_nothing_is_sent_once_the_page_has_died(st):
    """The Stop button is on the page. The window calls this when WebKit crashes, and it has to work even if the VHF side doesn't."""
    from types import SimpleNamespace
    from ham891 import window
    def broken(): raise OSError("no Bluetooth")
    st.field, st.tx_on, st.hunting = SimpleNamespace(stop=broken, close=lambda: None), True, ["W1AW"]
    with pytest.raises(OSError): window.stop_sending(st)
    assert not st.tx_on and not st.hunting and st.abort.is_set() and "transmit is off" in list(st.events)[-1]["text"]
