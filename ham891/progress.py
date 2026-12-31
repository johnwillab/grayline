"""What the app is doing right now, in plain words, for the progress strip."""
import threading
import time


class Tasks:
    def __init__(self):
        self._t, self._lock = {}, threading.Lock()

    def set(self, key, title, text, done=None, left=None):
        """done: 0 to 1, or None when unknown. left: seconds to go, or None."""
        with self._lock:
            t = self._t.get(key)
            if not t or t["over"]:
                t = self._t[key] = {"key": key, "since": time.time(), "over": 0, "ok": True}
            t.update(title=title, text=text, done=None if done is None else round(max(0.0, min(1.0, done)), 4),
                     left=None if left is None else max(0, round(left, 1)))

    def end(self, key, text="", ok=True):
        """With text, the result stays up for a few seconds."""
        with self._lock:
            if not text:
                self._t.pop(key, None)
            elif key in self._t:
                self._t[key].update(text=text, done=1.0 if ok else None, left=None, over=time.time(), ok=ok)

    def list(self):
        now = time.time()
        with self._lock:
            for k in [k for k, t in self._t.items() if t["over"] and now - t["over"] > 12]:
                del self._t[k]
            return [dict(t, age=round(now - t["since"])) for t in self._t.values()]
