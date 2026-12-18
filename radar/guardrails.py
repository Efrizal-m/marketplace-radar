"""Pengaman sejak hari pertama (sesuai laporan): jeda acak, variasi koordinat, kuota harian,
auto-stop saat CAPTCHA / logout / peringatan akun / layar hitam (FLAG_SECURE), dan notifikasi.

Prinsip: sistem TIDAK mencoba melewati CAPTCHA atau blokir. Begitu terdeteksi, run berhenti,
event dicatat, notifikasi dikirim, dan run berikutnya ditahan selama masa cooldown.
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

from .uixml import Bounds, UiNode, all_labels, packages

log = logging.getLogger(__name__)


class ScreenState(str, Enum):
    OK = "ok"
    CAPTCHA = "captcha"
    LOGIN_WALL = "login_wall"
    ACCOUNT_WARNING = "account_warning"
    BLANK = "blank"                 # dump kosong / layar hitam / FLAG_SECURE
    FOREIGN_APP = "foreign_app"     # yang tampil bukan aplikasi marketplace
    NETWORK_ERROR = "network_error"
    NOT_FOUND = "not_found"         # toko tidak ada / dihapus


HARD_STOP = {ScreenState.CAPTCHA, ScreenState.LOGIN_WALL, ScreenState.ACCOUNT_WARNING, ScreenState.BLANK}
SOFT_SKIP = {ScreenState.NETWORK_ERROR, ScreenState.NOT_FOUND, ScreenState.FOREIGN_APP}


DEFAULT_PATTERNS = {
    ScreenState.CAPTCHA: [
        r"captcha", r"verifikasi keamanan", r"security (check|verification)", r"geser .*(puzzle|kepingan|slider)",
        r"slide to (verify|complete)", r"saya bukan robot", r"i'?m not a robot", r"verifikasi bahwa (anda|kamu)",
        r"selesaikan verifikasi", r"drag the slider",
    ],
    ScreenState.ACCOUNT_WARNING: [
        r"akun (anda|kamu) (telah )?(dibatasi|diblokir|ditangguhkan|dinonaktifkan)", r"aktivitas (tidak biasa|mencurigakan)",
        r"unusual activity", r"account (has been )?(restricted|suspended|banned)", r"terlalu banyak permintaan",
        r"too many requests",
    ],
    ScreenState.NETWORK_ERROR: [
        r"tidak ada koneksi", r"periksa koneksi", r"koneksi (internet )?terputus", r"no internet", r"gagal memuat",
    ],
    ScreenState.NOT_FOUND: [
        r"toko tidak ditemukan", r"halaman tidak ditemukan", r"toko (sedang )?(tutup|libur)", r"shop not found",
        r"page not found",
    ],
}
LOGIN_FIELD_PATTERNS = [r"kata sandi", r"password", r"nomor (hp|handphone|telepon)", r"no\. handphone", r"email/"]
LOGIN_ACTION_PATTERNS = [r"^masuk$", r"^log ?in$", r"^masuk sekarang$", r"^daftar$", r"masuk dengan"]


@dataclass
class Detector:
    package: str
    extra_patterns: dict[ScreenState, list[str]] = field(default_factory=dict)
    allowed_packages: tuple[str, ...] = ()

    def __post_init__(self):
        self._pats: dict[ScreenState, list[re.Pattern]] = {}
        for state, pats in DEFAULT_PATTERNS.items():
            self._pats[state] = [re.compile(p, re.I) for p in pats + self.extra_patterns.get(state, [])]
        self._login_fields = [re.compile(p, re.I) for p in LOGIN_FIELD_PATTERNS]
        self._login_actions = [re.compile(p, re.I) for p in LOGIN_ACTION_PATTERNS]

    def classify(self, root: Optional[UiNode], product_cards_found: int = 0) -> tuple[ScreenState, str]:
        if root is None:
            return ScreenState.BLANK, "uiautomator tidak menghasilkan hierarki (layar aman/FLAG_SECURE atau hang)"
        labels = all_labels(root)
        all_pkgs = packages(root)
        if all_pkgs == {"com.android.systemui"}:
            return ScreenState.FOREIGN_APP, "yang tampil layar kunci/notifikasi (systemui)"
        pkgs = all_pkgs - {"com.android.systemui"}
        if not labels:
            return ScreenState.BLANK, "tidak ada teks di layar (layar hitam / FLAG_SECURE?)"
        allowed = {self.package, *self.allowed_packages}
        if pkgs and not (pkgs & allowed):
            return ScreenState.FOREIGN_APP, f"aplikasi aktif: {', '.join(sorted(pkgs))}"
        joined = "\n".join(labels)
        for state in (ScreenState.CAPTCHA, ScreenState.ACCOUNT_WARNING):
            for rx in self._pats[state]:
                if rx.search(joined):
                    return state, f"teks cocok '{rx.pattern}'"
        # Login wall: ada field kredensial + tombol masuk, dan tidak ada kartu produk
        if product_cards_found == 0:
            has_field = any(rx.search(joined) for rx in self._login_fields)
            has_action = any(rx.search(lab) for lab in labels for rx in self._login_actions)
            if has_field and has_action:
                return ScreenState.LOGIN_WALL, "halaman login muncul"
        for state in (ScreenState.NOT_FOUND, ScreenState.NETWORK_ERROR):
            for rx in self._pats[state]:
                if rx.search(joined):
                    return state, f"teks cocok '{rx.pattern}'"
        return ScreenState.OK, ""


def png_looks_blank(png: bytes, threshold: float = 4.0) -> Optional[bool]:
    """True jika screenshot nyaris seragam (layar hitam/FLAG_SECURE). None jika Pillow tidak ada."""
    if not png:
        return True
    try:
        from io import BytesIO

        from PIL import Image, ImageStat
    except ImportError:
        return None
    try:
        img = Image.open(BytesIO(png)).convert("L")
    except Exception:
        return True
    img.thumbnail((90, 160))
    stddev = ImageStat.Stat(img).stddev[0]
    return stddev < threshold


@dataclass
class PacingConfig:
    min_delay_s: float = 2.5
    max_delay_s: float = 7.0
    long_pause_every: int = 8          # tiap ~N aksi, istirahat panjang
    long_pause_min_s: float = 15.0
    long_pause_max_s: float = 40.0
    store_pause_min_s: float = 20.0    # jeda antar toko
    store_pause_max_s: float = 60.0
    tap_jitter_px: int = 12
    swipe_duration_ms: tuple[int, int] = (350, 750)
    # Tunggu halaman termuat setelah buka link / tap navigasi (HP murah: 10–16 detik untuk halaman toko).
    # Layar dibaca ulang tiap load_poll_s sampai tombol/kartu yang dicari muncul; 0 = tidak menunggu.
    load_timeout_s: float = 30.0
    load_poll_s: float = 2.0


class Pacer:
    """Jeda acak + variasi koordinat. `sleep` bisa diganti (test memakai no-op)."""

    def __init__(self, cfg: PacingConfig, rng: Optional[random.Random] = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self.rng = rng or random.Random()
        self.sleep = sleep
        self.actions = 0

    def wait(self) -> float:
        self.actions += 1
        d = self.rng.uniform(self.cfg.min_delay_s, self.cfg.max_delay_s)
        if self.cfg.long_pause_every and self.actions % self.cfg.long_pause_every == 0:
            d += self.rng.uniform(self.cfg.long_pause_min_s, self.cfg.long_pause_max_s)
        self.sleep(d)
        return d

    def between_stores(self) -> float:
        d = self.rng.uniform(self.cfg.store_pause_min_s, self.cfg.store_pause_max_s)
        self.sleep(d)
        return d

    def jitter_point(self, b: Bounds) -> tuple[int, int]:
        cx, cy = b.center
        jx = min(self.cfg.tap_jitter_px, max(0, b.width // 4))
        jy = min(self.cfg.tap_jitter_px, max(0, b.height // 4))
        return cx + self.rng.randint(-jx, jx), cy + self.rng.randint(-jy, jy)

    def scroll_gesture(self, width: int, height: int) -> tuple[int, int, int, int, int]:
        """Geser ke atas ~55-70% tinggi layar, dengan posisi & durasi bervariasi."""
        x = int(width * self.rng.uniform(0.35, 0.65))
        y1 = int(height * self.rng.uniform(0.74, 0.82))
        y2 = int(height * self.rng.uniform(0.18, 0.26))
        x2 = x + self.rng.randint(-25, 25)
        dur = self.rng.randint(*self.cfg.swipe_duration_ms)
        return x, y1, x2, y2, dur

    def drag_gesture(self, area: Bounds, distance: int, kick: int = 48) -> tuple[int, int, int, int, int]:
        """Seretan (x1, y1, x2, y2, tahan_ms) yang menggeser isi `area` ke atas sejauh `distance` px, atau
        sejauh yang muat di dalam area. Titik sentuh awal (y1 + kick) tetap di dalam area, tidak pernah di
        bilah tombol Beli/Keranjang di bawah daftar; x di sisi kanan-tengah, jauh dari tepi layar (gestur
        kembali) dan dari foto/video yang biasanya di kiri."""
        x = int(area.left + area.width * self.rng.uniform(0.55, 0.85))
        y1 = area.bottom - kick - self.rng.randint(24, 60)
        y2 = max(area.top + 16, y1 - max(0, int(distance)))
        return x, y1, x + self.rng.randint(-8, 8), y2, self.rng.randint(300, 500)


class Notifier:
    """Kirim peringatan ke Telegram bila token & chat id ada di environment; selain itu hanya log."""

    def __init__(self, token_env: str = "RADAR_TG_TOKEN", chat_env: str = "RADAR_TG_CHAT"):
        self.token = os.environ.get(token_env, "")
        self.chat = os.environ.get(chat_env, "")
        self.sent: list[str] = []

    def send(self, message: str) -> None:
        self.sent.append(message)
        log.warning("NOTIFIKASI: %s", message)
        if not (self.token and self.chat):
            return
        data = urllib.parse.urlencode({"chat_id": self.chat, "text": message[:3500]}).encode()
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=15) as r:
                json.load(r)
        except Exception as e:  # notifikasi tidak boleh menggagalkan run
            log.error("Gagal kirim Telegram: %s", e)
