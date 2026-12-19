"""Selector default untuk halaman selain tab Terbaru toko: pencarian, detail produk, daftar ulasan,
pilihan varian/stok, dan halaman depan toko (voucher, flash sale, paket).

Semua berupa regex teks yang terlihat di layar (bukan resource-id), karena teks lebih jarang berubah.
Nilai di sini TEBAKAN AWAL berdasarkan tampilan umum aplikasi; cocokkan dengan HP asli memakai
`python -m radar capture -m <marketplace>` lalu timpa di config: [marketplaces.<nama>.ui].
"""
from __future__ import annotations

COMMON_UI: dict = {
    # ---------------------------------------------------------------- pencarian
    "search_url": "",
    "search_max_pages": 3,

    # ---------------------------------------------------------------- detail produk
    # Toko penjual: teks di dekat tombol "Kunjungi Toko".
    "store_anchor": r"^(kunjungi toko|lihat toko|kunjungi|kunjungi merchant|follow|ikuti)$",   # Tokopedia: "Follow"
    "store_name_ids": [],   # resource-id nama toko di halaman produk (lebih andal dari tombol di sebelahnya)
    "store_ignore": [r"^aktif", r"online", r"pengikut", r"^\d", r"^(ikuti|chat|follow)", r"terakhir",
                     r"^(kota|kab\.?) ", r"produk$", r"penilaian", r"^(star|mall|official)"],
    "product_ignore": [r"^(beli|keranjang|chat|bagikan|favorit)", r"^(rincian|spesifikasi|deskripsi)", r"^pilih",
                       r"^aktif", r"lainnya dari", r"^(penilaian|ulasan)", r"^stoknya", r"kabari saat"],

    # ---------------------------------------------------------------- ulasan (model 1)
    # Dari halaman produk ke daftar ulasan.
    "review_open": [
        {"pattern": r"^lihat semua", "near": r"(penilaian produk|ulasan pembeli|ulasan|rating & ulasan)",
         "scrolls": 3, "note": "tombol Lihat Semua di bagian ulasan"},
    ],
    # Chip filter bintang. {n} diganti 1..5.
    "star_filter": r"^(★\s*)?{n}(\s*bintang|\s*★)?(\s*\([\d.,]+\s*(rb|jt)?\+?\))?$",
    # Tanggal ulasan; Shopee menulis ulasan tahun ini tanpa tahun ("06 Mar"): bentuk itu hanya cocok bila
    # labelnya persis tanggal saja.
    "review_date": (r"(\d{4}-\d{2}-\d{2}(\s+\d{1,2}:\d{2})?|\d+\s+(detik|menit|jam|hari|minggu|bulan|tahun)\s+lalu"
                    r"|^hari ini$|^kemarin$|\d{1,2}\s+(jan|feb|mar|apr|mei|jun|jul|agu|agt|sep|okt|nov|des)\w*\s+\d{4}"
                    r"|^\d{1,2}\s+(jan|feb|mar|apr|mei|jun|jul|agu|agt|sep|okt|nov|des)[a-z]*$)"),
    "review_variant": r"^(?:variasi|varian|variant|tipe)\s*:\s*(.+)$",
    "review_rating": r"(?:^|\s)([1-5])\s*(?:bintang|stars?|/\s*5)|rating\s*:?\s*([1-5])",
    "review_ignore": [r"^membantu", r"^\d+$", r"^(respon|balasan|tanggapan) penjual", r"^lihat (balasan|lainnya|semua)",
                      r"^laporkan", r"^(semua|dengan foto|dengan video|komentar)", r"^\d+\s*(orang )?terbantu",
                      r"^(ulasan|penilaian) (produk|pembeli)", r"^urutkan", r"^filter"],
    "review_end": [r"tidak ada (ulasan|penilaian) lagi", r"^belum ada (ulasan|penilaian)", r"semua ulasan sudah"],
    # Ulasan tambahan dari pembeli yang sama di kartu yang sama (Shopee: "Update Penilaian" + tanggal kedua).
    "review_update": [r"^update (penilaian|ulasan)$", r"^(penilaian|ulasan) (diperbarui|tambahan)$"],

    # ---------------------------------------------------------------- varian & stok (model 5)
    "variant_open": [],     # langkah membuka panel varian bila tidak tampil langsung di halaman produk
    "variant_header": r"^(warna|ukuran|variasi|varian|size|tipe|model|pilihan|isi|rasa|motif)\b",
    # batas bawah daftar chip varian (judul grup lain, jumlah/stok, bagian halaman berikutnya); teks harga juga batas
    "variant_stop": (r"^(stok|jumlah|kuantitas|sisa|deskripsi|detail|spesifikasi|pengiriman|rincian|kunjungi"
                     r"|lihat semua|ulasan|penilaian|produk lainnya)\b"),
    "variant_out": r"(stok habis|habis|tidak tersedia|kosong)",
    "stock_count": [r"stok\s*(?:total)?\s*:?\s*(?:sisa\s*)?(\d[\d.]*)", r"sisa\s+(\d[\d.]*)", r"tersisa\s+(\d[\d.]*)"],
    # Blibli: "(Stok habis)" di samping nama varian terpilih + spanduk "Stoknya lagi habis. Kabari saat stok tersedia"
    "stock_out": r"^\(?\s*(stok habis|habis|stok kosong|barang habis|tidak tersedia)\b|^stoknya (lagi |sedang )?habis",
    "stock_in": r"^stok tersedia$",     # Tokopedia: varian ada, jumlahnya tidak ditampilkan (angka hanya saat menipis)
    "variant_close": [],    # tombol tutup panel varian (default: tombol kembali)

    # ---------------------------------------------------------------- promo toko (model 6)
    "voucher": r"(voucher|kupon|diskon|potongan|cashback)\s+(rp\s?[\d.,]+\s*(rb|k)?|\d{1,2}\s*%)",
    "voucher_min": r"min(?:\.|imal)?\s*(?:belanja|blj|pembelian|transaksi)\s*rp\s?([\d.,]+\s*(?:rb|k|jt)?)",
    "voucher_max": r"maks(?:\.|imal)?\s*(?:diskon|potongan)?\s*rp\s?([\d.,]+\s*(?:rb|k|jt)?)",
    # "flash_sale" dengan garis bawah: Shopee hanya menandai blok flash sale lewat ID
    # (content-desc "shop_page_shop_tab_flash_sale_ongoing_session"); judulnya gambar
    "flash_sale": r"(flash[ _]?sale|promo kilat|flash deals?|kejar diskon|serba kilat)",
    "countdown": r"(\d{1,2})\s*:\s*(\d{2})\s*:\s*(\d{2})",      # Blibli: "08 : 00 : 32"
    "flash_upcoming": r"(segera|dimulai|mulai)\s*(pukul|jam)?\s*(\d{1,2})[.:](\d{2})",
    # paket diskon per produk: Shopee "Pilih 3, diskon 3%", "Beli 2 diskon 5%" (dicek sebelum pola voucher)
    "bundle_deal": r"^(pilih|beli)\s*\d+\s*(pcs|item|barang)?\s*,?\s*(diskon|hemat)\s*(?P<pct>\d{1,2})\s*%",
    "bundle": (r"(paket|bundl|kombo|combo|beli\s*\d+\s*(gratis|free)\s*\d+|buy\s*\d+\s*get\s*\d+|"
               r"isi\s*\d+|\d+\s*pcs|hemat\s+beli|beli banyak|grosir)"),
    "gift": r"(gratis|free|bonus|hadiah)\b(?!\s*ongkir)",
}

SHOPEE_UI: dict = {
    "search_url": "https://shopee.co.id/search?keyword={q}",
    # Aplikasi 3.87 (Des 2026): bagian ulasan di halaman produk tanpa tombol "Lihat Semua"; judul bagiannya
    # ("4.8 ★ Penilaian Produk (19,4RB)") yang dibuka. Daftar "Penilaian & Ulasan": filter "Bintang" membuka popup
    # pilihan select_star_1..5 + "OK"; satu bintang per kali (memilih baris lain menggantikan pilihan sebelumnya;
    # tombolnya lalu bertuliskan "1 Bintang (59)"). Rating tiap ulasan berupa ikon icon_star1..5. Tiap ulasan satu
    # kartu rating_card (dibaca & digulir per kartu); nama pengguna (author_username) tidak disimpan.
    "review_open": [{"pattern": r"^Penilaian Produk$", "scrolls": 3, "note": "judul bagian ulasan"}],
    "star_select": {"open": {"pattern": r"^Bintang$", "rid": r"star_filter$"},
                    "pick": {"pattern": "", "rid": r"select_star_{n}$"},
                    "confirm": {"pattern": r"^OK$"}},
    "review_rating_id": r"icon_star(\d)$",
    "review_ignore_ids": ["author_username"],
    "review_card_id": r"rating_card$",
    "store_name_ids": ["labelShopUserName"],       # bagian toko ±1 layar di bawah judul ("NAMA TOKO" + "Kunjungi")
    # Model 5: varian tampil langsung di halaman produk sebagai deretan FOTO tanpa teks; namanya terbaca setelah
    # dipilih ("Warna: Navy"). Angka stok hanya ada di panel tombol Beli/Keranjang (tidak pernah dibuka).
    "variant_open": [],
}

TOKOPEDIA_UI: dict = {
    "search_url": "https://www.tokopedia.com/search?q={q}",
    "review_open": [{"pattern": r"^lihat semua", "near": r"(ulasan pembeli|ulasan|rating & ulasan)", "scrolls": 3}],
    # Model 4: bagian toko di halaman produk tanpa teks (OCR), tombol "Follow" sering tak terbaca: nama toko = baris
    # di atas lokasi toko bila di bawahnya ada ciri bagian toko (lihat parse_store_name)
    "store_below_hint": r"(total barang|rating toko)",
    # Model 5: baris "6 Warna ›" membuka panel "Pilih varian" (chip bernama, "Jumlah: Stok tersedia"/"Sisa N",
    # varian kosong -> tombol "Stok Habis"). Teksnya sendiri yang diketuk: kontainernya juga memuat deretan foto.
    "variant_open": [{"pattern": r"^\d+\s+(warna|ukuran|varian|pilihan|model|tipe|motif|rasa|size)\b",
                      "optional": True, "scrolls": 1, "self_tap": True, "note": "baris 'N Warna' di halaman produk"}],
}

BLIBLI_UI: dict = {
    "search_url": "https://www.blibli.com/cari/{q}",
    # logo "Flash sale" berupa gambar; teksnya hanya "Berakhir dalam" + hitung mundur di sebelahnya
    "flash_sale": r"(flash[ _]?sale|promo kilat|flash deals?|kejar diskon|serba kilat|^berakhir dalam$)",
    "review_open": [{"pattern": r"^(lihat semua|semua ulasan)", "near": r"(ulasan|review)", "scrolls": 3}],
    "store_name_ids": ["tv_supplier_name"],        # tanpa tombol "Kunjungi"; hasil pencarian juga memuat nama toko
    # Model 5: chip varian bernama langsung di halaman produk ("Warna: graphite" + chip graphite/olive/...).
    "variant_open": [],
}
