"""Satellite photos and topo maps from the USGS National Map: free, public domain, no key, United States only.
Each square that has been looked at stays on this laptop, so it also shows without internet.

The USGS can take many seconds to find a square nobody has asked for lately, so squares are fetched side by side
in the background. The page asks what is ready and never waits on a download."""
import http.client
import os
import threading
import time

from . import config

LAYERS = {"satellite": "USGSImageryOnly", "topo": "USGSTopo"}
HOST, PATH = "basemap.nationalmap.gov", "/arcgis/rest/services/{}/MapServer/tile/{}/{}/{}"
MAX_Z, WORKERS, TIMEOUT = 16, 12, 9
_lock = threading.Condition()
_todo, _busy, _none, _wait = [], set(), set(), {}     # to fetch in order, being fetched, no such picture, {square: (tries, not before)}
_mine, _started, trouble = threading.local(), [], ""


def _key(layer, z, x, y):
    z, x, y = int(z), int(x), int(y)
    if layer not in LAYERS or not 0 <= z <= MAX_Z or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise ValueError("There is no such map square.")
    return layer, z, x, y


def _file(k):
    return config.DIR / "maps" / k[0] / str(k[1]) / str(k[2]) / f"{k[3]}.img"


def tile(layer, z, x, y):
    """A square that is already here."""
    f = _file(_key(layer, z, x, y))
    if not f.exists():
        raise ValueError("That map square isn't here yet.")
    return f.read_bytes()


def want(layer, squares):
    """What the map needs now, most important first. Replaces the last list, so squares scrolled past are dropped."""
    keys = [_key(layer, *s.split("-")) for s in squares.split(",")[:200] if s]
    ready, name = [], lambda k: "-".join(map(str, k[1:]))
    with _lock:
        _todo.clear()
        for k in keys:
            if k in _none:
                continue
            if _file(k).exists():
                ready.append(name(k))
            elif k not in _busy:
                _todo.append(k)
        while _todo and len(_started) < WORKERS:
            t = threading.Thread(target=_work, daemon=True)
            _started.append(t)
            t.start()
        _lock.notify_all()
        return {"ready": ready, "none": [name(k) for k in keys if k in _none], "trouble": trouble}


def _next():
    now = time.monotonic()
    for k in _todo:
        if _wait.get(k, (0, 0))[1] <= now:
            _todo.remove(k)
            return k


def _work():
    global trouble
    while True:
        with _lock:
            while not (k := _next()):
                _lock.wait(0.5 if _todo else None)
            _busy.add(k)
        problem = ""
        try:
            status, b = _fetch(k)
            if status == 404:
                _none.add(k)
            elif status == 200 and (b[:3] == b"\xff\xd8\xff" or b[:4] == b"\x89PNG"):
                _keep(k, b)
            else:
                problem = "The map service is slow to answer. Still trying."
        except TimeoutError:
            problem = "The map service is slow to answer. Still trying."
        except (OSError, http.client.HTTPException):
            problem = "The map pictures need internet."
        with _lock:
            _busy.discard(k)
            if problem:             # again soon, then less and less often
                n = _wait.get(k, (0, 0))[0] + 1
                _wait[k] = (n, time.monotonic() + min(20, 0.5 * 2 ** n))
                if n > 1:
                    trouble = problem
            else:
                _wait.pop(k, None)
                trouble = ""


def _keep(k, b):
    f = _file(k)
    f.parent.mkdir(parents=True, exist_ok=True)
    t = f.with_suffix(f".{threading.get_ident()}")      # whole or not at all
    t.write_bytes(b)
    os.replace(t, f)


def _fetch(k):
    """(status, body), over a connection that stays open between squares."""
    layer, z, x, y = k
    for again in (False, True):
        c, used = getattr(_mine, "c", None), True
        if c is None:
            c, used = http.client.HTTPSConnection(HOST, timeout=TIMEOUT), False
        _mine.c = None
        try:
            c.request("GET", PATH.format(LAYERS[layer], z, y, x), headers={"User-Agent": "ham891"})
            r = c.getresponse()
            b = r.read(3_000_000)
        except TimeoutError:
            c.close()
            raise
        except (OSError, http.client.HTTPException):
            c.close()
            if used and not again:      # it had gone stale while idle
                continue
            raise
        if r.isclosed():
            _mine.c = c
        else:
            c.close()
        return r.status, b
