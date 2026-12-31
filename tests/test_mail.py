"""Mail, forms and folders against a real private Pat. Nothing goes to the network or the air."""
import json, re, time, urllib.parse, urllib.request
import pytest
from ham891 import config, mail, station
from ham891.logbook import Logbook
from ham891.radio import Radio
from ham891.sim import SimAir, SimPlayer, SimPtt, SimRadio
from ham891.winlink import Winlink, WinlinkError
from fakes import STATION


@pytest.fixture(scope="module")
def st(tmp_path_factory):
    d = tmp_path_factory.mktemp("m"); config.DIR = d; station.audio.set_levels = lambda: None
    src = d / "src.json"
    src.write_text(json.dumps({"mycall": "KD7XAB", "locator": "DN36qt", "listen": [], "connect_aliases": {}, "telnet": {},
                               "version_reporting_disabled": True}))
    wl = Winlink(lambda t: None, http=8094, tnc=18700, mbox=d / "mb", source=src, ardop_cmd=["sleep", "1"], sim=True)
    s = SimRadio(); r = Radio(s); r.open()
    x = station.Station(dict(STATION), r, SimPtt(s), SimAir(), SimPlayer(), Logbook(d / "l.db"), wl); x.sim = s
    wl.start_pat(); yield x
    x.quit.set(); wl.close()


def test_message_with_files_and_cc(st):
    st.wl.compose("W1AW", "Hi \u00e9", "Body\nline", cc="N0CALL", files=[("a b.txt", b"hello\r\n\x00\xff")])
    m = next(x for x in st.wl.mailbox("out") if x["subject"].startswith("Hi"))
    r = st.wl.read("out", m["mid"])
    assert r["to"] == "W1AW" and r["cc"] == "N0CALL" and r["body"].splitlines()[:2] == ["Body", "line"]
    assert st.wl.attachment("out", m["mid"], r["files"][0]["name"]) == b"hello\r\n\x00\xff"
    with pytest.raises(WinlinkError): st.wl.compose("", "x", "y")
    with pytest.raises(WinlinkError): st.wl.compose("W1AW", "x", "y", files=[("big", b"0" * 5_100_000)])


def test_form_is_filled_attached_and_viewable(st):
    paths = [f["path"] for g in st.wl.forms()["folders"] for f in g["forms"] if re.search(r"ICS213\b", f["path"])]
    if not paths: pytest.skip("Winlink forms aren't installed")
    f = st.wl.form_open(paths[0]); assert st.wl.form_result(f["key"]) is None
    page = urllib.request.urlopen(f["url"]).read().decode("utf-8", "replace")
    names = set(re.findall(r'name="([^"]+)"', page)) | {"Submit"}
    act = urllib.parse.urljoin(f["url"], re.search(r'action="([^"]+)"', page, re.I)[1])
    data = "".join(f'--zz\r\nContent-Disposition: form-data; name="{n}"\r\n\r\nZebra\r\n' for n in sorted(names)) + "--zz--\r\n"
    urllib.request.urlopen(urllib.request.Request(act, data.encode(), {"Content-Type": "multipart/form-data; boundary=zz"})).read()
    r = st.wl.form_result(f["key"]); assert r["subject"] and "Zebra" in r["body"]
    st.wl.compose("W1AW", "Form " + r["subject"], r["body"], form=f["key"])
    m = next(x for x in st.wl.mailbox("out") if x["subject"].startswith("Form ")); d = st.wl.read("out", m["mid"])
    assert any(n["name"].startswith("RMS_Express_Form_") for n in d["files"]) and d["form"]
    assert "Zebra" in urllib.request.urlopen(d["form"]).read().decode("utf-8", "replace")


def test_folders_trash_and_search(st):
    st.wl.compose("W1AW", "Move me", "a purple elephant"); m = next(x for x in st.wl.mailbox("out") if x["subject"] == "Move me")
    ref = {"box": "out", "mid": m["mid"]}; st.mail_folder("Net")
    assert [x["mid"] for x in st.mail_search("purple elephant")] == [m["mid"]]
    st.mail_move([ref], "Net"); assert [x["mid"] for x in st.mail_list("Net")["mail"]] == [m["mid"]]
    assert not st.mail_list("archive")["mail"]
    ref["box"] = "archive"
    with pytest.raises(WinlinkError): st.mail_delete([ref])
    st.mail_folder("Net", remove=True); assert len(st.mail_list("archive")["mail"]) == 1
    st.mail_move([ref], "trash"); st.mail_delete([ref]); assert not st.mail_list("trash")["mail"]
    with pytest.raises(WinlinkError): st.wl.read("../x", "abc")


def test_requests_and_groups(st):
    st.request_catalog(["LIST", "bad id!"]); r = next(x for x in st.wl.mailbox("out") if x["subject"] == "REQUEST")
    assert st.wl.read("out", r["mid"])["body"].split() == ["LIST"]
    g = st.request_grib(dict(north=50, south=40, west=-115, east=-100, step=1, hours=48, items=["WIND"], preview=True))
    assert g["line"] == "send GFS:50N,40N,115W,100W|1,1|0,6..48|WIND"
    st.book_put("contacts", [{"name": "Pat", "address": "a@b.c", "groups": "family"}, {"name": "Sis", "address": "W1AW", "groups": "Family, net"}])
    assert st.expand("@family, pat, N0CALL") == "a@b.c, W1AW, N0CALL"
    with pytest.raises(WinlinkError): st.expand("@nobody")
    st.wl.position(45.8, -108.5, "test"); assert any("POSITION" in x["subject"].upper() for x in st.wl.mailbox("out"))


def test_catalog_parsing():
    t = "CATEGORY INQUIRY_ID SIZE SUBJECT\nWX_US_MT MT_HLN 2100 Helena zone forecast\njunk\nPROPAGATION PROP_WWV 900 WWV report\n"
    assert mail.parse_catalog(t) == [["WX_US_MT", "MT_HLN", "Helena zone forecast"], ["PROPAGATION", "PROP_WWV", "WWV report"]]


def test_progress_words(st):
    st.wl_state["busy"], st._xfer, st._speed = True, {}, 100
    ev = lambda n, **k: st._pat_event({"Progress": dict(mid="A", subject="Net report", bytes_transferred=n, bytes_total=2000, receiving=True, **k)})
    ev(0); ev(500); t = next(x for x in st.tasks.list() if x["key"] == "wl")
    assert t["text"] == 'Receiving "Net report", 500 bytes of 2.0 KB' and t["done"] == 0.25 and 14 <= t["left"] <= 16
    ev(2000, done=True); assert st._xfer["A"]["done"]; st.wl_state["busy"] = False


def test_failed_session_is_recorded(st):
    st.radio.set_freq(7102300)
    st.winlink_radio([{"call": "W1AW", "dial": 7102300, "bw": "500MAX"}])
    for _ in range(150):
        if st.activity == "idle": break
        time.sleep(0.1)
    assert st.activity == "idle" and not st.wl_state["busy"] and not st.sim.keyed
    assert config.load_json("winlink-sessions.json", [])[-1]["ok"] is False
