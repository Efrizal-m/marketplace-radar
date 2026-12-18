"""Lapisan eksekusi ADB (tanpa root): dump UI, screencap, tap/swipe, buka deep link.

Semua perintah lewat binary `adb` resmi. Device bisa USB (serial) atau TCP (100.x.y.z:5555 lewat Tailscale).

Pembacaan layar (dump UI) punya dua cara, dipilih lewat `[device] ui_backend`:
- `uiautomator dump` bawaan Android: tidak butuh apa-apa, tetapi menolak membaca layar yang tidak pernah diam
  ("could not get idle state"), mis. halaman toko yang memutar video Live atau hitung mundur flash sale.
- paket Python `uiautomator2`: menjalankan server kecil di HP (`u2.apk` di /data/local/tmp, lewat app_process,
  tidak dipasang sebagai aplikasi) selama sesi. Pustaka AndroidX di dalamnya hanya mencatat peringatan bila
  layar tidak diam lalu tetap membaca. Server dimatikan lagi lewat `close()`.
"""
from __future__ import annotations

import logging
import os
import random
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Optional, Protocol

log = logging.getLogger(__name__)

UI_BACKENDS = ("auto", "uiautomator2", "cli")
# Lokasi bawaan uiautomator2 (/data/local/tmp/u2.apk, izin 777) dikenal luas dan bisa dicek aplikasi yang mencari
# jejak otomasi. Folder 0700 milik user shell tidak bisa dibuka aplikasi, jadi isinya tidak bisa dicek.
U2_DEVICE_DIR = "/data/local/tmp/.radar"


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
    def drag(self, x1: int, y1: int, x2: int, y2: int, hold_ms: int = 400) -> None: ...
    def back(self) -> None: ...
    def wake(self) -> None: ...
    def open_url(self, url: str, package: str) -> None: ...
    def force_stop(self, package: str) -> None: ...
    def health(self) -> DeviceHealth: ...
    def screen_size(self) -> tuple[int, int]: ...
    def is_installed(self, package: str) -> bool: ...


class AdbDevice:
    def __init__(self, serial: Optional[str] = None, adb_path: str = "adb", timeout_s: float = 30.0,
                 ui_backend: str = "cli", idle_timeout_ms: int = 1500):
        """ui_backend: "cli" = `uiautomator dump`; "uiautomator2" = wajib server uiautomator2;
        "auto" = uiautomator2 bila paketnya terpasang dan servernya bisa jalan, selain itu `uiautomator dump`.
        idle_timeout_ms: batas tunggu layar diam sebelum tiap baca lewat uiautomator2."""
        if ui_backend not in UI_BACKENDS:
            raise ValueError(f"ui_backend harus salah satu dari {', '.join(UI_BACKENDS)}, bukan {ui_backend!r}")
        self.serial = serial
        self.adb_path = adb_path
        self.timeout_s = timeout_s
        self.ui_backend = ui_backend
        self.idle_timeout_ms = idle_timeout_ms
        self._size: Optional[tuple[int, int]] = None
        self._u2: Any = None                       # uiautomator2.Device selama servernya jalan
        self._u2_off = ui_backend == "cli"         # True = baca layar dengan `uiautomator dump`
        self._no_motionevent = False               # True = Android < 11: drag() memakai swipe biasa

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
        d = self._u2_device()
        if d is not None:
            return self._u2_dump(d)
        return self._cli_dump()

    def _cli_dump(self) -> str:
        path = "/sdcard/radar_dump.xml"
        for attempt in range(3):
            # 2>&1: pesan galat uiautomator ditulis ke stderr; tanpa ini alasannya tidak terlihat di log
            out = self.shell(f"uiautomator dump {path} 2>&1", timeout=45)
            if "dumped to" in out.lower():
                xml = self._run("exec-out", "cat", path)
                if "<hierarchy" in xml:
                    return xml
            # "could not get idle state" = layar tidak pernah diam 1 detik (video, hitung mundur, animasi);
            # "null root node" = layar mati atau sedang transisi. Tunggu lalu ulang.
            log.info("uiautomator dump belum berhasil (%s), ulang...", out.strip()[:80])
            time.sleep(1.5 + attempt)
        return ""

    # ------------------------------------------------------------ uiautomator2
    def _u2_device(self) -> Any:
        """Server uiautomator2 di HP, dinyalakan sekali lalu dipakai sampai close().
        None = baca layar dengan `uiautomator dump`."""
        if self._u2 is not None or self._u2_off:
            return self._u2
        try:
            import uiautomator2
        except ImportError as e:
            if self.ui_backend == "uiautomator2":
                raise AdbError('ui_backend = "uiautomator2", tetapi paket uiautomator2 belum terpasang '
                               "(pip install -r requirements.txt)") from e
            log.info("Paket uiautomator2 tidak terpasang; layar dibaca dengan 'uiautomator dump'.")
            self._u2_off = True
            return None
        exe = shutil.which(self.adb_path)
        if exe:  # adbutils (dipakai uiautomator2) memakai binary adb yang sama dengan radar
            os.environ.setdefault("ADBUTILS_ADB_PATH", exe)
        os.environ.setdefault("U2_APK_PATH", f"{U2_DEVICE_DIR}/u2.apk")
        # Server mendengarkan di semua antarmuka tanpa autentikasi (tidak ada opsi bind ke localhost): hidupkan
        # hanya selama sesi, di port acak, bukan 9008 yang dikenal luas. Rentangnya di bawah port efemeral Android
        # (32768–60999): port yang sedang dipakai koneksi keluar aplikasi lain membuat server gagal
        # ("bind failed: EADDRINUSE", pernah terjadi di HP uji). Gagal sekali: coba sekali lagi di port lain.
        rng = random.SystemRandom()
        for attempt in (1, 2):
            try:
                # Sisa server dari sesi yang terputus memegang UiAutomation ("already registered"): hentikan dulu.
                # Pola '[c]om...' agar pkill -f tidak ikut mencocokkan (dan membunuh) perintah shell ini sendiri.
                self.shell(f"mkdir -p {U2_DEVICE_DIR} && chmod 700 {U2_DEVICE_DIR}; "
                           "pkill -f '[c]om.github.uiautomator2.Console'; true")
                d = uiautomator2.connect(self.serial, port=rng.randint(20000, 32000), timeout=self.timeout_s)
                d.start_uiautomator()
                break
            except Exception as e:  # paket pihak ketiga: jenis galatnya beragam
                if attempt == 1:
                    log.info("Server uiautomator2 gagal dijalankan (%s); dicoba sekali lagi di port lain.", e)
                    continue
                if self.ui_backend == "uiautomator2":
                    raise AdbError(f"Server uiautomator2 gagal dijalankan di HP: {e}") from e
                log.warning("Server uiautomator2 gagal dijalankan (%s); layar dibaca dengan 'uiautomator dump'.", e)
                self._u2_off = True
                return None
        self._u2_limit_idle_wait(d)
        self._u2 = d
        log.info("Layar dibaca lewat uiautomator2; servernya jalan di HP sampai sesi selesai.")
        return d

    def _u2_limit_idle_wait(self, d: Any) -> None:
        """AndroidX menunggu layar diam sampai 10 detik sebelum tiap baca. Di halaman yang tidak pernah diam
        (video Live, hitung mundur) setiap baca jadi makan 10 detik penuh; batasi tunggunya."""
        try:
            conf = d.jsonrpc.getConfigurator()
            keys = [k for k in conf if "waitforidle" in k.lower()]
            if keys:
                for k in keys:
                    conf[k] = int(self.idle_timeout_ms)
                d.jsonrpc.setConfigurator(conf)
        except Exception as e:  # versi server lama tanpa RPC ini: tetap jalan, hanya lebih lambat
            log.info("waitForIdleTimeout uiautomator2 tidak bisa diatur (%s); tiap baca bisa sampai 10 detik.", e)

    def _u2_dump(self, d: Any) -> str:
        try:
            # Hanya jendela aktif, sama seperti `uiautomator dump`: parser & pengaman dibuat untuk bentuk itu.
            return d.dump_hierarchy(compressed=False, root_in_active=True)
        except Exception as e:
            log.warning("Baca layar lewat uiautomator2 gagal: %s", e)
            return ""

    def close(self) -> None:
        """Matikan server uiautomator2 di HP bila tadi dinyalakan. Aman dipanggil berkali-kali."""
        d, self._u2 = self._u2, None
        if d is None:
            return
        try:
            d.stop_uiautomator()
        except Exception as e:
            log.warning("Server uiautomator2 di HP gagal dimatikan: %s", e)
        try:
            # server selalu membuat folder kosong /data/local/tmp/u2 (izin 777, mudah dicek aplikasi lain):
            # hapus lagi; rmdir hanya menghapus folder yang kosong
            self.shell("rmdir /data/local/tmp/u2 2>/dev/null; true")
        except AdbError as e:
            log.debug("Folder /data/local/tmp/u2 tidak bisa dihapus: %s", e)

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

    # Gerakan pertama sejauh ini melewati "touch slop" (8 dp): daftar mulai bergeser dari titik gerakan
    # pertama, jadi jarak ini tidak ikut menggulir. Titik sentuh awal drag() = y1 + DRAG_KICK_PX.
    DRAG_KICK_PX = 48

    def drag(self, x1: int, y1: int, x2: int, y2: int, hold_ms: int = 400) -> None:
        """Seret lalu diam sebentar sebelum melepas jari: daftar bergeser tepat (y1 - y2) px tanpa meluncur.

        `input swipe` melepas jari selagi bergerak sehingga daftar meluncur (fling) ~20% lebih jauh dari
        usapannya dan sulit diperkirakan; kartu berikutnya bisa terpotong di atas. Di HP uji (Android 15,
        Shopee) seretan ini bergeser tepat 250 px untuk 250 px dan 152 px untuk 152 px. Jeda antar perintah
        ~0,12 detik, jauh di bawah batas tekan-lama (0,4 detik). Butuh `input motionevent` (Android 11+);
        bila tidak ada, jatuh ke swipe biasa."""
        x1, y1, x2, y2 = (int(v) for v in (x1, y1, x2, y2))
        if self._no_motionevent:
            self.swipe(x1, y1, x2, y2, 600)
            return
        kick = self.DRAG_KICK_PX if y1 >= y2 else -self.DRAG_KICK_PX
        steps = [f"input motionevent DOWN {x1} {y1 + kick}", f"input motionevent MOVE {x1} {y1}"]
        for i in (1, 2, 3):
            steps.append(f"input motionevent MOVE {x1 + (x2 - x1) * i // 3} {y1 + (y2 - y1) * i // 3}")
        steps += [f"sleep {max(0, int(hold_ms)) / 1000:.2f}", f"input motionevent UP {x2} {y2}"]
        out = self._run("shell", "; ".join(steps), check=False)
        if re.search(r"(?i)unknown command|usage:", out):     # Android < 11: subperintah motionevent belum ada
            self._no_motionevent = True
            log.warning("input motionevent tidak tersedia (%s); drag memakai swipe biasa", out.strip()[:120])
            self.swipe(x1, y1, x2, y2, 600)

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
