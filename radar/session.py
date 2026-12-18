"""Kerangka sesi ADB yang dipakai SEMUA model analytics (radar produk baru, ulasan, share of shelf, MAP,
stok, promo). Satu tempat untuk:

- preflight: masa jeda setelah CAPTCHA/peringatan, kuota halaman harian (dibagi semua model karena 1 HP),
  batas halaman harian per model, baterai/suhu/kunci layar, aplikasi terpasang;
- observe: dump UI + simpan XML/screenshot mentah + deteksi CAPTCHA/login/layar hitam -> auto-stop;
- aksi aman: tap berdasarkan teks (dengan variasi koordinat), scroll, back. Tombol yang mengubah akun
  atau memulai transaksi (Beli, Keranjang, Bayar, Klaim voucher, Ikuti, Chat) TIDAK PERNAH di-tap;
- loop target dengan penanganan galat yang sama (hard stop = berhenti total + notifikasi).
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from .adb import AdbError, Device
from .cards import CardExtractor, ProductCard
from .config import Config
from .guardrails import HARD_STOP, Detector, Notifier, Pacer, ScreenState, png_looks_blank
from .marketplaces import MarketplacePlugin, NavigationError, NavStep
from .ocr import OcrEngine, OcrError, TesseractOcr, apply_ocr, default_breaker
from .storage import Storage, utcnow
from .uixml import Bounds, UiDumpError, UiNode, find_by_text, parse_dump, to_xml

log = logging.getLogger(__name__)

# Tombol yang tidak boleh disentuh otomatis apa pun alasannya (transaksi / perubahan akun / kontak penjual).
FORBIDDEN_TAP_PATTERNS = (
    r"beli sekarang", r"^beli( langsung)?$", r"^beli dengan", r"keranjang", r"tambah ke (bag|tas)", r"checkout",
    r"^bayar", r"buat pesanan",
    r"^klaim", r"^pakai$", r"^gunakan$", r"simpan voucher", r"^ikuti$", r"^follow$", r"^chat", r"^kirim",
    r"^daftar$", r"^masuk$", r"^log ?in$", r"^ingatkan saya$", r"^langganan", r"^beri ulasan", r"^laporkan",
)
_FORBIDDEN = [re.compile(p, re.I) for p in FORBIDDEN_TAP_PATTERNS]


def is_forbidden_label(label: str) -> bool:
    lab = (label or "").strip()
    return any(rx.search(lab) for rx in _FORBIDDEN)


class HardStop(RuntimeError):
    def __init__(self, state: ScreenState, detail: str):
        super().__init__(f"{state.value}: {detail}")
        self.state = state
        self.detail = detail


class SoftSkip(RuntimeError):
    pass


class QuotaReached(RuntimeError):
    pass


class UnsafeTap(RuntimeError):
    pass


@dataclass
class Target:
    """Satu unit kerja: toko, produk, kata kunci, atau merek. `url` boleh kosong (mis. kata kunci)."""
    marketplace: str
    key: str
    url: str = ""
    name: str = ""
    category: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class StoreResult:
    store: Any                       # Store (radar) atau Target (model lain)
    cards: int = 0                   # jumlah item yang tersimpan (kartu, ulasan, varian, ...)
    pages: int = 0
    status: str = "ok"
    detail: str = ""


TargetResult = StoreResult


@dataclass
class RunResult:
    run_id: Optional[int]
    status: str
    pages: int = 0
    cards: int = 0
    stores: list[StoreResult] = field(default_factory=list)
    note: str = ""
    alerts: list[str] = field(default_factory=list)


@dataclass
class Observation:
    root: UiNode
    cards: list[ProductCard]
    shot: Optional[str]


@dataclass
class Screen:
    """Satu bacaan layar: XML dump, pohonnya (sudah berisi teks OCR bila marketplace memakai OCR), dan screenshot
    yang diambil untuk OCR (dipakai ulang saat menyimpan data mentah, agar tidak diambil dua kali)."""
    xml: str
    root: Optional[UiNode]
    png: Optional[bytes] = None
    ocr_nodes: int = 0


class BaseSession:
    job = "radar"                          # nama model (kolom runs.job, subfolder data mentah)
    target_noun = "target"

    def __init__(self, cfg: Config, device: Device, storage: Storage, plugin: MarketplacePlugin,
                 pacer: Pacer, notifier: Optional[Notifier] = None, device_name: str = "device",
                 clock: Callable[[], dt.datetime] = utcnow, ocr: Optional[OcrEngine] = None):
        self.cfg = cfg
        self.device = device
        self.db = storage
        self.plugin = plugin
        self.pacer = pacer
        self.notifier = notifier or Notifier()
        self.device_name = device_name
        self.clock = clock
        self.detector: Detector = plugin.detector()
        self.extractor = CardExtractor(plugin.card_rules)
        self.screenshots_enabled = cfg.storage.save_screenshots
        self.run_id: Optional[int] = None
        self.pages = 0
        # OCR hanya untuk marketplace yang teksnya tidak diekspos ke aksesibilitas (plugin.ocr, lihat radar/ocr.py)
        self.ocr_opts = plugin.ocr_options
        self.ocr: Optional[OcrEngine] = None
        if self.ocr_opts.enabled:
            self.ocr = ocr if ocr is not None else TesseractOcr.from_options(self.ocr_opts.engine)
            self._ocr_breaker = default_breaker(plugin.card_rules.ignore_patterns)

    # ------------------------------------------------------------ setelan per model
    @property
    def job_cfg(self) -> dict[str, Any]:
        return self.cfg.jobs.get(self.job, {}) if self.job != "radar" else {}

    def job_opt(self, key: str, default: Any) -> Any:
        return self.job_cfg.get(key, default)

    # ------------------------------------------------------------ preflight
    def _day_start_utc(self) -> dt.datetime:
        tz = ZoneInfo(self.cfg.limits.timezone)
        local = self.clock().astimezone(tz)
        return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(dt.timezone.utc)

    def pages_used_today(self) -> int:
        return self.db.pages_since(self._day_start_utc(), self.device_name)

    def job_pages_used_today(self) -> int:
        return self.db.pages_since(self._day_start_utc(), self.device_name, job=self.job)

    def job_daily_cap(self) -> Optional[int]:
        cap = self.job_opt("daily_page_cap", None)
        return int(cap) if cap else None

    def _quota_reason(self) -> Optional[str]:
        if self.pages_used_today() >= self.cfg.limits.daily_page_quota:
            return f"Kuota harian {self.cfg.limits.daily_page_quota} halaman (semua model) sudah habis untuk hari ini."
        cap = self.job_daily_cap()
        if cap is not None and self.job_pages_used_today() >= cap:
            return f"Batas harian model {self.job} ({cap} halaman) sudah habis untuk hari ini."
        return None

    def preflight(self, force: bool = False) -> Optional[str]:
        """Kembalikan alasan batal (str) atau None bila aman jalan."""
        now = self.clock()
        stop = self.db.last_hard_stop(now - dt.timedelta(hours=self.cfg.limits.cooldown_hours_after_stop))
        if stop and not force:
            return (f"Masih masa jeda setelah '{stop[1]}' pada {stop[0]} ({stop[2]}). Cek HP secara manual dulu; "
                    f"jalankan dengan --force bila sudah aman.")
        q = self._quota_reason()
        if q:
            return q
        if self.ocr is not None and self.ocr_opts.mode == "always" and not self.ocr.available():
            return (f"{self.plugin.name} dibaca dengan OCR, tetapi tesseract belum terpasang "
                    f"(paket tesseract-ocr dan tesseract-ocr-ind; image Docker radar sudah memuatnya).")
        try:
            if not self.device.is_installed(self.plugin.package):
                return f"Aplikasi {self.plugin.package} belum terpasang di HP."
            self.device.wake()  # HP yang tidak dicas sudah mematikan layarnya saat jadwal mulai
            h = self.device.health()
        except AdbError as e:
            return f"ADB error: {e}"
        if h.battery_level is not None and h.battery_level < self.cfg.device.min_battery:
            return f"Baterai {h.battery_level}% di bawah batas {self.cfg.device.min_battery}%."
        if h.battery_temp_c is not None and h.battery_temp_c > self.cfg.device.max_temp_c:
            return f"Suhu baterai {h.battery_temp_c}°C di atas batas {self.cfg.device.max_temp_c}°C."
        if h.keyguard_showing:
            return "Layar HP terkunci. Matikan kunci layar di HP khusus radar, atau buka kunci dulu."
        return None

    # ------------------------------------------------------------ observe
    def _raw_dir(self, target) -> str:
        day = self.clock().strftime("%Y%m%d")
        parts = [self.cfg.path(self.cfg.storage.raw_dir)]
        if self.job != "radar":
            parts.append(self.job)
        parts += [self.plugin.name, day, target.key]
        d = os.path.join(*parts)
        os.makedirs(d, exist_ok=True)
        return d

    def _raw_path(self, target, label: str, ext: str) -> str:
        return os.path.join(self._raw_dir(target), f"run{self.run_id}_{label}.{ext}")

    def _count_page(self) -> None:
        self.pages += 1
        if self.run_id is not None:
            self.db.add_pages(self.run_id, 1)

    def content_count(self, root: UiNode, cards: list[ProductCard]) -> int:
        """Berapa 'konten' terbaca di layar (dipakai deteksi login wall: ada konten = bukan halaman login)."""
        return len(cards)

    def _read_screen(self, force_ocr: bool = False) -> Screen:
        """Baca layar tanpa menyimpan file dan tanpa menghitung kuota (juga dipakai selama menunggu halaman).
        Untuk marketplace ber-OCR, teks dari screenshot disisipkan ke pohon UI (`force_ocr`: walau layarnya sudah
        punya cukup teks, mis. bagian toko Tokopedia yang tanpa teks di halaman produk yang sebagian bertekst)."""
        # Jeda antar aksi/toko bisa lebih lama dari batas layar mati bila HP tidak dicas; layar mati
        # memberi dump kosong + screenshot hitam yang dikira FLAG_SECURE (henti otomatis + jeda 48 jam).
        # WAKEUP tidak berefek bila layar sudah menyala.
        self.device.wake()
        xml = self.device.dump_ui()
        try:
            root = parse_dump(xml) if xml else None
        except UiDumpError:
            root = None
        screen = Screen(xml, root)
        if root is not None and self.ocr is not None and (force_ocr or self.ocr_opts.needed(root)):
            if not self.ocr.available():
                if not self.ocr_opts.needed(root):
                    return screen       # OCR tambahan (force_ocr) tidak tersedia: layarnya tetap punya teks
                raise SoftSkip(f"teks layar {self.plugin.name} tidak diekspos ke aksesibilitas dan tesseract (OCR) "
                               f"belum terpasang (paket tesseract-ocr dan tesseract-ocr-ind)")
            screen.png = self.device.screencap()
            if screen.png and png_looks_blank(screen.png) is not True:
                try:
                    screen.ocr_nodes = apply_ocr(root, screen.png, self.ocr, self.ocr_opts, self._ocr_breaker)
                except OcrError as e:
                    log.warning("OCR gagal: %s", e)
        return screen

    def wait_ready(self, ready: Callable[[UiNode, list[ProductCard]], bool],
                   timeout_s: Optional[float] = None) -> Optional[Screen]:
        """Baca ulang layar sampai `ready(root, kartu)` terpenuhi, atau sampai tampil layar yang harus ditangani
        observe() (CAPTCHA, login, peringatan akun, toko tidak ada, galat jaringan). Kembalikan bacaan terakhir
        untuk observe(screen=...); None bila menunggu dimatikan ([pacing] load_timeout_s = 0) atau kuota habis.

        HP murah butuh 10–16 detik memuat halaman toko, lebih lama dari jeda antar aksi (2,5–7 detik): tanpa
        menunggu, yang terbaca masih spinner/kerangka kosong. Bacaan selama menunggu tidak dihitung ke kuota
        karena halamannya sama dan tidak ada permintaan baru ke marketplace."""
        timeout = self.cfg.pacing.load_timeout_s if timeout_s is None else timeout_s
        if not timeout or timeout <= 0 or self._quota_reason():
            return None
        poll = max(0.5, self.cfg.pacing.load_poll_s)
        deadline = time.monotonic() + timeout
        screen: Optional[Screen] = None
        # batas jumlah baca juga (selain jam), supaya test dengan jeda palsu tetap selesai
        for _ in range(math.ceil(timeout / poll) + 1):
            screen = self._read_screen()
            root = screen.root
            if root is not None:
                cards = self.extractor.extract(root)
                state, _ = self.detector.classify(root, self.content_count(root, cards))
                if (state in HARD_STOP and state != ScreenState.BLANK) or \
                        state in (ScreenState.NOT_FOUND, ScreenState.NETWORK_ERROR):
                    return screen                   # jangan terus membaca layar CAPTCHA / login / galat
                if state == ScreenState.OK and ready(root, cards):
                    return screen
            if time.monotonic() >= deadline:
                break
            self.pacer.sleep(poll)
        log.info("Halaman belum siap setelah menunggu %.0f detik; dibaca apa adanya.", timeout)
        return screen

    def observe(self, target, label: str, expect_cards: bool = False, screenshot: Optional[bool] = None,
                screen: Optional[Screen] = None) -> Observation:
        """Baca layar (atau pakai `screen` dari wait_ready), hitung 1 halaman, simpan data mentah, cek pengaman."""
        q = self._quota_reason()
        if q:
            raise QuotaReached(f"{q} (berhenti di {target.key})")
        if screen is None:
            screen = self._read_screen()
        self._count_page()
        xml, root = screen.xml, screen.root
        if self.cfg.storage.save_xml and xml:
            with open(self._raw_path(target, label, "xml"), "w", encoding="utf-8") as f:
                f.write(xml)
            if screen.ocr_nodes and root is not None:
                # pohon + teks OCR: `radar parse-xml run<id>_<label>_ocr.xml -m <mp>` bisa diulang tanpa HP/OCR
                with open(self._raw_path(target, label + "_ocr", "xml"), "w", encoding="utf-8") as f:
                    f.write(to_xml(root))
        cards = self.extractor.extract(root) if root is not None else []
        n_content = self.content_count(root, cards) if root is not None else 0
        state, detail = self.detector.classify(root, n_content)
        shot_path = None
        if state == ScreenState.BLANK:
            # Bedakan layar hitam sungguhan (FLAG_SECURE/HP mati) dari halaman yang belum termuat (spinner tanpa
            # teks) atau uiautomator yang gagal membaca: bila screenshot jelas tidak hitam, target ini dilewati saja.
            png = screen.png if screen.png is not None else self.device.screencap()
            if png and png_looks_blank(png) is False:
                shot_path = self._raw_path(target, label + "_dumpfail", "png")
                with open(shot_path, "wb") as f:
                    f.write(png)
                raise SoftSkip("layar tidak terbaca padahal tidak hitam (halaman belum termuat, atau uiautomator "
                               "gagal membaca); lihat PNG mentah")
        want_shot = self.screenshots_enabled if screenshot is None else (screenshot and self.screenshots_enabled)
        if want_shot and state != ScreenState.BLANK:
            png = screen.png if screen.png is not None else self.device.screencap()
            blank = png_looks_blank(png)
            if blank and expect_cards and n_content:
                # XML terbaca tapi screenshot hitam: aplikasi memasang FLAG_SECURE. Data tetap dari XML.
                self.db.log_event(self.run_id, "warn", "flag_secure",
                                  f"Screenshot {self.plugin.name} hitam; screenshot dimatikan untuk run ini.", self.clock())
                self.screenshots_enabled = False
            elif png:
                shot_path = self._raw_path(target, label, "png")
                with open(shot_path, "wb") as f:
                    f.write(png)
        if state in HARD_STOP:
            raise HardStop(state, detail)
        if state != ScreenState.OK:
            raise SoftSkip(f"{state.value}: {detail}")
        assert root is not None
        return Observation(root, cards, shot_path)

    # ------------------------------------------------------------ aksi
    def tap_node(self, node: UiNode, label: Optional[str] = None) -> None:
        lab = label if label is not None else " ".join(t.label for t in node.texts())
        if is_forbidden_label(lab) or is_forbidden_label(node.label):
            raise UnsafeTap(f"menolak tap tombol '{lab[:40]}' (transaksi/perubahan akun)")
        x, y = self.pacer.jitter_point(node.bounds)
        self.device.tap(x, y)
        self.pacer.wait()

    def find_tappable(self, root: UiNode, pattern: str) -> Optional[UiNode]:
        """Seperti find_clickable_by_text, tapi melewati node yang dinonaktifkan dan tombol terlarang."""
        for n in find_by_text(root, pattern):
            if is_forbidden_label(n.label):
                continue
            if n.clickable:
                return n
            for anc in n.ancestors():
                if anc.clickable and anc.bounds.height < 400:
                    return anc
            return n
        return None

    def tap_text(self, root: UiNode, pattern: str) -> bool:
        node = self.find_tappable(root, pattern)
        if node is None:
            return False
        self.tap_node(node, node.label or pattern)
        return True

    def find_near(self, root: UiNode, pattern: str, near: str) -> Optional[UiNode]:
        """Tombol `pattern` yang letaknya paling dekat di bawah judul bagian `near` (mis. 'Lihat Semua'
        milik bagian Ulasan, bukan milik bagian lain)."""
        anchors = find_by_text(root, near)
        if not anchors:
            return None
        best = None
        for n in find_by_text(root, pattern):
            if is_forbidden_label(n.label):
                continue
            for a in anchors:
                if a is n:
                    continue
                dy = n.bounds.top - a.bounds.top
                if -40 <= dy <= 900 and (best is None or dy < best[0]):
                    best = (dy, n)
        if best is None:
            return None
        node = best[1]
        if not node.clickable:
            for anc in node.ancestors():
                if anc.clickable and anc.bounds.height < 400:
                    return anc
        return node

    def find_by_rid(self, root: UiNode, rid_pattern: str) -> Optional[UiNode]:
        """Tombol ikon tanpa teks, dicari lewat resource-id (regex); naik ke leluhur yang bisa di-tap."""
        rx = re.compile(rid_pattern)
        for n in root.walk():
            if not n.resource_id or not rx.search(n.resource_id) or is_forbidden_label(n.label):
                continue
            if n.clickable:
                return n
            for anc in n.ancestors():
                if anc.clickable and anc.bounds.height < 400:
                    return anc
            return n
        return None

    def find_step(self, root: UiNode, step: NavStep) -> Optional[UiNode]:
        """Node untuk satu langkah navigasi: lewat teks (pattern/near), atau resource-id (rid) bila teksnya tidak ada."""
        node = None
        if step.pattern and step.self_tap:
            node = next((n for n in find_by_text(root, step.pattern) if not is_forbidden_label(n.label)), None)
        elif step.pattern:
            node = self.find_near(root, step.pattern, step.near) if step.near else self.find_tappable(root, step.pattern)
        if node is None and step.rid:
            node = self.find_by_rid(root, step.rid)
        return node

    def tap_step(self, root: UiNode, step: NavStep) -> bool:
        node = self.find_step(root, step)
        if node is None:
            return False
        self.tap_node(node, node.label or step.pattern or step.rid)
        return True

    def run_nav(self, target, steps: list[NavStep], label: str = "nav") -> Optional[Observation]:
        """Jalankan langkah navigasi berbasis teks. Kembalikan observasi terakhir (sebelum tap terakhir).
        Langkah dengan `scrolls` boleh scroll beberapa kali untuk mencari tombolnya."""
        obs = None
        for i, step in enumerate(steps):
            obs = self.observe(target, f"{label}{i}")
            found = self.tap_step(obs.root, step)
            tries = 0
            while not found and tries < step.scrolls:
                tries += 1
                self.scroll_search()
                obs = self.observe(target, f"{label}{i}s{tries}")
                found = self.tap_step(obs.root, step)
            if not found:
                if step.optional:
                    continue
                raise NavigationError(f"Tidak menemukan '{step.pattern}' ({step.note}). "
                                      f"Lihat XML mentah lalu sesuaikan langkah navigasi di config.")
        return obs

    def scroll(self) -> None:
        w, h = self.device.screen_size()
        x1, y1, x2, y2, dur = self.pacer.scroll_gesture(w, h)
        self.device.swipe(x1, y1, x2, y2, dur)
        self.pacer.wait()

    def drag_scroll(self, distance: int, area: Optional[Bounds] = None) -> None:
        """Geser isi daftar `area` ke atas tepat `distance` px (seret lalu tahan, tanpa meluncur), supaya
        kartu berikutnya mulai utuh di atas daftar. Perangkat tanpa drag() memakai scroll() biasa."""
        drag = getattr(self.device, "drag", None)
        if drag is None:
            self.scroll()
            return
        if area is None or area.height < 200:
            w, h = self.device.screen_size()
            area = Bounds(0, int(h * 0.12), w, int(h * 0.88))
        x1, y1, x2, y2, hold = self.pacer.drag_gesture(area, distance)
        drag(x1, y1, x2, y2, hold)
        self.pacer.wait()

    def scroll_search(self) -> None:
        """Gulir untuk MENCARI tombol/judul di halaman: seret-tahan ~70% tinggi layar tanpa meluncur, sehingga
        tiap bagian halaman pasti sempat tampil. Swipe biasa + meluncur bisa melompati judul yang dicari (di HP
        uji, judul "Penilaian Produk" Shopee terlewat: layar berikutnya sudah di "Rangkuman Penilaian")."""
        w, h = self.device.screen_size()
        area = Bounds(0, int(h * 0.12), w, int(h * 0.88))
        self.drag_scroll(int(area.height * 0.7), area)

    def scroll_up(self) -> None:
        w, h = self.device.screen_size()
        x1, y1, x2, y2, dur = self.pacer.scroll_gesture(w, h)
        self.device.swipe(x2, y2, x1, y1, dur)
        self.pacer.wait()

    def back(self) -> None:
        self.device.back()
        self.pacer.wait()

    def open(self, url: str) -> None:
        self.device.open_url(url, self.plugin.package)
        self.pacer.wait()

    # ------------------------------------------------------------ loop target
    def process(self, target) -> StoreResult:  # pragma: no cover - diisi turunan
        raise NotImplementedError

    def order_targets(self, targets: list) -> list:
        return targets

    def after_run(self, result: RunResult) -> None:
        """Hook setelah loop (mis. hitung peringatan stok). Default: tidak ada."""

    def run(self, targets: list, force: bool = False) -> RunResult:
        reason = self.preflight(force=force)
        if reason:
            log.warning("Run dibatalkan: %s", reason)
            return RunResult(run_id=None, status="skipped", note=reason)
        self.run_id = self.db.start_run(self.plugin.name, self.device_name, self.clock(), job=self.job)
        result = RunResult(run_id=self.run_id, status="ok")
        soft_errors = 0
        targets = self.order_targets(targets)
        for i, target in enumerate(targets):
            try:
                sr = self.process(target)
                soft_errors = 0
            except HardStop as e:
                msg = (f"[radar/{self.job}] {self.plugin.name}: berhenti otomatis di '{target.key}' karena "
                       f"{e.state.value} ({e.detail}). Tidak dicoba melewati; cek HP secara manual.")
                self.db.log_event(self.run_id, "hard_stop", e.state.value, msg, self.clock())
                self.notifier.send(msg)
                result.stores.append(StoreResult(target, status=e.state.value, detail=e.detail))
                result.status = f"stopped:{e.state.value}"
                break
            except QuotaReached as e:
                self.db.log_event(self.run_id, "info", "quota", str(e), self.clock())
                result.status = "quota"
                break
            except (SoftSkip, NavigationError, AdbError, UnsafeTap, ValueError) as e:
                soft_errors += 1
                self.db.log_event(self.run_id, "warn", "store_skipped", f"{target.key}: {e}", self.clock())
                result.stores.append(StoreResult(target, status="skipped", detail=str(e)))
                if soft_errors >= self.cfg.limits.max_soft_errors:
                    msg = (f"[radar/{self.job}] {self.plugin.name}: {soft_errors} target gagal beruntun, "
                           f"run dihentikan. Terakhir: {e}")
                    self.db.log_event(self.run_id, "warn", "too_many_errors", msg, self.clock())
                    self.notifier.send(msg)
                    result.status = "stopped:errors"
                    break
                continue
            result.stores.append(sr)
            result.cards += sr.cards
            if i < len(targets) - 1:
                self.pacer.between_stores()
        try:
            self.device.force_stop(self.plugin.package)
        except AdbError:
            pass
        try:
            self.after_run(result)
        except Exception as e:  # analisis pasca-run tidak boleh menggagalkan pencatatan run
            log.exception("after_run gagal: %s", e)
            self.db.log_event(self.run_id, "warn", "after_run", str(e), self.clock())
        result.pages = self.pages
        ok = sum(1 for s in result.stores if s.status == "ok")
        result.note = f"{ok}/{len(targets)} {self.target_noun} berhasil"
        self.db.finish_run(self.run_id, result.status, self.pages, result.cards, result.note, self.clock())
        return result
