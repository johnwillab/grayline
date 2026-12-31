import threading
import time

import pytest

from ham891 import config, tiles

JPG = b"\xff\xd8\xff" + b"x" * 50


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DIR", tmp_path)
    with tiles._lock:
        tiles._todo.clear(); tiles._none.clear(); tiles._wait.clear()
    tiles.trouble = ""


def until(f, seconds=5):
    end = time.time() + seconds
    while not f():
        assert time.time() < end, "took too long"
        time.sleep(0.02)


def test_kept_for_offline(monkeypatch):
    asked = []
    monkeypatch.setattr(tiles, "_fetch", lambda k: asked.append(k) or (200, JPG))
    assert tiles.want("satellite", "13-1627-2925")["ready"] == []
    until(lambda: tiles.want("satellite", "13-1627-2925")["ready"] == ["13-1627-2925"])
    assert tiles.tile("satellite", 13, 1627, 2925) == JPG and asked == [("satellite", 13, 1627, 2925)]


def test_side_by_side_and_asking_never_waits(monkeypatch):
    go, n = threading.Event(), []
    monkeypatch.setattr(tiles, "_fetch", lambda k: n.append(k) or go.wait(5) and (200, JPG))
    L = ",".join(f"6-{i}-1" for i in range(12))
    t = time.time(); tiles.want("topo", L)
    assert time.time() - t < 0.5
    until(lambda: len(n) == 12)                     # all twelve are out before any has come back
    go.set()
    until(lambda: len(tiles.want("topo", L)["ready"]) == 12)


def test_a_stall_is_tried_again(monkeypatch):
    n = []

    def f(k):
        n.append(k)
        if len(n) == 1:
            raise TimeoutError
        return 200, JPG
    monkeypatch.setattr(tiles, "_fetch", f)
    until(lambda: tiles.want("topo", "3-1-1")["ready"])
    assert len(n) == 2


def test_offline_says_so_and_error_pages_are_not_kept(monkeypatch, tmp_path):
    def off(k):
        raise OSError("no network")
    monkeypatch.setattr(tiles, "_fetch", off)
    until(lambda: "internet" in tiles.want("topo", "3-1-1")["trouble"])
    monkeypatch.setattr(tiles, "_fetch", lambda k: (200, b"<html>sorry"))
    until(lambda: "slow" in tiles.want("topo", "4-1-1")["trouble"])
    assert not list(tmp_path.rglob("*.img"))
    monkeypatch.setattr(tiles, "_fetch", lambda k: (404, b""))
    until(lambda: tiles.want("topo", "5-1-1")["none"] == ["5-1-1"])


@pytest.mark.parametrize("a", [("../x", 1, 0, 0), ("topo", 17, 0, 0), ("topo", 2, 4, 0), ("topo", 2, 0, -1), ("topo", "../2", 0, 0)])
def test_bad_squares_refused(a):
    with pytest.raises(ValueError):
        tiles.tile(*a)
