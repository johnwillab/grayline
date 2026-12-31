import numpy as np
import pytest
from ham891 import ft8


def slot(msg, f0=1500, snr_db=None, seed=1):
    y = ft8.waveform(ft8.tones(msg), f0, rate=12000).astype(float) / 32767
    buf = np.zeros(180000); buf[6000:6000 + len(y)] = y
    noise = np.random.default_rng(seed).normal(0, 1, len(buf))
    a = 0.3 if snr_db is None else np.sqrt(2 * 10 ** (snr_db / 10) * 2500 / 6000)
    n = 0.001 if snr_db is None else 1
    x = a * buf + n * noise
    return (x / np.abs(x).max() * 20000).astype("<i2")


@pytest.mark.parametrize("msg,f0", [("CQ KD7XAB DN36", 300), ("K5KEB KD7XAB R-07", 1500), ("K5KEB KD7XAB RR73", 2700)])
def test_generated_signal_decodes(msg, f0):
    d = ft8.decode(slot(msg, f0), "KD7XAB")
    assert [x["text"] for x in d] == [msg]
    assert abs(d[0]["freq"] - f0) <= 3 and abs(d[0]["dt"]) < 0.3


def test_weak_signal():
    assert any(x["text"] == "CQ KD7XAB DN36" for x in ft8.decode(slot("CQ KD7XAB DN36", 1200, -15), ""))


def test_waveform_shape():
    y = ft8.waveform(ft8.tones("CQ KD7XAB DN36"), 1500)
    assert len(y) == 79 * 7680 and abs(int(y[0])) < 50 and np.abs(y.astype(int)).max() <= 32767


def test_refuses_message_it_cannot_send():
    with pytest.raises(ValueError):
        ft8.tones("HELLO WORLD THIS IS TOO LONG")


def rx(text, snr=-5):
    return ft8.parse(f"054715 {snr:3d}  0.1 1500 ~  {text}", "KD7XAB")


def test_answering_a_cq():
    q = ft8.Qso("KD7XAB", "DN36qt"); q.answer(rx("CQ POTA K5KEB EM12")[0])
    assert (q.dx, q.dxgrid, q.message()) == ("K5KEB", "EM12", "K5KEB KD7XAB DN36")
    assert not q.feed(rx("W1AW K5KEB -10")) and q.state == "grid"
    assert not q.feed(rx("KD7XAB K5KEB -12", -7)); assert q.message() == "K5KEB KD7XAB R-07"
    assert q.feed(rx("KD7XAB K5KEB RR73")); assert q.message() == "K5KEB KD7XAB 73"
    assert (q.sent, q.rcvd) == ("-07", "-12") and q.after_tx() is False
    assert not q.feed(rx("KD7XAB K5KEB RR73"))          # never logged twice


def test_calling_cq():
    q = ft8.Qso("KD7XAB", "DN36qt"); q.call_cq(); assert q.message() == "CQ KD7XAB DN36"
    q.feed(rx("KD7XAB W4EIS EM13", 3)); assert q.message() == "W4EIS KD7XAB +03"
    assert not q.feed(rx("KD7XAB N0XX EM13")) and q.dx == "W4EIS"
    assert q.feed(rx("KD7XAB W4EIS R-09")); assert q.message() == "W4EIS KD7XAB RR73"
    q.feed(rx("KD7XAB W4EIS 73")); assert q.state == "done" and q.message() == ""


def test_gives_up():
    q = ft8.Qso("KD7XAB", "DN36qt"); q.answer(rx("CQ K5KEB EM12")[0])
    assert [q.after_tx() for _ in range(6)] == [True] * 5 + [False]


def test_parse_edge_cases():
    assert rx("CQ DX OA4ENG FH17")[0]["call"] == "OA4ENG"
    assert rx("W1AW/7WY <...> 73")[0]["call"] == ""
    assert rx("LZ2HN W4KWS RR73")[0]["grid"] == ""
