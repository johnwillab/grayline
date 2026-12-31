import threading, time
import numpy as np
from ham891 import ft8


class FakePlayer:
    def __init__(self): self.t, self.dur, self.n = 0, 0, 0
    def start(self, y): self.t, self.dur, self.n = time.time(), len(y) / 48000, self.n + 1
    def playing(self): return time.time() < self.t + self.dur
    def stop(self): self.dur = 0


class FakeRx:
    """Returns whatever messages the script says are on the air in a slot."""
    level_db = -40.0
    def __init__(self): self.air, self.on = {}, False
    def start(self): self.on = True
    def stop(self): self.on = False
    def alive(self): return self.on
    count, hint = 0, ""
    def fresh(self, pos): return np.zeros(0, "<i2"), pos
    def spectrum(self): return []
    def since(self, t0):
        x = np.random.default_rng(1).normal(0, 60, 180000)
        for i, (msg, f) in enumerate(self.air.pop(round(t0 / 15), [])):
            y = ft8.waveform(ft8.tones(msg), f, rate=12000).astype(float) * 0.1
            x[6000:6000 + len(y)] += y
        return x.astype("<i2")


from ham891 import config
config.TESTING = True
STATION = {**config.DEFAULTS, **config.BEFORE_SETUP, "mycall": "KD7XAB", "grid": "DN36qt", "qth": "Montana", "state": "MT"}
