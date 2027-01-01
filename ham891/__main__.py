"""Start the app:  python3 -m ham891 [--sim] [--no-window]"""
import argparse
import os
import signal
import sys
import threading

from . import audio, config, server, tools
from .logbook import Logbook
from .radio import Radio
from .rigs import Parts
from .station import Station
from .winlink import Winlink


def only_one(path):
    """An open file that no second copy of the app can lock, or None if one is running."""
    f = open(path, "a+", encoding="utf-8")
    try:
        if tools.WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return f


def practice_settings(cfg):
    """The pretend radio starts ready to use, with this person's own details if they've been through Setup."""
    if cfg["setup"]:
        return
    mine = config.load()                        # DIR still points at the real settings here
    cfg.update({k: mine[k] for k in ("mycall", "grid", "name", "qth", "state", "license", "region", "bands", "units", "theme", "group")})
    if not mine["setup"] or not mine["mycall"] or mine["license"] == "none":
        cfg.update(mycall="K1TST", grid="FN31pr", name="", qth="Connecticut", state="CT", license="G", region=2, bands=["80m", "40m", "20m", "15m", "10m"])
    cfg.update(setup=1, rig={**config.RIG, "kind": "ft891", "name": "Pretend radio", "port": "none", "ptt": "rts", "ptt_port": "none"}, wrl_enabled=False)


def main():
    ap = argparse.ArgumentParser(prog="grayline")
    ap.add_argument("--sim", action="store_true", help="practice with a pretend radio (never touches hardware)")
    ap.add_argument("--no-window", action="store_true", help="print the address instead of opening a window")
    ap.add_argument("--browser", action="store_true", help="use the web browser instead of a window")
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    real = config.DIR
    if a.sim:
        config.DIR = real / "sim"
    config.DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock = only_one(config.DIR / "lock")
    if not lock:
        from .window import say
        say("Grayline is already open.")
        sys.exit(1)
    cfg, ref = config.load(), {}

    def log(t):
        ref["s"].log(t)
    if a.sim:
        here, config.DIR = config.DIR, real
        practice_settings(cfg)
        config.DIR = here
        from .sim import SimAir, SimPlayer, SimPtt, SimRadio
        rig = SimRadio()
        ptt, rx = SimPtt(rig), SimAir(cfg["mycall"])
        player = SimPlayer(rx)
        audio.set_levels = lambda: None
        radio, wl = Radio(rig), Winlink(log, http=8096, tnc=18600, mbox=config.DIR / "mailbox", ardop_cmd=["sleep", "1"], sim=True)
        parts = None
    else:
        parts = Parts(cfg)
        radio, ptt, rx, player, wl = parts.radio, parts.ptt, audio.Receiver(), audio.Player(), Winlink(log)
    st = ref["s"] = Station(cfg, radio, ptt, rx, player, Logbook(config.DIR / "log.db"), wl)
    st.fixed = a.sim
    if parts:
        st.use_parts(parts)
    st.identify()
    st.want_radio = bool(cfg["setup"]) and "hf" not in cfg["off"]
    st.start()
    from . import window
    kind = None if a.no_window else window.choose(a.browser)
    if kind == "gtk":
        from .field.ble import BleLink
        BleLink.external_loop = True    # the window runs the main loop that Bluetooth uses
    srv, url, _ = server.make(st, a.port, sim=a.sim)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        if a.no_window:
            print(url, flush=True)
            done = threading.Event()
            st.close_window = done.set
            signal.signal(signal.SIGTERM, lambda *_: done.set())
            while not done.wait(1):
                pass
        else:
            window.run(kind, url, st)
            st.shutdown()
            os._exit(0)                 # everything is already shut down; skip toolkit teardown
    except KeyboardInterrupt:
        pass
    finally:
        st.shutdown()


if __name__ == "__main__":
    main()
