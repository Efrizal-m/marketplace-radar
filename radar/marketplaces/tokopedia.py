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
                             # lencana merah "Harga diskon" di bawah judul (ikon tag-nya terbaca "22")
                             r"harga diskon",
                             # content-desc generik aplikasi 45.x (bukan teks yang terlihat)
                             r"^(product cover image|add to cart button|shopping cart)$"),
            ad_patterns=(r"^(ad|ads|iklan|topads)$",),
            require_fully_visible=False,
            # lencana "Power Shop" (ikon + teks) di depan judul hasil pencarian; ikonnya terbaca "©", "Oo", "C9"
            title_strip_patterns=(r"(?i)^\W{0,3}\s*(?:\w{1,2}\s+)?power\s*shop\s+",
                                  # lencana "Harga diskon" yang terlanjur tergabung ke judul oleh OCR
                                  r"(?i)\s+\S{0,3}\s*harga diskon$"),
            # kartu hasil OCR (layar 720 px): judul <= 220 px di atas harga. Daftar toko: judul ±163 px di atas harga
            # (lencana & rating di antaranya); grid pencarian: tulisan di dalam foto ±280–310 px di atas harga,
            # nama toko & promo ("+2 lagi, diskon 3%") di bawah harga
            title_max_gap=220,
        ),
        extra_patterns={
            ScreenState.NOT_FOUND: [r"toko ini sedang (tutup|libur)", r"oops, toko tidak ditemukan"],
        },
        ui=dict(TOKOPEDIA_UI),
        ocr=dict(
            mode="auto",                               # OCR hanya bila dump tanpa teks (aplikasi 45.x)
            lang="ind+eng", psm=11, min_conf=60,
            # grid hasil pencarian: huruf kecil & abu-abu muda -> perbesar 2x lalu tebalkan (ambang 200)
            scale=2.0, threshold=200,
            keep_low_conf=r"^\s*[rR][pP]\.?\s?\d",          # baris harga: dicek ulang oleh pola harga
            mask_desc=r"image|gambar|foto",            # "product cover image": teks di foto produk bukan data
            mask_classes=("ImageView",),               # ikon bintang/keranjang terbaca sebagai sampah
            fixups=(
                (r"^[rR][pP]\.? ?(?=\d)", "Rp"),                       # "rp8.000" -> "Rp8.000"
                (r"^(Rp\d)\s(\d)", r"\1\2"),                          # "Rp6 2.704" -> "Rp62.704"
                (r"^(Rp\d{1,3}(?:\.\d{3})+) ?[A-Za-z]{1,3}$", r"\1"),   # "Rp8.000z": ikon di sebelah harga
                # hasil pencarian: harga akhir + ikon + harga coret satu baris ("Rp208.000 58 Rp420.000",
                # skala 2x: "Rp62.70458 Rp150.000" -> angka ikon menempel), ambil harga pertama saja
                (r"^(Rp\d{1,3}(?:\.\d{3})+)\d{0,3}\s+\S.*$", r"\1"),
                # rating kehilangan titik: "k48 3,8 rb terjual" / "48 3," -> "4.8 ..." (ikon bintang terbaca huruf)
                (r"^\W*[A-Za-z]{0,3}\s*([1-5])([0-9])\s+(?=\d)", r"\1.\2 "),
            ),
        ),
    )
