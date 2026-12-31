"""Everything that sends or receives sound: the shared transmit path, keyboard modes, pictures, WSPR, tuning."""
import base64
import io
import pathlib
import threading
import time
from datetime import datetime, timezone

import numpy as np

from . import audio, bands, config, ft8, guard, tools
from .errors import Busy
from .modes import olivia, psk, rtty, sstv
from .places import Places
from .radio import RadioError

SWR_LIMIT = 100          # raw meter; 52 is about 1.4:1 on this radio
ID_EVERY = 540           # seconds; the rule is ten minutes

# name: (half width Hz, how to send, how to receive, {band: dial}, usual tone, what it is)
TEXT = {
    "PSK31": (40, lambda t, f, c: psk.transmit(t, f, 31.25, c["audio_db"]), lambda f, c: psk.Receiver(f, 31.25),
              bands.T["PSK"], 1000, "Keyboard chat. Narrow, about 50 words a minute."),
    "PSK63": (75, lambda t, f, c: psk.transmit(t, f, 62.5, c["audio_db"]), lambda f, c: psk.Receiver(f, 62.5),
              bands.T["PSK"], 1500, "Twice the speed of PSK31, needs a little more signal."),
    "RTTY": (140, lambda t, f, c: rtty.transmit(t, f, c["audio_db"]), lambda f, c: rtty.Receiver(f),
             bands.T["RTTY"], 1500, "The classic teleprinter mode. Capitals only, common in contests."),
    "Olivia 8/250": (130, lambda t, f, c: olivia.transmit(t, f, "olivia", 8, 250, c["audio_db"]),
                     lambda f, c: olivia.Receiver(f, "olivia", 8, 250), bands.T["Olivia"], 1500,
                     "Slow, but gets through when you can barely hear a signal."),
    "Olivia 8/500": (255, lambda t, f, c: olivia.transmit(t, f, "olivia", 8, 500, c["audio_db"]),
                     lambda f, c: olivia.Receiver(f, "olivia", 8, 500), bands.T["Olivia"], 1500,
                     "Rugged chat at about 30 words a minute."),
    "Olivia 16/500": (255, lambda t, f, c: olivia.transmit(t, f, "olivia", 16, 500, c["audio_db"]),
                      lambda f, c: olivia.Receiver(f, "olivia", 16, 500), bands.T["Olivia"], 1500,
                      "Tougher than 8/500, a little slower."),
    "Contestia 8/250": (130, lambda t, f, c: olivia.transmit(t, f, "contestia", 8, 250, c["audio_db"]),
                        lambda f, c: olivia.Receiver(f, "contestia", 8, 250), bands.T["Olivia"], 1500,
                        "Like Olivia but twice as fast. Capitals only."),
}
SSTV_DIAL = bands.T["SSTV"]


def pictures():
    d = (config.DIR if "sim" in str(config.DIR) or config.TESTING else pathlib.Path.home() / "Pictures" / ("Grayline" if tools.WINDOWS else "ham891"))
    d = d / "sstv" if d == config.DIR else d
    d.mkdir(parents=True, exist_ok=True)
    return d


class Digital:
    def digital_init(self):
        self.places = Places(self.cfg["grid"])
        self.slot_mode, self.last_count, self.heard = "FT8", 0, {}
        self.txt = {"mode": "", "tone": 1000, "n": 0, "quality": 0, "queue": 0}
        self.txt_log, self.txt_rx, self._outbox = [], None, []
        self.pic = {"mode": "", "line": 0, "of": 0, "state": "", "n": 0}
        self.pic_rx, self.wspr_spots, self.wspr_state = None, [], {"tx": False, "until": 0}
        self.last_id, self._dig_stop, self._dig_thread = 0.0, threading.Event(), None

    # -- the one way onto the air (Winlink's modem aside)
    def ready_to_send(self, lo, hi, kind="data", watts=None):
        """Every rule that must hold before the key goes down."""
        guard.check(self.radio.freq(), lo, hi, kind)
        self.need_dial()
        if not self.radio.is_data(self.radio.mode()):
            raise Busy("The radio isn't in DATA mode. Stop and start this mode again.")
        top = self.cfg["digital_top"]
        want = min(top, watts or self.cfg["power_digital"])
        have = self.radio.power()                                # None when the radio can't say
        if have is not None and (have > top or (watts and have != want)):
            self.radio.set_power(want)

    def may_start(self, dial, lo=200, hi=2800, kind="data"):
        """Someone with a license is kept to frequencies they could answer on. Someone just listening may listen anywhere."""
        if self.cfg["license"] != "none":
            guard.check(dial, lo, hi, kind)

    def on_air(self, y, title, text, quiet_ok=5, watch_swr=True, adjust=True):
        """Key, play, watch the meters, unkey. Call ready_to_send first."""
        total = len(y) / 48000
        self.max_key = total + 2
        peak = {"po": 0, "alc": 0, "swr": 0}
        dead = high = 0
        t0 = time.monotonic()
        try:
            self._key(True)
            self.player.start(y)
            self.tasks.set("air", f"{title} transmitting", text, 0, total)
            self.abort.wait(0.4)
            while self.player.playing() and not self.abort.is_set():
                gone = time.monotonic() - t0
                self.tasks.set("air", f"{title} transmitting", text, gone / total, total - gone)
                m = self.radio.meters()
                self.st.update(m, tx=True)
                peak = {k: max(v, m.get(k, 0)) for k, v in peak.items()}
                dead = dead + 1 if m.get("po") == 0 else 0        # a radio without a power meter leaves it out
                high = high + 1 if m.get("swr", 0) > SWR_LIMIT else 0
                if watch_swr and high >= 3:
                    raise Busy("SWR is too high. Check the antenna and tuner")
                if dead >= quiet_ok:
                    raise Busy("No power is coming out. Check that the radio is keying and the audio cable is in")
                self.abort.wait(0.15)
        finally:
            self.player.stop()
            self._key(False)
            self.max_key = None
            self.tasks.end("air")
        if adjust and not self.abort.is_set():
            self._adjust_audio(peak)
        return peak

    def _begin(self, activity, dial, lo, hi, kind="data", watts=None):
        self._need_idle()
        self.may_start(dial, lo, hi, kind)
        self.tasks.set("setup", "Setting up the radio", "Checking the data settings", 0.2, 2)
        try:
            self.prepare_digital(dial, watts or self.cfg["power_digital"])
            audio.set_levels()
            self.ptt.open()
            self.rx.start()
        finally:
            self.tasks.end("setup")
        self.activity, self.tx_on, self.tx_error = activity, False, ""
        self.abort.clear()
        self._dig_stop = threading.Event()

    def _run_digital(self, f):
        self._dig_thread = threading.Thread(target=self._guarded, args=(f, self._dig_stop), daemon=True)
        self._dig_thread.start()

    def _guarded(self, f, stop):
        while not stop.is_set() and not self.quit.is_set():
            try:
                return f(stop)
            except (guard.Blocked, RadioError, Busy, ValueError, OSError) as e:
                self.tx_error = str(e)
                self._outbox.clear()
                self.wspr_state["tx"] = False
                if self.keyed_at or self.tx_on:
                    self.stop_tx(str(e))
                else:
                    self.log(str(e), "error")
                stop.wait(0.5)

    def digital_stop(self):
        if self.activity not in ("text", "cw", "sstv", "wspr", "tune"):
            return
        name = self.txt["mode"] if self.activity == "text" else {"cw": "Morse", "sstv": "SSTV", "wspr": "WSPR", "tune": "Tuning"}[self.activity]
        self._dig_stop.set()
        self._outbox.clear()
        self.stop_tx(f"{name} stopped")
        if self._dig_thread and self._dig_thread is not threading.current_thread():
            self._dig_thread.join(20)
        self.rx.stop()
        self.ptt.close()
        for k in ("slot", "text", "sstv"):
            self.tasks.end(k)
        self.activity = "idle"

    def _audio_ok(self):
        if not self.rx.alive():
            self.log("Lost the sound interface. Check its USB cable.", "error")
            self.quit.wait(3)
            self.rx.stop()
            self.rx.start()
            return False
        return True

    # -- keyboard modes
    def text_start(self, mode, band, dial=None):
        if mode not in TEXT:
            raise ValueError("unknown mode")
        half, _, make, dials, tone, _ = TEXT[mode]
        if self.activity == "text":
            self.digital_stop()
        self._begin("text", int(dial or dials[band]), tone - half, tone + half)
        self.rx.hint = mode
        self.txt.update(mode=mode, tone=tone, quality=0)
        self.txt_rx = make(tone, self.cfg)
        self._run_digital(self._text_loop)
        self.log(f"{mode} on {band}. Receiving.", "good")

    def text_tone(self, hz):
        """Move to another signal in the passband."""
        if self.activity != "text":
            raise Busy("Start a keyboard mode first.")
        half = TEXT[self.txt["mode"]][0]
        self.txt["tone"] = int(max(half + 100, min(2900 - half, hz)))
        self.txt_rx = TEXT[self.txt["mode"]][2](self.txt["tone"], self.cfg)

    def text_send(self, text):
        if self.activity != "text":
            raise Busy("Start a keyboard mode first.")
        text = text.strip("\r")
        if not text.strip():
            raise Busy("Type something to send first.")
        if len(text) > 1500:
            raise Busy("That's too long for one transmission. Send it in parts.")
        half, send, *_ = TEXT[self.txt["mode"]]
        my = self.cfg["mycall"]
        if my in text.upper():
            self.last_id = time.time()
        elif time.time() - self.last_id > ID_EVERY:
            text = f"{text.rstrip()} de {my} "
            self.last_id = time.time()
        y = send(text, self.txt["tone"], self.cfg)
        if len(y) / 48000 > 240:
            raise Busy(f"That would take {len(y) / 48000 / 60:.0f} minutes to send. Shorten it to under four.")
        guard.check(self.radio.freq(), self.txt["tone"] - half, self.txt["tone"] + half)
        self.abort.clear()
        self.tx_error = ""
        self._outbox.append((text, y, half))
        return {"seconds": round(len(y) / 48000)}

    def _say(self, who, text):
        if self.txt_log and self.txt_log[-1]["who"] == who == "rx" and len(self.txt_log[-1]["text"]) < 600:
            self.txt_log[-1]["text"] += text
        else:
            self.txt["n"] += 1
            self.txt_log.append({"id": self.txt["n"], "who": who, "t": time.time(), "text": text, "mode": self.txt["mode"]})
            del self.txt_log[:-200]

    def _text_loop(self, stop):
        pos = self.rx.count
        while not stop.wait(0.1):
            if self._outbox:
                text, y, half = self._outbox.pop(0)
                f = self.txt["tone"]
                self.ready_to_send(f - half, f + half)
                self._say("tx", text)
                shown = text.strip().replace("\n", " ")
                self.on_air(y, self.txt["mode"], f"Sending: {shown[:60]}{'...' if len(shown) > 60 else ''}",
                            quiet_ok=5)
                pos = self.rx.count
                self.txt_rx = TEXT[self.txt["mode"]][2](f, self.cfg)
                continue
            if not self._audio_ok():
                pos = 0
                continue
            x, pos = self.rx.fresh(pos)
            if len(x):
                got = self.txt_rx.feed(x)
                if got:
                    self._say("rx", got)
                self.txt["quality"] = round(float(self.txt_rx.quality), 2)
                self.txt["found"] = round(float(self.txt_rx.tuned))

    # -- pictures
    def sstv_start(self, band):
        if self.activity == "sstv":
            self.digital_stop()
        self._begin("sstv", SSTV_DIAL[band], 1100, 2350, "image")
        self.rx.hint = "SSTV"
        self.pic_rx, self._outbox = sstv.Receiver(), []
        self.pic.update(mode="", line=0, of=0, state="Waiting for a picture")
        self._run_digital(self._sstv_loop)
        self.log(f"SSTV on {band}. Waiting for a picture.", "good")

    def sstv_now(self, mode):
        """Start drawing without the header, for a picture already under way."""
        if self.activity != "sstv":
            raise Busy("Start SSTV first.")
        if mode not in sstv.MODES:
            raise ValueError("unknown picture mode")
        self.pic_rx.reset()
        self.pic_rx.start(mode)

    def sstv_send(self, data_url, mode):
        from PIL import Image, ImageDraw, ImageFont
        if self.activity != "sstv":
            raise Busy("Start SSTV first.")
        if mode not in sstv.MODES:
            raise ValueError("unknown picture mode")
        guard.check(self.radio.freq(), 1150, 2350, "image")      # checked again at the moment of keying
        im = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[-1]))).convert("RGB")
        _, w, h, *_ = sstv.MODES[mode]
        im = im.resize((w, h))
        d = ImageDraw.Draw(im)                                   # the callsign is always on the picture
        d.rectangle((0, 0, w, 17), fill=(20, 40, 50))
        d.text((6, 1), f"{self.cfg['mycall']}  {self.cfg['grid'][:4]}", fill=(255, 255, 255), font=ImageFont.load_default(14))
        self.abort.clear()
        self.tx_error = ""
        self._outbox.append((mode, np.asarray(im)))
        return {"seconds": round(sstv.seconds(mode))}

    def _sstv_loop(self, stop):
        pos = self.rx.count
        while not stop.wait(0.15):
            if self._outbox:
                mode, rgb = self._outbox.pop(0)
                y = sstv.transmit(rgb, mode, self.cfg["audio_db"])
                self.ready_to_send(1100, 2350, "image")
                self._save_picture(rgb, mode, "sent")
                self.last_id = time.time()
                self.on_air(y, "SSTV", f"Sending a {mode} picture")
                pos = self.rx.count
                self.pic_rx.reset()
                continue
            if not self._audio_ok():
                pos = 0
                continue
            x, pos = self.rx.fresh(pos)
            if not len(x):
                continue
            r = self.pic_rx
            was = r.mode and not r.done
            r.feed(x)
            if r.mode:
                h = sstv.MODES[r.mode][2]
                left = (h - r.line) * sstv.line_ms(r.mode) / 1000
                self.pic.update(mode=r.mode, line=r.line, of=h, state="Receiving" if not r.done else "Finished")
                if not r.done:
                    self.tasks.set("sstv", f"Receiving a {r.mode} picture", f"Line {r.line} of {h}", r.line / h, left)
                elif was:
                    if r.quality > 0.45:
                        self._save_picture(r.rgb, r.mode, "received")
                        self.tasks.end("sstv", "Picture saved")
                        self.log(f"Received a {r.mode} picture.", "good")
                    else:
                        self.tasks.end("sstv", "Lost the picture in the noise", ok=False)

    def _save_picture(self, rgb, mode, how):
        from PIL import Image
        name = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{how}-{mode.replace(' ', '')}.png"
        Image.fromarray(np.asarray(rgb, np.uint8)).save(pictures() / name)
        self.pic["n"] += 1

    def sstv_live(self):
        """The picture being received, as a PNG."""
        from PIL import Image
        if not self.pic_rx or self.pic_rx.rgb is None:
            raise Busy("No picture yet.")
        b = io.BytesIO()
        Image.fromarray(self.pic_rx.rgb).save(b, "PNG")
        return b.getvalue()

    # -- WSPR
    def wspr_start(self, band, transmit=False):
        from .station import DIALS
        if self.activity == "wspr":
            self.digital_stop()
        dial = DIALS["WSPR"][band]
        if transmit:
            guard.check(dial, 1400, 1600)
        self._begin("wspr", dial, 1400, 1600, watts=5)
        self.rx.hint = "WSPR"
        self.wspr_state = {"tx": bool(transmit), "until": time.time() + 3600, "band": band}
        self._run_digital(self._wspr_loop)
        self.log(f"WSPR on {band}" + (", sending 5 W about one slot in five for up to an hour. Stay near the radio." if transmit
                                     else ". Receiving."), "good")

    def _wspr_loop(self, stop):
        M, rng = ft8.MODES["WSPR"], np.random.default_rng()
        msg = f"{self.cfg['mycall']} {self.cfg['grid'][:4].upper()} 37"
        since = 0
        while not stop.is_set():
            slot = int(self.now() // 120)
            if self.now() - slot * 120 > M["late"]:
                slot += 1
            while self.now() < slot * 120 and not stop.wait(0.1):
                left = slot * 120 - self.now()
                self.tasks.set("slot", "WSPR", "Waiting for the next two-minute slot", 1 - left / 120, left)
            if stop.is_set():
                return
            since += 1
            if self.wspr_state["tx"] and time.time() > self.wspr_state["until"]:
                self.wspr_state["tx"] = False
                self.log("WSPR sending stopped after an hour. Still receiving.", "warn")
            if self.wspr_state["tx"] and since > 2 and (rng.random() < 0.34 or since >= 6):
                since = 0
                f = int(rng.integers(1420, 1580))
                self.tasks.end("slot")
                self.ready_to_send(f - 5, f + 10, watts=5)
                y = ft8.waveform(ft8.tones(msg, "WSPR"), f, level_db=self.cfg["audio_db"] - 7, mode="WSPR")
                while self.now() < slot * 120 + 1 and not self.abort.wait(0.01):
                    pass
                self.last_id = time.time()
                self.on_air(y, "WSPR", f"Sending: {msg}", adjust=False)
                continue
            while self.now() < slot * 120 + M["listen"] and not stop.wait(0.25):
                gone = max(0, self.now() - slot * 120)
                self.tasks.set("slot", "WSPR", "Listening for beacons", gone / M["listen"], M["listen"] - gone)
            if stop.is_set() or not self._audio_ok():
                continue
            self.tasks.set("slot", "WSPR", "Decoding what was heard", None, 5)
            when = datetime.fromtimestamp(slot * 120, timezone.utc)
            got = ft8.decode_wspr(self.rx.since(slot * 120), self.radio.freq(), when)
            for d in got:
                d.update(t=slot * 120, band=self.wspr_state["band"], **self.places.describe(d["call"], d["grid"]))
                self.wspr_spots.append(d)
                self.heard[d["call"]] = {"call": d["call"], "grid": d["grid"], "snr": d["snr"], "t": slot * 120, "mode": "WSPR",
                                         "band": self.wspr_state["band"]}
            del self.wspr_spots[:-500]
            self.log(f"WSPR: heard {len(got)} beacon{'s' if len(got) != 1 else ''}.")

    # -- a steady carrier for the antenna tuner
    def tune_carrier(self, seconds=6):
        """10 W on the current data frequency while an antenna tuner finds a match. SWR abort is off for these seconds."""
        self._need_idle(); self._need_radio()
        hz, mode, watts = self.radio.freq(), self.radio.mode(), self.radio.power()
        guard.check(hz, 1450, 1550, "image" if guard.in_phone(hz + 1500) else "data")
        kind = "image" if guard.in_phone(hz + 1500) else "data"
        self._begin("tune", hz, 1450, 1550, kind, watts=10)

        def run(stop):
            try:
                self.ready_to_send(1450, 1550, kind, watts=10)
                n = int(48000 * max(2, min(10, seconds)))
                y = np.sin(2 * np.pi * 1500 * np.arange(n) / 48000)
                y[:480] *= np.linspace(0, 1, 480)
                y[-480:] *= np.linspace(1, 0, 480)
                y = (y * 32767 * 10 ** (self.cfg["audio_db"] / 20)).astype("<i2")
                self.on_air(y, "Tuning", "Steady 10 W carrier for the antenna tuner", watch_swr=False, adjust=False)
                swr = self.st["swr"]
                self.tune_result = "good" if swr <= 60 else "fair" if swr <= SWR_LIMIT else "high"
                self.log(f"Tuning finished. SWR reads {self.tune_result}.", "good" if swr <= SWR_LIMIT else "error")
            finally:
                self.rx.stop()
                self.ptt.close()
                self.activity = "idle"
                if self.radio.connected:
                    if watts is not None:
                        self.radio.set_power(watts if not mode.startswith("DATA") else min(watts, self.cfg["digital_top"]))
                    self.radio.set_mode(mode)
        self._run_digital(run)

    def digital_snapshot(self):
        return {"txt": {**self.txt, "queue": len(self._outbox)}, "pic": self.pic,
                "wspr": {**self.wspr_state, "count": len(self.wspr_spots)}, "cw": self.cw_snapshot(), "tune_result": getattr(self, "tune_result", "")}
