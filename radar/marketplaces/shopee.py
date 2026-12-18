"""Shopee Indonesia (aplikasi com.shopee.id).

Halaman toko di aplikasi: tab "Toko" / "Produk" / "Kategori"; di tab Produk ada baris urutan
"Populer | Terbaru | Terlaris | Harga". Harga sering dipecah jadi node "Rp" + "35.000".
Angka terjual dibulatkan ("10RB+ terjual", "1,2RB terjual").
"""
from ..cards import CardRules
from ..guardrails import ScreenState
from .base import MarketplacePlugin, NavStep
from .ui import SHOPEE_UI


def plugin() -> MarketplacePlugin:
    return MarketplacePlugin(
        name="shopee",
        package="com.shopee.id",
        domains=("shopee.co.id",),
        nav_steps=[
            NavStep(r"^Produk$", optional=True, note="tab Produk di halaman toko"),
            NavStep(r"^Terbaru$", optional=False, note="urutan Terbaru"),
        ],
        card_rules=CardRules(
            min_title_len=12,
            # "4.8 Penilaian Toko" = rating toko yang dicetak di tiap kartu (aplikasi 3.87, Des 2026)
            ignore_patterns=(r"^voucher", r"^diskon rp", r"^min\.? bel", r"^chat$", r"^ikuti$", r"^mengikuti$",
                             r"pengikut", r"^performa chat", r"bergabung", r"^lihat semua", r"penilaian toko",
                             r"^toko lainnya$"),                     # banner iklan toko di hasil pencarian
            # label kartu di hasil pencarian ("Garansi Harga Terbaik", 21 huruf, bukan judul)
            # flash sale di halaman depan toko: "STOK TERBATAS" (labelSoldOutCountBar) bukan judul
            ignore_resource_ids=("itemCardLabel", "labelSoldOutCountBar"),
            # Lencana gambar di depan judul ("Star+", "Mall | ORI") terbaca sebagai "0" (halaman toko) atau "!"
            # (hasil pencarian): "00Masker ..." / "!!NAMAMEREK Official ..." -> judul tanpa awalan
            title_strip_patterns=(r"^!{1,4}", r"^0{1,4}(?=[^\W\d_]|[\[(【「\"'])"),   # "!" tak pernah mengawali judul asli
            ad_patterns=(r"^(ad|ads|iklan)$",),
            require_fully_visible=False,
        ),
        extra_patterns={
            ScreenState.CAPTCHA: [r"geser untuk verifikasi", r"verifikasi untuk melanjutkan"],
        },
        ui=dict(SHOPEE_UI),
    )
