"""World Radio League from end to end, against a stand-in that refuses what its API document says it refuses."""
import time
import pytest
from fake_wrl import FakeWrl
from ham891 import config, feeds, online, server, spots
from ham891.logbook import Logbook, alike, mode_name
from test_server import app  # noqa: F401
from test_station import st  # noqa: F401

AT = "2026-12-28T06:00:00Z"
Q = dict(ts=AT, freq=7.0755, band="40m", mode="FT8", rst_sent="-07", rst_rcvd="-12", grid="EM12", power=25, name="Pat Smith", state="TX", filled=1)


@pytest.fixture
def w(st, tmp_path, monkeypatch):
    """A station whose WRL account is the stand-in. st.go() is one pass of what the sending thread does."""
    monkeypatch.setattr(config, "DIR", tmp_path); config.set_wrl_key("K"); f, real = FakeWrl(), online._call
    monkeypatch.setattr(online, "_call", lambda base, *a, **k: real(f.url, *a, **k)); st.book = Logbook(tmp_path / "wrl.db")
    def go():
        for x in st.book.doomed(): st._wrl_remove("K", x)
        for q in st.book.pending(): st._wrl_one("K", q)
    st.go = go; yield f; f.close()


def sent(w, method): return [b for m, p, b in w.calls if m == method]


def test_sent_once_and_then_only_the_changes(st, w):
    i = st.log_contact(call="k5keb", park="US-0001", **Q); st.go(); q = st.book.one(i); c = w.contacts[q["wrl_id"]]
    assert q["wrl"] == "sent" and (c["name"], c["state"], c["gridsquare"], c["stationCallsign"], c["myGridsquare"]) == ("Pat Smith", "TX", "EM12", "KD7XAB", "DN36qt")
    st.book.edit(i, comment="", mode="FT8"); assert st.book.one(i)["wrl"] == "sent"                  # nothing really changed
    st.cfg["grid"] = "FN31pr"; st.book.edit(i, comment="Nice", state=""); st.go()                    # moved house since
    assert sent(w, "PATCH") == [{"notes": "Nice", "state": ""}] and w.contacts[q["wrl_id"]]["myGridsquare"] == "DN36qt" and st.book.tally() == {"sent": 1, "lacking": 0}


def test_filling_in_what_wrl_lacks_only_when_asked(st, w):
    """Older versions never told WRL the names they looked up."""
    i, j = st.log_contact(call="K5KEB", park="US-0001", **Q), st.log_contact(call="N0ABC", **{**Q, "grid": "1234"}); st.go(); c = w.contacts[st.book.one(i)["wrl_id"]]; c.update(name=None, state=None, notes="Written there", gridsquare="EM13")
    st.book._db.execute("DELETE FROM wrl"); w.calls.clear(); st.wrl_pull(everything=True); st.go()
    assert not sent(w, "PATCH") and not sent(w, "POST") and st.snapshot()["wrl"]["lacking"] == 1                                        # opening the new version changes nothing there
    assert st.book.fill_there() == 1 and st.book.one(j)["wrl"] == "sent"; st.go()
    assert sent(w, "PATCH") == [{"name": "Pat Smith", "state": "TX"}] and (c["notes"], c["gridsquare"]) == ("Written there", "EM13") and st.snapshot()["wrl"]["lacking"] == 0


def test_a_strange_answer_does_not_end_sending(st, w, monkeypatch):
    def strange(*a, **k): raise TypeError("odd")
    monkeypatch.setattr(st.quit, "wait", lambda t=0, n=iter([False, False, True, True, True]): next(n)); real = online.wrl_send
    st.log_contact(call="K5KEB", **Q); monkeypatch.setattr(online, "wrl_send", strange); st._wrl_loop(); assert "couldn't read" in st.wrl_msg and st._wrl_wait > time.time() + 200 and st.book.pending()
    monkeypatch.setattr(online, "wrl_send", real); monkeypatch.setattr(st.quit, "wait", lambda t=0, n=iter([False, False, True]): next(n)); st._wrl_wait = 0; st.cfg["wrl_pull"] = False; st._wrl_loop(); assert not st.book.pending() and st.wrl_msg == ""


def test_refused_contact_goes_again_when_corrected(st, w):
    i = st.log_contact(call="K5KEB", **{**Q, "band": "2200m"}); st.go(); q = st.book.one(i)
    assert q["wrl"] == "failed" and "Not a band" in q["wrl_note"] and st.snapshot()["wrl"]["refused"] == 1
    st.book.edit(i, band="40m"); assert st.book.one(i)["wrl"] == "pending"; st.go(); assert st.book.one(i)["wrl"] == "sent"


def test_a_change_during_sending_is_not_lost(st, w):
    i = st.log_contact(call="K5KEB", **Q); w.on_call = lambda m, b: st.book.edit(i, comment="Late"); st.go(); w.on_call = None
    assert st.book.one(i)["wrl"] == "edited"; st.go(); assert next(iter(w.contacts.values()))["notes"] == "Late" and not st.book.pending()
    j = st.log_contact(call="W1AW", **Q); w.on_call = lambda m, b: st.book.delete(j); st.go(); w.on_call = None         # deleted while it was on its way
    assert len(w.contacts) == 2; st.go(); assert len(w.contacts) == 1


def test_deleting(st, w):
    a, b = (st.log_contact(call=c, **Q) for c in ("K5KEB", "W1AW")); st.go(); st.book.delete(a); st.book.delete(b, there=True); st.go()
    assert [c["call"] for c in w.contacts.values()] == ["K5KEB"]; st.wrl_pull(True); assert st.book.recent() == []       # and it doesn't come back
    c = st.log_contact(call="N0ABC", **Q); st.go(); w.contacts.popitem(); st.book.delete(c, there=True); st.go(); assert not st.book.doomed()


def test_deleted_there_and_edited_here(st, w):
    i = st.log_contact(call="K5KEB", **Q); st.go(); w.contacts.clear(); st.book.edit(i, comment="Hi"); st.go(); q = st.book.one(i)
    assert (q["wrl"], q["wrl_id"]) == ("failed", "") and "any more" in q["wrl_note"]; st.book.retry_failed(); st.go(); assert len(w.contacts) == 1


def test_corrections_made_there(st, w):
    i = st.log_contact(call="K5KEB", contest="ARRL-FD", exch_sent="1D MT", exch_rcvd="2A NTX", comment="Loud", **Q); st.go(); c = next(iter(w.contacts.values())); assert st.wrl_pull(True)["corrected"] == 0
    w.store(c, call="K5KEC", notes=c["notes"].replace("Loud", "Very loud"), name=""); st.book.edit(i, comment="Mine wins"); assert st.wrl_pull(True)["corrected"] == 1; q = st.book.one(i)
    assert (q["call"], q["name"], q["comment"]) == ("K5KEC", "Pat Smith", "Mine wins")                # a blank there erases nothing
    st.go(); assert "call" not in sent(w, "PATCH")[0]; c = w.contacts[q["wrl_id"]]; w.store(c, notes=c["notes"].replace("Mine wins", "Theirs")); st.wrl_pull(True); assert st.book.one(i)["comment"] == "Theirs"


def test_logged_from_both(st, w):
    c = w.add(call="K5KEB", timestamp="2026-12-28T06:09:00Z", band=40, freq=7.0755, mode="FT8", rstSent="-07", notes="By phone"); i = st.log_contact(call="K5KEB", park="US-0001", **Q); st.go(); q = st.book.one(i)
    assert q["wrl_id"] == c["id"] and q["comment"] == "By phone" and q["wrl"] == "edited"; st.go(); c = w.contacts[c["id"]]
    assert c["name"] == "Pat Smith" and c["theirActivities"][0]["ref"] == "US-0001" and c["notes"] == "By phone" and len(w.contacts) == 1


def test_read_back_keeps_two_modes_apart(st, w):
    a = st.log_contact(call="K5KEB", **{**Q, "mode": "FT4"}); w.add(call="K5KEB", timestamp=AT, band=40, freq=7.0755, mode="FT8"); w.add(call="W7UHF", timestamp=AT, band=.7, freq=446., mode="FM"); st.wrl_pull(True)
    assert st.book.one(a)["wrl"] == "pending" and len(st.book.search("K5KEB")) == 2 and st.book.search("W7UHF")[0]["band"] == "70cm"
    assert alike("USB", "SSB") and alike("USB", "LSB") and alike("FT4", "MFSK") and not alike("FT4", "JS8") and not alike("FT8", "MFSK")


def test_reads_everything_once_a_week(st, w):
    w.add(call="K5KEB", timestamp="2020-01-01T00:00:00Z"); assert st.wrl_pull()["added"] == 1; w.add(call="W1AW", timestamp="2020-01-02T00:00:00Z")
    assert st.wrl_pull()["added"] == 0; config.save_json("wrl-pull.json", {**config.load_json("wrl-pull.json", {}), "full": time.time() - 8 * 86400}); assert st.wrl_pull()["added"] == 1


def test_parks_summits_and_islands(st, w):
    assert [online.kind_of(x) for x in ("US-0662", "K-1234", "KFF-0662", "VKFF-0001", "W7M/BE-001", "NA-001", "NA-0001")] == ["POTA", "POTA", "WWFF", "WWFF", "SOTA", "IOTA", "POTA"]
    i = st.log_contact(call="K5KEB", park="US-9999", my_park="US-0001", **Q); st.go(); q = st.book.one(i); c = w.contacts[q["wrl_id"]]
    assert c["notes"] == "Park US-9999" and c["myActivities"][0]["ref"] == "US-0001" and "US-9999" in q["wrl_note"]          # only the unknown one moves
    st.book.edit(i, comment="Hi"); st.go(); assert w.contacts[q["wrl_id"]]["notes"] == "Hi; Park US-9999"
    st.book.edit(i, park="KFF-0662"); st.go(); c = w.contacts[q["wrl_id"]]; assert c["theirActivities"][0]["type"] == "WWFF" and st.book.one(i)["wrl_note"] == ""


def test_what_is_wrong_is_said(st, w):
    st.log_contact(call="K5KEB", **Q); q = st.book.pending()[0]
    for code, words in (("MEMBERSHIP_REQUIRED", "membership"), ("KEY_REVOKED", "turned off"), ("INVALID_KEY", "didn't accept the key")):
        w.down = (403, code, "x")
        with pytest.raises(online.WrlError) as e: st._wrl_one("K", q)
        assert words in str(e.value) and e.value.retry
    w.down = (409, "CONFLICT", "That logbook is locked", ); st._wrl_one("K", q); assert st.book.one(q["id"])["wrl_note"] == "That logbook is locked."


def test_waits_a_moment_for_the_name(st, w):
    st.log_contact(call="K5KEB", **{**Q, "name": "", "filled": ""}); q = st.book.pending()[0]; assert st._wrl_early(q); st._wrl_held[q["id"]] = 0; assert not st._wrl_early(q)
    st.cfg["fill_log"] = False; st._wrl_held.clear(); assert not st._wrl_early(q)


def test_where_they_were_not_where_they_live(st, monkeypatch):
    monkeypatch.setattr(online, "lookup", lambda c: {"name": "Pat Smith", "state": "CT", "grid": "FN31pr"}); P = {"US-0001": {"state": "ME", "grid": "FN54vh"}, "US-4582": {"state": "", "grid": ""}}
    def park(r):
        if r not in P: raise feeds.NotFound("no")
        return P[r]
    monkeypatch.setattr(feeds, "park", park); d = lambda *a: tuple(st.details(*a).values())
    assert d("W1AW") == ("Pat Smith", "CT", "FN31pr") and d("W1AW", "US-0001") == ("Pat Smith", "ME", "FN54vh") and d("W1AW/7") == d("W1AW", "US-4582") == d("W1AW", "US-9999") == d("W1AW", "KFF-0001") == ("Pat Smith", "", "")
    assert d("DL1ABC") == ("", "", "") and st.listed("VP9/W1AW") and st.listed("VE3RAC") and not st.listed("DL1ABC")


def test_lookup_uses_the_licensed_call_and_remembers(tmp_path, monkeypatch):
    assert [online.base_call(c) for c in ("w1aw", "VP9/W1AW", "W1AW/7", "KH6/W1AW/P", "VK9X/W1AW", "W1AW/VK9X", "hello", "", "LZ1876TMS")] == ["W1AW"] * 6 + ["", "", "LZ1876TMS"]
    asked, answer = [], {"status": "VALID", "name": "PAT", "address": {"line2": "HELENA, MT 59601-1234"}, "location": {"gridsquare": "DN36qt"}}
    def site(u, timeout=10): asked.append(u); return answer
    def away(*a, **k): raise OSError
    monkeypatch.setattr(config, "TESTING", False); monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(online, "_json", site); monkeypatch.setattr(online, "_calls", {}); monkeypatch.setattr(online, "_read", None)
    assert online.lookup("VP9/W1AW")["name"] == online.lookup("W1AW")["name"] == "Pat" and len(asked) == 1 and online.lookup("W1AW")["town"] == "Helena, MT 59601-1234"
    monkeypatch.setattr(online, "_json", away)
    for old in (0, 200 * 86400):                                    # the next day without internet, and half a year later
        monkeypatch.setattr(online, "_calls", {}); monkeypatch.setattr(online, "_read", None); monkeypatch.setattr(time, "time", lambda t=time.time() + old: t)
        assert online.lookup("W1AW")["grid"] == online.cached_grid("W1AW") == "DN36qt"
    with pytest.raises(ValueError): online.lookup("K5KEB", second=away)
    # The FCC's site can't know a Canadian, and an answer that never came isn't remembered as "nobody".
    monkeypatch.setattr(online, "_json", site); asked.clear()
    with pytest.raises(ValueError): online.lookup("VE3SUN", second=away)
    assert online.lookup("VE3SUN", second=lambda c: {"call": c, "found": True, "name": "Lee", "grid": "FN03"})["name"] == "Lee" and asked == []


def test_names_from_records_in_capitals():
    for raw, name in (("DENNIS G MCDONALD JR", "Dennis G McDonald Jr"), ("PAT O'BRIEN", "Pat O'Brien"), ("KIM NG", "Kim Ng"), ("Pat Smith", "Pat Smith")): assert online._proper(raw) == name
    for raw, name in (("ARRL HQ OPERATORS CLUB", "ARRL HQ Operators Club"), ("ST PAUL VHF SOCIETY", "St Paul VHF Society")): assert online._proper(raw, True) == name


def test_adif_there_and_back(tmp_path):
    a, b = Logbook(tmp_path / "a.db"), Logbook(tmp_path / "b.db"); a.add(call="K5KEB", my_park="US-0001", park="KFF-0662", contest="ARRL-FD", exch_sent="1D MT", exch_rcvd="2A", comment="Très fort", my_call="KD7XAB", my_grid="DN45", **{**Q, "mode": "Olivia 8/250"})
    a.add(call="W1AW", **{**Q, "freq": 0, "mode": "USB"}); out = a.adif("W7XX", "DN36qt"); assert "<FREQ:8>0.0" not in out and "<MODE:3>SSB <SUBMODE:3>USB" in out and "MY_GRIDSQUARE:4>DN45" in out
    assert b.import_adif(out) == (2, 0) and b.import_adif(out) == (0, 2); q = b.search("K5KEB")[0]
    assert [q[k] for k in ("name", "state", "park", "my_park", "contest", "exch_rcvd", "comment", "my_call", "my_grid")] == ["Pat Smith", "TX", "KFF-0662", "US-0001", "ARRL-FD", "2A", "Très fort", "KD7XAB", "DN45"]
    head = "<EOH><CALL:4>N0AA<QSO_DATE:8>20261228<TIME_ON:4>0600<FREQ:6>14.074<MODE:3>FT8"
    assert b.import_adif(head + "<COMMENT:9>Très fort<EOR>") == (1, 0) and (b.search("N0AA")[0]["band"], b.search("N0AA")[0]["comment"]) == ("20m", "Très fort") and b.import_adif(head.replace("1228", "1345") + "<EOR>") == (0, 1)
    assert not b.pending() and b.send_imported() == 3 and len(b.pending()) == 3


def test_one_file_for_each_activation(app, tmp_path, monkeypatch):
    st, s, call = app; monkeypatch.setattr(server, "SAVE_TO", tmp_path / "out"); st.cfg["my_park"] = "US-0001,US-0002"
    for c, park, mode in (("K5KEB", "", "SSB"), ("K5KEB", "", "SSB"), ("K5KEB", "", "CW"), ("W1AW", "US-0100,US-0200", "SSB"), ("N0ABC", "KFF-0662", "SSB")): st.log_contact(call=c, park=park, **{**Q, "mode": mode})
    st.log_contact(call="K5KEB", **{**Q, "ts": "2026-12-29T00:00:01Z"}); st.log_contact(call="K5KEB", my_park="", **Q); assert st.book.activation("US-0002", "2026-12-28") == 4 and st.book.activation("US-000", "2026-12-28") == 0
    f = tmp_path / "out" / "KD7XAB@US-0002-20261228.adi"; assert call("/api/adif", {"park": "US-0002", "day": "2026-12-28"})[1]["path"] == str(f); text = f.read_text()
    assert text.count("<EOR>") == 6 and text.count("<MY_SIG_INFO:7>US-0002") == 6 and "US-0001" not in text and "KFF" not in text and [text.count(x) for x in ("<SIG_INFO:7>US-0100", "<SIG_INFO:7>US-0200", "<SIG_INFO")] == [1, 1, 2]


def test_correcting_the_call(app):
    st, s, call = app; i = st.log_contact(call="W1AX", **{**Q, "freq": 0}); row = {"id": i, "call": "W1AW", "mhz": "", "mode": "FT8", "name": "", "state": "", "grid": ""}
    assert call("/api/log_edit", row)[0] == 200; q = st.book.one(i); assert (q["call"], q["name"], q["filled"], q["band"], q["freq"]) == ("W1AW", "", "", "40m", 0) and st.book.unfilled()["id"] == i
    rev = st.snapshot()["log_rev"]; call("/api/log_edit", {**row, "mhz": "7.2"}); assert st.snapshot()["log_rev"] > rev and st.book.one(i)["freq"] == 7.2 and call("/api/log_add", row)[0] == 400
    for n in range(5): st.log_contact(call=f"K{n}AA", **Q)
    a, b = (call(f"/api/log?n=3&skip={k}")[1]["qsos"] for k in (0, 3)); assert len({x["id"] for x in a + b}) == 6


def test_search_finds_by_more_than_the_call(tmp_path):
    b = Logbook(tmp_path / "a.db"); b.add(call="K5KEB", **Q); b.add(call="W1AW", ts="2026-11-02T06:00:00Z", freq=14.25, band="20m", mode="SSB", name="Lee", state="CT")
    for words, call in (("lee", "W1AW"), ("ct", "W1AW"), ("20m ssb", "W1AW"), ("2026-12", "K5KEB"), ("smith ft8", "K5KEB")): assert [q["call"] for q in b.search(words)] == [call], words


def test_log_form_is_checked(app):
    st, s, call = app; row = {"call": "w1aw", "mhz": "14.25", "mode": "USB", "park": "us-0001, us-0002", "state": "ct"}; ok = call("/api/log_add", row)[1]["id"]; q = st.book.one(ok)
    assert (q["mode"], q["park"], q["state"], q["power"], q["my_call"]) == ("SSB", "US-0001,US-0002", "CT", "", "KD7XAB")
    for bad, words in (({"call": "nobody"}, "callsign"), ({"mhz": "x"}, "14.26"), ({"mode": "DATA-U"}, "Which mode"), ({"grid": "zz"}, "grid square"), ({"ts": "2026-13-01T00:00:00Z"}, "Write the time"), ({"ts": "2999-01-01T00:00:00Z"}, "UTC")):
        r = call("/api/log_add", {**row, **bad}); assert r[0] == 400 and words in r[1]["error"], bad
    call("/api/log_edit", {**row, "id": ok, "state": "", "name": "Lee"}); assert (st.book.one(ok)["state"], st.book.one(ok)["name"]) == ("", "Lee") and [mode_name(m) for m in ("cw-r", "ft8", "Olivia 8/250")] == ["CW", "FT8", "Olivia 8/250"]
    st.fixed = True; assert call("/api/wrl_key", {"key": "K"})[0] == 400; st.fixed = False                                # practice never touches the real logbook


def test_spots_on_every_band():
    for khz, mode in ((7074.5, "FT8"), (7047.5, "FT4"), (7020, "CW"), (7090, "Data"), (7200, "SSB"), (14074, "FT8"), (14020, "CW"), (14260, "SSB"), (21074, "FT8"), (28400, "SSB"), (18075, "CW"), (10136, "FT8"), (50313, "FT8"), (50125, "SSB"), (146520, ""), (9000, "")): assert spots.guess_mode(khz, "") == mode, khz
    assert spots.guess_mode(14074, "RTTY loud") == "RTTY"
    c = {**config.DEFAULTS}
    with pytest.raises(ValueError): config.update(c, {"cluster_host": "host:port here"})
