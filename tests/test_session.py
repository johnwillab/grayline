"""Read the radio at the start, put it back at the end, and never mistake the app's own settings for his."""
import copy
import time
import pytest
from ham891 import config, station
from ham891.logbook import Logbook
from ham891.radio import FIRST_KEPT, DIGITAL, Radio, RadioError
from ham891.sim import SimPtt, SimRadio
from fakes import STATION, FakePlayer, FakeRx

HIS = {**{k: v for k, v in FIRST_KEPT}, "MD0": "1", "FA": "003860000", "FB": "007250000", "PC": "080", "SH0": "014", "NR0": "1", "EX1607": "043", "MG": "061"}


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(station.audio, "set_levels", lambda: None)
    monkeypatch.setattr("ham891.radio.time.sleep", lambda s: None)
    made = []

    def go(rig):
        r = Radio(rig); r.open()
        x = station.Station(dict(STATION), r, SimPtt(rig), FakeRx(), FakePlayer(), Logbook(tmp_path / "l.db"), None)
        x.sim = rig; x.adopt_radio(); x.st.update(radio=True, freq=r.freq(), mode=r.mode(), power=r.power()); made.append(x)
        return x
    yield go
    for x in made: x.quit.set()


@pytest.fixture
def his():
    s = SimRadio(); s.v.update(HIS); s.modes = {"C": {"SH0": "009", "NR0": "1", "NB0": "0", "NA0": "0", "GT0": "4"}}
    return s


def all_of(s): m = copy.deepcopy(s.modes); m[s.v["MD0"]] = {k: s.v[k] for k in s.per}; return {k: v for k, v in s.v.items() if k not in s.per}, m


def use(x):
    x.ft8_start("40m"); x.ft8_stop(); x.voice("20m"); x.set_control("mic", 20); x.set_control("nb", "1"); x.set_control("dnr", "0"); x.vfo("a2b")


def test_reading_at_the_start_changes_nothing(make, his):
    make(his); assert not [c for c in his.sent if len(c.rstrip(";")) > 6 or c.startswith(("MD0", "PC", "SH0")) and len(c) > 4]


def test_everything_goes_back_and_it_turns_off(make, his):
    before = all_of(his); x = make(his); use(x); assert all_of(his) != before
    r = x.finish(); after = all_of(his)
    assert after[0] == before[0] and all(after[1][m] == before[1][m] for m in before[1]) and r["bad"] == []
    assert his.off and his.sent[-2] == "PS0;" or his.off; assert not config.load_json("radio-session.json", {})["open"]


def test_protected_menus_never_written(make, his):
    x = make(his); his.v.update(EX0506="1", EX0517="+05", EX1623="1"); use(x); x.finish()
    assert not [c for c in his.sent if c[:6] in ("EX0506", "EX0507", "EX0508", "EX0517", "EX1623", "EX1701") and len(c) > 7]
    assert not [c for c in his.sent if c.startswith(("TX1", "TX2", "VX1"))]


def test_missed_power_off_uses_the_earlier_save(make, his):
    before = all_of(his); x = make(his); use(x); x.ft8_start("40m"); x.ft8_stop()          # then the laptop dies
    y = make(his); assert y.session.recovered; y.finish(); after = all_of(his)
    assert after[0] == before[0] and all(after[1][m] == before[1][m] for m in before[1])


def test_his_own_changes_since_are_kept(make, his):
    x = make(his); use(x)
    his.v.update(EX0204="07", MG="055")                      # he used it by hand after a missed power off
    make(his).finish(); assert his.v["EX0204"] == "07" and his.v["MG"] == "055" and his.v["EX0801"] == "0"


def test_app_settings_with_no_record_use_an_older_save(make, his):
    x = make(his); use(x); x.finish(); his.off = False
    his.v.update({k: v for k, v in DIGITAL}, MD0="C", PC="025")
    y = make(his); assert "save from" in y.session.recovered; y.finish()
    assert all(his.v[k] == v for k, v in FIRST_KEPT if k.startswith("EX")) and (his.v["MD0"], his.v["PC"]) == ("1", "080")


def test_app_settings_with_no_save_at_all_use_the_written_originals(make):
    s = SimRadio(); y = make(s); assert "December 27" in y.session.recovered; y.finish()
    assert all(s.v[k] == v for k, v in FIRST_KEPT if k.startswith("EX")) and s.v["MD0"] == "1" and s.v["PC"] == "050"


def test_a_setting_that_sticks_is_reported_and_radio_stays_on(make, his):
    x = make(his); use(x); his.stuck = {"EX0804"}
    with pytest.raises(RadioError, match="08-04"): x.finish()
    assert not his.off and config.load_json("radio-session.json", {})["open"] and x.want_radio
    r = x.finish(anyway=True); assert r["bad"] and his.off


def test_unplugged_keeps_the_save(make, his):
    x = make(his); use(x); his.dead = True
    try: x.radio.freq()
    except RadioError: pass
    r = x.finish(); assert "couldn't be put back" in r["text"] and config.load_json("radio-session.json", {})["open"]


def test_resume_goes_back_to_my_setup(make, his):
    x = make(his); x.voice("40m"); x.set_control("mic", 33); x.st.update(freq=7_200_000, mode="LSB", power=50); x.finish(); his.off = False
    y = make(his); assert his.v["MG"] == "061" and "7.2000" in y._resume_line
    y.resume(); assert his.v["MG"] == "033" and his.v["FA"] == "007200000" and not his.keyed


def test_power_off_unkeys_first(make, his):
    x = make(his); x.ft8_start("40m"); x.qso.call_cq(); x.tx_on = True; x.ptt.open(); x._key(True); x.finish()
    assert not his.keyed and x.activity == "idle" and his.off


def test_today_counts(make, his):
    x = make(his); x.log_contact(call="W1AW", freq=7.074, band="40m", mode="FT8", grid="FN31")
    r = x.finish(); assert r["summary"]["contacts"] == 1 and list((config.DIR / "backups").glob("*.adi"))
