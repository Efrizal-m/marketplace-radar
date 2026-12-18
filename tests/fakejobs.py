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
    "shopee": {"reviews_header": "Penilaian Produk", "store_btn": "Kunjungi Toko", "buy": ["Chat", "Masukkan Keranjang", "Beli Sekarang"],
               "variant_row": "Pilih Variasi", "star": "{n} Bintang ({c})", "variant_prefix": "Variasi: "},
    "tokopedia": {"reviews_header": "Ulasan Pembeli", "store_btn": "Kunjungi", "buy": ["Chat", "+ Keranjang", "Beli Langsung"],
                  "variant_row": None, "star": "★ {n}", "variant_prefix": "Varian: "},
    "blibli": {"reviews_header": "Ulasan", "store_btn": "Kunjungi toko", "buy": ["Chat", "+ Keranjang", "Beli sekarang"],
               "variant_row": "Pilih varian", "star": "{n} Bintang", "variant_prefix": "Varian: "},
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
        self.interrupt_at_dump = interrupt_at_dump
        self.reviews_offscreen = reviews_offscreen
        self.health_ = DeviceHealth(80, 33.0, True, False, self.pkg)
        self._hot: list[tuple[tuple[int, int, int, int], Optional[Callable], str]] = []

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
        root = N("android.widget.FrameLayout", b=(0, 0, W, H))
        s = self.cur
        kind = s["kind"]
        if kind == "product":
            self._render_product(root, s)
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
            if self.L["variant_row"]:
                sv.children.append(self._button(f"{self.L['variant_row']} ({len(it.variants)} {it.variant_group})",
                                                (0, y(top), W, y(top + 110)), self._open_variants))
                top += 130
            else:  # Tokopedia: chip varian langsung di halaman produk
                sel = s.get("selected")
                sv.children.append(N(TV, f"{it.variant_group}: {sel or 'Pilih'}", (40, y(top), 700, y(top + 50))))
                top += 60
                self._chips(sv, it, (top - off), s)
                top += ((len(it.variants) + 3) // 4) * 120 + 20
                stock = dict(it.variants).get(sel) if sel else sum(v for _, v in it.variants)
                txt = (f"Stok: Sisa {stock}" if sel and stock else "Stok habis" if sel else f"Stok Total: {stock}")
                sv.children.append(N(TV, txt, (40, y(top), 700, y(top + 50))))
                top += 80
        sv.children.append(N(TV, it.store, (200, y(top + 20), 700, y(top + 80))))
        sv.children.append(N(TV, "Aktif 5 menit lalu", (200, y(top + 90), 700, y(top + 140))))
        sv.children.append(self._button(self.L["store_btn"], (780, y(top + 20), 1040, y(top + 100)), None))
        sv.children.append(N(TV, it.location, (200, y(top + 150), 700, y(top + 190))))
        top += 230
        sv.children.append(N(TV, "Produk Lainnya dari Toko", (40, y(top), 700, y(top + 60))))
        sv.children.append(self._button("Lihat Semua", (780, y(top), 1040, y(top + 60)), None))
        rtop = 2500 if self.reviews_offscreen else top + 120
        sv.children.append(N(TV, self.L["reviews_header"], (40, y(rtop), 700, y(rtop + 60))))
        sv.children.append(self._button("Lihat Semua", (780, y(rtop), 1040, y(rtop + 60)), self._open_reviews))
        if it.reviews:
            r = it.reviews[0]
            sv.children.append(N(TV, r.text, (40, y(rtop + 100), 1040, y(rtop + 200))))
        bar = N(VG, b=(0, 2260, W, H))
        for i, lab in enumerate(self.L["buy"]):
            bar.children.append(self._forbidden(lab, (i * 360, 2270, i * 360 + 350, 2390)))
        root.children.append(bar)
        if s.get("sheet"):
            self._render_variant_sheet(root, it, s)

    def _chips(self, parent: N, it: FakeItem, top: int, s: dict) -> None:
        for i, (lab, stock) in enumerate(it.variants):
            x = 40 + (i % 4) * 250
            t = top + (i // 4) * 120
            extra = [N(TV, "Habis", (x + 150, t + 5, x + 230, t + 40))] if (stock == 0 and self.mp == "tokopedia") else None
            enabled = stock > 0 or self.mp == "tokopedia"
            parent.children.append(self._button(lab, (x, t, x + 230, t + 100), (lambda l=lab: self._select(l)),
                                                enabled=enabled, extra=extra))

    def _render_variant_sheet(self, root: N, it: FakeItem, s: dict) -> None:
        sheet = N(VG, b=(0, 1100, W, H))
        sel = s.get("selected")
        sheet.children.append(N(TV, _rp(it.price), (300, 1130, 700, 1190)))
        stock = dict(it.variants).get(sel) if sel else sum(v for _, v in it.variants)
        sheet.children.append(N(TV, (f"Stok: {stock}" if stock else "Stok Habis"), (300, 1200, 700, 1250)))
        sheet.children.append(N(TV, it.variant_group, (40, 1300, 400, 1360)))
        self._chips(sheet, it, 1380, s)
        sheet.children.append(N(TV, "Jumlah", (40, 1900, 300, 1960)))
        sheet.children.append(self._forbidden(self.L["buy"][1], (40, 2200, 1040, 2340)))
        root.children.append(sheet)

    def _render_reviews(self, root: N, s: dict) -> None:
        it: FakeItem = self.items[s["url"]]
        off = s.get("offset", 0)
        root.children.append(N(TV, self.L["reviews_header"], (40, 100, 700, 160)))
        lst = N("androidx.recyclerview.widget.RecyclerView", b=(0, 180, W, H), scrollable=True)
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

    def _card(self, it: FakeItem, x: int, top: int, url: str) -> N:
        fp = FakeProduct(it.title, f"{it.price:,}".replace(",", ".") if self.mp == "shopee" else _rp(it.price),
                         it.sold, it.rating, None,
                         _rp(it.original_price) if it.original_price else None,
                         (f"-{round(100 * (1 - it.price / it.original_price))}%" if it.original_price else None),
                         it.location)
        card = {"shopee": _shopee_card, "tokopedia": _toped_card, "blibli": _blibli_card}[self.mp](fp, x, top)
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
        self._push({"kind": "reviews", "url": self.cur["url"], "star": None, "offset": 0})

    def _star(self, n) -> None:
        self.cur["star"] = n
        self.cur["offset"] = 0

    def _open_variants(self) -> None:
        self.cur["sheet"] = True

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
        if url in self.items:
            self.stack = [{"kind": "product", "url": url, "offset": 0}]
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
        if self.stack and self.stack[-1].get("sheet"):
            self.stack[-1]["sheet"] = False
        elif len(self.stack) > 1:
            self.stack.pop()

    def swipe(self, x1, y1, x2, y2, duration_ms=400) -> None:
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        if self.stack and not self.cur.get("sheet"):
            self.cur["offset"] = max(0, self.cur.get("offset", 0) + (y1 - y2))

    def tap(self, x: int, y: int) -> None:
        self.render()
        hit = None
        for b, act, lab in self._hot:
            if b[0] <= x <= b[2] and b[1] <= y <= b[3]:
                area = (b[2] - b[0]) * (b[3] - b[1])
                if hit is None or area < hit[0]:
                    hit = (area, act, lab)
        self.taps.append((x, y, hit[2] if hit else ""))
        if hit and hit[1]:
            hit[1]()
