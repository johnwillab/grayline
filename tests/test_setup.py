"""Setup for anyone: bands and licenses, answers checked before they're kept, and an old station carried over untouched."""
import os, json, time
import pytest
from fakes import STATION, FakePlayer, FakeRx
from ham891 import audio, bands, config, detect, guard, rigs, station, tools
from ham891.errors import Busy
from ham891.logbook import Logbook
from ham891.radio import RadioError
from ham891.sim import SimRadio

NEW = {"mycall": "w1aw", "grid": "FN31pr", "license": "E", "region": 2, "bands": ["20m", "15m"], "digital_top": 25,
       "rig": {**config.RIG, "kind": "hamlib", "model": 1, "name": "Dummy", "port": os.devnull, "ptt": "cat", "watts": 100}}


def use(**k): guard.use({**STATION, **k})


def ok(dial, lo=1000, hi=1100, kind="data"):
    try: guard.check(dial, lo, hi, kind); return True
    except guard.Blocked: return False


def test_each_license_keeps_to_its_own_segments():
    every = list(bands.ORDER)
    use(license="T", bands=every); assert not ok(14_074_000) and ok(28_074_000) and ok(50_313_000)
    use(license="G", bands=every); assert ok(14_074_000) and not ok(14_020_000, kind="cw")
    use(license="E", bands=every); assert ok(14_020_000, kind="cw")
    use(license="none", bands=every); assert not ok(14_074_000)
    use(license="G", bands=["40m"]); assert ok(7_074_000) and not ok(14_074_000)             # only the bands they chose
    use(license="G", bands=every, mycall=""); assert not ok(14_074_000)


def test_every_calling_frequency_is_legal_where_it_is_offered():
    for region in bands.REGIONS:
        for lic in ("E",) if region == 2 else ("other",):
            use(license=lic, region=region, bands=list(bands.ORDER))
            for mode in ("FT8", "FT4", "PSK", "RTTY"):
                for b, hz in bands.T[mode].items(): assert guard.band_of(hz) == b and ok(hz), (region, mode, b)


def test_missing_band_is_a_plain_message():
    use(license="T", bands=["10m"])
    with pytest.raises(bands.NoBand) as e: bands.T["FT8"]["20m"]
    assert "20" in str(e.value)


def test_bad_answers_are_refused():
    assert config.check_setup(json.loads(json.dumps(NEW)))["mycall"] == "W1AW"
    for k, v in (("mycall", "not a call"), ("grid", "ZZ99"), ("license", "Q"), ("bands", ["11m"]), ("region", 9)):
        with pytest.raises(ValueError): config.check_setup({**NEW, k: v})
    for k, v in (("kind", "x"), ("ptt", "x"), ("model", 0), ("port", "")):
        with pytest.raises(ValueError): config.check_setup({**NEW, "rig": {**NEW["rig"], k: v}})


def test_old_station_is_carried_over_and_new_one_starts_blank(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path)
    c = config.load(); assert not c["setup"] and not c["mycall"] and c["rig"]["kind"] == ""
    (tmp_path / "config.json").write_text(json.dumps({"mycall": "KD7XAB", "grid": "DN36qt", "power_digital": 10}))
    c = config.load(); assert c["setup"] and c["rig"]["kind"] == "ft891" and c["bands"] == ["40m", "20m"] and c["license"] == "G" and c["first_station"]


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path)
    cfg = config.load(); p = rigs.Parts(cfg)
    x = station.Station(cfg, p.radio, p.ptt, FakeRx(), FakePlayer(), Logbook(tmp_path / "l.db"), None); x.use_parts(p)
    yield x
    x.quit.set(); x.radio.close(); audio.use(config.RIG)


@pytest.mark.skipif(not tools.find("rigctld"), reason="Hamlib isn't installed")
def test_from_nothing_to_a_working_radio(st):
    with pytest.raises(Exception): st.radio.open()
    assert st.try_radio(NEW["rig"])["ok"]
    st.setup_save(config.check_setup(json.loads(json.dumps(NEW)))); assert st.cfg["setup"] and "W1AW" in vars(st.qso).values()
    st.radio.open(); st.session.begin(); st.st["radio"] = True
    st.prepare_digital(bands.T["FT8"]["20m"], 25); assert st.radio.freq() == 14_074_000 and st.radio.power() == 25
    st.radio.set_mode("USB"); assert st.try_keying(0.1)["seen"] and st.radio.tx_state() == "0"
    assert config.load()["rig"]["model"] == 1                                             # kept for next time


def test_nothing_chosen_never_keys(st):
    with pytest.raises(RadioError): st.ptt.key(True)
    with pytest.raises(Busy): st.try_keying(0)


def test_finding_things_never_fails():
    assert isinstance(detect.ports(), list) and set(detect.sounds()) >= {"in", "out"} and isinstance(tools.engines(), (dict, list))


def test_setup_keeps_the_sound_level_worked_out_for_this_interface(st):
    a = config.check_setup(json.loads(json.dumps(NEW))); a["rig"]["mixer"] = 17; st.setup_save(a)
    b = config.check_setup(json.loads(json.dumps(NEW))); assert b["rig"]["mixer"] == 0
    st.setup_save(b); assert st.cfg["rig"]["mixer"] == 17
    c = config.check_setup(json.loads(json.dumps(NEW))); c["rig"]["out"] = "another"; st.setup_save(c); assert st.cfg["rig"]["mixer"] == 0
