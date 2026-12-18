"""Blibli (aplikasi blibli.mobile.commerce).

Halaman merchant: daftar produk dengan tombol "Urutkan" -> pilihan "Terbaru". Sebagian besar
official store; angka terjual publik paling minim (kadang hanya "Terjual 1,2 rb" atau tidak ada),
sehingga skor Blibli lebih mengandalkan jumlah ulasan dan kemunculan produk baru.
"""
from ..cards import CardRules
from ..guardrails import ScreenState
from .base import MarketplacePlugin, NavStep
from .ui import BLIBLI_UI


def plugin() -> MarketplacePlugin:
    return MarketplacePlugin(
        name="blibli",
        package="blibli.mobile.commerce",
        domains=("blibli.com",),
        # Aplikasi Des 2026: kunjungan pertama ke halaman seller menampilkan panduan "Oke, mengerti"; tab Produk
        # sudah terpilih; tombol urutan = ikon tanpa teks (resource-id layout_sort_chip) yang membuka lembar
        # "Urutkan" (Terlaris/Termurah/Termahal/Terpopuler/Terbaru/Terdekat, langsung berlaku tanpa "Terapkan").
        nav_steps=[
            NavStep(r"^Oke,? mengerti$", optional=True, note="tutup panduan halaman seller (muncul sekali)"),
            NavStep(r"^Produk$", optional=True, note="tab produk merchant"),
            NavStep(r"^(Urutkan|Urutan)$", optional=True, rid=r"layout_sort_chip$", note="buka pilihan urutan"),
            NavStep(r"^Terbaru$", optional=False, note="urutan Terbaru"),
            NavStep(r"^(Terapkan|Simpan)$", optional=True, note="konfirmasi"),
        ],
        # daftar "Semua produk" ada di bawah flash sale, filter, dan kategori: gulir dulu sampai kartu terlihat
        list_anchor=r"^Semua produk$",
        list_scrolls=3,                 # geseran pertama setelah lembar urutan ditutup kadang tertelan
        card_rules=CardRules(
            min_title_len=12,
            ignore_patterns=(r"^(ikuti|mengikuti|chat|info toko)$", r"pengikut", r"^lihat semua",
                             r"^(gratis ongkir|cicilan 0%|bisa cicil)", r"^\d+ produk$", r"^official store",
                             r"^(promo|voucher) ",
                             # aplikasi Des 2026: cicilan "mulai Rp135 rb/bln", lokasi gudang, kartu flash sale
                             # (hanya harga + "Beli sekarang") dan judul hitung mundurnya
                             r"^mulai rp", r"^gudang ", r"^beli sekarang$", r"^berakhir dalam",
                             r"^semua produk$", r"^tambah alamat",            # judul bagian / ajakan isi alamat
                             r"rating seller"),                               # hasil pencarian: rating TOKO
            # semua teks kartu Blibli punya resource-id; judul produk selalu tv_product_name (hasil pencarian juga
            # memuat "Diskon maks. 15rb", nama toko, dsb. yang panjangnya mirip judul)
            title_resource_ids=("tv_product_name",),
            shop_resource_ids=("tv_seller_info",),         # hasil pencarian menampilkan nama toko (model 4)
            ad_patterns=(r"^(ad|ads|iklan|sponsored)$",),
            require_fully_visible=False,
            strike_price_ids=("tv_strike_through_price",),     # "3.299.000", tanpa "Rp"
        ),
        extra_patterns={
            # merchant nonaktif (aplikasi Des 2026): "Seller sedang tidak aktif / Tidak ada produk yang dijual
            # seller ini sekarang" -> langsung dilewati, tanpa menunggu tombol urutan 30 detik
            ScreenState.NOT_FOUND: [r"seller sedang tidak aktif", r"tidak ada produk yang dijual seller"],
        },
        ui=dict(BLIBLI_UI),
    )
