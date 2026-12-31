"""Live control of the UVL-15W over classic Bluetooth, using Icom-style CI-V commands. Nothing here writes the radio's memory
or keys its transmitter: it only asks and sets what the radio is tuned to.

FE FE A4 E0 command FD goes out, FE FE E0 A4 answer FD comes back; FB means done and FA means refused.
Reading the frequency was proven on firmware 3.12.02. The commands themselves were first noted by the uvl15w-sat project."""
import socket
import threading
import time

NAME, CHANNELS = "ET25SE", (2, 1, 3)
OK, NO = 0xFB, 0xFA


class CivError(Exception):
    """Shown to the user."""


def bcd(hz):
    s = f"{int(hz):010d}"
    return bytes(int(s[i:i + 2], 16) for i in (8, 6, 4, 2, 0))


def unbcd(b):
    try:
        return int(bytes(b)[::-1].hex())
    except ValueError:
        raise CivError("The radio's answer was garbled.")


class CivLink:
    def __init__(self):
        self.connected, self._s, self._lock = False, None, threading.Lock()

    def connect(self, address):
        last = None
        for ch in CHANNELS:
            s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            s.settimeout(10)
            try:
                s.connect((address, ch))
                self._s, self.connected = s, True
                return
            except OSError as e:
                last = e
                s.close()
        raise CivError(f"The radio's control link wouldn't open ({last.strerror or 'no answer'}).")

    def close(self):
        self.connected = False
        if self._s:
            self._s.close()
        self._s = None

    def ask(self, body, timeout=1.2):
        with self._lock:
            if not self.connected:
                raise CivError("Live control isn't connected.")
            try:
                self._s.setblocking(False)              # drop anything left over from before
                try:
                    while self._s.recv(1024):
                        pass
                except OSError:
                    pass
                self._s.settimeout(timeout)
                self._s.sendall(b"\xFE\xFE\xA4\xE0" + bytes(body) + b"\xFD")
                buf, end = b"", time.time() + timeout
                while time.time() < end:
                    d = self._s.recv(512)
                    if not d:
                        raise OSError("closed")
                    buf += d
                    i = buf.find(b"\xFE\xFE\xE0\xA4")
                    j = buf.find(b"\xFD", i + 4) if i >= 0 else -1
                    if j > 0:
                        return buf[i + 4:j]
            except TimeoutError:
                pass
            except (OSError, AttributeError):
                self.close()
                raise CivError("The radio's control link dropped.")
        raise CivError("The radio didn't answer.")


class Control:
    """What the app does with that link. Every change is read back, so it never reports a change that didn't happen."""

    def __init__(self, link, pause=.12):
        self.link, self.pause, self.side, self.base = link, pause, "", 0

    def freqs(self):
        out = []
        for which in (0, 1):
            r = self.link.ask([0x25, which])
            out.append(unbcd(r[2:7]) if len(r) >= 7 and r[0] == 0x25 else 0)
        return out

    def _do(self, body):
        r = self.link.ask(body)
        time.sleep(self.pause)
        return r[:1] == bytes([OK])

    def pick(self, side):
        if side not in ("A", "B"):
            raise CivError("Choose side A or B.")
        n = "AB".index(side)
        if not self._do([0x07, n]) and not self._do([0x07, 0xD0 + n]):
            raise CivError("The radio wouldn't change sides. Press its A/B key instead.")
        self.side = side

    def tune(self, hz):
        """Tunes the active side straight to a frequency. No offset or tone, so it's for simplex and listening."""
        self._do([0x25, 0, *bcd(hz)])
        if self.freqs()[0] != hz:
            raise CivError("The radio didn't change frequency. Put that side in frequency (VFO) mode with its V/M key and try again.")

    def memory(self, n, hz, neighbours=()):
        """Brings up a stored channel on the active side. True only if the radio is then on that channel's frequency."""
        for base in dict.fromkeys((self.base, 0, 1)):
            k = n + base
            if self._do([0x08, int(f"{k // 100:02d}", 16), int(f"{k % 100:02d}", 16)]) and self.freqs()[0] == hz:
                self.base = base
                return True
        return False
