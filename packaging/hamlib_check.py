"""Shows exactly how this computer's Hamlib starts and answers, using its own pretend radio. For finding problems on other systems."""
import os
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ham891 import tools                                                    # noqa: E402
from ham891.rigs import free_port                                           # noqa: E402

EXE = tools.path("rigctld")
print(EXE, subprocess.run([EXE, "--version"], capture_output=True, text=True, timeout=20).stdout.strip())
for args in (["-m", "1"], ["-m", "1", "-P", "RIG"], ["-m", "3073", "-r", "COM99" if tools.WINDOWS else "/dev/ttyUSB99"]):
    port, t = free_port(), time.monotonic()
    log = tempfile.TemporaryFile()              # not a pipe: a full one would stop Hamlib
    p = subprocess.Popen([EXE, "-t", str(port), "-vvvv", "-T", "127.0.0.1", *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log)
    s, said = None, []
    while not s and time.monotonic() - t < 6 and p.poll() is None:
        try:
            s = socket.create_connection(("127.0.0.1", port), 1)
        except OSError:
            time.sleep(0.1)
    said.append(f"connected={bool(s)} after {time.monotonic() - t:.1f}s exit={p.poll()}")
    for c in (b"+\\get_freq\n", b"f\n", b"+\\dump_caps\n") if s else ():
        s.settimeout(4)
        t = time.monotonic()
        try:
            s.sendall(c)
            said.append(f"{c!r} -> {s.recv(4096)[:90]!r} in {time.monotonic() - t:.1f}s")
        except OSError as e:
            said.append(f"{c!r} -> {e!r}")
            break
    if s:
        s.close()
    p.kill()
    p.wait()
    log.seek(0)
    err = log.read().decode("utf-8", "replace").splitlines()
    print("\n==", args, *said, *["   " + x[:160] for x in err[-14:]], sep="\n")
