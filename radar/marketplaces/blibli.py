"""Blibli (aplikasi blibli.mobile.commerce).

Halaman merchant: daftar produk dengan tombol "Urutkan" -> pilihan "Terbaru". Sebagian besar
official store; angka terjual publik paling minim (kadang hanya "Terjual 1,2 rb" atau tidak ada),
sehingga skor Blibli lebih mengandalkan jumlah ulasan dan kemunculan produk baru.
"""
from ..cards import CardRules
from .base import MarketplacePlugin, NavStep
from .ui import BLIBLI_UI


def plugin() -> MarketplacePlugin:
    return MarketplacePlugin(
        name="blibli",
        package="blibli.mobile.commerce",
        domains=("blibli.com",),
        nav_steps=[
            NavStep(r"^(Produk|Semua produk)$", optional=True, note="tab produk merchant"),
            NavStep(r"^(Urutkan|Urutan)$", optional=True, note="buka pilihan urutan"),
            NavStep(r"^Terbaru$", optional=False, note="urutan Terbaru"),
            NavStep(r"^(Terapkan|Simpan)$", optional=True, note="konfirmasi"),
        ],
        card_rules=CardRules(
            min_title_len=12,
            ignore_patterns=(r"^(ikuti|mengikuti|chat|info toko)$", r"pengikut", r"^lihat semua",
                             r"^(gratis ongkir|cicilan 0%|bisa cicil)", r"^\d+ produk$", r"^official store",
                             r"^(promo|voucher) "),
            ad_patterns=(r"^(ad|ads|iklan|sponsored)$",),
            require_fully_visible=False,
        ),
        ui=dict(BLIBLI_UI),
    )
