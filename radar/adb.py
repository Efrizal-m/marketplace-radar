"""Lapisan eksekusi ADB (tanpa root): dump UI, screencap, tap/swipe, buka deep link.

Semua perintah lewat binary `adb` resmi. Device bisa USB (serial) atau TCP (100.x.y.z:5555 lewat Tailscale).
"""
from __future__ import annotations

import logging
import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from typing import Optional, Protocol

log = logging.getLogger(__name__)


class AdbError(RuntimeError):
    pass


@dataclass
class DeviceHealth:
    battery_level: Optional[int] = None
    battery_temp_c: Optional[float] = None
    screen_on: Optional[bool] = None
    keyguard_showing: Optional[bool] = None
    focused_package: Optional[str] = None


class Device(Protocol):
    """Antarmuka yang dipakai collector. AdbDevice = HP asli, FakeDevice = untuk test."""

    def dump_ui(self) -> str: ...
    def screencap(self) -> bytes: ...
    def tap(self, x: int, y: int) -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400) -> None: ...
    def back(self) -> None: ...
    def wake(self) -> None: ...
    def open_url(self, url: str, package: str) -> None: ...
    def force_stop(self, package: str) -> None: ...
    def health(self) -> DeviceHealth: ...
    def screen_size(self) -> tuple[int, int]: ...
    def is_installed(self, package: str) -> bool: ...


class AdbDevice:
    def __init__(self, serial: Optional[str] = None, adb_path: str = "adb", timeout_s: float = 30.0):
        self.serial = serial
        self.adb_path = adb_path
        self.timeout_s = timeout_s
        self._size: Optional[tuple[int, int]] = None

    # ------------------------------------------------------------ raw
    def _cmd(self, *args: str) -> list[str]:
        base = [self.adb_path]
        if self.serial:
            base += ["-s", self.serial]
        return base + list(args)

    def _run(self, *args: str, binary: bool = False, check: bool = True, timeout: Optional[float] = None):
        cmd = self._cmd(*args)
        log.debug("adb: %s", " ".join(cmd))
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=timeout or self.timeout_s)
        except FileNotFoundError as e:
            raise AdbError(f"Binary adb tidak ditemukan: {self.adb_path}") from e
        except subprocess.TimeoutExpired as e:
            raise AdbError(f"Timeout: {' '.join(cmd)}") from e
        if check and proc.returncode != 0:
            raise AdbError(f"adb gagal ({proc.returncode}): {proc.stderr.decode(errors='replace').strip()}")
        return proc.stdout if binary else proc.stdout.decode("utf-8", errors="replace")

    def shell(self, command: str, timeout: Optional[float] = None) -> str:
        return self._run("shell", command, timeout=timeout)

    # ------------------------------------------------------------ koneksi
    def connect(self) -> None:
        """Untuk serial TCP (host:port) jalankan `adb connect`. USB tidak perlu."""
        if self.serial and ":" in self.serial:
            out = subprocess.run([self.adb_path, "connect", self.serial], capture_output=True, text=True,
                                 timeout=self.timeout_s)
            if "connected" not in (out.stdout + out.stderr):
                raise AdbError(f"Gagal connect ke {self.serial}: {out.stdout.strip()} {out.stderr.strip()}")
        state = self._run("get-state", check=False).strip()
        if state != "device":
            raise AdbError(f"Device tidak siap (state='{state or 'tidak ada'}'). Cek kabel/USB debugging/Tailscale.")

    # ------------------------------------------------------------ observasi
    def dump_ui(self) -> str:
        path = "/sdcard/radar_dump.xml"
        for attempt in range(3):
            out = self.shell(f"uiautomator dump {path}", timeout=45)
            if "dumped to" in out.lower():
                xml = self._run("exec-out", "cat", path)
                if "<hierarchy" in xml:
                    return xml
            # "could not get idle state" sering muncul saat animasi; tunggu lalu ulang
            log.info("uiautomator dump belum berhasil (%s), ulang...", out.strip()[:80])
            time.sleep(1.5 + attempt)
        return ""

    def screencap(self) -> bytes:
        return self._run("exec-out", "screencap", "-p", binary=True, timeout=45)

    def screen_size(self) -> tuple[int, int]:
        if self._size is None:
            out = self.shell("wm size")
            m = re.findall(r"(\d+)x(\d+)", out)
            if not m:
                raise AdbError(f"Tidak bisa membaca ukuran layar: {out!r}")
            w, h = m[-1]  # 'Override size' (jika ada) muncul terakhir
            self._size = (int(w), int(h))
        return self._size

    def health(self) -> DeviceHealth:
        h = DeviceHealth()
        bat = self.shell("dumpsys battery")
        m = re.search(r"level:\s*(\d+)", bat)
        h.battery_level = int(m.group(1)) if m else None
        m = re.search(r"temperature:\s*(\d+)", bat)
        h.battery_temp_c = int(m.group(1)) / 10 if m else None
        power = self.shell("dumpsys power")
        m = re.search(r"mWakefulness=(\w+)", power)
        h.screen_on = (m.group(1) == "Awake") if m else None
        win = self.shell("dumpsys window")
        flags = re.findall(r"(?:isKeyguardShowing|mKeyguardShowing|mDreamingLockscreen|mShowingLockscreen)=(true|false)",
                           win)
        h.keyguard_showing = ("true" in flags) if flags else None
        m = re.search(r"mCurrentFocus=Window\{[^ ]+ [^ ]+ ([\w.]+)(?:/|\})", win)
        h.focused_package = m.group(1) if m else None
        if h.focused_package in ("NotificationShade", "StatusBar", "Keyguard"):
            h.keyguard_showing = True if h.keyguard_showing is None else h.keyguard_showing
        return h

    def is_installed(self, package: str) -> bool:
        out = self.shell(f"pm list packages {shlex.quote(package)}")
        return f"package:{package}" in out.split()

    # ------------------------------------------------------------ aksi
    def tap(self, x: int, y: int) -> None:
        self.shell(f"input tap {int(x)} {int(y)}")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 400) -> None:
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration_ms)}")

    def back(self) -> None:
        self.shell("input keyevent KEYCODE_BACK")

    def wake(self) -> None:
        self.shell("input keyevent KEYCODE_WAKEUP")

    def open_url(self, url: str, package: str) -> None:
        """Buka link toko langsung di aplikasi resmi (VIEW intent dipaksa ke package aplikasinya)."""
        out = self.shell(
            f"am start -W -a android.intent.action.VIEW -d {shlex.quote(url)} -p {shlex.quote(package)}",
            timeout=60,
        )
        if "Error" in out:
            raise AdbError(f"Gagal membuka {url}: {out.strip()}")

    def force_stop(self, package: str) -> None:
        self.shell(f"am force-stop {shlex.quote(package)}")
