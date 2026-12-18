"""Simulator layar aplikasi marketplace untuk test (tanpa HP).

Menghasilkan XML bergaya `uiautomator dump` untuk halaman toko Shopee/Tokopedia/Blibli dan
FakeDevice yang mengikuti tap/swipe: tap harus jatuh di dalam bounds tombol agar layar berpindah.
Struktur & teks dibuat mirip aplikasi asli, tetapi BUKAN salinan; selector asli tetap perlu dicek di HP.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Optional

from radar.adb import DeviceHealth

W, H = 1080, 2400


@dataclass
class N:
    cls: str
    text: str = ""
    b: tuple[int, int, int, int] = (0, 0, 0, 0)
    clickable: bool = False
    rid: str = ""
    desc: str = ""
    selected: bool = False
    scrollable: bool = False
    children: list["N"] = field(default_factory=list)
    enabled: bool = True
    clip: bool = False      # isi hanya terlihat di dalam batas node ini (daftar ulasan), seperti uiautomator


def _clip(b, vp):
    l, t, r, bt = b
    return (l, max(t, vp[0]), r, min(bt, vp[1]))


def _visible(b, vp):
    return b[3] > vp[0] and b[1] < vp[1]


def to_xml(root: N, package: str, vp=(0, H)) -> str:
    out = ["<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>", '<hierarchy rotation="0">']

    def emit(n: N, idx: int, depth: int, vp=vp):
        if not _visible(n.b, vp):
            return
        l, t, r, b = _clip(n.b, vp)
        attrs = (f'index="{idx}" text="{html.escape(n.text, quote=True)}" resource-id="{n.rid}" class="{n.cls}" '
                 f'package="{package}" content-desc="{html.escape(n.desc, quote=True)}" checkable="false" '
                 f'checked="false" clickable="{str(n.clickable).lower()}" enabled="{str(n.enabled).lower()}" focusable="{str(n.clickable).lower()}" '
                 f'focused="false" scrollable="{str(n.scrollable).lower()}" long-clickable="false" password="false" '
                 f'selected="{str(n.selected).lower()}" bounds="[{l},{t}][{r},{b}]"')
        pad = "  " * depth
        kid_vp = (max(vp[0], n.b[1]), min(vp[1], n.b[3])) if n.clip else vp
        kids = [c for c in n.children if _visible(c.b, kid_vp)]
        if not kids:
            out.append(f"{pad}<node {attrs} />")
            return
        out.append(f"{pad}<node {attrs}>")
        for i, c in enumerate(kids):
            emit(c, i, depth + 1, kid_vp)
        out.append(f"{pad}</node>")

    emit(root, 0, 1)
    out.append("</hierarchy>")
    return "\n".join(out)


@dataclass
class FakeProduct:
    title: str
    price: str                      # teks harga, mis. "35.000" (Shopee) atau "Rp35.000"
    sold: Optional[str] = None      # teks terjual persis seperti di kartu
    rating: Optional[str] = None
    reviews: Optional[str] = None   # mis. "(120)"
    original_price: Optional[str] = None
    discount: Optional[str] = None
    location: str = "KOTA JAKARTA BARAT"


# ------------------------------------------------------------------ Shopee
def _shopee_card(p: FakeProduct, x: int, top: int) -> N:
    card = N("android.view.ViewGroup", b=(x, top, x + 516, top + 820), clickable=True)
    card.children.append(N("android.widget.ImageView", b=(x, top, x + 516, top + 516)))
    info = N("android.view.ViewGroup", b=(x, top + 516, x + 516, top + 820))
    info.children.append(N("android.widget.TextView", p.title, (x + 16, top + 530, x + 500, top + 620)))
    pr = N("android.view.ViewGroup", b=(x + 16, top + 630, x + 500, top + 690))
    pr.children.append(N("android.widget.TextView", "Rp", (x + 16, top + 645, x + 50, top + 680)))
    pr.children.append(N("android.widget.TextView", p.price, (x + 52, top + 630, x + 230, top + 690)))
    if p.discount:
        pr.children.append(N("android.widget.TextView", p.discount, (x + 400, top + 640, x + 500, top + 680)))
    info.children.append(pr)
    st = N("android.view.ViewGroup", b=(x + 16, top + 700, x + 500, top + 750))
    if p.rating:
        st.children.append(N("android.widget.ImageView", b=(x + 16, top + 708, x + 46, top + 738)))
        st.children.append(N("android.widget.TextView", p.rating, (x + 50, top + 702, x + 110, top + 748)))
    if p.sold:
        st.children.append(N("android.widget.TextView", p.sold, (x + 150, top + 702, x + 500, top + 748)))
    info.children.append(st)
    info.children.append(N("android.widget.TextView", p.location, (x + 16, top + 760, x + 500, top + 800)))
    card.children.append(info)
    return card


def shopee_screen(screen: str, store_name: str, products: list[FakeProduct], offset: int = 0) -> str:
    root = N("android.widget.FrameLayout", b=(0, 0, W, H))
    content = N("android.view.ViewGroup", b=(0, 0, W, H), rid="android:id/content")
    root.children.append(content)
    hdr = N("android.view.ViewGroup", b=(0, 80, W, 550))
    hdr.children += [
        N("android.widget.TextView", store_name, (200, 180, 800, 240)),
        N("android.widget.TextView", "4.9 | 12,3RB Pengikut", (200, 250, 700, 300)),
        N("android.widget.TextView", "Aktif 5 menit lalu", (200, 310, 700, 350)),
        N("android.view.ViewGroup", b=(820, 180, 1040, 260), clickable=True,
          children=[N("android.widget.TextView", "Ikuti", (870, 195, 990, 245))]),
        N("android.view.ViewGroup", b=(820, 280, 1040, 360), clickable=True,
          children=[N("android.widget.TextView", "Chat", (880, 295, 980, 345))]),
        N("android.widget.TextView", "Voucher Toko Diskon Rp10RB", (40, 420, 700, 470)),
    ]
    content.children.append(hdr)
    tabs = N("android.view.ViewGroup", b=(0, 560, W, 680))
    for i, t in enumerate(["Toko", "Produk", "Kategori"]):
        x = i * 360
        tabs.children.append(N("android.view.ViewGroup", b=(x, 560, x + 360, 680), clickable=True,
                               selected=(screen == "home" and t == "Toko") or (screen != "home" and t == "Produk"),
                               children=[N("android.widget.TextView", t, (x + 120, 590, x + 240, 650))]))
    content.children.append(tabs)
    if screen == "home":
        content.children.append(N("android.widget.TextView", "Produk Unggulan", (40, 700, 600, 760)))
        sv = N("android.widget.ScrollView", b=(0, 780, W, H), scrollable=True)
        for i, p in enumerate(products[:2]):
            sv.children.append(_shopee_card(p, 16 + i * 532, 800))
        content.children.append(sv)
        return to_xml(root, "com.shopee.id")
    sort = N("android.view.ViewGroup", b=(0, 690, W, 800))
    for i, t in enumerate(["Populer", "Terbaru", "Terlaris", "Harga"]):
        x = i * 270
        sort.children.append(N("android.view.ViewGroup", b=(x, 690, x + 270, 800), clickable=True,
                               selected=(screen == "newest" and t == "Terbaru") or (screen == "popular" and t == "Populer"),
                               children=[N("android.widget.TextView", t, (x + 60, 720, x + 210, 770))]))
    content.children.append(sort)
    sv = N("android.widget.ScrollView", b=(0, 810, W, H), scrollable=True)
    items = products if screen == "newest" else list(reversed(products))
    for i, p in enumerate(items):
        row, col = divmod(i, 2)
        top = 822 + row * 836 - offset
        if top > H or top + 820 < 810:
            continue
        sv.children.append(_shopee_card(p, 16 + col * 532, top))
    if screen == "newest" and 822 + ((len(items) + 1) // 2) * 836 - offset < H:
        sv.children.append(N("android.widget.TextView", "Tidak ada produk lagi",
                             (300, 822 + ((len(items) + 1) // 2) * 836 - offset + 20, 780,
                              822 + ((len(items) + 1) // 2) * 836 - offset + 80)))
    content.children.append(sv)
    return to_xml(root, "com.shopee.id", vp=(0, H))


# ------------------------------------------------------------------ Tokopedia
def _toped_card(p: FakeProduct, x: int, top: int) -> N:
    rid = "com.tokopedia.tkpd:id/"
    card = N("androidx.cardview.widget.CardView", b=(x, top, x + 516, top + 860), clickable=True, rid=rid + "productCardGrid")
    inner = N("android.widget.LinearLayout", b=(x, top, x + 516, top + 860))
    inner.children.append(N("android.widget.ImageView", b=(x, top, x + 516, top + 516), rid=rid + "imageProduct"))
    inner.children.append(N("android.widget.TextView", p.title, (x + 16, top + 530, x + 500, top + 620), rid=rid + "textViewProductName"))
    inner.children.append(N("android.widget.TextView", p.price, (x + 16, top + 630, x + 400, top + 680), rid=rid + "textViewPrice"))
    if p.original_price:
        inner.children.append(N("android.widget.TextView", p.discount or "", (x + 16, top + 685, x + 90, top + 720), rid=rid + "labelDiscount"))
        inner.children.append(N("android.widget.TextView", p.original_price, (x + 100, top + 685, x + 300, top + 720), rid=rid + "textViewSlashedPrice"))
    inner.children.append(N("android.widget.TextView", p.location, (x + 16, top + 730, x + 500, top + 770), rid=rid + "textViewShopLocation"))
    rr = N("android.widget.LinearLayout", b=(x + 16, top + 780, x + 500, top + 830))
    if p.rating:
        rr.children.append(N("android.widget.TextView", p.rating, (x + 50, top + 782, x + 110, top + 828), rid=rid + "salesRatingFloat"))
    if p.sold:
        rr.children.append(N("android.widget.TextView", p.sold, (x + 120, top + 782, x + 500, top + 828), rid=rid + "textViewSales"))
    inner.children.append(rr)
    card.children.append(inner)
    return card


def tokopedia_screen(screen: str, store_name: str, products: list[FakeProduct], offset: int = 0) -> str:
    rid = "com.tokopedia.tkpd:id/"
    root = N("android.widget.FrameLayout", b=(0, 0, W, H))
    hdr = N("android.widget.LinearLayout", b=(0, 80, W, 520))
    hdr.children += [
        N("android.widget.TextView", store_name, (200, 160, 800, 220), rid=rid + "shopName"),
        N("android.widget.TextView", "Jakarta Barat", (200, 230, 600, 270)),
        N("android.widget.TextView", "4.8 • 2,1 rb pengikut", (200, 280, 700, 320)),
        N("android.widget.Button", "Follow", (840, 170, 1040, 240), clickable=True),
    ]
    root.children.append(hdr)
    tabs = N("android.widget.HorizontalScrollView", b=(0, 530, W, 640))
    for i, t in enumerate(["Beranda", "Produk", "Ulasan"]):
        x = i * 360
        tabs.children.append(N("android.widget.LinearLayout", b=(x, 530, x + 360, 640), clickable=True,
                               selected=(screen == "home") == (t == "Beranda"),
                               children=[N("android.widget.TextView", t, (x + 100, 560, x + 260, 610))]))
    root.children.append(tabs)
    if screen == "home":
        root.children.append(N("android.widget.TextView", "Etalase Toko", (40, 680, 600, 730)))
        return to_xml(root, "com.tokopedia.tkpd")
    bar = N("android.widget.LinearLayout", b=(0, 650, W, 760))
    bar.children.append(N("android.widget.LinearLayout", b=(20, 660, 300, 750), clickable=True,
                          children=[N("android.widget.TextView", "Urutkan", (60, 680, 260, 730))]))
    bar.children.append(N("android.widget.TextView", f"{len(products)} Produk", (700, 680, 1040, 730)))
    root.children.append(bar)
    rv = N("androidx.recyclerview.widget.RecyclerView", b=(0, 770, W, H), scrollable=True, rid=rid + "recycler_view")
    items = products if screen == "newest" else list(reversed(products))
    for i, p in enumerate(items):
        row, col = divmod(i, 2)
        top = 780 + row * 880 - offset
        if top > H or top + 860 < 770:
            continue
        rv.children.append(_toped_card(p, 16 + col * 532, top))
    root.children.append(rv)
    if screen in ("sort_sheet", "sort_sheet_selected"):
        sheet = N("android.widget.FrameLayout", b=(0, 1300, W, H), rid=rid + "bottom_sheet")
        sheet.children.append(N("android.widget.TextView", "Urutkan", (40, 1330, 600, 1390)))
        for i, t in enumerate(["Paling Sesuai", "Terbaru", "Ulasan", "Harga Tertinggi", "Harga Terendah"]):
            y = 1420 + i * 140
            sheet.children.append(N("android.widget.LinearLayout", b=(0, y, W, y + 130), clickable=True,
                                    selected=(screen == "sort_sheet_selected" and t == "Terbaru"),
                                    children=[N("android.widget.TextView", t, (60, y + 40, 700, y + 90))]))
        sheet.children.append(N("android.widget.Button", "Terapkan", (40, 2200, 1040, 2340), clickable=True))
        root.children.append(sheet)
    return to_xml(root, "com.tokopedia.tkpd")


# ------------------------------------------------------------------ Blibli
def _blibli_card(p: FakeProduct, x: int, top: int) -> N:
    card = N("android.view.View", b=(x, top, x + 516, top + 880), clickable=True)
    card.children.append(N("android.widget.ImageView", b=(x, top, x + 516, top + 516)))
    card.children.append(N("android.view.View", b=(x + 16, top + 530, x + 500, top + 620), desc=p.title))
    card.children.append(N("android.widget.TextView", p.price, (x + 16, top + 630, x + 400, top + 680)))
    if p.original_price:
        card.children.append(N("android.widget.TextView", p.original_price, (x + 16, top + 685, x + 220, top + 720)))
        card.children.append(N("android.widget.TextView", p.discount or "", (x + 230, top + 685, x + 330, top + 720)))
    if p.rating:
        card.children.append(N("android.widget.TextView", p.rating, (x + 50, top + 735, x + 110, top + 775)))
    if p.reviews:
        card.children.append(N("android.widget.TextView", p.reviews, (x + 115, top + 735, x + 220, top + 775)))
    if p.sold:
        card.children.append(N("android.widget.TextView", p.sold, (x + 240, top + 735, x + 500, top + 775)))
    card.children.append(N("android.widget.TextView", p.location, (x + 16, top + 790, x + 500, top + 830)))
    return card


def blibli_screen(screen: str, store_name: str, products: list[FakeProduct], offset: int = 0) -> str:
    root = N("android.widget.FrameLayout", b=(0, 0, W, H))
    root.children.append(N("android.widget.TextView", store_name, (200, 150, 800, 210)))
    root.children.append(N("android.widget.TextView", "Official Store", (200, 220, 500, 260)))
    root.children.append(N("android.widget.Button", "Ikuti", (840, 150, 1040, 220), clickable=True))
    tabs = N("android.view.View", b=(0, 300, W, 400))
    for i, t in enumerate(["Beranda", "Produk", "Promo"]):
        x = i * 360
        tabs.children.append(N("android.view.View", b=(x, 300, x + 360, 400), clickable=True,
                               children=[N("android.widget.TextView", t, (x + 100, 325, x + 260, 375))]))
    root.children.append(tabs)
    if screen == "home":
        root.children.append(N("android.widget.TextView", "Promo spesial minggu ini", (40, 440, 900, 500)))
        return to_xml(root, "blibli.mobile.commerce")
    bar = N("android.view.View", b=(0, 410, W, 510))
    bar.children.append(N("android.view.View", b=(20, 420, 300, 500), clickable=True,
                          children=[N("android.widget.TextView", "Urutkan", (60, 435, 260, 485))]))
    bar.children.append(N("android.view.View", b=(320, 420, 600, 500), clickable=True,
                          children=[N("android.widget.TextView", "Filter", (360, 435, 560, 485))]))
    root.children.append(bar)
    rv = N("androidx.recyclerview.widget.RecyclerView", b=(0, 520, W, H), scrollable=True)
    items = products if screen == "newest" else list(reversed(products))
    for i, p in enumerate(items):
        row, col = divmod(i, 2)
        top = 530 + row * 900 - offset
        if top > H or top + 880 < 520:
            continue
        rv.children.append(_blibli_card(p, 16 + col * 532, top))
    root.children.append(rv)
    if screen in ("sort_sheet", "sort_sheet_selected"):
        sheet = N("android.view.View", b=(0, 1400, W, H))
        for i, t in enumerate(["Paling sesuai", "Terbaru", "Terlaris", "Harga terendah"]):
            y = 1450 + i * 140
            sheet.children.append(N("android.view.View", b=(0, y, W, y + 130), clickable=True,
                                    children=[N("android.widget.TextView", t, (60, y + 40, 700, y + 90))]))
        sheet.children.append(N("android.widget.Button", "Terapkan", (40, 2200, 1040, 2340), clickable=True))
        root.children.append(sheet)
    return to_xml(root, "blibli.mobile.commerce")


RENDER = {"shopee": shopee_screen, "tokopedia": tokopedia_screen, "blibli": blibli_screen}
PACKAGES = {"shopee": "com.shopee.id", "tokopedia": "com.tokopedia.tkpd", "blibli": "blibli.mobile.commerce"}

CAPTCHA_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="{pkg}" content-desc="" clickable="false" selected="false" bounds="[0,0][1080,2400]">
<node index="0" text="Verifikasi keamanan" resource-id="" class="android.widget.TextView" package="{pkg}" content-desc="" clickable="false" selected="false" bounds="[100,600][980,680]" />
<node index="1" text="Geser kepingan puzzle untuk melanjutkan" resource-id="" class="android.widget.TextView" package="{pkg}" content-desc="" clickable="false" selected="false" bounds="[100,700][980,760]" />
</node></hierarchy>"""

# Halaman yang masih dimuat (seperti Shopee/Tokopedia asli di HP murah): bar judul + spinner, tanpa teks sama sekali.
LOADING_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="{pkg}" content-desc="" clickable="false" selected="false" bounds="[0,0][1080,2400]">
<node index="0" text="" resource-id="" class="android.widget.ImageButton" package="{pkg}" content-desc="" clickable="true" selected="false" bounds="[6,110][122,258]" />
<node index="1" text="" resource-id="" class="android.widget.ProgressBar" package="{pkg}" content-desc="" clickable="false" selected="false" bounds="[477,1213][603,1339]" />
</node></hierarchy>"""

LOGIN_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="{pkg}" content-desc="" clickable="false" selected="false" bounds="[0,0][1080,2400]">
<node index="0" text="Log in" resource-id="" class="android.widget.TextView" package="{pkg}" content-desc="" clickable="false" selected="false" bounds="[100,300][980,380]" />
<node index="1" text="" resource-id="" class="android.widget.EditText" package="{pkg}" content-desc="No. Handphone/Username/Email" clickable="true" selected="false" bounds="[60,500][1020,620]" />
<node index="2" text="" resource-id="" class="android.widget.EditText" package="{pkg}" content-desc="Password" clickable="true" selected="false" bounds="[60,660][1020,780]" />
<node index="3" text="Log in" resource-id="" class="android.widget.Button" package="{pkg}" content-desc="" clickable="true" selected="false" bounds="[60,850][1020,970]" />
<node index="4" text="Daftar" resource-id="" class="android.widget.TextView" package="{pkg}" content-desc="" clickable="true" selected="false" bounds="[400,1050][680,1110]" />
</node></hierarchy>"""


class FakeDevice:
    """Meniru aplikasi marketplace: state layar berpindah hanya bila tap tepat di tombolnya."""

    def __init__(self, marketplace: str, stores: dict[str, tuple[str, list[FakeProduct]]],
                 interrupt_at_dump: Optional[int] = None, interrupt: str = "captcha",
                 battery: int = 80, temp: float = 33.0, keyguard: bool = False,
                 screen_on: bool = True, screen_off_after_dump: Optional[int] = None, load_dumps: int = 0):
        self.mp = marketplace
        self.pkg = PACKAGES[marketplace]
        self.stores = stores                     # url -> (nama toko, produk terbaru dulu)
        self.screen = "none"
        self.offset = 0
        self.current: Optional[str] = None
        self.dumps = 0
        self.taps: list[tuple[int, int, str]] = []
        self.swipes: list[tuple[int, int, int, int, int]] = []
        self.opened: list[str] = []
        self.interrupt_at_dump = interrupt_at_dump
        self.interrupt = interrupt
        self.health_ = DeviceHealth(battery, temp, screen_on, keyguard, self.pkg)
        self.screen_off_after_dump = screen_off_after_dump
        self.wakes = 0
        self.last_xml = ""
        self.load_dumps = load_dumps             # sekian dump pertama setelah buka link / pindah layar = spinner
        self.loading_left = 0

    # -- Device protocol
    def dump_ui(self) -> str:
        self.dumps += 1
        if not self.health_.screen_on:
            return ""                            # layar mati: uiautomator tidak mendapat hierarki
        if self.dumps == self.screen_off_after_dump:
            self.health_.screen_on = False       # layar mati sendiri pada jeda sesudah dump ini
        if self.interrupt_at_dump and self.dumps >= self.interrupt_at_dump:
            return (CAPTCHA_XML if self.interrupt == "captcha" else LOGIN_XML if self.interrupt == "login" else "").format(pkg=self.pkg)
        if not self.current:
            return ""
        if self.loading_left > 0:
            self.loading_left -= 1
            return LOADING_XML.format(pkg=self.pkg)
        name, prods = self.stores[self.current]
        self.last_xml = RENDER[self.mp](self.screen, name, prods, self.offset)
        return self.last_xml

    def screencap(self) -> bytes:
        return b""  # tanpa gambar di test

    def screen_size(self) -> tuple[int, int]:
        return (W, H)

    def is_installed(self, package: str) -> bool:
        return package == self.pkg

    def health(self) -> DeviceHealth:
        return self.health_

    def open_url(self, url: str, package: str) -> None:
        assert package == self.pkg
        self.opened.append(url)
        self.current = url
        self.screen = "home"
        self.offset = 0
        self.loading_left = self.load_dumps

    def force_stop(self, package: str) -> None:
        self.screen = "none"

    def back(self) -> None:
        pass

    def wake(self) -> None:
        self.wakes += 1
        self.health_.screen_on = True

    def swipe(self, x1, y1, x2, y2, duration_ms=400) -> None:
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        self.offset = max(0, self.offset + (y1 - y2))

    def tap(self, x: int, y: int) -> None:
        from radar.uixml import parse_dump
        name, prods = self.stores[self.current]
        root = parse_dump(RENDER[self.mp](self.screen, name, prods, self.offset))
        hit = None
        for n in root.walk():
            b = n.bounds
            if n.clickable and b.left <= x <= b.right and b.top <= y <= b.bottom:
                if hit is None or b.width * b.height < hit.bounds.width * hit.bounds.height:
                    hit = n
        label = " ".join(t.label for t in hit.texts()) if hit else ""
        self.taps.append((x, y, label))
        s = self.screen
        if label == "Produk":
            self.screen, self.offset = "popular", 0
        elif label == "Terbaru" and self.mp == "shopee":
            self.screen, self.offset = "newest", 0
        elif label == "Urutkan" and s in ("popular", "newest"):
            self.screen = "sort_sheet"
        elif label == "Terbaru" and s == "sort_sheet":
            self.screen = "sort_sheet_selected"
        elif label == "Terapkan" and s == "sort_sheet_selected":
            self.screen, self.offset = "newest", 0
        if self.screen != s:
            self.loading_left = self.load_dumps  # layar baru dimuat dulu
