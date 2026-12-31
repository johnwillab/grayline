"""Sound interface: continuous receive, and cancellable transmit playback. ALSA's own tools on Linux, PortAudio on Windows."""
import collections
import re
import subprocess
import threading
import time

import numpy as np

from . import tools

BLOCK = 1200                                    # 0.1 s at 12 kHz
_dev = {"in": "default", "out": "default", "mixer": 0}


def use(rig):
    """The devices chosen in Setup."""
    _dev.update({"in": rig["in"] or "default", "out": rig["out"] or "default", "mixer": rig["mixer"]})


def _card():
    m = re.search(r"CARD=([^,]+)", _dev["out"])
    return m and m[1]


def set_levels():
    """Only on a sound interface whose level was worked out in advance. Everyone else's mixer is left alone."""
    if _dev["mixer"] and _card() and not tools.WINDOWS:
        for args in (["Speaker", str(_dev["mixer"])], ["Auto Gain Control", "off"]):
            subprocess.run(["amixer", "-q", "-c", _card(), "sset", *args], capture_output=True)


def ardop_devices():
    """Capture and playback as ardopcf wants them: ALSA names on Linux, its own numbers on Windows."""
    if not tools.WINDOWS:
        return [_dev["in"], _dev["out"]]
    return [str(_windows(w)[1]) for w in ("in", "out")]


def _windows(way):
    """(PortAudio number, ardopcf number) for the chosen device."""
    import sounddevice as sd
    from .detect import windows_sounds
    L = [(n, name) for w, n, name in windows_sounds(sd) if w == way]
    hit = [n for n, name in L if name == _dev[way]] or ([n for n, _ in L] if _dev[way] == "default" else [])
    if not hit:
        raise OSError(f"The sound device {_dev[way]} isn't plugged in.")
    return hit[0]


class PaCapture:
    """PortAudio recording, with the few methods of a process that Receiver needs."""
    def __init__(self, take, device=None):
        import sounddevice as sd
        self.last, self._take = time.monotonic(), take
        self._s = sd.RawInputStream(samplerate=12000, blocksize=BLOCK, channels=1, dtype="int16",
                                    device=_windows("in")[0] if device is None else device, callback=self._heard)
        self._s.start()

    def _heard(self, data, frames, when, status):
        self.last = time.monotonic()
        self._take(bytes(data))

    def poll(self):
        """None while sound is arriving. An unplugged device goes quiet instead of failing."""
        return None if self._s.active and time.monotonic() - self.last < 4 else 1

    def terminate(self):
        self._s.abort()

    def wait(self):
        self._s.close()


class PaPlay:
    def __init__(self, samples, device=None):
        import sounddevice as sd
        self._d, self._at, self._stop = samples.tobytes(), 0, sd.CallbackStop
        self._s = sd.RawOutputStream(samplerate=48000, channels=1, dtype="int16", device=_windows("out")[0] if device is None else device, callback=self._more)
        self._s.start()

    def _more(self, out, frames, when, status):
        part = self._d[self._at:self._at + len(out)]
        out[:len(part)] = part
        out[len(part):] = bytes(len(out) - len(part))
        self._at += len(out)
        if self._at >= len(self._d):
            raise self._stop

    def poll(self):
        return None if self._s.active else 0

    def kill(self):
        self._s.abort()

    def wait(self):
        self._s.close()


def listen(device, seconds=3):
    """How loud a device is, in dB below full scale, for the Setup page."""
    if tools.WINDOWS:
        import sounddevice as sd
        from .detect import windows_sounds
        got, n = [], next((i[0] for w, i, name in windows_sounds(sd) if w == "in" and name == device), None)
        try:
            s = PaCapture(got.append, n)
        except Exception as e:
            raise OSError(f"The sound device couldn't be opened: {e}") from e
        time.sleep(seconds)
        s.terminate()
        s.wait()
        raw = b"".join(got)
    else:
        if device.startswith("-"):
            raise ValueError("Choose a sound device.")
        r = subprocess.run(["arecord", "-q", "-D", device or "default", "-f", "S16_LE", "-r", "12000", "-c", "1", "-t", "raw", "-d", str(seconds)], capture_output=True, timeout=seconds + 8)
        if r.returncode:
            raise OSError("The sound device couldn't be opened. Is another program using it?")
        raw = r.stdout
    x = np.frombuffer(raw[:len(raw) // 2 * 2], "<i2").astype(float)
    if not len(x):
        raise OSError("The sound device sent nothing at all. Choose another one.")
    x -= x.mean()
    return float(20 * np.log10(max(1.0, np.sqrt(np.mean(x ** 2))) / 32768))


class Receiver:
    def __init__(self, cmd=None):
        self.cmd = cmd
        self._p, self._buf, self._lock = None, collections.deque(maxlen=1300), threading.Lock()
        self.level_db = -99.0
        self.count = 0                          # samples received since start
        self.hint = ""

    def start(self):
        if self._p:
            return
        self._buf.clear()
        if tools.WINDOWS and not self.cmd:
            try:
                self._p = PaCapture(self._take)
            except Exception as e:              # PortAudio has its own error type
                raise OSError(f"The sound device couldn't be opened: {e}") from e
            return
        self._p = subprocess.Popen(self.cmd or ["arecord", "-q", "-D", _dev["in"], "-f", "S16_LE", "-r", "12000", "-c", "1", "-t", "raw"],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._run, args=(self._p,), daemon=True).start()

    def _run(self, p):
        while len(b := p.stdout.read(BLOCK * 2)) == BLOCK * 2:
            self._take(b)

    def _take(self, b):
        x = np.frombuffer(b, "<i2")
        self.level_db = float(20 * np.log10(max(1.0, np.sqrt(np.mean(x.astype(float) ** 2))) / 32768))
        with self._lock:
            self._buf.append((time.time(), x))
            self.count += len(x)

    def fresh(self, pos):
        """New audio after absolute sample `pos`, and the new position."""
        with self._lock:
            n = min(self.count - pos, len(self._buf) * BLOCK)
            blocks = [b for _, b in list(self._buf)[len(self._buf) - (n + BLOCK - 1) // BLOCK:]] if n > 0 else []
            end = self.count
        return (np.concatenate(blocks)[-n:] if blocks else np.zeros(0, "<i2")), end

    def alive(self):
        return bool(self._p) and self._p.poll() is None

    def since(self, t0):
        """Audio from wall-clock time t0 until now, padded so index 0 is t0."""
        with self._lock:
            blocks = list(self._buf)
        if not blocks:
            return np.zeros(0, "<i2")
        x = np.concatenate([b for _, b in blocks])
        start = blocks[-1][0] - len(x) / 12000
        i = int((t0 - start) * 12000)
        return x[i:] if i >= 0 else np.concatenate([np.zeros(-i, "<i2"), x])

    def spectrum(self, bins=340):
        with self._lock:
            blocks = [b for _, b in list(self._buf)[-4:]]
        if len(blocks) < 4:
            return []
        x = np.concatenate(blocks)[:4096].astype(float)
        p = np.abs(np.fft.rfft(x * np.hanning(4096)))[:1024]            # 0-3000 Hz
        k = 1024 // bins
        p = p[:bins * k].reshape(bins, k).max(1)               # about 8.8 Hz per column
        return [round(float(v), 1) for v in 20 * np.log10(p + 1)]

    def stop(self):
        if self._p:
            self._p.terminate()
            self._p.wait()
            self._p = None


class Player:
    def __init__(self, cmd=None):
        self.cmd = cmd
        self._p = None

    def start(self, samples):
        if tools.WINDOWS and not self.cmd:
            try:
                self._p = PaPlay(samples)
            except Exception as e:
                raise OSError(f"The sound device couldn't be opened: {e}") from e
            return
        self._p = subprocess.Popen(self.cmd or ["aplay", "-q", "-D", _dev["out"], "-f", "S16_LE", "-r", "48000", "-c", "1", "-t", "raw"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)

        def feed(p, data):
            try:
                p.stdin.write(data)
                p.stdin.close()
            except OSError:
                pass
        threading.Thread(target=feed, args=(self._p, samples.tobytes()), daemon=True).start()

    def playing(self):
        return bool(self._p) and self._p.poll() is None

    def stop(self):
        if self._p:
            if self._p.poll() is None:
                self._p.kill()
            self._p.wait()
            self._p = None
