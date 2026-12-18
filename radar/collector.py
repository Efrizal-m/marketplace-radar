"""Model 3 — Early Winning Product Radar: orkestrasi satu sesi pengambilan tab Produk Terbaru.

Per toko: buka link toko di aplikasi -> tap tab Produk -> urutan Terbaru -> baca kartu produk
dari beberapa layar (scroll) -> simpan snapshot + XML/screenshot mentah.
HP hanya mengumpulkan data mentah; skor dihitung di server (sesuai laporan Fase 3).
Kerangka sesi (preflight, pengaman, observe, loop) ada di radar/session.py dan dipakai semua model.
"""
from __future__ import annotations

import logging
from typing import Optional

from .cards import ProductCard
from .marketplaces import NavigationError, Store
from .session import (BaseSession, HardStop, Observation, QuotaReached, RunResult, SoftSkip,  # noqa: F401
                      StoreResult)
from .uixml import all_labels, find_by_text

log = logging.getLogger(__name__)


def _completeness(c: ProductCard) -> tuple:
    return (c.sold is not None, c.price is not None, c.rating is not None, c.bounds.height)


class Collector(BaseSession):
    job = "radar"
    target_noun = "toko"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.max_pages = self.cfg.limits.max_pages_per_store or self.plugin.max_pages_per_store

    # kompatibel dengan kode lama
    def observe(self, store, label, expect_cards=False, screenshot=None, screen=None):  # type: ignore[override]
        obs: Observation = super().observe(store, label, expect_cards, screenshot, screen=screen)
        return obs.root, obs.cards, obs.shot

    def _list_visible(self, root, cards) -> bool:
        """Daftar produk sudah tampil: ada kartu, atau penanda daftar (Blibli: "Semua produk") terlihat."""
        return bool(cards) or bool(self.plugin.list_anchor and find_by_text(root, self.plugin.list_anchor))

    def navigate_to_newest(self, store: Store) -> None:
        steps = self.plugin.nav_steps
        root = None                      # None = layar berubah sejak bacaan terakhir (atau belum dibaca)
        for i, step in enumerate(steps):
            if root is None:
                rest = steps[i:]
                # Tunggu sampai salah satu tombol yang tersisa muncul. Daftar produk saja baru dianggap "siap" bila
                # tidak ada langkah wajib lagi: tab Toko Shopee juga berisi kartu, padahal tab Produk belum diketuk.
                need_button = any(not s.optional for s in rest)
                screen = self.wait_ready(lambda r, cards, rest=rest, need_button=need_button:
                                         any(self.find_step(r, s) for s in rest)
                                         or (not need_button and self._list_visible(r, cards)))
                root, _, _ = self.observe(store, f"nav{i}", screen=screen)
            if self.tap_step(root, step):
                root = None              # layar berpindah: langkah berikutnya membaca ulang
            elif not step.optional:
                raise NavigationError(f"Tidak menemukan '{step.pattern}' ({step.note}). "
                                      f"Lihat XML mentah lalu sesuaikan nav_steps di config.")
            # langkah opsional yang tidak ada: layar tidak berubah, bacaan yang sama dipakai untuk langkah berikutnya

    def collect_store(self, store: Store) -> StoreResult:
        res = StoreResult(store=store)
        pages_before = self.pages
        self.plugin.validate_store(store)
        self.db.upsert_store(store.marketplace, store.key, store.name, store.url, store.category)
        self.open(store.url)
        self.navigate_to_newest(store)

        collected: dict[str, tuple[ProductCard, int, Optional[str]]] = {}
        order: list[str] = []
        quota_hit: Optional[QuotaReached] = None
        for page in range(1, self.max_pages + 1):
            try:
                screen = self._first_list_screen() if page == 1 else None
                root, cards, shot = self.observe(store, f"p{page}", expect_cards=True, screen=screen)
            except QuotaReached as e:
                quota_hit = e      # simpan yang sudah terbaca, lalu hentikan run
                break
            new = 0
            for c in cards:
                if c.key not in collected:
                    collected[c.key] = (c, page, shot)
                    order.append(c.key)
                    new += 1
                elif _completeness(c) > _completeness(collected[c.key][0]):
                    collected[c.key] = (c, collected[c.key][1], shot)
            log.info("%s/%s halaman %d: %d kartu, %d baru", self.plugin.name, store.key, page, len(cards), new)
            if page == 1 and not cards:
                raise SoftSkip("tidak ada kartu produk terbaca di halaman pertama (cek selector)")
            if new == 0 or self.plugin.is_end_of_list(all_labels(root)) or page == self.max_pages:
                break
            self.scroll()

        now = self.clock()
        for rank, key in enumerate(order, start=1):
            card, page, shot = collected[key]
            pid = self.db.match_or_create_product(store.marketplace, store.key, card, now, rank)
            self.db.add_snapshot(self.run_id, pid, now, card, rank, page, shot)
        self.db.commit()
        res.cards = len(order)
        res.pages = self.pages - pages_before
        if quota_hit:
            raise quota_hit
        return res

    process = collect_store

    def _first_list_screen(self):
        """Halaman 1: daftar Terbaru dimuat ulang setelah tap, jadi tunggu kartunya. Bila daftar baru dimulai di
        bawah layar (Blibli: flash sale & kategori di atasnya), gulir sampai kartu terlihat."""
        screen = self.wait_ready(self._list_visible)
        for _ in range(self.plugin.list_scrolls):
            if screen is None or screen.root is None or self.extractor.extract(screen.root):
                break
            self.scroll()
            # Daftarnya sudah termuat; yang perlu ditunggu hanya geseran. Geseran pertama kadang tertelan (Blibli
            # baru menutup lembar urutan), jadi cek sebentar lalu gulir lagi, jangan menunggu 30 detik penuh.
            screen = self.wait_ready(lambda r, cards: bool(cards), timeout_s=min(8.0, self.cfg.pacing.load_timeout_s))
        return screen

    def order_targets(self, stores: list[Store]) -> list[Store]:
        """Toko yang paling lama tidak diambil didahulukan (supaya kuota habis tetap adil)."""
        last = {(r[0], r[1]): r[2] for r in self.db.query(
            "SELECT p.marketplace, p.store_key, MAX(s.captured_at) FROM snapshots s "
            "JOIN products p ON p.id = s.product_id GROUP BY p.marketplace, p.store_key")}
        return sorted(stores, key=lambda s: last.get((s.marketplace, s.key)) or "")

    order_stores = order_targets
