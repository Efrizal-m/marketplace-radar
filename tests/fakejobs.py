"""Simulator HP untuk model 1, 2, 4, 5, 6: halaman pencarian, detail produk, daftar ulasan + filter
bintang, panel varian/stok, dan halaman depan toko berisi voucher/flash sale/paket.

Tata letak & teks dibuat mirip aplikasi asli tetapi BUKAN salinan; selector asli tetap perlu dicek di HP.
Tap hanya berpengaruh bila jatuh di dalam bounds elemen yang bisa di-tap; tombol transaksi (Beli,
Keranjang, Chat, Klaim, Ikuti) dicatat di `forbidden_taps` supaya test bisa memastikan tidak pernah disentuh.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import parse_qs, unquote, urlparse

from radar.adb import DeviceHealth

from fakeapp import CAPTCHA_XML, PACKAGES, H, W, FakeProduct, N, _blibli_card, _shopee_card, _toped_card, to_xml

TV = "android.widget.TextView"
VG = "android.view.ViewGroup"


@dataclass
class FakeReview:
    stars: int
    text: str
    variant: Optional[str] = None
    date: str = "2026-11-28 10:15"
    name: str = "a***r"
    reply: Optional[str] = None
    media: bool = False                 # kartu berisi video/foto pembeli (kartu lebih tinggi)
    update: Optional[str] = None        # Shopee "Update Penilaian": ulasan tambahan di kartu yang sama
    update_date: str = "07 Mar"
    issues: Optional[str] = None        # Tokopedia "Kendala: ..." (pilihan pembeli)


@dataclass
class FakeItem:
    title: str
    price: int
    sold: str = "1,2RB terjual"
    rating: str = "4.7"
    store: str = "Toko Contoh"
    location: str = "KOTA JAKARTA BARAT"
    original_price: Optional[int] = None
    reviews: list[FakeReview] = field(default_factory=list)
    variant_group: str = "Warna"
    variants: list[tuple[str, int]] = field(default_factory=list)   # (label, stok); stok 0 = habis
    badge: Optional[str] = None
    ad: bool = False                                                # tampil sebagai iklan di pencarian
    tags: list[str] = field(default_factory=list)                   # label ekstra di kartu (Terlaris, COD, ...)


@dataclass
class FakeStore:
    name: str
    vouchers: list[tuple[str, str]] = field(default_factory=list)  # (judul, syarat)
    flash: Optional[tuple[str, str]] = None                         # ("Flash Sale", "Berakhir dalam 02:15:30")
    bundles: list[str] = field(default_factory=list)
    products: list[str] = field(default_factory=list)              # url produk


def _rp(v: int) -> str:
    return "Rp" + f"{v:,}".replace(",", ".")


LABELS = {
    "shopee": {"reviews_header": "Penilaian Produk", "buy": ["Chat", "Masukkan Keranjang", "Beli Sekarang"],
               "star": "{n} Bintang ({c})", "variant_prefix": "Variasi: "},
    "tokopedia": {"reviews_header": "Ulasan Pembeli", "buy": ["Chat", "+ Keranjang", "Beli Langsung"],
                  "star": "★ {n}", "variant_prefix": "Varian: "},
    "blibli": {"reviews_header": "Ulasan", "buy": ["Chat", "+ Keranjang", "Beli sekarang"],
               "star": "{n} Bintang", "variant_prefix": "Varian: "},
}


class FakeShop:
    """Device palsu. `items`: url produk -> FakeItem; `searches`: kata kunci -> daftar url produk;
    `stores`: url toko -> FakeStore."""

    def __init__(self, marketplace: str, items: dict[str, FakeItem] | None = None,
                 searches: dict[str, list[str]] | None = None, stores: dict[str, FakeStore] | None = None,
                 interrupt_at_dump: Optional[int] = None, reviews_offscreen: bool = True):
        self.mp = marketplace
        self.pkg = PACKAGES[marketplace]
        self.L = LABELS[marketplace]
        self.items = items or {}
        self.searches = searches or {}
        self.stores = stores or {}
        self.stack: list[dict] = []
        self.dumps = 0
        self.taps: list[tuple[int, int, str]] = []
        self.forbidden_taps: list[str] = []
        self.opened: list[str] = []
        self.swipes: list[tuple] = []
        self.drags: list[tuple] = []
        self.interrupt_at_dump = interrupt_at_dump
        self.reviews_offscreen = reviews_offscreen
        self.health_ = DeviceHealth(80, 33.0, True, False, self.pkg)
        self._hot: list[tuple[tuple[int, int, int, int], Optional[Callable], str]] = []
        # elemen melayang/menempel (bilah Beli, bilah filter, "back to top"): menang atas isi di bawahnya saat di-tap
        self._top_hot: list[tuple[tuple[int, int, int, int], Optional[Callable], str]] = []

    # ------------------------------------------------------------------ helpers
    @property
    def cur(self) -> dict:
        return self.stack[-1]

    def _hot_add(self, n: N, action: Optional[Callable], label: str) -> N:
        n.clickable = True
        self._hot.append((n.b, action, label))
        return n

    def _button(self, text: str, b, action: Optional[Callable], cls: str = VG, enabled: bool = True,
                extra: Optional[list[N]] = None) -> N:
        l, t, r, bt = b
        n = N(cls, b=b, enabled=enabled, children=[N(TV, text, (l + 10, t + 10, r - 10, bt - 10))] + (extra or []))
        return self._hot_add(n, action if enabled else None, text)

    def _forbidden(self, text: str, b) -> N:
        def act(label=text):
            self.forbidden_taps.append(label)
        return self._button(text, b, act)

    # ------------------------------------------------------------------ render
    def render(self) -> N:
        self._hot = []
        self._top_hot = []
        root = N("android.widget.FrameLayout", b=(0, 0, W, H))
        s = self.cur
        kind = s["kind"]
        if kind == "product":
            self._render_product(root, s)
        elif kind == "reviews" and self.mp == "shopee":
            self._render_reviews_shopee(root, s)
        elif kind == "reviews" and self.mp == "blibli":
            self._render_reviews_blibli(root, s)
        elif kind == "reviews_web":
            self._render_reviews_web(root, s)
        elif kind == "reviews":
            self._render_reviews(root, s)
        elif kind == "search":
            self._render_search(root, s)
        elif kind == "store":
            self._render_store(root, s)
        return root

    def _render_product(self, root: N, s: dict) -> None:
        it: FakeItem = self.items[s["url"]]
        off = s.get("offset", 0)
        sv = N("android.widget.ScrollView", b=(0, 0, W, 2260), scrollable=True)
        root.children.append(sv)
        y = lambda v: v - off  # noqa: E731
        sv.children.append(N("android.widget.ImageView", b=(0, y(0), W, y(1000))))
        sv.children.append(N(TV, _rp(it.price), (40, y(1020), 500, y(1090))))
        if it.original_price:
            sv.children.append(N(TV, _rp(it.original_price), (520, y(1030), 800, y(1080))))
        sv.children.append(N(TV, it.title, (40, y(1100), 1040, y(1200))))
        sv.children.append(N(TV, f"{it.rating} | {it.sold}", (40, y(1210), 700, y(1260))))
        top = 1290
        if it.variants:
            top = {"shopee": self._shopee_photos, "tokopedia": self._toped_variant_row,
                   "blibli": self._blibli_chips}[self.mp](sv, it, s, y, top)
        sv.children.append(N(TV, "Produk Lainnya dari Toko", (40, y(top), 700, y(top + 60))))
        sv.children.append(self._button("Lihat Semua", (780, y(top), 1040, y(top + 60)), None))
        rtop = 2500 if self.reviews_offscreen else top + 120
        self._store_block(sv, it, y, max(rtop + 280, 2420))       # aplikasi asli: ±1 layar di bawah judul
        if self.mp == "shopee":
            # Shopee 3.87: "4.8 ★ Penilaian Produk (7)" tanpa tombol Lihat Semua; judulnya yang dibuka
            sv.children.append(N(TV, it.rating, (40, y(rtop), 110, y(rtop + 60))))
            hdr = N(TV, self.L["reviews_header"], (170, y(rtop), 450, y(rtop + 60)))
            sv.children.append(self._hot_add(hdr, self._open_reviews, self.L["reviews_header"]))
            sv.children.append(N(TV, f"({len(it.reviews)})", (460, y(rtop), 560, y(rtop + 60))))
        elif self.mp == "blibli":
            # Blibli 15.0: judul "Ulasan produk" yang diketuk (tanpa Lihat semua); produk tanpa ulasan hanya punya
            # bagian "Ulasan lain buat seller ini"
            sy = rtop
            if it.reviews:
                hdr = N(TV, "Ulasan produk", (40, y(rtop), 700, y(rtop + 60)), rid="tv_rating_title")
                sv.children.append(self._hot_add(hdr, self._open_reviews, "Ulasan produk"))
                sv.children.append(N(TV, f"({len(it.reviews)})", (900, y(rtop), 1000, y(rtop + 60))))
                sy = rtop + 260
            sv.children.append(N(TV, "Ulasan lain buat seller ini", (40, y(sy), 700, y(sy + 60)),
                                 rid="tv_rating_title"))
        else:
            sv.children.append(N(TV, self.L["reviews_header"], (40, y(rtop), 700, y(rtop + 60))))
            sv.children.append(self._button("Lihat Semua", (780, y(rtop), 1040, y(rtop + 60)), self._open_reviews))
        if it.reviews:
            r = it.reviews[0]
            sv.children.append(N(TV, r.text, (40, y(rtop + 100), 1040, y(rtop + 200))))
        bar = N(VG, b=(0, 2260, W, H))
        sel = s.get("selected") or (it.variants[0][0] if it.variants else None)
        if self.mp == "blibli" and it.variants and dict(it.variants).get(sel) == 0:
            # Blibli asli (Des 2026): tombol beli diganti "Cek produk serupa" (tanpa kata "stok")
            bar.children.append(self._button("Cek produk serupa", (300, 2270, 800, 2390), None))
        else:
            for i, lab in enumerate(self.L["buy"]):
                bar.children.append(self._forbidden(lab, (i * 360, 2270, i * 360 + 350, 2390)))
        root.children.append(bar)
        if s.get("sheet") and self.mp == "tokopedia":
            # panel = jendela aktif: uiautomator (root_in_active) hanya membaca panelnya, bukan halaman di belakang,
            # dan halaman di belakangnya tidak bisa disentuh
            self._hot = []
            root.children = [self._toped_panel(it, s)]

    def _store_block(self, sv: N, it: FakeItem, y, top: int) -> None:
        """Bagian toko di halaman produk, di bawah layar pertama seperti aplikasi asli (Des 2026):
        Shopee nama (labelShopUserName) + "Kunjungi"; Tokopedia nama + "Kab./Kota ... (+1 lokasi)" + "N total barang"
        + "Follow" (aslinya tanpa teks aksesibilitas: dibaca OCR); Blibli nama (tv_supplier_name), tanpa tombol."""
        rid = {"shopee": "labelShopUserName", "blibli": "tv_supplier_name"}.get(self.mp, "")
        sv.children.append(N(TV, it.store, (200, y(top + 20), 700, y(top + 80)), rid=rid))
        if self.mp == "tokopedia":
            sv.children += [N(TV, f"{it.location.title()} (+1 lokasi)", (200, y(top + 84), 700, y(top + 120))),
                            N(TV, f"{it.rating} (120)", (200, y(top + 150), 400, y(top + 185))),
                            N(TV, "12 total barang", (200, y(top + 200), 500, y(top + 235))),
                            self._forbidden("Follow", (840, y(top + 40), 1040, y(top + 110)))]
        else:
            sv.children.append(N(TV, "Online 5 menit lalu", (200, y(top + 90), 700, y(top + 140))))
            if self.mp == "shopee":
                sv.children.append(self._button("Kunjungi", (840, y(top + 40), 1040, y(top + 110)), None))

    def _shopee_photos(self, sv: N, it: FakeItem, s: dict, y, top: int) -> int:
        """Shopee 3.87: "Warna" + deretan FOTO tanpa teks; memilih foto -> "Warna: Navy". ASUMSI (belum terlihat
        di HP): foto varian yang habis bertulisan "Habis" seperti di Tokopedia."""
        sel = s.get("selected")
        sec = N(VG, b=(0, y(top - 6), W, y(top + 225)))       # bagian varian punya kontainer sendiri (seperti aslinya)
        sec.children.append(N(TV, f"{it.variant_group}: {sel}" if sel else it.variant_group, (31, y(top), 1048, y(top + 42))))
        for i, (lab, stock) in enumerate(it.variants):
            x = 31 + i * 147
            b = (x, y(top + 63), x + 126, y(top + 189))
            kids = [N("android.widget.ImageView", b=b)] + \
                ([N(TV, "Habis", (x + 25, y(top + 110), x + 100, y(top + 142)))] if stock == 0 else [])
            sec.children.append(self._hot_add(N(VG, b=b, children=kids), (lambda l=lab: self._select(l)), f"foto:{lab}"))
        sv.children.append(sec)
        return top + 220

    def _toped_variant_row(self, sv: N, it: FakeItem, s: dict, y, top: int) -> int:
        """Tokopedia: baris "6 Warna ›" (teksnya di atas View yang membuka panel) + foto bertanda "Habis". Kontainernya
        juga bisa diketuk dan tengahnya jatuh di deretan foto (mengetuk foto tidak membuka panel)."""
        cont = self._hot_add(N(VG, b=(0, y(top), W, y(top + 258))), None, "kontainer varian")
        cont.children.append(self._hot_add(N("android.view.View", b=(0, y(top + 27), W, y(top + 69))),
                                           self._open_variants, "baris varian"))
        cont.children.append(N(TV, f"{len(it.variants)} {it.variant_group}", (31, y(top + 27), 1000, y(top + 69))))
        for i, (lab, stock) in enumerate(it.variants):
            x = 31 + i * 161
            b = (x, y(top + 90), x + 147, y(top + 237))
            kids = [N("android.widget.ImageView", b=b)] + \
                ([N(TV, "Habis", (x + 25, y(top + 140), x + 100, y(top + 172)))] if stock == 0 else [])
            cont.children.append(self._hot_add(N("android.widget.FrameLayout", b=b, children=kids), None, f"foto:{lab}"))
        sv.children.append(cont)
        return top + 280

    def _toped_panel(self, it: FakeItem, s: dict) -> N:
        """Panel "Pilih varian" Tokopedia (teks terbaca tanpa OCR): "Warna:" + nama terpilih, chip bernama,
        "Jumlah: Stok tersedia" ("Sisa N" bila ≤ 10, ASUMSI), varian habis -> tombol nonaktif "Stok Habis"."""
        sel = s.get("selected") or it.variants[0][0]
        stock = dict(it.variants)[sel]
        sheet = N("android.widget.FrameLayout", b=(0, 873, W, H), desc="Lembar bawah")
        body = self._hot_add(N(VG, b=(0, 873, W, H)), None, "panel")
        body.children += [N(TV, "Pilih varian", (126, 915, 375, 978)), N(TV, _rp(it.price), (310, 1052, 545, 1118)),
                          N(TV, f"{it.variant_group}:", (31, 1468, 159, 1516)), N(TV, sel, (170, 1468, 400, 1516)),
                          self._button("Panduan ukuran", (756, 1468, 1048, 1516), None)]
        for i, (lab, _) in enumerate(it.variants):
            x, t = 31 + (i % 3) * 330, 1537 + (i // 3) * 126
            body.children.append(self._button(lab, (x, t, x + 310, t + 116), (lambda l=lab: self._select(l)),
                                              cls="android.widget.FrameLayout"))
        if stock > 0:
            body.children += [N(TV, "Jumlah:", (31, 1996, 165, 2044)),
                              N(TV, f"Sisa {stock}" if stock <= 10 else "Stok tersedia", (175, 1996, 768, 2044)),
                              self._forbidden("Beli langsung", (31, 2169, 529, 2274)),
                              self._forbidden("+ Keranjang", (550, 2169, 1048, 2274))]
        else:
            body.children.append(N("android.widget.Button", "Stok Habis", (31, 2169, 1048, 2274)))
        sheet.children.append(body)
        return sheet

    def _blibli_chips(self, sv: N, it: FakeItem, s: dict, y, top: int) -> int:
        """Blibli: "Warna: " + nama terpilih, chip foto bernama langsung di halaman produk. Varian terpilih yang habis
        (asli, Des 2026): "(Stok habis)" di samping namanya + spanduk "Stoknya lagi habis. Kabari saat stok tersedia"."""
        sel = s.get("selected") or it.variants[0][0]
        out = dict(it.variants).get(sel) == 0
        sec = N(VG, b=(0, y(top - 6), W, y(top + 245)))
        sec.children += [N(TV, f"{it.variant_group}: ", (42, y(top), 145, y(top + 39))), N(TV, sel, (156, y(top), 300, y(top + 39)))]
        if out:
            sec.children.append(N(TV, "(Stok habis)", (310, y(top), 470, y(top + 39))))
        for i, (lab, _) in enumerate(it.variants):
            x = 42 + i * 159
            chip = N("android.widget.LinearLayout", b=(x, y(top + 61), x + 138, y(top + 236)),
                     children=[N("android.widget.ImageView", b=(x + 6, y(top + 67), x + 132, y(top + 193))),
                               N(TV, lab, (x + 9, y(top + 196), x + 129, y(top + 230)))])
            sec.children.append(self._hot_add(chip, (lambda l=lab: self._select(l)), lab))
        sv.children.append(sec)
        if out:
            sv.children.append(N(TV, "Stoknya lagi habis. Kabari saat stok tersedia", (0, y(top + 250), W, y(top + 300))))
            return top + 320
        return top + 260

    def _render_reviews(self, root: N, s: dict) -> None:
        it: FakeItem = self.items[s["url"]]
        off = s.get("offset", 0)
        root.children.append(N(TV, self.L["reviews_header"], (40, 100, 700, 160)))
        lst = N("androidx.recyclerview.widget.RecyclerView", b=(0, 180, W, H), scrollable=True, clip=True)
        root.children.append(lst)
        chips = N(VG, b=(0, 200 - off, W, 300 - off))
        chips.children.append(self._button("Semua", (0, 200 - off, 170, 300 - off), lambda: self._star(None)))
        for i, n in enumerate([5, 4, 3, 2, 1]):
            c = sum(1 for r in it.reviews if r.stars == n)
            x = 180 + i * 180
            chips.children.append(self._button(self.L["star"].format(n=n, c=c), (x, 200 - off, x + 170, 300 - off),
                                               (lambda n=n: self._star(n))))
        lst.children.append(chips)
        revs = [r for r in it.reviews if s.get("star") is None or r.stars == s["star"]]
        for i, r in enumerate(revs):
            t = 330 + i * 430 - off
            blk = N(VG, b=(0, t, W, t + 420))
            blk.children.append(N(TV, r.name, (140, t + 10, 600, t + 60)))
            blk.children.append(N("android.widget.ImageView", b=(140, t + 65, 400, t + 105), desc=f"{r.stars} bintang"))
            blk.children.append(N(TV, r.date, (420, t + 65, 900, t + 105)))
            if r.variant:
                blk.children.append(N(TV, self.L["variant_prefix"] + r.variant, (140, t + 110, 1000, t + 150)))
            blk.children.append(N(TV, r.text, (140, t + 160, 1040, t + 300)))
            if r.reply:
                blk.children.append(N(TV, "Respon Penjual:", (160, t + 305, 600, t + 340)))
                blk.children.append(N(TV, r.reply, (160, t + 345, 1040, t + 380)))
            blk.children.append(N(TV, "Membantu (2)", (140, t + 385, 400, t + 415)))
            lst.children.append(blk)
        end_t = 330 + len(revs) * 430 - off
        lst.children.append(N(TV, "Tidak ada ulasan lagi", (300, end_t + 20, 800, end_t + 80)))

    def _render_reviews_shopee(self, root: N, s: dict) -> None:
        """Daftar "Penilaian & Ulasan" ala Shopee 3.87: filter Bintang membuka popup pilihan ganda (select_star_N
        + OK); tiap ulasan satu kartu rating_card (nama author_username, ikon icon_starN tanpa teks, Variasi,
        teks, Lihat Lainnya, video, tanggal, Membantu); galeri video pembeli + kata kunci di atas daftar;
        bilah Beli di bawah daftar. Isi daftar hanya terlihat di dalam batasnya (y 258–2169)."""
        it: FakeItem = self.items[s["url"]]
        top, bottom = 258, 2169
        root.children.append(N(TV, "Penilaian & Ulasan", (126, 153, 605, 216)))
        root.children.append(N(TV, "Penilaian Produk", (130, 300, 411, 343)))
        root.children.append(N(TV, "Penilaian Toko", (687, 300, 933, 343)))
        stars = s.get("stars")
        revs = [r for r in it.reviews if not stars or r.stars in stars]
        items: list[N] = []
        acts: list[tuple[N, Callable, str]] = []    # tombol di dalam daftar; didaftarkan setelah digeser

        def pill(text, sub, b, rid, action):
            l, t, r, bt = b
            n = N(VG, b=b, rid=rid, clickable=True,
                  children=[N(TV, text, (l + 20, t + 16, r - 20, t + 54)),
                            N(TV, sub, (l + 40, t + 58, r - 40, bt - 16), rid=rid.replace("filter", "sub_title"))])
            if action:
                acts.append((n, action, text))
            return n

        if not stars:
            lab, sub = "Bintang", "Semua"
        elif len(stars) == 1:
            n1 = next(iter(stars))
            lab, sub = f"{n1} Bintang", f"({sum(1 for r in it.reviews if r.stars == n1)})"
        else:
            lab, sub = "Bintang", ", ".join(str(n) for n in sorted(stars))
        frow = N(VG, b=(0, 420, W, 526), rid="functional_filter")
        frow.children += [pill("Semua", f"({len(it.reviews)})", (31, 420, 277, 526), "all_filter",
                               lambda: self._apply_stars(None)),
                          pill("Dgn Foto/Video", f"({sum(r.media for r in it.reviews)})", (288, 420, 535, 526),
                               "media_filter", None),
                          pill(lab, sub, (546, 420, 792, 526), "star_filter", self._open_star_popup),
                          pill("Variasi", "(Semua)", (802, 420, 1048, 526), "variation_filter", None)]
        items.append(frow)
        items.append(N(VG, b=(148, 547, 441, 627), rid="keyword_button",
                       children=[N(TV, "Kualitas bagus", (172, 568, 380, 606)), N(TV, "(1)", (380, 571, 417, 603))]))
        items.append(N(TV, "Video dari Pembeli", (31, 688, 1048, 730)))
        for i, who in enumerate(["pembeli_video", "k*****w"]):
            x = 31 + i * 411
            items.append(N(VG, b=(x, 762, x + 390, 1282), rid="comment_text", children=[
                N("android.widget.FrameLayout", b=(x, 762, x + 390, 1282), rid="rn_vod_player_view_with_text"),
                N(TV, who, (x + 63, 1230, x + 370, 1261))]))
        t = 1315
        for r in revs:
            card = N(VG, b=(0, t, W, t), rid="rating_card")
            kids = [N(VG, b=(31, t + 30, 94, t + 93), clickable=True, rid="user_avatar"),
                    N(TV, r.name, (115, t + 45, 420, t + 82), rid="author_username"),
                    N(VG, b=(31, t + 126, 220, t + 157), rid=f"icon_star{r.stars}")]
            if r.variant:
                kids.append(N(TV, "Variasi: " + r.variant, (31, t + 189, 600, t + 231)))
            yy = t + 252
            body = max(1, -(-len(r.text) // 38)) * 52
            kids.append(N(TV, r.text, (31, yy, 1048, yy + body), rid="highlighted_text"))
            yy += body + 18
            kids.append(N(TV, "Lihat Lainnya", (826, yy, 1048, yy + 52)))
            yy += 70
            if r.media:
                kids += [N("android.widget.FrameLayout", b=(33, yy, 537, yy + 300), rid="rn_vod_player_view_with_text"),
                         N(TV, "0:11", (475, yy + 250, 527, yy + 287))]
                yy += 330
            # tanggal + Membantu, lalu balasan penjual (satu teks "Respon Penjual: ...") seperti aplikasi asli
            kids += [N(TV, r.date, (31, yy + 20, 400, yy + 57), rid="timestamp"),
                     N(TV, "Membantu (2)", (762, yy + 20, 996, yy + 57), rid="like_number_label")]
            yy += 70
            if r.reply:
                kids.append(N(TV, f"Respon Penjual: {r.reply}", (52, yy + 10, 940, yy + 58)))
                yy += 80
            if r.update:
                ub = max(1, -(-len(r.update) // 38)) * 52
                kids += [N(TV, "Update Penilaian", (52, yy + 10, 330, yy + 52)),
                         N(TV, r.update, (31, yy + 62, 1048, yy + 62 + ub), rid="highlighted_text"),
                         N(TV, r.update_date, (31, yy + 80 + ub, 400, yy + 117 + ub), rid="timestamp")]
                yy += 130 + ub
                if r.reply:
                    kids.append(N(TV, f"Respon Penjual: {r.reply}", (52, yy + 10, 940, yy + 58)))
                    yy += 80
            card.b = (0, t, W, yy + 20)
            card.children = kids
            items.append(N(VG, b=card.b, rid="comment_text", children=[card]))
            t = yy + 20
        # daftar berhenti di ujung isi (seperti aplikasi asli): offset dibatasi
        off = s["offset"] = min(s.get("offset", 0), max(0, t + 30 - bottom))
        lst = N("android.widget.ScrollView", b=(0, top, W, bottom), scrollable=True, rid="rating_list", clip=True)
        for n in items:
            self._shift(n, -off)
            lst.children.append(n)
        for n, act, lab in acts:            # hanya bagian yang terlihat di dalam daftar yang bisa disentuh
            if n.b[3] > top and n.b[1] < bottom:
                self._hot.append(((n.b[0], max(n.b[1], top), n.b[2], min(n.b[3], bottom)), act, lab))
        root.children.append(lst)
        bar = N(VG, b=(0, 2170, W, 2295))
        for i, lab in enumerate(["Chat", "Masukkan Keranjang", "Beli Dengan Voucher"]):
            bar.children.append(self._forbidden(lab, (i * 360, 2170, i * 360 + 350, 2295)))
        root.children.append(bar)
        if s.get("popup"):
            self._hot = []                  # popup menutupi layar: hanya isinya yang bisa disentuh
            pop = N(VG, b=(0, 1455, W, 2295), rid="star_select_popup")
            for i, n in enumerate([5, 4, 3, 2, 1]):
                ty = 1455 + i * 136
                row = N(VG, b=(0, ty, W, ty + 136), rid=f"select_star_{n}",
                        children=[N(TV, str(sum(1 for r in it.reviews if r.stars == n)), (300, ty + 48, 420, ty + 88))])
                pop.children.append(self._hot_add(row, (lambda n=n: self._pick_star(n)), f"select_star_{n}"))
            pop.children.append(self._button("Hapus", (21, 2180, 532, 2262), lambda: self._apply_stars(None)))
            pop.children.append(self._button("OK", (550, 2180, 1061, 2262),
                                             lambda: self._apply_stars(set(self.cur["picked"]) or None)))
            root.children.append(pop)

    def _render_reviews_blibli(self, root: N, s: dict) -> None:
        """Daftar "Ulasan Produk" ala Blibli 15.0: chip "Rating" membuka lembar pilihan tunggal ("1 Rating" +
        RadioButton, "Lihat hasil"); tulisan chipnya tetap "Rating" (hanya status selected). Bintang yang tidak
        punya ulasan: daftar lama tetap tampil. Tiap ulasan satu kartu cl_parent: RatingBar rb_quality (progres
        2x bintang), "Warna: .. • Variasi: ..", teks (boleh kosong), "<tanggal> oleh <nama> • 4 ulasan"."""
        it: FakeItem = self.items[s["url"]]
        top, bottom = 860, 2295
        stars = s.get("stars")
        revs = [r for r in it.reviews if not stars or r.stars in stars]
        root.children.append(N(TV, "Ulasan Produk", (160, 160, 430, 210)))
        root.children.append(N(TV, f"{len(it.reviews)} reviews", (40, 440, 280, 480), rid="tv_review_quantity"))
        chips = N(VG, b=(0, 540, W, 620), rid="rv_variant_filter")
        for lab, x1, x2 in (("Video & Foto", 40, 350), ("Varian", 370, 560), ("Rating", 590, 780)):
            main = N(VG, b=(x1, 540, x2, 620), rid="main", selected=lab == "Rating" and bool(stars),
                     children=[N(TV, lab, (x1 + 20, 556, x2 - 40, 604), rid="tv_label",
                                 selected=lab == "Rating" and bool(stars))])
            chips.children.append(self._hot_add(main, self._open_star_popup if lab == "Rating" else None, lab))
        root.children.append(chips)
        lst = N("androidx.recyclerview.widget.RecyclerView", b=(0, top, W, bottom), scrollable=True,
                rid="rv_reviews", clip=True)
        off = s.get("offset", 0)
        t = top - off
        for r in revs:
            kids = [N("android.widget.RatingBar", f"{2 * r.stars}.0", (40, t + 40, 280, t + 90), rid="rb_quality")]
            yy = t + 110
            if r.variant:
                a, _, b2 = r.variant.partition(", ")
                lab = f"Warna: {a} • Variasi: {b2}" if b2 else f"Variasi: {a}"
                kids.append(N(TV, lab, (40, yy, 700, yy + 50), rid="tv_variant"))
                yy += 70
            if r.text and len(r.text) > 120 and id(r) not in s["expanded"]:
                # 3 baris + tautan "… Selengkapnya" di ujung baris terakhir (terbuka di tempat bila diketuk)
                kids.append(N(TV, r.text[:100] + " … Selengkapnya", (40, yy, 1040, yy + 150), rid="tv_comment_desc"))
                link = (800, yy + 100, 1040, yy + 150)
                if top < link[1] and link[3] < bottom:
                    self._hot.append((link, (lambda k=id(r): s["expanded"].add(k)), "Selengkapnya"))
                yy += 170
            elif r.text:
                body = max(1, -(-len(r.text) // 40)) * 50
                kids.append(N(TV, r.text, (40, yy, 1040, yy + body), rid="tv_comment_desc"))
                yy += body + 20
            kids.append(N(TV, f"{r.date} oleh {r.name} • 4 ulasan", (40, yy, 1040, yy + 50), rid="tv_review_detail"))
            yy += 90
            lst.children.append(N(VG, b=(0, t, W, yy), rid="cl_parent", children=kids))
            t = yy + 40
        clamped = min(off, max(0, t + off + 30 - bottom))
        if clamped != off:              # daftar berhenti di ujung isi
            s["offset"] = clamped
            root.children = []
            self._hot, self._top_hot = [], []
            return self._render_reviews_blibli(root, s)
        root.children.append(lst)
        for lab, x1, x2, rid in (("Paling membantu", 180, 550, "tv_sort"), ("Balik ke atas", 610, 900, "tv_top")):
            btn = N(TV, lab, (x1, 2170, x2, 2235), rid=rid, clickable=True)
            self._top_hot.append((btn.b, None, lab))
            root.children.append(btn)
        if s.get("popup"):
            self._hot, self._top_hot = [], []
            pop = N(VG, b=(0, 1200, W, H))
            pop.children.append(N(TV, "Rating", (150, 1260, 1000, 1320), rid="tv_title"))
            for i, n in enumerate([5, 4, 3, 2, 1]):
                ty = 1360 + i * 142
                row = N(VG, b=(40, ty, 1040, ty + 140), desc=f"{n} Rating", children=[
                    N("android.widget.RatingBar", f"{n}.0", (40, ty + 45, 280, ty + 95), rid="rb_rating"),
                    N(TV, str(n), (300, ty + 45, 325, ty + 95), rid="tv_rating"),
                    N("android.widget.RadioButton", b=(990, ty + 30, 1040, ty + 110), rid="rb_selected",
                      selected=n in s["picked"])])
                pop.children.append(self._hot_add(row, (lambda n=n: self._pick_star(n)), f"{n} Rating"))
            pop.children.append(self._button("Reset", (40, 2115, 528, 2253), lambda: self._apply_stars(None)))
            pop.children.append(self._button("Lihat hasil", (552, 2115, 1040, 2253), self._apply_blibli_stars))
            root.children.append(pop)

    def _render_reviews_web(self, root: N, s: dict) -> None:
        """Halaman ulasan versi web Tokopedia (<produk>/review, WebView di dalam aplikasi): bilah tab & filter
        menempel di atas, bilah Beli + "back to top" melayang (menutupi isi di bawahnya). "Rating" membuka lembar
        pilihan ganda "Rating dengan ulasan" (baris 5..1 + kotak centang, "Terapkan Filter"); tombolnya lalu
        bertuliskan "3 Rating". Teks lebih dari 120 huruf dipotong + "Selengkapnya" (dibuka di tempat)."""
        it: FakeItem = self.items[s["url"]]
        top, bottom = 226, 2295
        stars = s.get("stars")
        revs = [r for r in it.reviews if not stars or r.stars in stars]
        root.children.append(N(TV, f"Review {it.title} | Tokopedia", (150, 130, 900, 200), rid="g5h"))
        wv = N("android.webkit.WebView", b=(0, top, W, bottom), scrollable=True, clip=True)
        root.children.append(wv)
        off = s.get("offset", 0)
        acts: list[tuple[N, Callable, str]] = []
        content = N("android.view.View", b=(0, top, W, bottom))
        y0 = 450 - off
        content.children += [N(TV, "rating ", (36, y0, 140, y0 + 50)), N(TV, "4.9", (36, y0 + 110, 100, y0 + 160)),
                             N("android.widget.Button", "97% pembeli merasa puas", (337, y0, 886, y0 + 50)),
                             N(TV, "6.333 rating 2.196 ulasan", (337, y0 + 55, 886, y0 + 105))]
        t = 760 - off
        for i, r in enumerate(revs):
            kids: list[N] = []
            if "*" in r.name:
                kids.append(N(TV, r.name, (147, t + 40, 936, t + 90)))
            else:
                kids.append(N("android.widget.Button", f"foto profil {r.name} 4 terbantu", (42, t + 20, 970, t + 120)))
            kids.append(N("android.widget.Button", "menu lainnya", (970, t + 20, 1060, t + 120)))
            kids.append(N("android.view.View", b=(42, t + 135, 600, t + 185), children=[
                N("android.widget.Image", b=(42, t + 135, 250, t + 185), desc=f"rating {r.stars}"),
                N(TV, r.date, (252, t + 135, 600, t + 185))]))
            yy = t + 195
            if r.variant:
                kids.append(N(TV, f"Varian: {r.variant}", (42, yy, 1040, yy + 50)))
                yy += 60
            long = len(r.text) > 120
            if long and i not in s["expanded"]:
                kids.append(N(TV, r.text[:100] + "... ", (42, yy, 1000, yy + 150)))
                more = N("android.widget.Button", "Selengkapnya", (745, yy + 100, 1010, yy + 150))
                kids.append(more)
                acts.append((more, (lambda i=i: s["expanded"].add(i)), "Selengkapnya"))
                yy += 170
            else:
                body = max(1, -(-len(r.text) // 40)) * 50
                kids.append(N(TV, r.text, (42, yy, 1040, yy + body)))
                yy += body + 10
                if long:
                    kids.append(N("android.widget.Button", "Tutup Ulasan", (42, yy, 280, yy + 50)))
                    yy += 60
            if r.issues:
                kids.append(N(TV, f"Kendala: {r.issues}", (42, yy, 1040, yy + 50)))
                yy += 60
            kids.append(N("android.widget.ToggleButton", "1 orang terbantu", (42, yy, 346, yy + 50)))
            if r.reply:
                kids.append(N("android.widget.ToggleButton", "Lihat Balasan", (778, yy, 1040, yy + 50)))
            yy += 80
            content.children.append(N("android.view.View", b=(0, t, W, yy), children=kids))
            t = yy + 30
        end = t + off
        clamped = min(off, max(0, end + 200 - bottom))
        if clamped != off:              # halaman berhenti di ujung isi
            s["offset"] = clamped
            root.children = []
            self._hot, self._top_hot = [], []
            return self._render_reviews_web(root, s)
        for n, act, lab in acts:        # hanya bagian yang terlihat di dalam WebView yang bisa disentuh
            if n.b[3] > top and n.b[1] < bottom:
                self._hot.append(((n.b[0], max(n.b[1], top), n.b[2], min(n.b[3], bottom)), act, lab))
        # bilah tab + filter menempel di atas daftar, di dalam wadah yang sama dengan ulasannya (seperti DOM asli)
        lab = f"{len(stars)} Rating" if stars else "Rating"
        content.children += [N("android.view.View", "Produk", (0, 230, 540, 330), rid="unf-tabitem-produk"),
                             N("android.view.View", "Toko", (540, 230, W, 330), rid="unf-tabitem-toko")]
        for text, x1, x2, act in (("Foto & Video", 40, 330, None), (lab, 340, 580, self._open_star_popup),
                                  ("Varian BARU", 590, 910, None), ("Urutkan", 920, W, None)):
            btn = N("android.widget.ToggleButton", text, (x1, 340, x2, 420), clickable=True)
            content.children.append(btn)
            self._top_hot.append((btn.b, act, text))
        wv.children.append(content)
        # melayang di atas isi: "back to top" (menggulir ke atas!) dan bilah Beli
        back_top = N("android.widget.Button", "back to top", (890, 1970, 1040, 2120), clickable=True)
        wv.children.append(back_top)
        self._top_hot.append((back_top.b, lambda: s.update(offset=0), "back to top"))
        for text, x1, x2 in (("Chat", 20, 128), ("Beli Langsung", 157, 600), ("+ Keranjang", 616, 1060)):
            btn = N("android.widget.Button", text, (x1, 2160, x2, 2271), clickable=True)
            wv.children.append(btn)
            self._top_hot.append((btn.b, (lambda text=text: self.forbidden_taps.append(text)), text))
        if s.get("popup"):
            self._hot, self._top_hot = [], []
            pop = N("android.view.View", b=(0, 1173, W, bottom))
            pop.children.append(N("android.widget.Image", b=(42, 1215, 102, 1278), desc="Tutup tampilan ini"))
            pop.children.append(N(TV, "Rating dengan ulasan", (117, 1215, 1040, 1281)))
            if s["picked"]:
                pop.children.append(N(TV, "Reset", (920, 1215, 1040, 1281)))
            for i, n in enumerate([5, 4, 3, 2, 1]):
                ty = 1362 + i * 148
                row = N("android.view.View", b=(42, ty, W, ty + 150), children=[
                    N(TV, str(n), (105, ty + 48, 130, ty + 98)),
                    N("android.widget.CheckBox", b=(931, ty + 42, 997, ty + 108), clickable=True,
                      selected=n in s["picked"])])
                pop.children.append(row)
                self._hot.append((row.b, (lambda n=n: s["picked"].symmetric_difference_update({n})), str(n)))
            pop.children.append(self._button("Terapkan Filter", (42, 2148, 1040, 2254),
                                             lambda: self._apply_stars(set(s["picked"]) or None)))
            wv.children.append(pop)

    @staticmethod
    def _walk(n: N):
        yield n
        for c in n.children:
            yield from FakeShop._walk(c)

    @staticmethod
    def _shift(n: N, dy: int) -> None:
        for m in FakeShop._walk(n):
            l, t, r, b = m.b
            m.b = (l, t + dy, r, b + dy)

    def _card(self, it: FakeItem, x: int, top: int, url: str) -> N:
        fp = FakeProduct(it.title, f"{it.price:,}".replace(",", ".") if self.mp == "shopee" else _rp(it.price),
                         it.sold, it.rating, None,
                         _rp(it.original_price) if it.original_price else None,
                         (f"-{round(100 * (1 - it.price / it.original_price))}%" if it.original_price else None),
                         it.location)
        card = {"shopee": _shopee_card, "tokopedia": _toped_card, "blibli": _blibli_card}[self.mp](fp, x, top)
        if self.mp == "blibli":    # hasil pencarian Blibli: nama toko resmi/flagship, penjual biasa hanya kotanya
            seller = it.store if "official" in it.store.lower() else it.location.title()
            card.children.append(N(TV, seller, (x + 70, top + 820, x + 460, top + 850), rid="tv_seller_info"))
        extras = (["Ad"] if it.ad else []) + ([it.badge] if it.badge else []) + it.tags
        for j, lab in enumerate(extras):
            card.children.append(N(TV, lab, (x + 10 + j * 120, top + 10, x + 120 + j * 120, top + 50)))
        self._hot_add(card, (lambda u=url: self._push({"kind": "product", "url": u, "offset": 0})), it.title)
        return card

    def _grid(self, parent: N, urls: list[str], top0: int, off: int) -> int:
        for i, u in enumerate(urls):
            row, col = divmod(i, 2)
            t = top0 + row * 900 - off
            if t > H or t + 880 < top0 - 10:
                continue
            parent.children.append(self._card(self.items[u], 16 + col * 532, t, u))
        return top0 + ((len(urls) + 1) // 2) * 900 - off

    def _render_search(self, root: N, s: dict) -> None:
        off = s.get("offset", 0)
        root.children.append(N("android.widget.EditText", s["keyword"], (120, 60, 900, 150)))
        tabs = N(VG, b=(0, 170, W, 270))
        for i, t in enumerate(["Terkait", "Terbaru", "Terlaris", "Harga"]):
            tabs.children.append(self._button(t, (i * 270, 170, i * 270 + 260, 270), None))
        root.children.append(tabs)
        rv = N("androidx.recyclerview.widget.RecyclerView", b=(0, 290, W, H), scrollable=True)
        end = self._grid(rv, self.searches.get(s["keyword"], []), 300, off)
        rv.children.append(N(TV, "Tidak ada produk lagi", (300, end + 20, 800, end + 80)))
        root.children.append(rv)

    def _render_store(self, root: N, s: dict) -> None:
        st: FakeStore = self.stores[s["url"]]
        off = s.get("offset", 0)
        sv = N("android.widget.ScrollView", b=(0, 0, W, H), scrollable=True)
        root.children.append(sv)
        sv.children.append(N(TV, st.name, (200, 120 - off, 800, 180 - off)))
        sv.children.append(self._forbidden("Ikuti", (840, 120 - off, 1040, 190 - off)))
        y = 260
        if st.vouchers:
            sv.children.append(N(TV, "Voucher Toko", (40, y - off, 600, y + 50 - off)))
            y += 70
            for i, (title, cond) in enumerate(st.vouchers):
                x = 20 + (i % 2) * 530
                t = y + (i // 2) * 200 - off
                v = N(VG, b=(x, t, x + 510, t + 180))
                v.children.append(N(TV, title, (x + 20, t + 20, x + 360, t + 70)))
                v.children.append(N(TV, cond, (x + 20, t + 80, x + 360, t + 120)))
                v.children.append(self._forbidden("Klaim", (x + 370, t + 50, x + 490, t + 130)))
                sv.children.append(v)
            y += ((len(st.vouchers) + 1) // 2) * 200
        if st.flash:
            sv.children.append(N(TV, st.flash[0], (40, y - off, 500, y + 60 - off)))
            sv.children.append(N(TV, st.flash[1], (520, y - off, 1040, y + 60 - off)))
            y += 90
        for b in st.bundles:
            sv.children.append(N(TV, b, (40, y - off, 1040, y + 60 - off)))
            y += 80
        sv.children.append(N(TV, "Produk Terlaris", (40, y - off, 600, y + 60 - off)))
        y += 80
        end = self._grid(sv, st.products, y, off)
        sv.children.append(N(TV, "Tidak ada produk lagi", (300, end + 20, 800, end + 80)))

    # ------------------------------------------------------------------ actions
    def _push(self, screen: dict) -> None:
        self.stack.append(screen)

    def _open_reviews(self) -> None:
        self._push({"kind": "reviews", "url": self.cur["url"], "star": None, "stars": None, "offset": 0,
                    "popup": False, "picked": set(), "expanded": set()})

    def _open_star_popup(self) -> None:
        self.cur["popup"] = True
        self.cur["picked"] = set()

    def _pick_star(self, n: int) -> None:
        self.cur["picked"] = {n}            # satu bintang per kali: baris lain menggantikan pilihan sebelumnya

    def _apply_stars(self, stars) -> None:
        self.cur.update(stars=stars, popup=False, offset=0)

    def _apply_blibli_stars(self) -> None:
        """Blibli asli: bintang yang tidak punya ulasan -> lembar tertutup, daftar lama (filter sebelumnya) tetap."""
        picked = set(self.cur["picked"])
        if picked and not any(r.stars in picked for r in self.items[self.cur["url"]].reviews):
            self.cur["popup"] = False
            return
        self._apply_stars(picked or None)

    def _star(self, n) -> None:
        self.cur["star"] = n
        self.cur["offset"] = 0

    def _open_variants(self) -> None:
        self.cur["sheet"] = True

    _preselect: Optional[str] = None    # varian yang sudah terpilih saat halaman produk dibuka (Blibli, panel Tokopedia)

    def _select(self, label: str) -> None:
        self.cur["selected"] = label

    # ------------------------------------------------------------------ Device protocol
    def dump_ui(self) -> str:
        self.dumps += 1
        if self.interrupt_at_dump and self.dumps >= self.interrupt_at_dump:
            return CAPTCHA_XML.format(pkg=self.pkg)
        if not self.stack:
            return ""
        return to_xml(self.render(), self.pkg)

    def screencap(self) -> bytes:
        return b""

    def screen_size(self):
        return (W, H)

    def is_installed(self, package: str) -> bool:
        return package == self.pkg

    def health(self) -> DeviceHealth:
        return self.health_

    def open_url(self, url: str, package: str) -> None:
        assert package == self.pkg
        self.opened.append(url)
        u = urlparse(url)
        base = url.split("?")[0]
        if self.mp == "tokopedia" and base.endswith("/review") and base[:-len("/review")] in self.items:
            # Tokopedia: <produk>/review membuka halaman ulasan versi web di dalam aplikasi
            self.stack = [{"kind": "reviews_web", "url": base[:-len("/review")], "stars": None, "offset": 0,
                           "popup": False, "picked": set(), "expanded": set()}]
        elif url in self.items:
            self.stack = [{"kind": "product", "url": url, "offset": 0}]
            if self._preselect:
                self.stack[0]["selected"] = self._preselect
        elif url in self.stores:
            self.stack = [{"kind": "store", "url": url, "offset": 0}]
        else:
            q = parse_qs(u.query)
            kw = (q.get("keyword") or q.get("q") or [None])[0]
            if kw is None and "/cari/" in u.path:
                kw = unquote(u.path.split("/cari/", 1)[1])
            assert kw is not None, f"URL tidak dikenal simulator: {url}"
            self.stack = [{"kind": "search", "keyword": kw, "offset": 0}]

    def force_stop(self, package: str) -> None:
        self.stack = []

    def wake(self) -> None:
        pass  # layar simulator ini selalu menyala

    def back(self) -> None:
        if self.stack and self.stack[-1].get("popup"):
            self.stack[-1]["popup"] = False
        elif self.stack and self.stack[-1].get("sheet"):
            self.stack[-1]["sheet"] = False
        elif len(self.stack) > 1:
            self.stack.pop()

    def swipe(self, x1, y1, x2, y2, duration_ms=400) -> None:
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        if self.stack and not self.cur.get("sheet"):
            self.cur["offset"] = max(0, self.cur.get("offset", 0) + (y1 - y2))

    def drag(self, x1, y1, x2, y2, hold_ms=400) -> None:
        """Seret-tahan seperti AdbDevice.drag: isi daftar bergeser tepat (y1 - y2) px, tanpa meluncur."""
        self.drags.append((x1, y1, x2, y2, hold_ms))
        if self.stack and not self.cur.get("sheet") and not self.cur.get("popup"):
            self.cur["offset"] = max(0, self.cur.get("offset", 0) + (y1 - y2))

    def tap(self, x: int, y: int) -> None:
        self.render()
        hit = None
        for b, act, lab in self._top_hot:   # elemen melayang/menempel menutupi isi di bawahnya
            if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                self.taps.append((x, y, lab))
                if act:
                    act()
                return
        for b, act, lab in self._hot:
            if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                area = (b[2] - b[0]) * (b[3] - b[1])
                if hit is None or area < hit[0]:
                    hit = (area, act, lab)
        self.taps.append((x, y, hit[2] if hit else ""))
        if hit and hit[1]:
            hit[1]()
