"""Links to packet radios other than the UVL-15W. They all speak KISS, so any TNC, Dire Wolf, or radio with one built in will do.
Each has the same few methods as ble.BleLink: connect, write, close."""
import asyncio
import socket
import sys
import threading
import time

from .ble import NAME, SERVICE, BleLink, LinkError

FAMILY = SERVICE[8:]                       # every part of the "KISS over BLE" service ends this way


class KissTcp:
    """Dire Wolf, a sound modem, or a TNC on the network."""
    def __init__(self, on_bytes, on_lost=lambda: None, where="localhost:8001"):
        self.on_bytes, self.on_lost, self.where = on_bytes, on_lost, where
        self.connected, self.address, self.name, self._s, self._lock = False, "", "", None, threading.Lock()

    def connect(self, address=None):
        host, _, port = self.where.rpartition(":")
        try:
            self._s = socket.create_connection((host, int(port)), 8)
        except (OSError, ValueError) as e:
            raise LinkError(f"Nothing answered at {self.where}. Is Dire Wolf or your TNC program running, with KISS over TCP turned on?") from e
        self._s.settimeout(None)
        self.connected, self.address, self.name = True, self.where, f"TNC at {self.where}"
        threading.Thread(target=self._read, args=(self._s,), daemon=True).start()
        return {"address": self.where, "name": self.name}

    def _read(self, s):
        try:
            while d := s.recv(4096):
                self.on_bytes(d)
        except OSError:
            pass
        if self._s is s and self.connected:
            self.close()
            self.on_lost()

    def write(self, data):
        with self._lock:
            if not self.connected:
                raise LinkError("The TNC isn't connected.")
            try:
                self._s.sendall(data)
            except OSError as e:
                raise LinkError("Sending to the TNC failed.") from e

    def close(self):
        s, self._s, self.connected = self._s, None, False
        if s:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()


class KissSerial:
    """A TNC on a USB, serial or paired Bluetooth port."""
    lines = False

    def __init__(self, on_bytes, on_lost=lambda: None, port="", baud=9600):
        self.on_bytes, self.on_lost, self.port, self.baud = on_bytes, on_lost, port, baud
        self.connected, self.address, self.name, self._s, self._lock = False, "", "", None, threading.Lock()

    def connect(self, address=None):
        import serial
        s = serial.Serial()
        s.port, s.baudrate, s.timeout, s.write_timeout = self.port, self.baud, 0.3, 3
        if sys.platform != "win32":
            s.exclusive = True
        try:
            s.rts = s.dtr = self.lines                  # some cables key the radio from these lines
            s.open()
        except (OSError, ValueError) as e:
            low = str(e).lower()
            raise LinkError("This account may not use serial ports yet. In a terminal run: sudo usermod -aG dialout $USER, then sign out and back in." if "permission denied" in low
                            else f"The TNC's port couldn't be opened ({self.port or 'none chosen'}). Check the cable, or that the TNC is paired and on.") from e
        self._s, self.connected, self.address, self.name = s, True, self.port, f"TNC on {self.port.rsplit('/', 1)[-1][:40]}"
        threading.Thread(target=self._read, args=(s,), daemon=True).start()
        return {"address": self.port, "name": self.name}

    def _read(self, s):
        try:
            while self._s is s:
                d = s.read(max(1, s.in_waiting))
                if d:
                    self.on_bytes(d)
        except (OSError, TypeError, AttributeError):    # pyserial raises odd things when closed underneath a read
            pass
        if self._s is s and self.connected:
            self.close()
            self.on_lost()

    def write(self, data):
        with self._lock:
            if not self.connected:
                raise LinkError("The TNC isn't connected.")
            try:
                self._s.write(data)
            except OSError as e:
                raise LinkError("Sending to the TNC failed.") from e

    def close(self):
        s, self._s, self.connected = self._s, None, False
        if s:
            s.close()


class BleakLink:
    """Bluetooth LE through the bleak library, which is what Windows needs. Same job as BleLink on Linux."""
    def __init__(self, on_bytes, on_lost=lambda: None):
        self.on_bytes, self.on_lost = on_bytes, on_lost
        self.connected, self.address, self.name = False, "", ""
        self._loop = self._c = self._tx = None
        self._lock, self.mtu = threading.Lock(), 20

    def _do(self, job, timeout):
        if not self._loop:
            self._loop = asyncio.new_event_loop()
            threading.Thread(target=self._loop.run_forever, daemon=True).start()
        f = asyncio.run_coroutine_threadsafe(job, self._loop)
        try:
            return f.result(timeout)
        except LinkError:
            raise
        except TimeoutError as e:
            f.cancel()
            raise LinkError("Bluetooth took too long to answer.") from e
        except Exception as e:                          # bleak passes on many kinds of Windows error
            raise LinkError(f"Bluetooth: {str(e)[:120] or type(e).__name__}") from e

    def connect(self, address=None):
        try:
            import bleak
        except ImportError as e:
            raise LinkError("Bluetooth support (the bleak library) is missing.") from e
        return self._do(self._connect(bleak, address), 50)

    async def _connect(self, bleak, address):
        found = []
        async with bleak.BleakScanner(service_uuids=[SERVICE]) as sc:
            end = time.monotonic() + 12
            while time.monotonic() < end and not found:
                await asyncio.sleep(0.5)
                found = [d for d, _ in sc.discovered_devices_and_advertisement_data.values() if not address or d.address == address]
        if not found:
            raise LinkError("The radio wasn't found. Turn it on, turn on its Bluetooth, and close the phone app if it's connected.")
        d = sorted(found, key=lambda d: NAME not in (d.name or ""))[0]
        c = bleak.BleakClient(d, disconnected_callback=self._gone)
        await c.connect()
        tx = rx = None
        for s in c.services:
            for ch in s.characteristics:
                if ch.uuid.lower().endswith(FAMILY):
                    rx = ch if {"notify", "indicate"} & set(ch.properties) else rx
                    tx = ch if {"write", "write-without-response"} & set(ch.properties) else tx
        if not tx or not rx:
            await c.disconnect()
            raise LinkError("This device doesn't offer the radio's data service.")
        await c.start_notify(rx, lambda _, b: self.on_bytes(bytes(b)))
        self._c, self._tx, self.mtu = c, tx, max(20, (c.mtu_size or 23) - 3)
        self.connected, self.address, self.name = True, d.address, d.name or "Bluetooth TNC"
        return {"address": d.address, "name": self.name}

    def _gone(self, c):
        if self.connected and c is self._c:
            self.connected = False
            threading.Thread(target=self.on_lost, daemon=True).start()

    def write(self, data):
        if not self.connected:
            raise LinkError("The radio isn't connected.")
        answer = "write-without-response" not in self._tx.properties
        with self._lock:
            for i in range(0, len(data), self.mtu):
                self._do(self._c.write_gatt_char(self._tx, data[i:i + self.mtu], response=answer), 8)

    def close(self):
        c, self._c, self.connected = self._c, None, False
        if c:
            try:
                self._do(c.disconnect(), 8)
            except LinkError:
                pass

    def classic(self):
        return ""                                       # Windows doesn't say; the address can be typed in Settings


def make(kind, on_bytes, on_lost, s):
    if kind == "kiss_tcp":
        return KissTcp(on_bytes, on_lost, s["kiss_host"])
    if kind == "kiss_serial":
        return KissSerial(on_bytes, on_lost, s["kiss_port"], int(s["kiss_baud"]))
    return (BleakLink if sys.platform == "win32" else BleLink)(on_bytes, on_lost)
