import time
import pytest
from ham891 import awards, config, station
from test_station import st  # noqa: F401


def dec(text, call, cq=False, me=False, slot=None):
    slot = int(time.time() // 15) if slot is None else slot
    return {"text": text, "call": call, "cq": cq, "to_me": me, "snr": -8, "freq": 1200, "grid": "FN31", "slot": slot, "t": slot * 15, "dt": .1}


@pytest.fixture
def h(st): st.tx_on = False; st.qso.reset(); return st


def test_waits_until_they_are_free(h):
    h.hunt_add("w1aw"); assert not h.tx_on
    h._hunt_step([dec("K1ABC W1AW -05", "W1AW")]); assert not h.tx_on and "someone else" in h.hunting[0]["state"]
    h._hunt_step([dec("CQ W1AW FN31", "W1AW", cq=True)]); assert h.tx_on and h.qso.dx == "W1AW" and h.qso.state == "grid"


def test_calls_at_once_if_just_heard(h):
    h.decodes.append(dec("CQ W1AW FN31", "W1AW", cq=True)); h.hunt_add("W1AW"); assert h.tx_on


def test_gives_up_and_moves_on(h):
    h.hunt_add("W1AW"); h.hunt_add("K1ABC", first=False)
    for _ in range(4): h._hunt_step([dec("CQ W1AW FN31", "W1AW", cq=True)]); h.tx_on = False
    h._hunt_step([dec("CQ W1AW FN31", "W1AW", cq=True), dec("CQ K1ABC FN42", "K1ABC", cq=True)]); assert h.qso.dx == "K1ABC"


def test_stop_and_time_limit(h):
    h.hunt_add("W1AW"); h.stop_tx(); assert h.hunting == []
    h.hunt_add("W1AW"); h.hunting[0]["until"] = 0; h._hunt_step([dec("CQ W1AW FN31", "W1AW", cq=True)]); assert not h.tx_on


def test_only_a_real_call(h):
    for bad in ("", "ABC", h.cfg["mycall"], "W1AW; X"):
        with pytest.raises(station.Busy): h.hunt_add(bad)


def test_logging_ends_the_hunt(h):
    h.hunt_add("W1AW"); h.log_contact(call="W1AW", freq=7.074, band="40m", mode="FT8"); assert h.hunting == [] and h.logged["call"] == "W1AW"


def test_new_country_state_park(h):
    s = {"call": "JA1ABC", "country": "Japan"}; assert h.whats_new(s) == "country"
    h.log_contact(call="W1AW", freq=7.2, band="40m", mode="SSB", state="CT", park="US-0001", grid="FN31"); h._needs = None
    u = {"call": "W1XX", "country": "United States", "grid": "FN31"}; assert h.whats_new(u) == ""
    assert h.whats_new({**u, "loc": "US-MT"}) == "state" and h.whats_new({**u, "loc": "US-CT", "park": "US-0002"}) == "park"


def test_free_text(h):
    with pytest.raises(station.Busy): h.ft8_free("TU 73 GL")
    h.last_id = time.time(); h.ft8_free("tu 73 gl"); assert h.qso.message() == "TU 73 GL"
    with pytest.raises(station.Busy): h.ft8_free("FAR TOO LONG A MESSAGE")


def test_clear_spot_is_in_the_widest_gap(h):
    for f in (400, 600, 900, 2000, 2400): h.decodes.append({**dec("CQ X", "X1X"), "freq": f})
    assert 1200 < h.clear_spot() < 1700


def test_awards_and_cabrillo(h):
    for c, s, m in (("W1AW", "CT", "SSB"), ("K7ABC", "MT", "CW")):
        h.log_contact(call=c, freq=7.2, band="40m", mode=m, state=s, contest="ARRL-RTTY", rst_sent="59", rst_rcvd="59", exch_sent="MT", exch_rcvd=s, my_park="US-0001")
    a = awards.progress([dict(x, **h.places.describe(x["call"], "")) for x in h.book.search()])
    for n, of, level in ((9, 10, "Bronze"), (10, 20, "Silver"), (60, 75, "Sapphire"), (75, 100, ""), (212, 300, "")):       # the next Parks on the Air award
        p = awards.progress([{**h.book.one(1), "park": f"US-{i:04}"} for i in range(n)])["parks"]; assert (p["n"], p["of"], p["level"]) == (n, of, level)
    assert a["states"]["n"] == 2 and a["countries"]["n"] == 1 and a["activations"][0]["n"] == 2 and not a["activations"][0]["ok"]
    t, n = h.book.cabrillo("W1AW", "ARRL-RTTY"); assert n == 2 and "QSO:  7200 PH" in t and t.endswith("END-OF-LOG:\n")


def test_old_log_gains_the_new_columns(tmp_path):
    import sqlite3
    from ham891.logbook import Logbook
    d = sqlite3.connect(tmp_path / "x.db"); d.execute("CREATE TABLE qso(id INTEGER PRIMARY KEY, ts TEXT, call TEXT, freq REAL, band TEXT, mode TEXT, rst_sent TEXT, rst_rcvd TEXT, grid TEXT, power INTEGER, comment TEXT, park TEXT, wrl TEXT DEFAULT 'pending', wrl_note TEXT DEFAULT '')")
    d.execute("INSERT INTO qso(ts,call,freq,band,mode,park,grid) VALUES('2026-12-01T00:00:00Z','W1AW',7.074,'40m','FT8','','')"); d.commit(); d.close()
    b = Logbook(tmp_path / "x.db"); assert b.recent()[0]["state"] == "" and "W1AW" in b.adif("W1AW", "FN31"); assert b.unfilled()["call"] == "W1AW"


def test_distance_is_never_from_the_middle_of_the_us(h, monkeypatch):
    from ham891 import online
    from ham891.places import grid_to_ll, ll_to_grid, path
    monkeypatch.setattr(online, "_calls", {}); r = h.locate("W1AW"); assert r["km"] is None and r["country"] == "United States"
    online._calls["W1AW"] = {"grid": h.cfg["grid"]}; assert h.locate("W1AW")["km"] == 0          # same house, same square
    assert h.locate("W1AW/7")["km"] is None                                                     # portable: not at the license address
    h.heard["W1AW"] = {"grid": "FN31"}; assert h.locate("W1AW")["at"] == "FN31"
    h.cfg["known"] = {"W1AW": "FN31pr"}; assert h.locate("W1AW", "FN31")["at"] == "FN31pr" and h.locate("W1AW", "EM12")["at"] == "EM12"
    j = h.locate("JA1ABC"); assert j["km"] and not j["exact"]
    assert ll_to_grid(*grid_to_ll("DN36qt")) == "DN36qt" and path(grid_to_ll("FN31pr"), grid_to_ll("DN36qt"))[0] > 2700


def test_alerts_do_not_flood(h):
    n = len(h.events); s = {"call": "JA1ABC", "country": "Japan", "loc": "", "new": "country", "park": ""}
    h.consider_alert(s, "here"); assert len(h.events) == n                                      # nearly everything is new in a short log
    h.cfg["watch"] = "JA1"; h.consider_alert(s, "here"); h.consider_alert(s, "here"); assert len(h.events) == n + 1


def test_reply_can_start_a_little_late(h, monkeypatch):
    now = {"t": 1000 * 15 + 2.0}; sent = []
    monkeypatch.setattr(h, "now", lambda: now["t"]); monkeypatch.setattr(h, "_ft8_tx", sent.append)
    h.tx_on, h.tx_even = True, True; assert h._ft8_turn(1000) and sent == [1000]
    now["t"] += 3; assert not h._ft8_turn(1000)                     # too far in
    now["t"] = 1001 * 15 + 1; assert not h._ft8_turn(1001)          # not our turn
