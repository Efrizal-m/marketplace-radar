import copy
import datetime as dt

from fakeapp import FakeDevice, FakeProduct
from helpers import Clock, make_cfg, make_collector, store

from radar.scoring import compute_scores

TOPED_URL = "https://www.tokopedia.com/botolkita"
BLIBLI_URL = "https://www.blibli.com/merchant/elektronik-rumah/ELR-60001"


def toped_products():
    return [FakeProduct(f"Botol Minum Stainless Model {i:02d} Tahan Panas Dingin", f"Rp{60 + i}.000",
                        f"{i * 10}+ terjual" if i % 3 else None, "4.8", location="Jakarta Barat")
            for i in range(1, 9)]


def blibli_products():
    return [FakeProduct(f"Rice Cooker Digital Seri {i:02d} Anti Lengket 1.8L", f"Rp{500 + i * 10}.000",
                        None, "4.9", reviews=f"({i * 4})", original_price=f"Rp{700 + i * 10}.000", discount="25%")
            for i in range(1, 7)]


def test_tokopedia_end_to_end(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = FakeDevice("tokopedia", {TOPED_URL: ("Toko Botol Kita", toped_products())})
    col, db = make_collector(cfg, dev, "tokopedia", Clock())
    res = col.run([store("tokopedia", "botolkita", TOPED_URL)])
    assert res.status == "ok", res
    assert [t[2] for t in dev.taps] == ["Produk", "Urutkan", "Terbaru", "Terapkan"]
    rows = db.query("SELECT p.title, s.sold, s.sold_lower_bound, s.price FROM snapshots s "
                    "JOIN products p ON p.id = s.product_id ORDER BY s.rank")
    assert [r[0] for r in rows] == [p.title for p in toped_products()]
    assert rows[0][1:] == (10, 1, 61000)
    assert rows[2][1] is None             # produk tanpa label terjual tetap tersimpan


def test_blibli_end_to_end_and_review_metric(tmp_path):
    cfg = make_cfg(tmp_path)
    prods = blibli_products()
    stores = {BLIBLI_URL: ("Elektronik Rumah Official Store", prods)}
    clock = Clock()
    db = None
    for i, day in enumerate([0, 4, 8]):
        clock.now = dt.datetime(2026, 12, 1, 3, tzinfo=dt.timezone.utc) + dt.timedelta(days=day)
        prods[0].reviews = f"({4 + [0, 40, 90][i]})"       # ulasan produk pertama melonjak
        dev = FakeDevice("blibli", stores)
        col, db = make_collector(cfg, dev, "blibli", clock, db=db)
        res = col.run([store("blibli", "elektronik-rumah", BLIBLI_URL)])
        assert res.status == "ok", res
        assert [t[2] for t in dev.taps] == ["Produk", "Urutkan", "Terbaru", "Terapkan"]
    n = db.query("SELECT COUNT(*) FROM products WHERE marketplace='blibli'")[0][0]
    assert n == 6
    scores = compute_scores(db, cfg.scoring, "blibli", now=clock.now)
    top = scores[0]
    assert top.title.startswith("Rice Cooker Digital Seri 01") and top.metric == "ulasan"
    assert top.delta == 90 and top.label in ("BREAKOUT", "NAIK")
    assert all(s.label == "-" for s in scores[1:])


def test_all_marketplaces_share_one_database(tmp_path):
    cfg = make_cfg(tmp_path)
    from catalog import SHOPEE_PRODUCTS
    clock = Clock()
    db = None
    for mp, url, data in [("shopee", "https://shopee.co.id/dapurrapi", ("Toko Dapur", copy.deepcopy(SHOPEE_PRODUCTS))),
                          ("tokopedia", TOPED_URL, ("Toko Botol Kita", toped_products())),
                          ("blibli", BLIBLI_URL, ("Elektronik Rumah", blibli_products()))]:
        dev = FakeDevice(mp, {url: data})
        col, db = make_collector(cfg, dev, mp, clock, db=db)
        assert col.run([store(mp, "s1", url)]).status == "ok"
    counts = dict(db.query("SELECT marketplace, COUNT(*) FROM products GROUP BY marketplace"))
    assert counts == {"shopee": 9, "tokopedia": 8, "blibli": 6}
    # kuota harian dihitung per HP, gabungan semua marketplace
    assert col.pages_used_today() == sum(r[6] for r in db.recent_runs(10))


INACTIVE_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node text="" class="android.widget.FrameLayout" package="blibli.mobile.commerce" bounds="[0,0][720,1600]">
<node text="Seller sedang tidak aktif" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[161,690][559,730]" />
<node text="Tidak ada produk yang dijual seller ini sekarang. Belanja dari seller lainnya dulu, ya." class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[0,758][720,828]" />
<node text="Oke siap" class="android.widget.Button" clickable="true" package="blibli.mobile.commerce" bounds="[264,870][457,962]" />
</node></hierarchy>"""


def test_blibli_inactive_seller_is_skipped_at_once(tmp_path):
    # layar asli aplikasi Blibli (Des 2026) untuk merchant yang nonaktif
    class Inactive(FakeDevice):
        def dump_ui(self):
            self.dumps += 1
            return INACTIVE_XML

    dev = Inactive("blibli", {BLIBLI_URL: ("Elektronik Rumah", blibli_products())})
    col, db = make_collector(make_cfg(tmp_path), dev, "blibli", Clock())
    res = col.run([store("blibli", "elr", BLIBLI_URL)])
    assert res.status == "ok" and res.stores[0].status == "skipped"
    assert res.stores[0].detail.startswith("not_found")
    # tidak menunggu tombol urutan 30 detik dan tidak mengetuk "Oke siap"
    assert dev.dumps == 1 and dev.taps == []


# Layar pertama merchant Blibli setelah urutan dipilih (aplikasi Des 2026): flash sale (harga + "Beli sekarang"),
# filter, dan judul "Semua produk"; kartu produknya baru terlihat setelah digulir.
BANNER_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node text="" class="android.widget.FrameLayout" package="blibli.mobile.commerce" bounds="[0,0][1080,2400]">
<node text="Produk" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[230,915][350,960]" />
<node text="" class="android.view.ViewGroup" package="blibli.mobile.commerce" bounds="[42,1100][1038,1630]">
 <node text="Berakhir dalam" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[480,1135][770,1180]" />
 <node text="" class="android.view.ViewGroup" package="blibli.mobile.commerce" bounds="[84,1215][320,1590]">
  <node text="Rp7.270.383" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[105,1460][300,1500]" />
  <node text="Beli sekarang" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[105,1510][260,1545]" />
 </node>
</node>
<node text="" class="android.view.ViewGroup" clickable="true" resource-id="blibli.mobile.commerce:id/layout_sort_chip" package="blibli.mobile.commerce" bounds="[837,1686][927,1776]" />
<node text="Semua produk" class="android.widget.TextView" clickable="true" package="blibli.mobile.commerce" bounds="[42,1914][316,1966]" />
</node></hierarchy>"""


def test_blibli_list_below_banner_is_scrolled_into_view(tmp_path):
    class BannerFirst(FakeDevice):
        revealed = False

        def dump_ui(self):
            xml = super().dump_ui()
            if self.screen == "newest" and not self.revealed:
                return BANNER_XML
            return xml

        def swipe(self, x1, y1, x2, y2, duration_ms=400):
            if self.screen == "newest" and not self.revealed:
                self.revealed = True             # geseran pertama hanya memunculkan daftar produk
                self.swipes.append((x1, y1, x2, y2, duration_ms))
                return
            super().swipe(x1, y1, x2, y2, duration_ms)

    cfg = make_cfg(tmp_path)
    dev = BannerFirst("blibli", {BLIBLI_URL: ("Elektronik Rumah", blibli_products())})
    col, db = make_collector(cfg, dev, "blibli", Clock())
    res = col.run([store("blibli", "elr", BLIBLI_URL)])
    assert res.status == "ok" and res.stores[0].status == "ok", res
    titles = [r[0] for r in db.query("SELECT p.title FROM snapshots s JOIN products p ON p.id = s.product_id "
                                     "ORDER BY s.rank")]
    assert titles[:2] == [p.title for p in blibli_products()][:2]
    # flash sale ("Beli sekarang") dan "Berakhir dalam" bukan produk; layar banner tidak dihitung sebagai halaman 1
    assert not any(t in ("Beli sekarang", "Berakhir dalam") for t in titles)
    assert dev.swipes and not any("Beli" in t[2] for t in dev.taps)


def test_nav_step_by_resource_id_for_icon_button(tmp_path):
    from radar.marketplaces import NavStep, get_plugin
    from radar.uixml import parse_dump
    col, _ = make_collector(make_cfg(tmp_path), FakeDevice("blibli", {}), "blibli", Clock())
    root = parse_dump(BANNER_XML)
    sort_step = next(s for s in get_plugin("blibli").nav_steps if s.rid)
    node = col.find_step(root, sort_step)                  # ikon tanpa teks, ditemukan lewat resource-id
    assert node is not None and node.resource_id.endswith("layout_sort_chip")
    assert col.find_step(root, NavStep(r"^Terbaru$")) is None
    assert col.find_step(root, NavStep("", optional=True)) is None   # langkah tanpa pola & rid tidak cocok apa pun
