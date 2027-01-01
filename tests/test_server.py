import os, json, threading, urllib.error, urllib.request
import pytest
from ham891 import config, server, station
from ham891.logbook import Logbook
from ham891.radio import Radio
from ham891.sim import SimAir, SimPlayer, SimPtt, SimRadio
from fakes import STATION


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(station.audio, "set_levels", lambda: None)
    s = SimRadio(); r = Radio(s); r.open()
    st = station.Station(dict(STATION), r, SimPtt(s), SimAir(), SimPlayer(), Logbook(tmp_path / "l.db"), None)
    srv, url, tok = server.make(st); threading.Thread(target=srv.serve_forever, daemon=True).start()
    def call(path, body=None, headers=None):
        q = urllib.request.Request(url.split("/?")[0] + path, data=None if body is None else json.dumps(body).encode(), headers={"X-Token": tok, **(headers or {})})
        try:
            with urllib.request.urlopen(q) as f: return f.status, json.load(f)
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
    yield st, s, call
    srv.shutdown()


def test_needs_token_and_local_host(app):
    st, s, call = app
    for h in ({"X-Token": "bad"}, {"X-Token": ""}, {"Host": "evil.example"}):
        assert call("/api/ft8_cq", {}, h)[0] == 403 and call("/api/state", None, h)[0] == 403


def test_actions(app):
    st, s, call = app
    assert call("/api/state")[1]["activity"] == "idle"
    assert call("/api/voice", {"band": "40m"})[0] == 200 and s.v["MD0"] == "1" and s.v["FA"] == "007200000" and s.v["PC"] == "050"
    assert call("/api/ft8_cq", {})[1]["error"] == "Start FT8 first."
    assert call("/api/log_add", {"call": "w1aw", "mhz": "7.2", "mode": "SSB", "park": "us-0001"})[0] == 200
    assert call("/api/log")[1]["qsos"][0]["park"] == "US-0001"
    assert call("/api/log_add", {"call": "w1aw", "mhz": "abc", "mode": "SSB"})[0] == 400
    assert call("/api/settings", {"changes": {"power_digital": 100, "mycall": "X"}})[0] == 200
    assert st.cfg["power_digital"] == 30 and st.cfg["mycall"] == "KD7XAB"
    assert call("/api/nonsense", {})[0] == 400


def test_key_never_returned(app):
    st, s, call = app
    config.set_wrl_key("SECRETKEY")
    assert "SECRETKEY" not in json.dumps(call("/api/state")[1]) and call("/api/state")[1]["wrl_key"] is True
    assert os.name == "nt" or (config.DIR / "wrl_key").stat().st_mode & 0o077 == 0        # Windows keeps other accounts out of AppData itself


# ---- parts people turn off
def test_parts_turn_off_one_at_a_time(app):
    st, s, call = app
    for n in ("binder", "nets", "binder"): assert call("/api/part", {"name": n, "on": False})[0] == 200
    assert st.cfg["off"] == ["nets", "binder"] and config.load_json("settings.json", {}).get("off", st.cfg["off"]) == ["nets", "binder"]
    assert call("/api/part", {"name": "nets", "on": True})[0] == 200 and st.cfg["off"] == ["binder"]
    assert call("/api/part", {"name": "nonsense", "on": False})[0] == 400
    assert call("/api/settings", {"changes": {"off": ["junk", "spots"]}})[0] == 200 and st.cfg["off"] == ["spots"]


def test_hf_waits_until_the_radio_has_its_settings_back(app):
    st, s, call = app
    c, r = call("/api/part", {"name": "hf", "on": False}); assert c == 400 and "Power off or Finish" in r["error"] and st.cfg["off"] == []
    st.radio.close(); assert call("/api/part", {"name": "hf", "on": False})[0] == 200 and st.want_radio is False
    for n in ("aprs", "nets", "deploy", "binder"): assert call("/api/part", {"name": n, "on": False})[0] == 200
    c, r = call("/api/part", {"name": "mesh", "on": False}); assert c == 400 and "at least one" in r["error"]


def test_parts_that_are_off_stop_running(app, monkeypatch):
    st, s, call = app
    assert call("/api/f/state")[1]["mesh"] is False
    c, r = call("/api/f/mesh_send", {"conv": "c0", "text": "x"}); assert c == 400 and "Connect a Meshtastic device" in r["error"]


def test_controls_chosen_for_the_top_bar_are_kept_for_each_kind_of_operating(app):
    st, s, call = app
    assert call("/api/settings", {"changes": {"bar": {"winlink": ["power"], "ssb": ["power", "dnr"], "junk": ["x"], "cw": "no"}}})[0] == 200
    assert st.cfg["bar"] == {"winlink": ["power"], "ssb": ["power", "dnr"]} and config.load()["bar"] == st.cfg["bar"]
    assert call("/api/settings", {"changes": {"power_digital": 999}})[0] == 200 and st.cfg["power_digital"] == st.cfg["digital_top"]
