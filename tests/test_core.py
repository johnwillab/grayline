import pytest
from ham891 import guard
from ham891.radio import FIRST_KEPT, DIGITAL, Radio, RadioError, allowed_set
from ham891.sim import SimRadio


@pytest.fixture
def rig():
    s = SimRadio(); r = Radio(s); r.open()
    return s, r


@pytest.mark.parametrize("hz", [7_074_000, 14_074_000, 7_102_300, 14_096_300])
def test_guard_allows(hz):
    guard.check(hz)


@pytest.mark.parametrize("hz", [3_573_000, 10_136_000, 21_074_000, 7_023_000, 7_123_000,
                                14_148_000, 14_098_500, 7_200_000, 28_074_000, 5_357_000])
def test_guard_blocks(hz):
    with pytest.raises(guard.Blocked):
        guard.check(hz)


@pytest.mark.parametrize("cmd", ["TX1;", "TX2;", "MX1;", "VX1;", "EX05061;", "EX05063;", "AC002;",
                                 "PS0;", "FA007074000;TX1;", "KY11;", "EX0507 1;", "PB01;", "EX16153;"])
def test_dangerous_writes_blocked(cmd):
    assert not allowed_set(cmd)


def test_put_cannot_send_blocked(rig):
    s, r = rig
    n = len(s.sent)
    for key, val in (("TX", "1"), ("EX0506", "1"), ("VX", "1"), ("FA", "007074000;TX1")):
        with pytest.raises(RadioError):
            r.put(key, val)
    with pytest.raises(RadioError):
        r.ask("TX1;")
    assert len(s.sent) == n


def test_profiles_round_trip(rig):
    s, r = rig
    assert r.mismatches(DIGITAL) == []
    r.apply(FIRST_KEPT)
    assert (s.v["EX0801"], s.v["SH0"], s.v["NR0"], s.v["EX1616"]) == ("0", "010", "1", "1")
    assert len(r.apply(DIGITAL)) == 8 and r.mismatches(DIGITAL) == []
    assert s.v["EX0506"] == "3" and not any(c.startswith("EX0506") and len(c) > 7 for c in s.sent)


def test_freq_power_unplug(rig):
    s, r = rig
    r.set_freq(14_074_000); assert r.freq() == 14_074_000
    r.set_power(500); assert r.power() == 100
    s.dead = True
    with pytest.raises(RadioError):
        r.freq()
    assert not r.connected


def test_radio_off():
    s = SimRadio(); s.v["ID"] = "9999"; r = Radio(s)
    with pytest.raises(RadioError):
        r.open()
    assert not r.connected
