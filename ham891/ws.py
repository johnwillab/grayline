"""A tiny WebSocket reader for Pat's live progress feed. Localhost only."""
import base64
import json
import os
import socket
import struct


def _frame(op, data=b""):
    mask = os.urandom(4)
    n = len(data)
    head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + struct.pack(">H", n))
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def listen(port, on_message, alive):
    """Blocks, calling on_message(dict) and sending back any dict it returns, until `alive()` is false or the connection ends."""
    s = socket.create_connection(("127.0.0.1", port), 5)
    try:
        s.sendall((f"GET /ws HTTP/1.1\r\nHost: localhost:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        f = s.makefile("rb")
        if b" 101 " not in f.readline():
            return
        while f.readline().strip():
            pass
        s.settimeout(None)
        text = b""
        while alive():
            h = f.read(2)
            if len(h) < 2:
                return
            n = h[1] & 127
            if n == 126:
                n = struct.unpack(">H", f.read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", f.read(8))[0]
            if n > 8_000_000:
                return
            data, op = f.read(n), h[0] & 15
            if op == 8:
                return
            if op == 9:
                s.sendall(_frame(10, data))
                continue
            text += data
            if not h[0] & 0x80:
                continue
            try:
                m = json.loads(text)
            except ValueError:
                m = {}
            text = b""
            if "Ping" in m:
                s.sendall(_frame(1, b'{"Pong":true}'))
            elif isinstance(m, dict):
                back = on_message(m)
                if back:
                    s.sendall(_frame(1, json.dumps(back).encode()))
    finally:
        s.close()
