"""Packet radios other than the UVL-15W, through a pretend TNC on a real socket and a real serial line."""
import os, socket, threading, time
import pytest
from ham891 import config
from ham891.field import aprs, core, links
from ham891.field.ble import LinkError
from ham891.progress import Tasks


def until(f, s=3):
    end = time.time() + s
    while time.time() < end and not f(): time.sleep(0.02)
    return f()


@pytest.fixture
def tnc():
    srv = socket.create_server(("127.0.0.1", 0)); got, peer = [], []
    def run():
        c, _ = srv.accept(); peer.append(c)
        try:
            while d := c.recv(4096): got.append(d)
        except OSError: pass
    threading.Thread(target=run, daemon=True).start()
    yield srv.getsockname()[1], got, peer
    srv.close(); [c.close() for c in peer]


def test_dire_wolf_both_ways(tnc, tmp_path, monkeypatch):
    port, got, peer = tnc; monkeypatch.setattr(config, "DIR", tmp_path); monkeypatch.setattr(core, "GAP", 0)
    f = core.Field({"mycall": "N0CALL", "grid": "FN31pr", "license": "G"}, lambda *a: None, Tasks(), lambda n, d: n)
    try:
        assert f.set["radio"] == ""
        with pytest.raises(core.Problem): f.connect()
        f.settings({"radio": "kiss_tcp", "kiss_host": f"127.0.0.1:{port}"}); f.connect(); assert f.link.connected and until(lambda: peer)
        peer[0].sendall(aprs.kiss(aprs.ax25("W1AW-9", aprs.position(41.7, -72.7, "/>", "Hi"))))
        assert until(lambda: "W1AW-9" in f.heard)
        f.beacon(); assert until(lambda: got) and aprs.unax25(aprs.Kiss().feed(b"".join(got))[0])["src"] == "N0CALL-7"
        with pytest.raises(core.Problem): f.tune("146.52")
        f.cfg["license"] = "none"
        with pytest.raises(core.Problem): f.beacon()
        with pytest.raises(core.Problem): f.settings({"kiss_host": "nonsense"})
    finally: f.close()


def test_lost_and_missing_tnc(tnc):
    port, _, peer = tnc; lost = threading.Event()
    k = links.KissTcp(lambda b: None, lost.set, f"127.0.0.1:{port}"); k.connect(); assert until(lambda: peer)
    peer[0].shutdown(socket.SHUT_RDWR); assert lost.wait(3) and not k.connected
    with pytest.raises(LinkError): k.write(b"x")
    with pytest.raises(LinkError) as e: links.KissTcp(lambda b: None, where="127.0.0.1:9").connect()
    assert "Dire Wolf" in str(e.value)


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pretend serial line")
def test_serial_tnc():
    a, b = os.openpty(); heard = []
    k = links.KissSerial(heard.append, port=os.ttyname(b)); k.connect()
    os.write(a, b"\xc0\x00hello\xc0"); assert until(lambda: b"hello" in b"".join(heard))
    k.write(b"out"); assert b"out" in os.read(a, 100)
    k.close(); assert not k.connected; os.close(a); os.close(b)
    with pytest.raises(LinkError): links.KissSerial(heard.append, port="/dev/none").connect()
