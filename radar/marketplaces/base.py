"""Kerangka plugin per marketplace. Shopee/Tokopedia/Blibli hanya mengisi detail yang berbeda:
nama package aplikasi, langkah navigasi ke tab produk terbaru, aturan kartu, dan pola layar khusus.
Semua detail ini bisa ditimpa dari config tanpa mengubah kode (UI aplikasi sering berubah).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Optional
from urllib.parse import quote, urlparse

from ..cards import CardRules
from ..guardrails import Detector, ScreenState


@dataclass
class NavStep:
    pattern: str                 # regex teks yang di-tap (case-insensitive)
    optional: bool = False       # lewati bila tidak ditemukan
    note: str = ""
    near: str = ""               # regex judul bagian: pilih tombol yang paling dekat DI BAWAH judul ini
    scrolls: int = 0             # boleh scroll sekian kali untuk mencari tombolnya
    rid: str = ""                # regex resource-id, untuk tombol ikon tanpa teks (mis. Blibli layout_sort_chip)
    self_tap: bool = False       # ketuk teksnya sendiri, bukan kontainer terdekat yang bisa diketuk (Tokopedia
                                 # "6 Warna": kontainernya juga memuat deretan foto varian, tengahnya jatuh di foto)


@dataclass
class Store:
    marketplace: str
    key: str
    url: str
    name: str = ""
    category: str = ""


class NavigationError(RuntimeError):
    pass


@dataclass
class MarketplacePlugin:
    name: str
    package: str
    domains: tuple[str, ...]
    nav_steps: list[NavStep]
    card_rules: CardRules = field(default_factory=CardRules)
    extra_patterns: dict[ScreenState, list[str]] = field(default_factory=dict)
    max_pages_per_store: int = 3
    # Daftar produk yang baru terlihat setelah digulir (Blibli: di bawah flash sale & kategori). Bila teks
    # list_anchor sudah tampil tetapi belum ada kartu, layar digulir sampai list_scrolls kali sebelum halaman 1.
    list_anchor: str = ""
    list_scrolls: int = 0
    end_of_list_patterns: tuple[str, ...] = (r"tidak ada produk lagi", r"sudah sampai (di )?(bawah|akhir)",
                                             r"semua produk sudah ditampilkan", r"^tidak ada produk")
    allowed_packages: tuple[str, ...] = ("com.google.android.webview",)
    # Selector halaman lain (pencarian, detail produk, ulasan, varian, promo) untuk model 1, 2, 4, 5, 6.
    # Default ada di ui.py; per marketplace & config hanya menimpa kunci yang berbeda.
    ui: dict[str, Any] = field(default_factory=dict)
    # OCR untuk aplikasi yang tidak mengekspos teks ke aksesibilitas (lihat radar/ocr.py). {} / enabled=false = mati.
    ocr: dict[str, Any] = field(default_factory=dict)

    @property
    def ocr_options(self):
        from ..ocr import OcrOptions
        return OcrOptions.from_dict(self.ocr)

    def ui_get(self, key: str) -> Any:
        from .ui import COMMON_UI
        return self.ui.get(key, COMMON_UI.get(key))

    @property
    def full_ui(self) -> dict[str, Any]:
        from .ui import COMMON_UI
        return {**COMMON_UI, **self.ui}

    def ui_steps(self, key: str) -> list[NavStep]:
        return [NavStep(**s) if isinstance(s, dict) else (s if isinstance(s, NavStep) else NavStep(str(s)))
                for s in (self.ui_get(key) or [])]

    def search_url(self, keyword: str) -> str:
        tpl = self.ui_get("search_url")
        if not tpl:
            raise ValueError(f"search_url untuk {self.name} belum diisi di config")
        return tpl.format(q=quote(keyword.strip()))

    def validate_url(self, url: str) -> None:
        self.validate_store(Store(self.name, "-", url))

    def detector(self) -> Detector:
        return Detector(self.package, self.extra_patterns, self.allowed_packages)

    def validate_store(self, store: Store) -> None:
        host = (urlparse(store.url).hostname or "").lower()
        if not any(host == d or host.endswith("." + d) for d in self.domains):
            raise ValueError(f"URL toko '{store.url}' bukan domain {self.name} ({', '.join(self.domains)})")

    def is_end_of_list(self, labels: list[str]) -> bool:
        joined = "\n".join(labels)
        return any(re.search(p, joined, re.I | re.M) for p in self.end_of_list_patterns)

    def with_overrides(self, overrides: Optional[dict[str, Any]]) -> "MarketplacePlugin":
        """Terapkan [marketplaces.<nama>] dari config."""
        if not overrides:
            return self
        p = replace(self)
        if "package" in overrides:
            p.package = overrides["package"]
        if "max_pages_per_store" in overrides:
            p.max_pages_per_store = int(overrides["max_pages_per_store"])
        if "list_anchor" in overrides:
            p.list_anchor = str(overrides["list_anchor"])
        if "list_scrolls" in overrides:
            p.list_scrolls = int(overrides["list_scrolls"])
        if "nav_steps" in overrides:
            p.nav_steps = [NavStep(**s) if isinstance(s, dict) else NavStep(str(s)) for s in overrides["nav_steps"]]
        if "end_of_list_patterns" in overrides:
            p.end_of_list_patterns = tuple(overrides["end_of_list_patterns"])
        cr = overrides.get("card_rules")
        if cr:
            kw = {k: (tuple(v) if isinstance(v, list) else v) for k, v in cr.items()}
            p.card_rules = replace(self.card_rules, **kw)
        if overrides.get("ui"):
            p.ui = {**self.ui, **overrides["ui"]}
        if "ocr" in overrides:
            p.ocr = {**self.ocr, **(overrides["ocr"] or {})}
        extra = overrides.get("screen_patterns")
        if extra:
            p.extra_patterns = {ScreenState(k): list(v) for k, v in extra.items()}
        return p
