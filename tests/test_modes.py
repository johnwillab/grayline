"""Every new way of transmitting: allowed only in band, stops at once, and leaves the radio unkeyed."""
import base64, io, threading, time
import pytest
from ham891 import config, digital, guard, spots, station
from ham891.errors import Busy
from ham891.logbook import Logbook
from ham891.places import Places
from ham891.radio import CONTROLS, Radio, RadioError
from ham891.sim import SimAir, SimPlayer, SimPtt, SimRadio
from fakes import STATION


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(station.audio, "set_levels", lambda: None)
    monkeypatch.setattr(digital, "pictures", lambda: tmp_path)
    s = SimRadio(); r = Radio(s); r.open()
    x = station.Station(dict(STATION), r, SimPtt(s), SimAir(), SimPlayer(), Logbook(tmp_path / "l.db"), None); x.sim = s
    x.st["radio"] = True; yield x
    x.quit.set(); x.stop_tx(); x.stop_all()


def until(f, s=8):
    t = time.time()
    while time.time() - t < s:
        if f(): return True
        time.sleep(0.02)
    return False


@pytest.mark.parametrize("mode", list(digital.TEXT))
def test_text_sends_and_stops(st, mode):
    st.text_start(mode, "40m"); st.text_send("CQ de KD7XAB KD7XAB this is a long line of test text to send"); assert until(lambda: st.sim.keyed)
    t = time.time(); st.stop_tx(); assert until(lambda: not st.sim.keyed, 1) and time.time() - t < 1 and not st._outbox


def test_text_blocked_out_of_band(st):
    st.text_start("PSK31", "20m"); st.sim.v["FA"] = "014200000"
    with pytest.raises(guard.Blocked): st.text_send("hello")
    st.sim.v["FA"] = "014070000"; st.text_send("hello KD7XAB"); assert until(lambda: st.sim.keyed)
    st.stop_tx(); st.ptt.history.clear(); st.sim.v["FA"] = "010136000"
    with pytest.raises(guard.Blocked): st.text_send("hello")
    assert True not in st.ptt.history


def test_callsign_is_added(st):
    st.text_start("PSK31", "40m"); st.last_id = 0; st.text_send("hello there"); assert "KD7XAB" in st._outbox[0][0] or until(lambda: any("KD7XAB" in m["text"] for m in st.txt_log))


def test_picture_blocked_in_data_segment(st):
    import io
    from PIL import Image
    f = io.BytesIO(); Image.new("RGB", (320, 256), (51, 102, 153)).save(f, "PNG"); png = "data:image/png;base64," + base64.b64encode(f.getvalue()).decode()
    st.sstv_start("20m"); st.sim.v["FA"] = "014074000"; st.ptt.history.clear()
    with pytest.raises(guard.Blocked): st.sstv_send(png, "Scottie S1")
    import numpy as np
    st._outbox.append(("Scottie S1", np.zeros((256, 320, 3), "uint8"))); assert until(lambda: "outside" in st.tx_error, 4)      # past the first check
    time.sleep(0.3); assert True not in st.ptt.history; st.sim.v["FA"] = "014230000"; st.sstv_send(png, "Scottie S1"); assert until(lambda: st.sim.keyed)
    st.stop_tx(); assert until(lambda: not st.sim.keyed, 1)


def test_carrier_blocked_and_short(st):
    st.sim.v["FA"] = "018100000"
    with pytest.raises(guard.Blocked): st.tune_carrier(6)
    st.sim.v["FA"] = "007100000"; st.tune_carrier(1); assert until(lambda: st.sim.keyed); assert int(st.sim.v["PC"]) <= 10
    assert until(lambda: not st.sim.keyed and st.activity == "idle", 6)


def test_wspr_beacon_power(st):
    st.wspr_start("40m", True); assert int(st.sim.v["PC"]) == 5; st.stop_tx(); assert st.wspr_state["tx"] is False


def test_controls_all_readable_and_restored_at_power_off(st):
    for k in CONTROLS: st.radio.get_control(k)
    st.session.begin(); old = st.radio.get_control("mic"); st.set_control("mic", 77); assert st.radio.get_control("mic") == 77
    st.set_control("nb", "1"); st.finish()
    assert int(st.sim.v["MG"]) == old and st.sim.v["NB0"] == "0" and st.sim.v["EX0506"] == "3"
    assert not any(c.startswith(("EX0506", "TX1", "TX2", "VX1")) and len(c) > 7 for c in st.sim.sent)


def test_modem_swr_abort(st):
    import types
    st.wl = types.SimpleNamespace(stop_modem=lambda: None, disconnect=lambda: None, close=lambda: None, connected=lambda: False)
    st.activity, st.st["swr"] = "winlink", 180; st.abort.clear(); st._watch_modem(); assert not st.abort.is_set(); st._watch_modem(); assert st.abort.is_set(); st.activity = "idle"


def test_log_edit_import_and_search(tmp_path):
    b = Logbook(tmp_path / "x.db"); a = b.add(call="W1AW", ts="2026-12-28T10:00:00Z", freq=7.074, band="40m", mode="FT4", grid="FN31"); b.edit(a, comment="nice")
    assert b.search("nice")[0]["call"] == "W1AW"; out = b.adif("KD7XAB", "DN36qt"); assert "<SUBMODE:3>FT4" in out
    c = Logbook(tmp_path / "y.db"); assert c.import_adif(out) == (1, 0) and c.import_adif(out) == (0, 1); r = c.search()[0]
    assert (r["mode"], r["band"], r["wrl"]) == ("FT4", "40m", "imported") and not c.pending(); c.delete(r["id"]); assert not c.search()


def test_cluster_line_and_login():
    import socket
    s = socket.create_server(("127.0.0.1", 0)); got = []
    def serve():
        k, _ = s.accept(); got.append(k.recv(99)); k.sendall(b"hello\r\nDX de W3LPL:     14074.0  JA1ABC       FT8 -12 dB                     1705Z\r\n"); time.sleep(1); k.close()
    threading.Thread(target=serve, daemon=True).start()
    c = spots.Cluster("Cluster", f"127.0.0.1:{s.getsockname()[1]}", "N0CALL", None); assert until(lambda: c.spots); c.close()
    v = next(iter(c.spots.values())); assert (v["call"], v["khz"], v["mode"], v["snr"]) == ("JA1ABC", 14074.0, "FT8", -12) and got == [b"N0CALL\r\n"]


def test_places():
    p = Places("DN36qt"); d = p.describe("JA1ABC", ""); assert d["country"] == "Japan" and 7000 < d["km"] < 10000
