"""Tokopedia (aplikasi com.tokopedia.tkpd).

Halaman toko: tab "Beranda" / "Produk" / "Ulasan". Di tab Produk urutan dipilih lewat tombol
"Urutkan" (atau chip filter) yang membuka bottom sheet berisi "Terbaru", lalu kadang perlu
tombol "Terapkan"/"Tampilkan". Angka terjual dibulatkan ("250+ terjual", "terjual 1 rb+").

Aplikasi 45.4 (Des 2026): link toko langsung membuka tab Produk dengan baris urutan
"Untukmu | Terlaris | Terbaru | Harga", dan teks kartu, tab, serta tombol urutan TIDAK diekspos ke
aksesibilitas (pohon UI hanya berisi kotak kosong). Teksnya dibaca dengan OCR dari screenshot (radar/ocr.py).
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
                             r"^(kupon|voucher|cashback) ", r"jam operasional",
                             # lencana di kartu (dibaca OCR): "Bisa COD | Lebih hemat s.d. 8%", "Brand Deals"
                             r"bisa cod", r"lebih hemat", r"gratis ongkir", r"cashback", r"brand deals",
                             # content-desc generik aplikasi 45.x (bukan teks yang terlihat)
                             r"^(product cover image|add to cart button|shopping cart)$"),
            ad_patterns=(r"^(ad|ads|iklan|topads)$",),
            require_fully_visible=False,
        ),
        extra_patterns={
            ScreenState.NOT_FOUND: [r"toko ini sedang (tutup|libur)", r"oops, toko tidak ditemukan"],
        },
        ui=dict(TOKOPEDIA_UI),
        ocr=dict(
            mode="auto",                               # OCR hanya bila dump tanpa teks (aplikasi 45.x)
            lang="ind+eng", psm=11, min_conf=60,
            mask_desc=r"image|gambar|foto",            # "product cover image": teks di foto produk bukan data
            mask_classes=("ImageView",),               # ikon bintang/keranjang terbaca sebagai sampah
            fixups=(
                (r"^[rR][pP]\.? ?(?=\d)", "Rp"),                       # "rp8.000" -> "Rp8.000"
                (r"^(Rp\d{1,3}(?:\.\d{3})+) ?[A-Za-z]{1,3}$", r"\1"),   # "Rp8.000z": ikon di sebelah harga
            ),
        ),
    )
