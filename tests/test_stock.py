import pytest
from fakejobs import FakeItem, FakeShop
from helpers import Clock, make_cfg, make_session

from radar.jobs.stock import NO_VARIANT, StockSession, stock_board
from radar.marketplaces import get_plugin
from radar.pages import parse_stock, parse_variants, selected_variant
from radar.session import Target
from radar.uixml import parse_dump

URLS = {"shopee": "https://shopee.co.id/hoodie-i.1.2", "tokopedia": "https://www.tokopedia.com/toko/hoodie",
        "blibli": "https://www.blibli.com/p/hoodie/ps--ABC"}


def hoodie(variants):
    return FakeItem("Hoodie Polos Fleece Tebal Unisex Premium", 129000, store="Hoodie Corner",
                    variant_group="Warna", variants=variants)


def run(tmp_path, mp, variants, clock, db=None, dev=None, **opts):
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"stock": {"per_variant": True, "max_variant_taps": 8, "low_stock": 10, **opts}}
    dev = dev or FakeShop(mp, items={URLS[mp]: hoodie(variants)})
    s, db = make_session(StockSession, cfg, dev, mp, clock, db=db)
    notes = []
    s.notifier.send = notes.append
    res = s.run([Target(mp, "hoodie", URLS[mp], "Hoodie pesaing", "", {"keyword": "hoodie polos"})])
    return res, db, dev, notes


# Yang ditampilkan aplikasi asli (Des 2026): Tokopedia "Stok tersedia" (angka hanya saat menipis: "Sisa N"),
# Shopee & Blibli tanpa angka stok sama sekali (angkanya hanya di panel tombol Beli/Keranjang yang tidak dibuka).
EXPECT = {"shopee": {"Hitam": (1, None), "Abu": (0, 0), "Navy": (1, None)},
          "tokopedia": {"Hitam": (1, None), "Abu": (0, 0), "Navy": (1, 5)},
          "blibli": {"Hitam": (1, None), "Abu": (0, 0), "Navy": (1, None)}}
TAPS = {"shopee": ["foto:Hitam", "foto:Abu", "foto:Navy"],     # foto tanpa teks: semua diketuk untuk tahu namanya
        "tokopedia": ["baris varian", "Abu", "Navy"],          # Hitam sudah terpilih: tidak diketuk
        "blibli": ["Abu", "Navy"]}


@pytest.mark.parametrize("mp", ["shopee", "tokopedia", "blibli"])
def test_stock_reads_each_variant(tmp_path, mp):
    res, db, dev, _ = run(tmp_path, mp, [("Hitam", 23), ("Abu", 0), ("Navy", 5)], Clock())
    assert res.status == "ok", res
    rows = {r[0]: r[1:] for r in db.query("SELECT variant, available, stock FROM stock_snapshots")}
    assert rows == EXPECT[mp]
    assert [t[2] for t in dev.taps] == TAPS[mp]
    assert dev.forbidden_taps == []                          # Beli/Keranjang tidak pernah disentuh


def test_stockout_alert_and_ads_hint(tmp_path):
    clock = Clock()
    _, db, _, notes = run(tmp_path, "tokopedia", [("Hitam", 23), ("Abu", 4), ("Navy", 15)], clock)
    assert notes == []                                       # cek pertama: belum ada pembanding
    clock.advance(days=1)
    res, db, _, notes = run(tmp_path, "tokopedia", [("Hitam", 0), ("Abu", 4), ("Navy", 8)], clock, db=db)
    kinds = sorted(a.split("varian ")[1].split(" ")[0] for a in res.alerts)
    assert kinds == ["Hitam", "Navy"]
    assert any("HABIS" in n and "hoodie polos" in n for n in notes)
    assert any("tinggal 8" in n for n in notes)              # "Stok tersedia" -> "Sisa 8": menipis
    assert db.query("SELECT COUNT(*) FROM stock_alerts")[0][0] == 2
    clock.advance(days=1)
    run(tmp_path, "tokopedia", [("Hitam", 0), ("Abu", 4), ("Navy", 1)], clock, db=db)
    board = {r["variant"]: r for r in stock_board(db)}
    assert board["Navy"]["sold_est_per_day"] == 7.0 and board["Hitam"]["available"] == 0
    clock.advance(days=1)
    res, db, _, notes = run(tmp_path, "tokopedia", [("Hitam", 0), ("Abu", 0), ("Navy", 0)], clock, db=db)
    assert any("semua varian" in a for a in res.alerts)


def test_no_variant_product(tmp_path):
    res, db, dev, _ = run(tmp_path, "tokopedia", [], Clock())
    assert res.status == "ok"
    assert db.query("SELECT variant, available FROM stock_snapshots") == [(NO_VARIANT, 1)]


def test_variant_tap_cap(tmp_path):
    res, db, dev, _ = run(tmp_path, "tokopedia", [(f"V{i}", 1 + i) for i in range(6)], Clock(), max_variant_taps=2)
    rows = db.query("SELECT variant, stock FROM stock_snapshots ORDER BY id")
    # V0 sudah terpilih (dibaca tanpa ketuk), V1-V2 diketuk, sisanya melewati batas ketuk: tersedia tanpa angka
    assert rows == [("V0", 1), ("V1", 2), ("V2", 3), ("V3", None), ("V4", None), ("V5", None)]


@pytest.mark.parametrize("mp", ["shopee", "tokopedia", "blibli"])
def test_small_variant_list_ignores_page_buttons(tmp_path, mp):
    # hanya 2 varian: tombol halaman produk di sekitarnya (Kunjungi toko, Lihat Semua) tidak boleh terbaca sebagai varian
    res, db, dev, _ = run(tmp_path, mp, [("Hitam", 23), ("Abu", 4)], Clock())
    assert sorted(r[0] for r in db.query("SELECT variant FROM stock_snapshots")) == ["Abu", "Hitam"]


def test_tokopedia_opens_panel_from_text_not_container(tmp_path):
    """Kontainer baris "N Warna" juga memuat deretan foto; tengahnya jatuh di foto (tidak membuka panel).
    Yang diketuk harus teks "3 Warna" itu sendiri."""
    res, db, dev, _ = run(tmp_path, "tokopedia", [("Hitam", 23), ("Abu", 0), ("Navy", 5)], Clock())
    assert dev.taps[0][2] == "baris varian" and not any(t[2].startswith("foto:") for t in dev.taps)


def test_shopee_photo_that_cannot_be_selected_keeps_last_name(tmp_path):
    """Foto varian yang tidak bisa dipilih (judul tetap): namanya diambil dari urutan cek sebelumnya, supaya
    peralihan "tersedia -> habis" tetap terdeteksi sebagai varian yang sama."""
    class Stubborn(FakeShop):
        def _select(self, label):
            if dict(self.items[self.cur["url"]].variants).get(label) != 0:
                super()._select(label)
    clock = Clock()
    _, db, _, _ = run(tmp_path, "shopee", [("Hitam", 23), ("Abu", 4), ("Navy", 5)], clock)
    clock.advance(days=1)
    dev = Stubborn("shopee", items={URLS["shopee"]: hoodie([("Hitam", 23), ("Abu", 0), ("Navy", 5)])})
    res, db, _, notes = run(tmp_path, "shopee", None, clock, db=db, dev=dev)
    rows = db.query("SELECT variant, available FROM stock_snapshots WHERE run_id=? ORDER BY id", (db.query(
        "SELECT MAX(run_id) FROM stock_snapshots")[0][0],))
    assert rows == [("Hitam", 1), ("Abu", 0), ("Navy", 1)]
    assert any("Abu HABIS" in a for a in res.alerts)


# ---------------------------------------------------------------- struktur layar asli (disamarkan)
TOPED_PANEL = """<?xml version="1.0"?><hierarchy rotation="0">
<node class="android.widget.FrameLayout" content-desc="Lembar bawah" bounds="[0,582][720,1530]">
 <node class="android.view.ViewGroup" clickable="true" bounds="[0,582][720,1530]">
  <node class="android.widget.TextView" text="Pilih varian" bounds="[84,610][250,652]"/>
  <node class="android.widget.TextView" text="49.000" bounds="[236,701][363,745]"/>
  <node class="android.widget.TextView" text="Warna:" bounds="[21,979][106,1011]"/>
  <node class="android.widget.TextView" text="{sel}" bounds="[113,979][180,1011]"/>
  <node class="android.widget.Button" text="Panduan ukuran" clickable="true" bounds="[504,979][699,1011]"/>
  <node class="android.view.ViewGroup" bounds="[21,1025][527,1277]">
   <node class="android.widget.FrameLayout" clickable="true" bounds="[21,1025][193,1109]">
    <node class="android.widget.ImageView" bounds="[49,1046][91,1088]"/>
    <node class="android.widget.TextView" text="Hitam" bounds="[98,1051][165,1083]"/></node>
   <node class="android.widget.FrameLayout" clickable="true" bounds="[193,1025][361,1109]">
    <node class="android.widget.TextView" text="Navy " bounds="[270,1051][333,1083]"/></node>
   <node class="android.widget.FrameLayout" clickable="true" bounds="[361,1025][527,1109]">
    <node class="android.widget.TextView" text="Army" bounds="[438,1051][499,1083]"/></node>
  </node>
  {bottom}
 </node>
</node></hierarchy>"""
TOPED_IN = """<node class="android.widget.TextView" text="Jumlah:" bounds="[21,1331][110,1363]"/>
  <node class="android.widget.TextView" text="Stok tersedia" bounds="[117,1331][512,1363]"/>
  <node class="android.widget.Button" text="Beli langsung" clickable="true" bounds="[21,1446][353,1516]"/>
  <node class="android.widget.Button" text="+ Keranjang" clickable="true" bounds="[367,1446][699,1516]"/>"""
TOPED_OUT = '<node class="android.widget.Button" text="Stok Habis" bounds="[21,1446][699,1516]"/>'


def test_parse_tokopedia_variant_panel():
    ui = get_plugin("tokopedia").full_ui
    root = parse_dump(TOPED_PANEL.format(sel="Hitam", bottom=TOPED_IN))
    assert [c.label for c in parse_variants(root, ui)] == ["Hitam", "Navy", "Army"]
    assert selected_variant(root, ui, "Warna") == "Hitam"
    assert (parse_stock(root, ui).stock, parse_stock(root, ui).available) == (None, True)    # "Stok tersedia"
    out = parse_dump(TOPED_PANEL.format(sel="Army", bottom=TOPED_OUT))
    assert selected_variant(out, ui, "Warna") == "Army"
    assert (parse_stock(out, ui).stock, parse_stock(out, ui).available) == (0, False)        # tombol "Stok Habis"


SHOPEE_PAGE = """<?xml version="1.0"?><hierarchy rotation="0">
<node class="android.widget.FrameLayout" bounds="[0,0][720,1530]">
 <node class="android.widget.TextView" text="Rp" bounds="[21,751][51,783]"/>
 <node class="android.widget.TextView" text="20.000" bounds="[51,741][172,783]"/>
 <node class="android.view.ViewGroup" bounds="[0,1026][720,1180]">
  <node class="android.widget.TextView" text="{head}" bounds="[21,1030][699,1058]"/>
  <node class="android.widget.HorizontalScrollView" bounds="[0,1058][720,1156]">
   <node class="android.view.ViewGroup" clickable="true" bounds="[21,1072][105,1156]">
    <node class="android.widget.ImageView" bounds="[21,1072][105,1156]"/></node>
   <node class="android.view.ViewGroup" clickable="true" bounds="[119,1072][203,1156]">
    <node class="android.widget.ImageView" bounds="[119,1072][203,1156]"/>
    <node class="android.widget.ImageView" bounds="[186,1072][203,1090]"/></node>
  </node>
 </node>
 <node class="android.view.ViewGroup" clickable="true" bounds="[0,1180][720,1279]">
  <node class="android.widget.TextView" text="Besok (Pesan sebelum Besok 10:00)" bounds="[63,1202][470,1230]"/></node>
 <node class="android.widget.TextView" text="Deskripsi" bounds="[21,1484][124,1512]"/>
</node></hierarchy>"""


def test_parse_shopee_photo_variants_and_selected_name():
    ui = get_plugin("shopee").full_ui
    root = parse_dump(SHOPEE_PAGE.format(head="Warna"))
    chips = parse_variants(root, ui)
    assert [(c.group, c.label, c.available) for c in chips] == [("Warna", "", True), ("Warna", "", True)]
    assert selected_variant(root, ui, "Warna") is None              # belum ada foto yang dipilih
    assert selected_variant(parse_dump(SHOPEE_PAGE.format(head="Warna: Navy")), ui, "Warna") == "Navy"


BLIBLI_SCROLLED = """<?xml version="1.0"?><hierarchy rotation="0">
<node class="android.widget.FrameLayout" bounds="[0,0][720,1600]">
 <node class="android.widget.ScrollView" scrollable="true" bounds="[0,0][720,1414]">
  <node class="android.view.ViewGroup" bounds="[0,170][720,350]">
   <node class="android.widget.TextView" text="Warna: " bounds="[28,183][97,209]"/>
   <node class="android.widget.TextView" text="olive" bounds="[104,183][150,209]"/>
   <node class="android.widget.LinearLayout" clickable="true" bounds="[28,223][120,340]">
    <node class="android.widget.ImageView" bounds="[32,227][116,311]"/>
    <node class="android.widget.TextView" text="graphite" bounds="[34,313][114,336]"/></node>
   <node class="android.widget.LinearLayout" clickable="true" bounds="[240,223][332,340]">
    <node class="android.widget.ImageView" bounds="[244,227][328,311]"/>
    <node class="android.widget.TextView" text="olive" bounds="[246,313][326,336]"/></node>
  </node>
  <node class="android.widget.TextView" text="Rp6.912.000" clickable="true" bounds="[28,372][219,416]"/>
  <node class="android.widget.TextView" text="Terjual 57" bounds="[557,371][646,397]"/>
 </node>
 <node class="android.widget.LinearLayout" clickable="true" content-desc="Varian" bounds="[140,181][266,265]">
  <node class="android.widget.TextView" text="Varian" bounds="[168,207][237,238]"/></node>
 <node class="android.widget.LinearLayout" clickable="true" content-desc="Detail" bounds="[392,181][518,265]">
  <node class="android.widget.TextView" text="Detail" bounds="[423,207][487,238]"/></node>
</node></hierarchy>"""


def test_parse_blibli_chips_under_sticky_tab_bar():
    """Halaman Blibli yang sudah digulir: bilah tab ("Varian", "Detail") menempel di atas, di antara judul
    "Warna:" dan chipnya. Tab bukan judul grup dan bukan batas bagian."""
    ui = get_plugin("blibli").full_ui
    root = parse_dump(BLIBLI_SCROLLED)
    assert [(c.group, c.label) for c in parse_variants(root, ui)] == [("Warna", "graphite"), ("Warna", "olive")]
    assert selected_variant(root, ui, "Warna") == "olive"


def test_split_rupiah_price_and_badge_in_title():
    """Panel varian Tokopedia & halaman Shopee: "Rp" terpisah dari angkanya ("Rp" + "49.000"); harga coret
    "Rp55.000" utuh di bawahnya. Judul bisa diawali gambar lencana (karakter "￼")."""
    from radar.pages import parse_product_page
    xml = """<?xml version="1.0"?><hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[0,0][720,1530]">
     <node class="android.widget.TextView" text="49.000" bounds="[236,701][363,745]"/>
     <node class="android.widget.TextView" text="Rp" bounds="[207,713][236,741]"/>
     <node class="android.widget.TextView" text="Rp55.000" bounds="[207,745][309,773]"/>
     <node class="android.widget.TextView" text="\ufffc\ufffcWaistbag Pria Wanita Tas Selempang Crossbody Series" bounds="[21,800][699,860]"/>
    </node></hierarchy>"""
    info = parse_product_page(parse_dump(xml), get_plugin("tokopedia").full_ui)
    assert (info.price, info.original_price) == (49000, 55000)
    assert info.title == "Waistbag Pria Wanita Tas Selempang Crossbody Series"


BLIBLI_OOS = """<?xml version="1.0"?><hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[0,0][720,1530]">
 <node class="android.view.ViewGroup" bounds="[0,720][720,900]">
  <node class="android.widget.TextView" text="Warna: " bounds="[28,734][97,760]"/>
  <node class="android.widget.TextView" text="Black" bounds="[104,734][155,760]"/>
  <node class="android.widget.TextView" text="(Stok habis)" bounds="[162,734][271,760]"/>
  <node class="android.widget.LinearLayout" clickable="true" bounds="[28,774][120,891]">
   <node class="android.widget.ImageView" bounds="[32,778][116,862]"/>
   <node class="android.widget.TextView" text="Black" bounds="[34,864][114,887]"/></node>
  <node class="android.widget.LinearLayout" clickable="true" bounds="[134,774][226,891]">
   <node class="android.widget.ImageView" bounds="[138,778][222,862]"/>
   <node class="android.widget.TextView" text="Gray" bounds="[140,864][220,887]"/></node>
 </node>
 <node class="android.widget.TextView" text="Stoknya lagi habis. Kabari saat stok tersedia" bounds="[0,905][720,965]"/>
 <node class="android.widget.TextView" text="Rp6.799.000" clickable="true" bounds="[28,983][224,1027]"/>
 <node class="android.widget.TextView" text="Ponsel Pintar Contoh 5G [12/256GB]" bounds="[28,1090][692,1121]"/>
 <node class="android.widget.TextView" text="Cek produk serupa" bounds="[289,1457][529,1492]"/>
</node></hierarchy>"""


def test_parse_blibli_sold_out_variant():
    """Blibli asli: varian terpilih yang habis bertanda "(Stok habis)" di samping namanya, plus spanduk
    "Stoknya lagi habis. Kabari saat stok tersedia" (bukan judul produk)."""
    from radar.pages import parse_product_page
    ui = get_plugin("blibli").full_ui
    root = parse_dump(BLIBLI_OOS)
    assert [c.label for c in parse_variants(root, ui)] == ["Black", "Gray"]
    assert selected_variant(root, ui, "Warna") == "Black"
    assert (parse_stock(root, ui).stock, parse_stock(root, ui).available) == (0, False)
    assert parse_product_page(root, ui).title == "Ponsel Pintar Contoh 5G [12/256GB]"


def test_preselected_variant_read_without_tap(tmp_path):
    """Blibli memilih varian terakhir saat halaman dibuka: statusnya dibaca dari layar awal tanpa diketuk."""
    item = hoodie([("Hitam", 23), ("Abu", 4), ("Navy", 0)])
    dev = FakeShop("blibli", items={URLS["blibli"]: item})
    dev._preselect = "Navy"
    res, db, dev, _ = run(tmp_path, "blibli", None, Clock(), dev=dev)
    assert [t[2] for t in dev.taps] == ["Hitam", "Abu"]
    assert db.query("SELECT variant, available FROM stock_snapshots ORDER BY id") == [("Hitam", 1), ("Abu", 1), ("Navy", 0)]
