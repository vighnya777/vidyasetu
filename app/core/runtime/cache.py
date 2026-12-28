import threading
import time

_LOCK = threading.Lock()
_STORE = {}


def cache_get(key):
    now = time.monotonic()
    with _LOCK:
        entry = _STORE.get(key)
        if not entry:
            return None
        expires_at, val = entry
        if now >= expires_at:
            _STORE.pop(key, None)
            return None
        return val


def cache_set(key, val, ttl_seconds: float = 60.0):
    expires_at = time.monotonic() + float(ttl_seconds)
    with _LOCK:
        _STORE[key] = (expires_at, val)
    return val


def cache_delete(key):
    with _LOCK:
        _STORE.pop(key, None)


def cache_invalidate_prefix(prefix: str):
    with _LOCK:
        for k in [k for k in _STORE if str(k).startswith(prefix)]:
            _STORE.pop(k, None)


def cache_clear_all():
    with _LOCK:
        _STORE.clear()
