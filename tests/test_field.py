import os, json, struct, subprocess, threading, time
import pytest
from ham891 import config
from ham891.field import aprs, binder, civ, core, desk, export, forms, jobs, script, uvl
from ham891.field.sim import SimLink, blank
from ham891.progress import Tasks


class Quiet(SimLink):
    talk = False


@pytest.fixture
def field(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(core, "GAP", 0)
    f = core.Field({"mycall": "N0CALL", "grid": "DN36qt", "name": "Pat"}, lambda *a: None, Tasks(), lambda n, d: n, sim=True, link=Quiet)
    f.civ.f = [144_390_000, 147_240_000]                # one side is on APRS, as it should be
    yield f
    f.close()


def packets(f): return [aprs.parse(aprs.unax25(p)) for b in f.link.sent if b[:1] == b"\xc0" for p in aprs.Kiss().feed(b)]


# ---- APRS
def test_kiss_survives_special_bytes_and_split_reads():
    p = aprs.ax25("N0CALL-7", ">x") + bytes([0xC0, 0xDB, 0xDC]); k, out = aprs.Kiss(), []
    for b in b"junk" + aprs.kiss(p) * 2: out += k.feed(bytes([b]))
    assert out == [p, p]


def test_packet_round_trip():
    q = aprs.unax25(aprs.ax25("N0CALL-7", aprs.position(45.8125, -108.625, "/[", "Hi")))
    r = aprs.parse(q)
    assert q["src"] == "N0CALL-7" and q["dst"] == aprs.TOCALL and q["path"] == ["WIDE1-1", "WIDE2-1"]
    assert r["ll"] == [pytest.approx(45.8125, abs=1e-3), pytest.approx(-108.625, abs=1e-3)] and r["symbol"] == "Person" and r["text"] == "Hi" and r["direct"]
    assert aprs.unax25(b"\x01" * 30) is None and aprs.unax25(b"") is None


def test_rounding_never_makes_sixty_minutes():
    assert aprs.position(45.99999, -108.99999)[1:20] == "4600.00N/10900.00W["


def test_positions_other_stations_use():
    P = lambda dst, info: aprs.parse({"src": "N0CALL", "dst": dst, "path": [], "info": info})
    m = P("S32UVT", b"`(_fn\"Oj/>Test")                        # the example in the APRS specification
    assert m["ll"] == [pytest.approx(33.427, abs=.01), pytest.approx(-112.129, abs=.01)] and m["mph"] == 23 and m["course"] == 251
    c = P("APRS", b"!/5L!!<*e7>7P[")                          # and its compressed one
    assert c["ll"] == [pytest.approx(49.5, abs=.01), pytest.approx(-72.75, abs=.01)] and c["mph"] == 42
    w = P("APRS", b"@092345z4903.50N/07201.75W_220/004g005t-07r000p000P000h50b09900")
    assert w["weather"]["temp"] == -7 and w["weather"]["wind"] == 4 and w["weather"]["pressure"] == 990.0
    o = P("APRS", b";LEADER   *092345z4903.50N/07201.75W>088/036")
    assert o["kind"] == "object" and o["call"] == "LEADER" and o["mph"] == 41
    for bad in (b"", b"!", b"`", b"`abc", b"!9999.99N/19999.99W>", b"}", b"}x", b":", b";", b")", b"\xff\xfe"): P("S32U6T", bad)


def test_message_limits():
    assert aprs.message("w1aw", "hello", "12") == ":W1AW     :hello{12"
    for to, t in (("", "x"), ("W1AW", ""), ("W1AW", "x" * 68), ("a b", "x")):
        with pytest.raises(ValueError): aprs.message(to, t)


def test_nothing_is_sent_without_a_press(field):
    field.connect(); field.link.hear("W1AW-7", aprs.message("N0CALL-7", "Are you there?", "5"))
    for i in range(3): field._turn(time.time() + 9999)
    assert packets(field) == [] and not field.beacon_on
    m = field.desk.aprs_all(); assert m[0]["text"] == "Are you there?"
    field.link.hear("W1AW-7", aprs.message("N0CALL-7", "Are you there?", "5")); assert len(field.desk.aprs_all()) == 1
    field.acknowledge(m[0]["id"]); assert packets(field)[0]["kind"] == "ack"
    with pytest.raises(core.Problem): field.acknowledge(m[0]["id"])


def test_message_tries_three_times_then_stops(field, monkeypatch):
    field.connect(); monkeypatch.setattr(field.link, "hear", lambda *a: None)
    field.message("W1AW-7", "Hi"); t = time.time()
    for i in range(12): t += 200; field._turn(t)
    assert len(packets(field)) == 3 and field.desk.aprs_all()[0]["state"] == "No answer"


def test_delivery_and_stop(field):
    field.connect(); field.message("W1AW-7", "Hi"); time.sleep(.6)
    assert field.desk.aprs_all()[0]["state"] == "Delivered" and not field.pending
    field.act("timed", {"on": True}); n = len(packets(field)); field.message("W1AW-7", "Two"); field.stop(); field._turn(time.time() + 99999)
    assert len(packets(field)) == n + 1 and not field.beacon_on


def test_beacon_timing_and_shared_channel(field, monkeypatch):
    field.connect(); field.act("timed", {"on": True}); t = time.time()
    field._turn(t + 60); assert len(packets(field)) == 1
    field._turn(t + 31 * 60); assert len(packets(field)) == 2
    field.settings({"minutes": 1}); assert field.set["minutes"] == 10
    monkeypatch.setattr(core, "GAP", 10)
    with pytest.raises(core.Problem, match="shared channel"): field.beacon()


def test_wrong_aprs_frequency_blocks_sending(field):
    field.link.mem[core.MEMORY_APRS:core.MEMORY_APRS + 4] = (146_520_000).to_bytes(4, "big")
    field.connect(); field.read(); field.connect()
    with pytest.raises(core.Problem, match="146.520"): field.beacon()
    assert packets(field) == []


# ---- the radio's memory
def test_escape_every_byte():
    d = bytes(range(256)); f = uvl.frame(uvl.READ, d)
    assert uvl.unescape(uvl.escape(d)) == d and not any(b in f[5:-1] for b in (0xFD, 0xFE))
    with pytest.raises(uvl.RadioError): uvl.parse(b"\xfe\xfe\xef\xee\xe1\x80\x81\xfd")


def test_read_makes_a_private_backup(field):
    field.connect(); field.link.sent.clear(); assert field.read()["n"] == 5
    f = list(field.vault.glob("*.bin")); assert len(f) == 1 and f[0].read_bytes() == blank() and (os.name == "nt" or f[0].stat().st_mode & 0o077 == 0)
    c = field.image.channel(24); assert (c["name"], c["rx"], c["tx"], c["tone"], c["dup"]) == ("N0RPT Airport", 147240000, 147840000, 100.0, "+")
    assert field.image.channel(33)["rxonly"] and field.image.zones()[0]["channels"] == [1, 24, 27] and field.link.writes == 0


CSV = "Location,Name,Frequency,Duplex,Offset,Tone,rToneFreq,cToneFreq,Mode\n24,N0RPT,147.24,+,0.6,Tone,100.0,88.5,FM\n25,N0RPB,147.0,+,0.6,Tone,91.5,88.5,FM\n40,Marine,156.8,,0,,88.5,88.5,FM\n41,Bad,abc,,,,,,FM\n"


def test_writing_is_locked_until_asked(field):
    field.connect(); field.read(); field.connect(); r = field.compare(CSV)
    assert [c["what"] for c in r["channels"]] == ["same", "new", "new"] and r["bad"] == ["Bad"]
    with pytest.raises(core.Problem, match="locked"): field.write(r["channels"])
    with pytest.raises(core.Problem): field.unlock("yes")
    field.fresh = None
    with pytest.raises(core.Problem, match="Read"): field.unlock("WRITE")
    assert field.link.writes == 0


def test_write_changes_only_the_chosen_channel(field):
    field.connect(); field.read(); field.connect(); before = bytes(field.link.mem)
    new = [c for c in field.compare(CSV)["channels"] if c["n"] in (25, 40)]
    field.unlock("WRITE"); field.write(new); after = bytes(field.link.mem)
    ok = [range(n * 48, n * 48 + 48) for n in (25, 40)] + [range(uvl.VALID, uvl.VALID + 128), range(uvl.SCAN, uvl.SCAN + 256)]
    assert all(any(i in r for r in ok) for i in range(len(before)) if before[i] != after[i])
    im = uvl.Image(after); assert im.channel(25)["tone"] == 91.5 and im.channel(40)["rxonly"] and im.channel(24) == uvl.Image(before).channel(24)
    assert field.unlocked == 0 and field.fresh is None


def test_write_refuses_a_strange_layout():
    d = bytearray(blank()); d[0x16B00:0x16B05] = b"EDG9\x07"
    with pytest.raises(uvl.RadioError): uvl.Image(d).put(1, {"name": "x", "rx": 146520000, "tx": 146520000})
    p = uvl.Programmer(lambda b: pytest.fail("wrote"))
    with pytest.raises(uvl.RadioError): p.write(bytes(d), bytes(d))


def test_chirp_file_round_trip():
    im = uvl.Image(blank()); L, bad = uvl.from_chirp(im.chirp_csv())
    assert not bad and [(c["n"], c["rx"], c["tx"], c["tone"], c["rxonly"]) for c in L] == [(c["n"], c["rx"], c["tx"], c["tone"], c["rxonly"]) for c in im.channels()]


def test_silent_radio_gives_up():
    p = uvl.Programmer(lambda b: None, timeout=.02)
    with pytest.raises(uvl.RadioError, match="answer"): p.identify()


# ---- nets
@pytest.fixture
def d(): return desk.Desk(":memory:")


def test_net_from_open_to_close(d):
    d.import_people("w1aw, Hiram, Newington\nN0AAA\tAnn\tSalem\nnot a call\n"); d.open_net("YARES", "147.240", "kd7xab")
    with pytest.raises(ValueError): d.open_net("Second")
    assert d.match("aa")[0]["call"] == "N0AAA" and d.match("hir")[0]["call"] == "W1AW"
    a = d.check_in("n0aaa", traffic="R"); d.check_in("K7XYZ", traffic="E"); again = d.check_in("N0AAA", tactical="Aid 1")
    assert again["again"] and again["id"] == a["id"]
    n = d.net_view(); by = {x["id"]: x["call"] for x in n["stations"]}
    assert [by[i] for i in n["waiting"]] == ["K7XYZ", "N0AAA"] and [p["call"] for p in n["missing"]] == ["W1AW"] and n["stations"][0]["name"] == "Ann"
    assert "K7XYZ, go ahead with your emergency" in n["script"][4]["text"] and "KD7XAB" in n["script"][0]["text"]
    d.check_out(a["id"]); d.check_in("N0AAA"); i = d.close_net()
    assert d.net_now() is None and d.net_view(i)["count"] == 2 and all(x["t_out"] for x in d.net_view(i)["stations"])
    assert [p["nets"] for p in d.people() if p["call"] == "N0AAA"] == [1]             # back twice, one net
    for bad in ("", "!!", "DROP TABLE x;--"):
        with pytest.raises(ValueError): d.check_in(bad)


def test_an_open_net_survives_a_crash(tmp_path):
    a = desk.Desk(tmp_path / "x.db"); a.open_net("Storm"); a.check_in("W1AW", traffic="P")
    b = desk.Desk(tmp_path / "x.db"); assert b.net_view()["stations"][0]["call"] == "W1AW"


def test_spreadsheet_cannot_run_formulas(d):
    d.open_net("N"); d.check_in("W1AW", notes="=HYPERLINK(1)"); assert b"'=HYPERLINK" in export.make(d, 'net', d.close_net(), 'csv')[1]


def test_lookup_never_replaces_typing(d):
    d.open_net("N"); d.check_in("W1AW", name="Mine"); d.person("W1AW", name="Mine"); d.fill("W1AW", "Other", "Town")
    assert d.people()[0]["name"] == "Mine" and d.people()[0]["town"] == "Town"


# ---- deployments and forms
def test_overdue_operator_and_finishing():
    t = [1000.0]; d = desk.Desk(":memory:", now=lambda: t[0]); d.dep_open("Flood", "Emergency"); d.post({"call": "n0aaa", "tactical": "Shelter 2", "every": 15})
    t[0] += 14 * 60; assert not d.dep_view()["posts"][0]["late"]
    t[0] += 120; p = d.dep_view()["posts"][0]; assert p["late"]
    d.post_seen(p["id"]); assert not d.dep_view()["posts"][0]["late"]
    with pytest.raises(ValueError, match="Shelter 2"): d.dep_close()
    d.post_seen(p["id"], "Released"); d.tick("D3|x", True, "x"); d.tick("D3|x", False); i = d.dep_close()
    assert d.dep_now() is None and d.dep_view(i)["log"][-1]["text"] == "Deployment finished."


def test_forms_fill_print_and_stay_separate(field):
    k = field.desk; i = k.open_net("Weekly", "147.24", "N0CALL"); k.message("A", "B", "Net traffic"); k.close_net()
    k.dep_open("Flood", "Emergency"); k.message("C", "D", "Flood traffic"); k.form_save("213", {"message": "Typed"})
    assert field.form("213")["message"] == "Typed" and field.form("213")["incident"] == "Flood"
    past = field.form("309", net=i); assert [x["text"] for x in past["log"]] == ["[R] Net traffic"] and past["incident"] == ""
    assert [x["text"] for x in field.form("309")["log"]] == ["[R] Flood traffic"]
    for name in forms.FORMS:
        v = field.form(name); v["message"] = "Long text " * 900 + "x" * 900; b = forms.pdf(name, v); assert b[:5] == b"%PDF-" and forms.text(name, v)


# ---- binder
TEXT = "\f".join(["COVER\n\n x", "CONTENTS\n x", "OPERATOR RECORD T1      ARES\n T1 Operator\n SECRET NAME", "DEPLOY D3      ARES\n\n D3 First Hour\n (Lead)\nPURPOSE  x\n\n 1. Confirm the request: who asked,\n what agency.\n 2. Open a net.\n\n  Never send anyone alone.\n",
                  "REFERENCE B18     ARES\n B18 Net prep\nPURPOSE  x\n\n [ ] Can hear all stations                                         [ ] Located away from the\n from here                                                         noise\n [ ] Headset                                                       [ ] Pencils\n B18.1 Running\n • Open short.\n", "OPERATOR RECORD T4     ARES\n SECRET FEMA"])


def test_binder_drops_personal_pages(tmp_path, monkeypatch):
    f = tmp_path / "ARES Binder.pdf"; f.write_bytes(b"x"); monkeypatch.setattr(binder, "_run", lambda *a: TEXT.replace("REFERENCE B18", "REFERENCE B18").encode() + b"\fLOCAL L1    A\n L1 Local\n x")
    b = binder.Binder(tmp_path / "b"); assert b.load(f) == 3
    assert "SECRET" not in (tmp_path / "b/binder.json").read_text() and b.search("secret") == []
    for n in (3, 6):
        with pytest.raises(binder.BinderError): b.page(n)
        with pytest.raises(binder.BinderError): b.picture(n)
    L = {x["code"]: x for x in b.lists()}
    assert L["D3"]["title"] == "First Hour (Lead)" and L["D3"]["sections"][0]["items"] == ["Confirm the request: who asked, what agency.", "Open a net."]
    assert L["B18"]["sections"][0]["items"] == ["Can hear all stations from here", "Located away from the noise", "Headset", "Pencils"]


def test_every_action_through_the_server_reports_plainly(field):
    for a, p in (("beacon", {}), ("read", {}), ("note", {"text": "x"}), ("checkin", {"call": "W1AW"}), ("form_pdf", {"kind": "../x", "values": {}})):
        with pytest.raises((*core.ERRORS, ValueError)): field.act(a, p)
    json.dumps([field.get(x, {}) for x in ("state", "about", "aprs", "channels", "net", "nets", "people", "dep", "deps", "binder")])


# ---- live control
def test_civ_bytes():
    assert civ.bcd(147_000_000) == bytes.fromhex("0000004701") and civ.unbcd(bytes.fromhex("0000394401")) == 144_390_000
    with pytest.raises(civ.CivError): civ.unbcd(b"\xff\xff\xff\xff\xff")


def test_channel_by_number_and_when_the_radio_refuses(field):
    field.connect(); field.read(); field.connect(); field.civ.f = [147_240_000, 146_520_000]
    assert "is up" in field.go_channel(27, "A")["note"] and field.tuned[0] == 447_500_000
    field.civ.memory_works = False
    r = field.go_channel(24); assert r["listen"] and "can hear" in r["note"] and field.tuned[0] == 147_240_000
    assert not field.go_channel(1)["listen"]
    with pytest.raises(core.Problem): field.go_channel(500)


def test_a_change_that_did_not_happen_is_reported(field, monkeypatch):
    field.connect(); field._control(); real = field.civ.ask
    monkeypatch.setattr(field.civ, "ask", lambda b, timeout=0: bytes([civ.OK]) if bytes(b)[0] == 0x25 and len(bytes(b)) > 2 else real(b))
    with pytest.raises(core.Problem, match="didn't change"): field.tune("146.52")
    for bad in ("88.5", "999"):
        with pytest.raises(core.Problem): field.tune(bad)


def test_aprs_switch_leaves_the_other_side_alone(field):
    field.civ.f = [147_240_000, 146_520_000]; field.connect(); field._control()
    assert field.aprs_ready() is False
    with pytest.raises(core.Problem, match="Switch to APRS"): field.beacon()
    assert packets(field) == []
    field.aprs_switch(); assert field.civ.f == [147_240_000, 144_390_000] and field.civ.on == 0 and field.aprs_ready()
    field.settings({"aprs_side": "A"}); field.civ.f = [147_240_000, 146_520_000]; field.aprs_switch(); assert field.civ.f == [144_390_000, 146_520_000]


def test_control_never_keys_or_writes(field):
    field.connect(); field.read(); field.connect(); field.aprs_switch(); field.go_channel(24, "A"); field.tune("146.52", "B")
    assert {b[0] for b in field.civ.asked} <= {0x25, 0x07, 0x08} and field.link.writes == 0


def test_control_can_be_turned_off(field):
    field.settings({"control": False}); field.connect(); field._turn(time.time())
    assert not field.civ.connected and field.aprs_ready() is None
    with pytest.raises(core.Problem, match="off"): field.tune("146.52")


def test_radio_settings_change_only_their_own_bits(field):
    field.connect(); field.read(); field.connect(); before = bytes(field.link.mem)
    field.unlock("WRITE"); field.write([], {"squelch": 2, "roger2": 1}); after = bytes(field.link.mem)
    assert [i for i in range(len(before)) if before[i] != after[i]] == [0xD41D, 0xD432] or before[0xD41D] & 2
    im = uvl.Image(after); assert im.settings()["squelch"]["value"] == 2 and im.settings()["roger2"]["value"] == 1
    for k, v in (("squelch", 99), ("nope", 1)):
        with pytest.raises(uvl.RadioError): im.set(k, v)


# ---- correcting old records
def test_past_net_can_be_corrected_deleted_and_brought_back(d):
    i = d.open_net("Weekly"); d.check_in("N0AAA"); d.message("N0AAA", "NCS", "Hi"); d.close_net(); n = d.net_view(i)
    d.edit("net", i, {"name": "Monday", "freq": "146.52", "opened": n["opened"] - 60}); d.edit("checkin", n["stations"][0]["id"], {"call": "n0aab", "traffic": "P"})
    d.add("checkin", i, {"call": "w1aw", "name": "Hiram"}); d.add("message", i, {"text": "Late entry", "frm": "w1aw"})
    n = d.net_view(i); assert n["name"] == "Monday" and [c["call"] for c in n["stations"]] == ["N0AAB", "W1AW"] and len(n["messages"]) == 2 and n["closed"]
    for bad in ({"name": ""}, {"opened": 0}, {"closed": 5}, {"closed": n["opened"] - 999}):
        with pytest.raises(ValueError): d.edit("net", i, bad)
    u = d.remove("net", i); assert d.nets() == [] and d.q("SELECT * FROM checkin") == []
    d.restore(u); assert d.net_view(i) == n and d.trash() == []
    d.reopen("net", i); assert d.net_now()["id"] == i and all(not c["t_out"] for c in d.net_view()["stations"][:1])
    with pytest.raises(ValueError): d.remove("net", i)
    with pytest.raises(ValueError): d.edit("trash", 1, {})


def test_past_deployment_can_be_corrected(d):
    i = d.dep_open("Flood"); d.post({"call": "n0aaa", "tactical": "Med 1"}); d.post_seen(d.dep_view()["posts"][0]["id"], "Released"); d.tick("x|y", True, "y"); d.dep_close(); v = d.dep_view(i)
    assert v["posts"][0]["job"] == "med"
    d.edit("activity", v["log"][0]["id"], {"text": "Fixed"}); d.add("activity", i, {"text": "Forgot this"}); d.form_save("201", {"situation": "Later"}, i)
    v = d.dep_view(i); assert "Fixed" in [a["text"] for a in v["log"]] and v["forms"]["201"]["situation"] == "Later"
    u = d.remove("dep", i); assert d.deps() == []; d.restore(u); assert d.dep_view(i) == v


def test_records_from_the_last_version_open(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"; c = sqlite3.connect(p)
    c.executescript("CREATE TABLE net(id INTEGER PRIMARY KEY, name TEXT, freq TEXT, ncs TEXT, backup TEXT DEFAULT '', kind TEXT DEFAULT 'Directed', dep INTEGER DEFAULT 0, opened REAL, closed REAL DEFAULT 0, called REAL DEFAULT 0, ident REAL DEFAULT 0);"
                    "CREATE TABLE dep(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, agency TEXT DEFAULT '', place TEXT DEFAULT '', mycall TEXT DEFAULT '', tactical TEXT DEFAULT '', stage INTEGER DEFAULT 0, opened REAL, closed REAL DEFAULT 0, forms TEXT DEFAULT '{}');"
                    "INSERT INTO net(name,opened,closed) VALUES('Old',1790000000,1790003600); INSERT INTO dep(name,kind,opened) VALUES('Running','Event',1790000000)"); c.commit(); c.close()
    d = desk.Desk(p); assert d.nets()[0]["name"] == "Old" and d.dep_view()["role"] == "lead" and desk.Desk(p).net_view(1)["script"]


# ---- jobs
@pytest.mark.parametrize("said,job", [("Net Control", "net"), ("NCS", "net"), ("APRS", "aprs"), ("Med 1", "med"), ("Aid Station 3", "med"), ("Shelter 2", "shelter"), ("EOC", "eoc"), ("SAG 4", "rover"), ("Rest Stop 2", "post"), ("Spotter", "weather"), ("Bob", "any"), ("", "any")])
def test_job_from_what_they_were_told(said, job): assert jobs.guess(said) == job


def test_every_job_is_complete():
    for k, j in jobs.describe().items():
        assert set(j["forms"]) <= set(forms.FORMS) and j["page"] in ("", "Net control", "APRS") and "words" not in j
        for r in j["reports"]:
            import re
            assert set(re.findall(r"{([^}]+)}", r["say"])) - {"me"} == set(r["ask"]), (k, r["name"])


def test_showing_up_with_a_job(d):
    d.dep_open("Ride", "Event", role="member", tactical="Med 1", boss="Dana"); v = d.dep_view()
    assert (v["role"], v["job"]) == ("member", "med") and "reporting to Dana" in v["log"][0]["text"]
    d.my_job("Net Control"); assert d.dep_view()["job"] == "net"


# ---- scripts
def test_scripts_for_every_kind_open_identify_and_close(d):
    for k in script.KINDS:
        S = script.build(k, "a flood", "Best contact?", "Meeting Tuesday"); t = " ".join(x["text"] for x in S)
        assert sum(x["do"] == "open" for x in S) == 1 and S[-1]["do"] == "close" and "{ncs} clear" in S[-1]["text"] and "Meeting Tuesday" in t, k
        i = d.open_net("Test", "147.24", "w1aw", steps=S); n = d.net_view(); assert "{" not in " ".join(x["text"] for x in n["script"]); d.close_net()


def test_guided_script_keeps_the_clocks():
    t = [1_800_000_000.0]; d = desk.Desk(":memory:", now=lambda: t[0]); d.open_net("N", ncs="W1AW", steps=script.build("Weekly")); t[0] += 300
    d.net_said(); assert d.net_view()["step"] == 1 and d.net_view()["ident"] == t[0]
    for _ in range(50): d.net_said()
    n = d.net_view(); assert n["step"] == len(n["script"]) - 1 and n["called"] == t[0]


def test_pasted_script():
    S = script.parse("OPENING\nThis is [call], net control.\n\nCheck-ins:\nCall now.\n\nThe net is now closed. {odd}")
    assert [(x["head"], x["do"]) for x in S][:2] == [("OPENING", "open"), ("Check-ins", "checkins")] and S[2]["do"] == "close" and "{ncs}" in script.fill("[call]", {}) + "{ncs}"
    assert script.fill(S[0]["text"], {"ncs": "W1AW"}) == "This is W1AW, net control." and script.fill(S[2]["text"], {}).endswith("{odd}")
    assert [x["text"] for x in script.parse(script.as_text(S))] == [x["text"] for x in S]
    with pytest.raises(ValueError): script.parse("  \n ")


# ---- exports
def test_everything_typed_can_come_back_out(field):
    import io, zipfile
    k = field.desk; k.person("W1AW", name="Hiram", regular=1); i = k.open_net("Net/1", steps=script.build("Weekly")); k.check_in("N0AAA", notes="Generator"); k.message("A", "B", "Two cots"); k.close_net()
    j = k.dep_open("Flood"); k.note("Bridge out"); k.dep_close(); s = k.script_save("Mine", script.parse("Hello there"))
    for kind, n, word in (("net", i, "Generator"), ("net", i, "Two cots"), ("dep", j, "Bridge out"), ("people", 0, "Hiram"), ("messages", 0, "Two cots"), ("nets", 0, "Net/1"), ("deps", 0, "Flood"), ("script", s, "Hello there")):
        for fmt in export.FORMATS: assert word in export.make(k, kind, n, fmt)[1].decode("utf-8-sig"), (kind, fmt)
    for kind in ("aprs", "heard", "channels"): assert export.make(k, kind, 0, "csv")[1]
    z = zipfile.ZipFile(io.BytesIO(export.everything(k)[1])); assert z.testzip() is None and len(z.namelist()) == 7 + 6 + 1 and not any(".." in n for n in z.namelist())
    with pytest.raises(ValueError): export.make(k, "secrets", 0, "csv")


def test_packet_and_past_forms(field):
    k = field.desk; i = k.dep_open("Flood"); k.post({"call": "N0AAA", "tactical": "Shelter 1", "boss": "Dana"}); parts = [(x, field.form(x)) for x in ("201", "204", "205A")]
    assert "Shelter 1" in forms.text("204", parts[1][1]) and forms.packet(parts)[:5] == b"%PDF-"
    k.post_seen(k.dep_view()["posts"][0]["id"], "Released"); k.dep_close(); k.form_save("214", {"log": [{"time": "1", "text": "Only this"}]}, i)
    assert field.form("214", dep=i)["log"] == [{"time": "1", "text": "Only this"}]
    k.open_net("Today"); assert field.form("309", dep=i)["net"] == ""


def test_any_pdf_can_be_the_binder(tmp_path, monkeypatch):
    pages = "Radio Manual\n\x0cSetting the clock\n Press MENU\x0c\x0c OPERATOR RECORD\n SECRET\x0c"
    (tmp_path / "manual.PDF").write_bytes(b"x"); (tmp_path / "notes.txt").write_bytes(b"x"); monkeypatch.setattr(binder, "_run", lambda *a: pages.encode())
    b = binder.Binder(tmp_path / "b"); assert binder.choices(tmp_path) == ["manual.PDF"] and not b.update_ready(tmp_path)
    assert b.load(folder=tmp_path, name="manual.PDF") == 3 and [p["page"] for p in b.index()] == [1, 2, 3] and b.lists() == []
    assert b.search("menu")[0]["page"] == 2 and "SECRET" not in (tmp_path / "b/binder.json").read_text() and not b.update_ready(tmp_path)
    assert b.load(folder=tmp_path) == 3                                                    # reading it again keeps the choice
    for bad in ("../x.pdf", "notes.txt", "/etc/passwd"):
        with pytest.raises(binder.BinderError): b.load(folder=tmp_path, name=bad)
