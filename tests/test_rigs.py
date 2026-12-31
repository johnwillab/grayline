"""Radios through Hamlib, using its own pretend radio. Nothing here opens a real port."""
import os, shutil, time
import pytest
from ham891 import config, rigs, session
from ham891.progress import Tasks
from ham891.radio import RadioError

pytestmark = pytest.mark.skipif(not shutil.which("rigctld"), reason="Hamlib isn't installed")
RIG = {**config.RIG, "kind": "hamlib", "model": 1, "name": "Dummy", "port": os.devnull, "ptt": "cat"}


@pytest.fixture
def rig():
    r = rigs.HamlibRadio(dict(RIG)); r.open(); yield r; r.close()


def test_everyday(rig):
    rig.set_freq(21_074_000); assert rig.freq() == 21_074_000
    rig.set_mode("CW"); assert rig.mode() == "CW"
    rig.set_power(25); assert rig.power() == 25
    assert rig.smeter() is not None and set(rig.meters()) == {"po", "swr", "alc"}
    assert {"nb", "agc", "preamp"} <= set(rig.controls)
    assert rig.set_control("nb", "1") == "1" and rig.set_control("rf", 40) == 40
    with pytest.raises(ValueError): rig.set_control("nb", "7")


def test_keying_and_letting_go(rig):
    p = rigs.RigPtt(rig); p.key(True); assert rig.tx_state() == "2"
    p.key(False); assert rig.tx_state() == "0"
    rig.key(True); p.close(); assert rig.tx_state() == "0"          # keyed by someone else, still released
    proc = rig._p; rig.close(); assert proc.poll() is not None and not rig.connected
    p.key(False)
    with pytest.raises(RadioError): p.key(True)


def test_data_mode(rig):
    rig.set_mode("LSB"); rig.set_control("nb", "1"); got = rig.prepare_data()
    assert rig.is_data(rig.mode()) and rig.get_control("nb") == "0" and ("Noise blanker", "On", "Off") in got


def test_saved_and_put_back(rig, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path); cfg = {"rig": RIG}; log = lambda *a: None
    rig.set_freq(7_200_000); rig.set_mode("LSB", 2400); rig.set_power(60); rig.set_control("nb", "1")
    s = session.session_for(rig, log, Tasks(), cfg); assert isinstance(s, session.HamSession)
    s.begin(); rig.prepare_data(); rig.set_freq(14_074_000); rig.set_power(20); s.seen(rig.freq(), rig.mode(), rig.power(), {"nb": "0"})
    again = session.HamSession(rig, log, Tasks(), cfg); again.begin()                    # the app was closed without finishing
    assert again.recovered and again.d["base"]["freq"] == 7_200_000
    done, bad = again.restore(); again.close()
    assert not bad and (rig.freq(), rig.mode(), rig.power(), rig.get_control("nb")) == (7_200_000, "LSB", 60, "1")


def test_no_control_link():
    r = rigs.HamlibRadio({**config.RIG, "kind": "manual", "ptt": "vox"}); r.open()
    assert r.power() is None and r.smeter() is None and r.meters() == {} and r.controls == {}
    r.set_freq(14_074_000); assert not r.dial_ok
    r.dial_ok = True; r.set_freq(14_074_000); assert r.dial_ok
    r.set_freq(7_074_000); assert not r.dial_ok; r.close()


def test_lost_link(rig):
    rig._p.kill(); rig._p.wait()
    with pytest.raises(RadioError): rig.freq()
    assert not rig.connected


def test_plain_errors():
    r = rigs.HamlibRadio({**RIG, "model": 3073, "port": "/dev/no-such-port", "name": "Icom IC-7300"}); t = time.time()
    with pytest.raises(RadioError) as e: r.open()
    assert "port is gone" in str(e.value) and time.time() - t < 3 and not r.connected
    r = rigs.HamlibRadio({**RIG, "kind": "network", "model": 2, "host": "127.0.0.1:9"})
    with pytest.raises(RadioError) as e: r.open()
    assert "Nothing answered at 127.0.0.1:9" in str(e.value)


def test_another_program_shares_its_radio(rig):
    r = rigs.HamlibRadio({**RIG, "kind": "network", "model": 2, "host": f"127.0.0.1:{rig.tcp}", "name": "shared"}); r.open()
    r.set_freq(10_136_000); assert rig.freq() == 10_136_000
    rigs.RigPtt(r).key(True); assert rig.tx_state() == "2"; rigs.RigPtt(r).close(); assert rig.tx_state() == "0"; r.close()


@pytest.mark.parametrize("which, on, off", [("Icom", "CI-V 1C 00 01", "CI-V 1C 00 00"), ("Kenwood", "TX1;", "RX;")])
def test_what_really_goes_down_the_cable(which, on, off):
    """Kenwoods must get TX1, or they transmit the microphone instead of the computer's sound."""
    import fake_rigs
    sim = getattr(fake_rigs, which)()
    r = rigs.HamlibRadio({**RIG, "model": sim.model, "port": fake_rigs.port(sim), "name": which}); r.open()
    try:
        assert r.freq() == 14_074_000 and sim.log == []                 # connecting never keys it
        p = rigs.RigPtt(r); p.key(True); time.sleep(.6); assert sim.tx and r.tx_state() == "2" and sim.log == [on]
        p.key(False); time.sleep(.1); assert not sim.tx and sim.log == [on, off]
        p.key(True); p.close(); time.sleep(.1); assert not sim.tx
    finally: r.close()


def test_keyed_is_remembered_when_the_radio_cannot_say(rig, monkeypatch):
    ask = rig.ask
    def dumb(line):
        if line == "get_ptt": raise rigs.Unsupported("no")
        return ask(line)
    monkeypatch.setattr(rig, "ask", dumb); rig.key(True); assert rig.tx_state() == "2" and not rig.sees_tx
    rig.key(False); assert rig.tx_state() == "0"


def test_nothing_is_left_running_if_the_app_crashes(tmp_path):
    import subprocess, sys
    code = f"import os\nfrom ham891 import rigs\nr = rigs.HamlibRadio({RIG!r}); r.open(); r.key(True); print(r.tcp, flush=True); os._exit(9)"
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    port = int(p.stdout); time.sleep(.5)
    with pytest.raises(OSError): __import__("socket").create_connection(("127.0.0.1", port), 1)
