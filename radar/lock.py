"""Kunci satu-HP-satu-pekerjaan: dua model tidak boleh menyetir HP yang sama bersamaan (timer bisa bertabrakan)."""
from __future__ import annotations

import contextlib
import os
from typing import Iterator


class DeviceBusy(RuntimeError):
    pass


@contextlib.contextmanager
def device_lock(path: str) -> Iterator[None]:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    f = open(path, "a+")
    try:
        try:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:          # Windows: tanpa kunci (jalankan satu per satu secara manual)
            pass
        except OSError as e:
            f.seek(0)
            raise DeviceBusy(f"HP sedang dipakai pekerjaan lain ({f.read().strip() or path})") from e
        f.seek(0)
        f.truncate()
        f.write(f"pid {os.getpid()}")
        f.flush()
        yield
    finally:
        f.close()


def lock_path(cfg, serial: str = "") -> str:
    name = "".join(ch if ch.isalnum() else "_" for ch in (serial or cfg.device.serial or "default"))
    return os.path.join(os.path.dirname(os.path.abspath(cfg.storage.raw_dir)) or ".", f"device_{name}.lock")
