"""Tokopedia (aplikasi com.tokopedia.tkpd).

Halaman toko: tab "Beranda" / "Produk" / "Ulasan". Di tab Produk urutan dipilih lewat tombol
"Urutkan" (atau chip filter) yang membuka bottom sheet berisi "Terbaru", lalu kadang perlu
tombol "Terapkan"/"Tampilkan". Angka terjual dibulatkan ("250+ terjual", "terjual 1 rb+").
"""
from ..cards import CardRules
from ..guardrails import ScreenState
from .base import MarketplacePlugin, NavStep
from .ui import TOKOPEDIA_UI


def plugin() -> MarketplacePlugin:
    return MarketplacePlugin(
        name="tokopedia",
        package="com.tokopedia.tkpd",
        domains=("tokopedia.com", "tk.tokopedia.com"),
        nav_steps=[
            NavStep(r"^Produk$", optional=True, note="tab Produk"),
            NavStep(r"^(Urutkan|Urutan|Sort)$", optional=True, note="buka pilihan urutan"),
            NavStep(r"^Terbaru$", optional=False, note="urutan Terbaru"),
            NavStep(r"^(Terapkan|Tampilkan( produk)?|Simpan)$", optional=True, note="konfirmasi bottom sheet"),
        ],
        card_rules=CardRules(
            min_title_len=12,
            ignore_patterns=(r"^(follow|ikuti|mengikuti|chat|info toko)$", r"pengikut", r"^lihat semua",
                             r"^(cari di toko|etalase)", r"^(beranda|produk|ulasan|feed)$", r"^\d+ produk$",
                             r"^(kupon|voucher|cashback) ", r"jam operasional"),
            ad_patterns=(r"^(ad|ads|iklan|topads)$",),
            require_fully_visible=False,
        ),
        extra_patterns={
            ScreenState.NOT_FOUND: [r"toko ini sedang (tutup|libur)", r"oops, toko tidak ditemukan"],
        },
        ui=dict(TOKOPEDIA_UI),
    )
