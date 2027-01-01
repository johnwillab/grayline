"""Automatic Morse: reads real sound, says the right thing, stays legal, and logs only finished contacts."""
import time
import numpy as np
import pytest
from ham891 import config, guard, morse, station
from ham891.errors import Busy
from ham891.logbook import Logbook
from ham891.modes import cw
from ham891.radio import Radio
from ham891.sim import SimAir, SimPlayer, SimPtt, SimRadio
from fakes import STATION

CFG = {**STATION, "name": "Sam"}


def sound(items, noise=300, seconds=None, seed=1):
    n = int(12000 * (seconds or 0)); ys = [(int(at * 12000), cw.transmit(t, f, w)[::4] * a) for t, f, w, a, at in items]
    n = max([n] + [at + len(y) + 48000 for at, y in ys]); x = np.random.default_rng(seed).normal(0, noise, n)
    for at, y in ys: x[at:at + len(y)] += y
    return x.clip(-32000, 32000).astype("<i2")


def read(x):
    r = cw.Reader(); return [o for i in range(0, len(x), 1200) for o in r.feed(x[i:i + 1200])]


def test_reads_several_stations_at_once_at_their_own_speeds():
    o = read(sound([("CQ POTA DE K1ABC K1ABC K", 520, 16, .05, 1), ("W1AW DE N0SIM UR 5NN 5NN CO BK", 903, 23, .04, 2), ("CQ DE VE6XYZ VE6XYZ K", 1500, 13, .06, 1)]))
    got = {round(v["tone"], -2): v for v in o}; assert got[500]["text"] == "CQ POTA DE K1ABC K1ABC K" and got[900]["text"] == "W1AW DE N0SIM UR 5NN 5NN CO BK" and got[1500]["text"] == "CQ DE VE6XYZ VE6XYZ K"
    assert abs(got[500]["wpm"] - 16) < 2 and abs(got[900]["wpm"] - 23) < 2.5 and abs(got[1500]["wpm"] - 13) < 2


def test_sends_like_a_person_but_stays_easy_to_read():
    a, b, exact = (cw.timing("CQ CQ DE KD7XAB KD7XAB K", 18, f) for f in (cw.Fist("KD7XAB"), cw.Fist("KD7XAB"), None)); assert a != b and len(a) == len(exact)      # never the same twice
    dot = 1.2 / 18; dits = [x[0] / dot for x, e in zip(a, exact) if e[0] < 2 * dot]; dahs = [x[0] / dot for x, e in zip(a, exact) if e[0] > 2 * dot]
    assert len(set(dits)) > .7 * len(dits) and .8 < min(dits) and max(dits) < 1.2 and 2.4 < min(dahs) and max(dahs) < 3.8 and abs(sum(map(sum, a)) / sum(map(sum, exact)) - 1) < .15
    assert (cw.Fist("KD7XAB").dash, cw.Fist("KD7XAB").word) == (cw.Fist("KD7XAB").dash, cw.Fist("KD7XAB").word) != (cw.Fist("W1AW").dash, cw.Fist("W1AW").word)      # one person, one style
    assert len(cw.timing("SK", 18)) == 6 and max(u for _, u in cw.timing("SK", 18)[:-1]) < 1.1 * dot                                     # run together, as operators send it
    o = read(sound([("W1AW TU 73 DE KD7XAB SK", 700, 18, .05, 1)])); assert o[0]["text"] == "W1AW TU 73 DE KD7XAB SK"


class Wide(cw.Exact):
    """Hand sending as really heard on 40 m: letters 8 to 10 dots apart."""
    def __init__(self, letter=9.0, word=16.0): self.rng, self.g = np.random.default_rng(3), {"in": 1.0, "letter": letter, "word": word}
    def mark(self, e): return super().mark(e) * self.rng.uniform(.85, 1.15)
    def gap(self, kind, after=""): return self.g[kind] * self.rng.uniform(.9, 1.1)


def wide(text, wpm, amp, noise=300, **k):
    y = cw.transmit(text, 700, wpm, fist=Wide(**k))[::4] * amp; x = np.random.default_rng(2).normal(0, noise, len(y) + 84000); x[24000:24000 + len(y)] += y
    return x.clip(-32000, 32000).astype("<i2")


def test_reads_callsigns_sent_with_wide_gaps_and_waits_for_the_end():
    o = read(wide("CQ CQ DE KD7XAB KD7XAB K", 12, .05)); assert len(o) == 1, o             # one over: a long pause between words isn't the end
    assert o[0]["text"] == "CQ CQ DE KD7XAB KD7XAB K" and morse.sender(o[0]["text"]) == "KD7XAB"
    o = read(wide("W1AW DE KD7XAB KN", 13, .05, letter=6)); assert o[0]["text"] == "W1AW DE KD7XAB KN"


def test_reads_a_weak_slow_cq():
    o = read(wide("CQ CQ CQ DE KD7XAB KD7XAB K", 10, .012, letter=4, word=8)); assert any(morse.sender(v["text"]) == "KD7XAB" and "CQ" in v["text"].split() for v in o), o


@pytest.mark.parametrize("raw,mended", [("K D 7 X A B", "KD7XAB"), ("KD 7 XABKN", "KD7XAB KN"), ("DEW1 AW K", "DE W1AW K"), ("CQCQ DE W1AW W1AW K", "CQ CQ DE W1AW W1AW K"), ("W1 A W K DE KD 7 XAB", "W1AW K DE KD7XAB"),
    ("KD7XAB K 5NN CT", "KD7XAB K 5NN CT"), ("TU UR 5 NN MT", "TU UR 5 NN MT"), ("KD7XAB DE W1AW UR 579 579 NAME HAL K", "KD7XAB DE W1AW UR 579 579 NAME HAL K"), ("CQ DE W1AW/7 K", "CQ DE W1AW/7 K")])
def test_mends_spacing_only_where_it_is_certain(raw, mended): assert cw.tidy(raw) == mended


def test_scraps_from_an_unknown_signal_are_not_shown():
    assert not any(cw.sane(t, .6) for t in ("EE EF", "B E", "TT", "ET", "E T E", "N EWT")) and all(cw.sane(t, .6) for t in ("TU 73", "AGN?", "K1ABC", "R R C")) and cw.sane("HW CT", .6, known=True)


def test_noise_and_a_carrier_read_as_nothing_with_a_callsign():
    x = sound([], 400, 40).astype(float) + 900 * np.sin(2 * np.pi * 1000 * np.arange(480000) / 12000)
    assert not [o for o in read(x.astype("<i2")) if morse.calls_in(o["text"])]


@pytest.mark.parametrize("text,call", [("CQ CQ DE W1AW W1AW K", "W1AW"), ("CQ POTA K7ABC K7ABC", "K7ABC"), ("TU UR5NN 5NN MT", ""), ("KD7XAB DE VE6XYZ K", "VE6XYZ"), ("CQ DE W1AW/7 K", "W1AW/7")])
def test_whose_call(text, call): assert morse.sender(text, "KD7XAB") == call


def test_reads_reports_names_and_places():
    d = morse.details("KD7XAB DE N0SIM GM UR RST 5NN 579 NAME SAM QTH DENVER HW? K"); assert (d["rcvd"], d["name"], d["qth"]) == ("599", "Sam", "Denver") and "state" not in d
    assert morse.details("KD7XAB UR 57N 57N CT CT BK") == {"rcvd": "579", "state": "CT"} and "state" not in morse.details("5NN DE W1AW")
    assert morse.explain("KD7XAB UR 5NN MT BK") == "KD7XAB your 599 MT (back to you)"


def test_answers_an_ordinary_cq_through_to_the_log():
    c = morse.Contact(CFG, "W1AW"); assert c.hear("K2XX DE W1AW R R UR 579", 20, 1) == ""                # busy with someone else
    assert c.hear("CQ CQ DE W1AW W1AW K", 20, 9) == "DE KD7XAB KD7XAB K"
    assert c.hear("KD7XAB DE W1AW GM UR 579 579 NAME HAL QTH NEWINGTON K", 20, 20) == "TU UR 5NN NAME SAM QTH MT DE KD7XAB K" and not c.log_it
    assert c.hear("W1AW R TU 73 KD7XAB DE W1AW SK", 20, 40) == "TU 73 DE KD7XAB SK" and c.log_it and c.got["rcvd"] == "579" and c.got["name"] == "Hal"


def test_gives_a_name_and_place_only_when_they_did_or_asked():
    def first(t): c = morse.Contact(CFG, "W1AW"); c.hear("CQ DE W1AW K", 20, 1); return c.hear(t, 20, 9)
    assert first("KD7XAB UR 599 K") == "TU UR 5NN DE KD7XAB K" and first("KD7XAB UR 599 NAME HAL K") == "TU UR 5NN NAME SAM DE KD7XAB K"
    assert first("KD7XAB UR 599 NAME? K") == "TU UR 5NN NAME SAM DE KD7XAB K"


def test_park_contact_is_short():
    c = morse.Contact(CFG, "K1ABC"); assert c.hear("CQ POTA DE K1ABC K", 9.5, 1) == "KD7XAB"
    assert c.hear("KD7XAB 5NN CT BK", 9.5, 9) == "TU 55N MT DE KD7XAB" and c.hear("BK TU 73 E E", 9, 20) == "" and c.log_it and c.got["state"] == "CT"
    c = morse.Contact(CFG, "K1ABC", "US-0001"); c.hear("CQ POTA DE K1ABC K", 5, 1); assert c.hear("KD7XAB 5NN CT BK", 5, 9) == "TU 53N 53N MT MT DE KD7XAB"      # weak: said twice


@pytest.mark.parametrize("ask,answer", [("ST?", "MT MT"), ("STATE ?", "MT MT"), ("QTH AGN", "MT MT"), ("RST?", "5NN 5NN"), ("NAME?", "SAM SAM"), ("AGN?", "TU 5NN 5NN MT MT DE KD7XAB"), ("?", "TU 5NN 5NN MT MT DE KD7XAB")])
def test_repeats_only_the_part_they_asked_for(ask, answer):
    c = morse.Contact(CFG, "K1ABC"); c.hear("CQ POTA K1ABC", 20, 1); c.hear("KD7XAB 5NN CT", 20, 9); assert c.hear(ask, 20, 15) == answer and not c.log_it
    assert c.hear("TU 73", 20, 25) == ("" if "KD7XAB" in answer else "73 DE KD7XAB") and c.log_it          # the last thing we send has our callsign in it


def test_a_half_heard_call_is_sent_again_and_nothing_else():
    c = morse.Contact(CFG, "K1ABC"); c.hear("CQ POTA K1ABC", 20, 1); assert c.hear("KD7?", 20, 5) == c.hear("KD7XAB?", 20, 9) == "KD7XAB KD7XAB" and c.state == "called"


def test_contests_get_their_own_exchange_or_nothing():
    c = morse.Contact(CFG, "K1ABC"); assert c.hear("CQ TEST K1ABC", 20, 1) == "" and c.over and "exchange" in c.note
    k = {**CFG, "contest": {"name": "CQ-WPX-CW", "send": "", "serial": True, "next": 7}}; c = morse.Contact(k, "K1ABC")
    assert c.hear("CQ TEST K1ABC", 6, 1) == "KD7XAB" and c.hear("KD7XAB 5NN 123", 20, 5) == "5NN 007 DE KD7XAB" and c.hear("TU K1ABC", 20, 9) == "" and c.log_it and c.got["exch"] == "123"
    k = {**CFG, "contest": {"name": "ARRL-FIELD-DAY", "send": "1D MT", "serial": False, "next": 1}}; c = morse.Contact(k, "K1ABC"); c.hear("CQ FD K1ABC", 20, 1); assert c.hear("KD7XAB 3A CT", 20, 5) == "1D MT DE KD7XAB" and c.rst == ""
    c = morse.Contact(CFG, "K1ABC"); assert c.hear("CQ SST K1ABC", 20, 1) == "KD7XAB" and c.hear("KD7XAB HAL CT", 20, 5) == "SAM MT DE KD7XAB" and c.got["state"] == "CT"


def test_nothing_automatic_is_ever_long():
    """Every path through a contact, at every strength, with the longest first name allowed."""
    import itertools
    says = ["CQ DE W1AW K", "CQ POTA DE W1AW K", "CQ SST W1AW", "CQ TEST W1AW", "KD7?", "KD7XAB?", "W1AW", "KD7XAB DE W1AW UR 579 579 NAME HAL QTH NEWINGTON CT RIG IS FT991 ANT DIPOLE WX COLD HW? K",
            "KD7XAB 5NN CT BK", "AGN?", "NAME? QTH? RST?", "TU 73"]
    k = {**CFG, "name": "Christopher James", "qth": "Montana", "contest": {"name": "X", "send": "MT", "serial": True, "next": 7}}; most = {}
    for park, call, snr, steps in itertools.product(("", "US-0001"), ("W1AW", ""), (5, 20), itertools.product(says, repeat=3)):
        c = morse.Contact({**k, "my_park": park}, call); out = [c.tick(5), c.tick(10)] if not call else []
        for i, t in enumerate(steps):
            out.append(c.hear(t, snr, 20 + 10 * i))
            if c.over: break
        for m in out: most[c.kind] = max(most.get(c.kind, ("", 0)), (m, len(m.split())), key=lambda x: x[1])
    assert most["chat"][1] <= 12 and all(v[1] <= 9 for n, v in most.items() if n != "chat"), most


def test_park_number_reaches_the_log(st):
    st.cw_start("40m"); st.cw_work("K1ABC", "us-0001"); c = st.cw_contact; assert c.brief; c.got = {"rcvd": "599", "state": "CT"}; st._cw_log_contact(c)
    q = st.book.recent()[0]; assert (q["park"], q["mode"], q["state"], q["rst_rcvd"]) == ("US-0001", "CW", "CT", "599"); assert True not in st.ptt.history


def test_waits_when_they_pick_someone_else_and_gives_up_after_four():
    c = morse.Contact(CFG, "K1ABC"); assert c.hear("CQ POTA K1ABC", 20, 1); assert c.hear("W7XYZ 5NN CT BK", 20, 8) == "" and c.state == "wait"
    for i in range(3): assert c.hear("TU 73 QRZ K1ABC", 20, 20 + i)
    assert c.hear("CQ POTA K1ABC", 20, 60) == "" and c.over and not c.log_it


def test_repeats_when_asked_and_never_logs_half_a_contact():
    c = morse.Contact(CFG, "W1AW"); c.hear("CQ DE W1AW K", 20, 1); assert c.hear("KD7?", 20, 5) and c.tries == 2
    c.hear("KD7XAB 599", 20, 9); assert c.hear("AGN?", 20, 15).count("5NN") == 2; assert c.tick(20) == ""; c.repeats = 1
    assert c.tick(60) == "" and c.over and not c.log_it


def test_cq_asks_first_reads_the_caller_and_corrects_the_call():
    c = morse.Contact(CFG); assert c.tick(2) == "" and c.tick(5) == "QRL? DE KD7XAB"; c.at = 8; assert c.tick(13).startswith("CQ CQ DE KD7XAB")
    assert c.hear("KD7XAB DE W0TSS K", 20, 20) == "W0TSS TU UR 5NN DE KD7XAB K"; assert c.hear("DE W0TST W0TST UR 559 559 K", 20, 40) == "W0TST TU 73 DE KD7XAB SK" and c.log_it and c.dx == "W0TST"
    d = morse.Contact(CFG); d.hear("QSO IN PROGRESS", 20, 1); assert d.over and "using this frequency" in d.note
    d = morse.Contact(CFG); d.tick(5); d.hear("R R C", 20, 8); assert d.over and "using this frequency" in d.note


@pytest.fixture
def st(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(station.audio, "set_levels", lambda: None)
    s = SimRadio(); r = Radio(s); r.open(); air = SimAir()
    x = station.Station({**STATION}, r, SimPtt(s), air, SimPlayer(air), Logbook(tmp_path / "l.db"), None); x.sim = s; x.st["radio"] = True; yield x
    x.quit.set(); x.stop_tx(); x.stop_all()


def until(f, s=8):
    t = time.time()
    while time.time() - t < s:
        if f(): return True
        time.sleep(0.02)
    return False


def test_sends_only_when_told_stops_at_once_and_blocks_out_of_segment(st):
    st.cw_start("40m"); time.sleep(.6); assert True not in st.ptt.history
    with pytest.raises(Busy): st.cw_work("")
    st.cw_send("HELLO KD7XAB TEST TEST TEST"); assert until(lambda: st.sim.keyed); st.stop_tx(); assert until(lambda: not st.sim.keyed, 1) and not st._cw_say
    time.sleep(.3); st.ptt.history.clear()
    for f in ("007200000", "007024000", "010110000"):
        st.sim.v["FA"] = f
        for go in (lambda: st.cw_send("HI"), lambda: st.cw_work("W1AW"), st.cw_cq):
            with pytest.raises(guard.Blocked): go()
    st.sim.v["FA"] = "007040000"; st.cw_work("W1AW"); st.sim.v["FA"] = "007200000"; st._cw_first = ("CQ DE W1AW", 20)
    assert until(lambda: "outside" in st.tx_error), (st.tx_error, st.tx_on, st.cw, st.cw_contact and vars(st.cw_contact), st._dig_thread.is_alive(), list(st.events)[-3:])
    assert True not in st.ptt.history and not st.tx_on


def test_search_moves_but_never_keys(st, monkeypatch):
    monkeypatch.setattr(morse, "DWELL", .3); st.cw_start("20m", search=True); a = st.st["freq"]; assert until(lambda: st.radio.freq() != a and st.cw["search"])
    assert True not in st.ptt.history and all(guard.check(f, 640, 760) for r in morse.SEARCH.values() for f in r)


def test_half_received_callsign_is_never_offered(st):
    s = {"wpm": 20, "snr": 20}; st._cw_row(7040700, "CQ POTA DE K1AN", s, time.time(), live=True); assert [r["call"] for r in st.cw_rows()["heard"]] == [""]
    st._cw_row(7040700, "CQ POTA DE K1ABC K1A", s, time.time(), live=True); assert st.cw_rows()["heard"][0]["call"] == "K1ABC"
