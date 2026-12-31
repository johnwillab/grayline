import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest
from ham891 import online
from ham891.logbook import Logbook

Q = dict(ts="2026-12-28T06:00:00Z", call="k5keb", freq=7.0755, band="40m", mode="FT8", rst_sent="-07",
         rst_rcvd="-12", grid="EM12", power=25, comment="", park="US-0662")


@pytest.fixture
def server():
    got, reply = [], [201, {"data": {"id": "x"}}, {}]
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, self.headers["Authorization"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(reply[0])
            for k, v in reply[2].items(): self.send_header(k, v)
            self.end_headers(); self.wfile.write(json.dumps(reply[1]).encode())
        do_PATCH = do_POST
        def do_GET(self):
            got.append((self.path, self.headers["Authorization"], None)); self.send_response(reply[0]); self.end_headers(); self.wfile.write(json.dumps(reply[1]).encode())
        do_DELETE = do_GET
        def log_message(self, *a): pass
    s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    yield got, reply, f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def spec(which):
    import pathlib
    return json.loads((pathlib.Path(__file__).parent / "wrl_fields.json").read_text())[which]


def test_log_and_adif(tmp_path):
    b = Logbook(tmp_path / "l.db"); i = b.add(**Q)
    assert b.recent()[0]["call"] == "K5KEB" and b.worked() == {"K5KEB|40m"} and [q["id"] for q in b.pending()] == [i]
    a = b.adif("KD7XAB", "DN36qt")
    assert "<CALL:5>K5KEB" in a and "<QSO_DATE:8>20261228" in a and "<TIME_ON:6>060000" in a and "<SIG_INFO:7>US-0662" in a
    b.mark(i, "sent"); assert not b.pending()
    with pytest.raises(ValueError): b.add(call=" ")


def test_wrl_payload(server, tmp_path):
    got, reply, url = server; b = Logbook(tmp_path / "l.db")
    b.add(**{**Q, "comment": "Nice signal", "my_park": "US-1234", "name": "Pat", "state": "TX", "contest": "ARRL-FIELD-DAY", "exch_sent": "1D MT", "exch_rcvd": "2A NTX"})
    online.wrl_send("KEY", b.pending()[0], "W1AW", "FN31pr", url, logbook="b" * 36)
    path, auth, c = got[0]; s = spec("ContactCreate")
    assert path == "/v1/contacts" and auth == "Bearer KEY" and c["call"] == "K5KEB" and "2A NTX" in c["notes"] and c["notes"].startswith("Nice signal")
    assert not set(c) - set(s["fields"]) and not set(s["required"]) - set(c)
    assert all(isinstance(c[k], str) for k in c if s["types"][k] == "string") and c["myActivities"][0]["ref"] == "US-1234"


def test_wrl_unknown_park_keeps_the_contact(server, tmp_path):
    got, reply, url = server; b = Logbook(tmp_path / "l.db"); b.add(**Q)
    reply[:] = [422, {"error": {"code": "UNKNOWN_ACTIVITY_REFERENCE", "message": "no"}}, {}]
    with pytest.raises(online.WrlError): online.wrl_send("K", b.pending()[0], "W1AW", "FN31", url)
    assert len(got) == 2 and "theirActivities" not in got[1][2] and "US-0662" in got[1][2]["notes"]


def test_wrl_update_and_delete(server, tmp_path):
    got, reply, url = server; b = Logbook(tmp_path / "l.db"); b.add(**Q); q = b.pending()[0]
    online.wrl_update("K", "abc", q, url); online.wrl_delete("K", "abc", url)
    assert not set(got[0][2]) - set(spec("ContactUpdate")["fields"]) and got[0][0] == got[1][0] == "/v1/contacts/abc"


def test_wrl_read_back(server, tmp_path):
    got, reply, url = server; b = Logbook(tmp_path / "l.db"); i = b.add(**Q)
    c = {"id": "1", "call": "K5KEB", "timestamp": "2026-12-28T06:09:00.000Z", "freq": 7.0755, "band": 40, "mode": "FT8", "theirActivities": []}
    far = {**c, "id": "2", "call": "w1aw", "gridsquare": "FN31pr", "state": "CT", "theirActivities": [{"type": "POTA", "ref": "US-0001"}]}
    reply[:] = [200, {"data": [c, far], "meta": {"nextCursor": None}}, {}]
    rows = [x for p in online.wrl_pages("K", base=url, pause=0) for x in p]
    assert b.merge_wrl(rows) == (1, []) and b.merge_wrl(rows) == (0, []) and b.one(i)["wrl_id"] == "1" and b.one(i)["changed"] == "grid,park,power,rst_sent,rst_rcvd"       # what WRL lacks is still to go
    assert b.search("W1AW")[0]["park"] == "US-0001" and len(b.recent()) == 2


def test_lookup_falls_back(monkeypatch):
    monkeypatch.setattr(online, "_calls", {}); monkeypatch.setattr(online, "_json", lambda u, timeout=10: {"status": "VALID", "name": "A", "address": {"line2": "HELENA, MT 59601"}, "location": {"gridsquare": ""}})
    r = online.lookup("W1AW", second=lambda c: {"call": c, "found": True, "grid": "DN36qt", "name": "Z"}); assert (r["grid"], r["name"], r["state"], r["town"]) == ("DN36qt", "A", "MT", "Helena, MT 59601")


def test_wrl_errors(server, tmp_path):
    got, reply, url = server; b = Logbook(tmp_path / "l.db"); b.add(**Q); q = b.pending()[0]
    reply[:] = [409, {"error": {"code": "DUPLICATE_CONTACT", "existingContactId": "z"}}, {}]
    assert online.wrl_send("K", q, "KD7XAB", "DN36", url)["duplicate"]
    reply[:] = [429, {}, {"Retry-After": "7"}]
    with pytest.raises(online.WrlError) as e: online.wrl_send("K", q, "KD7XAB", "DN36", url)
    assert e.value.retry and e.value.wait == 7
    reply[:] = [422, {"error": {"code": "BAD", "message": "Unknown park"}}, {}]
    with pytest.raises(online.WrlError) as e: online.wrl_send("K", q, "KD7XAB", "DN36", url)
    assert not e.value.retry and "Unknown park" in str(e.value)
    with pytest.raises(online.WrlError) as e: online.wrl_send("K", q, "KD7XAB", "DN36", "http://127.0.0.1:9")
    assert e.value.retry
