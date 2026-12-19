import datetime as dt
import json

import pytest
from fakejobs import FakeItem, FakeShop, FakeStore
from helpers import Clock, make_cfg, make_session

from radar.jobs.promo import (PromoSession, card_tags, flash_schedule, moment_of, moment_summary,
                              offers_table, pattern_lift)
from radar.session import Target

STORE = {"shopee": "https://shopee.co.id/glowia.official", "tokopedia": "https://www.tokopedia.com/glowia",
         "blibli": "https://www.blibli.com/merchant/glowia/GLW-60001"}


def items(mp):
    base = {"shopee": "https://shopee.co.id/p-i.9.{}", "tokopedia": "https://www.tokopedia.com/glowia/p{}",
            "blibli": "https://www.blibli.com/p/x/ps--P{}"}[mp]
    specs = [
        FakeItem("PAKET HEMAT Serum Niacinamide 2 pcs + Bonus Pouch", 89000, sold="10rb+ terjual", rating="4.9",
                 original_price=180000, badge="Mall", tags=["Gratis Ongkir"]),
        FakeItem("Beli 2 Gratis 1 Toner Exfoliating Glowia 100ml", 75000, sold="5rb+ terjual", rating="4.8",
                 original_price=150000, badge="Mall", tags=["Gratis Ongkir"]),
        FakeItem("Sunscreen Gel SPF 50 Glowia 50ml Original", 69000, sold="120 terjual", rating="4.7",
                 original_price=79000),
        FakeItem("Masker Wajah Clay Glowia 60gr Original", 45000, sold="80 terjual", rating="4.6"),
        FakeItem("Lip Serum Glowia Warna Natural 5ml", 39000, sold="45 terjual", rating="4.5"),
        FakeItem("Face Wash Gentle Glowia 100ml Original", 35000, sold="60 terjual", rating="4.6",
                 original_price=38000),
    ]
    return {base.format(i): it for i, it in enumerate(specs)}


def store(mp):
    its = items(mp)
    return FakeStore("Glowia Official", vouchers=[("Diskon 10%", "Min. belanja Rp100rb · Maks. potongan Rp25rb"),
                                                   ("Potongan Rp15rb", "Min. belanja Rp150rb")],
                     flash=("Flash Sale", "Berakhir dalam 02:15:30"), bundles=["Paket Bundling: Serum + Toner hemat 20%"],
                     products=list(its)), its


def run(tmp_path, mp, clock, db=None, targets=None, **opts):
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"promo": {"pages_per_store": 4, "top_n": 6, **opts}}
    st, its = store(mp)
    dev = FakeShop(mp, items=its, stores={STORE[mp]: st}, searches={"serum wajah": list(its)})
    s, db = make_session(PromoSession, cfg, dev, mp, clock, db=db)
    targets = targets or [Target(mp, "glowia", STORE[mp], "Glowia Official", "skincare", {})]
    return s.run(targets), db, dev


def test_moment_labels():
    assert moment_of(dt.datetime(2026, 12, 12, 20, 0)) == "tanggal_kembar+prime_time"
    assert moment_of(dt.datetime(2026, 11, 28, 10, 0)) == "gajian"
    assert moment_of(dt.datetime(2026, 11, 15, 10, 0)) == "biasa"


@pytest.mark.parametrize("mp", ["shopee", "tokopedia", "blibli"])
def test_store_offers_and_cards(tmp_path, mp):
    # 12 Des 2026 13:00 UTC = 20:00 WIB → tanggal kembar + prime time
    clock = Clock(dt.datetime(2026, 12, 12, 13, 0, tzinfo=dt.timezone.utc))
    res, db, dev = run(tmp_path, mp, clock)
    assert res.status == "ok", res
    assert dev.forbidden_taps == [] and not any("Klaim" in str(t) for t in dev.taps)
    offers = offers_table(db, clock() - dt.timedelta(days=1))
    kinds = sorted(o["kind"] for o in offers)
    assert kinds.count("voucher") == 2 and "flash_sale" in kinds and "bundle" in kinds
    v10 = next(o for o in offers if o["value_pct"] == 10)
    assert v10["min_spend"] == 100000 and v10["max_discount"] == 25000
    fs = next(o for o in offers if o["kind"] == "flash_sale")
    assert fs["ends_in_s"] == 2 * 3600 + 15 * 60 + 30 and fs["moment"] == "tanggal_kembar+prime_time"
    assert flash_schedule(db, clock() - dt.timedelta(days=1))[f"{mp}/glowia"] == ["berakhir 22:15"]
    cards = db.query("SELECT title, tags, discount_pct FROM promo_cards ORDER BY rank")
    assert len(cards) == 6
    tags = {t: set(json.loads(g)) for t, g, _ in cards}
    first = tags[next(t for t in tags if t.startswith("PAKET HEMAT"))]
    assert {"bundling_di_judul", "bonus_di_judul", "diskon_50+", "badge_toko", "gratis_ongkir",
            "judul_huruf_kapital", "kata_promo_di_judul"} <= first


def test_pattern_lift_and_moments(tmp_path):
    clock = Clock(dt.datetime(2026, 12, 12, 13, 0, tzinfo=dt.timezone.utc))
    _, db, _ = run(tmp_path, "shopee", clock)
    clock.advance(days=3, hours=-8)                         # 15 Des 12:00 WIB: momen biasa
    _, db, _ = run(tmp_path, "shopee", clock, db=db, targets=[
        Target("shopee", "kw-serum", "", "serum wajah", "skincare", {"keyword": "serum wajah"})])
    lift = {t.tag: t for t in pattern_lift(db, clock() - dt.timedelta(days=10))}
    assert lift["bundling_di_judul"].winners_share == 1.0 and lift["bundling_di_judul"].others_share == 0.0
    assert lift["badge_toko"].winners_share > lift["badge_toko"].others_share
    ms = {m["moment"]: m for m in moment_summary(db, clock() - dt.timedelta(days=10))}
    assert ms["tanggal_kembar+prime_time"]["vouchers"] == 2 and ms["tanggal_kembar+prime_time"]["flash_sales"] == 1
    assert ms["biasa"]["vouchers"] == 0


def test_card_tags_plain():
    from radar.cards import ProductCard
    from radar.marketplaces import get_plugin
    ui = get_plugin("tokopedia").full_ui
    assert card_tags(ProductCard("Kaos polos katun combed 30s", 50000), ui) == []


# Halaman depan toko di aplikasi asli (Des 2026). Shopee: blok flash sale hanya ditandai ID (judul & jam berupa
# gambar, hanya ":" yang berupa teks). Blibli: logo flash sale gambar, teks "Berakhir dalam" + jam ber-spasi.
SHOPEE_FRONT_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node text="" class="android.view.ViewGroup" package="com.shopee.id" bounds="[0,0][720,1600]">
 <node text="" class="android.view.ViewGroup" package="com.shopee.id" content-desc="shop_page_shop_tab_flash_sale_ongoing_session" bounds="[15,820][705,897]">
  <node text=":" class="android.widget.TextView" package="com.shopee.id" bounds="[264,844][270,876]" />
  <node text=":" class="android.widget.TextView" package="com.shopee.id" bounds="[314,844][320,876]" />
  <node text="" class="android.view.ViewGroup" package="com.shopee.id" content-desc="shop_page_shop_tab_flash_sale_ongoing_session" bounds="[551,841][691,879]">
   <node text="Lihat Semua" class="android.widget.TextView" package="com.shopee.id" bounds="[551,846][666,875]" />
  </node>
 </node>
</node></hierarchy>"""

BLIBLI_FRONT_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node text="" class="android.view.ViewGroup" package="blibli.mobile.commerce" bounds="[0,0][720,1600]">
 <node text="" class="android.view.ViewGroup" package="blibli.mobile.commerce" bounds="[28,442][567,570]">
  <node text="Diskon 8% (Maks. Rp3.000.000)" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[140,458][487,489]" />
  <node text="Produk tertentu" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[144,493][299,521]" />
  <node text="Tanpa min. transaksi" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[141,528][326,554]" />
 </node>
 <node text="" class="android.view.ViewGroup" package="blibli.mobile.commerce" bounds="[28,733][692,1087]">
  <node text="Berakhir dalam" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[323,757][515,788]" />
  <node text="" class="android.widget.LinearLayout" package="blibli.mobile.commerce" content-desc="08 : 00 : 32" bounds="[515,755][664,789]">
   <node text="0" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[550,759][562,785]" />
   <node text="8" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[562,759][574,785]" />
   <node text=" : " class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[574,759][588,785]" />
  </node>
  <node text="Rp7.270.383" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[70,975][200,1001]" />
  <node text="Beli sekarang" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[70,1008][174,1031]" />
 </node>
</node></hierarchy>"""


def test_real_store_front_flash_sale_and_vouchers():
    from radar.marketplaces import get_plugin
    from radar.pages import parse_offers
    from radar.uixml import parse_dump
    shp = parse_offers(parse_dump(SHOPEE_FRONT_XML), get_plugin("shopee").full_ui)
    assert [(o.kind, o.text) for o in shp] == [("flash_sale", "Flash sale (sedang berlangsung)")]
    bli = {o.kind: o for o in parse_offers(parse_dump(BLIBLI_FRONT_XML), get_plugin("blibli").full_ui)}
    assert (bli["voucher"].value_pct, bli["voucher"].max_discount) == (8.0, 3000000)
    assert bli["flash_sale"].ends_in_s == 8 * 3600 + 32
    assert bli["flash_sale"].text == "Berakhir dalam · 08 : 00 : 32"


def test_product_card_promo_labels_are_not_store_vouchers():
    # Blibli: kartu produk memuat label "Diskon 8%" (promo per produk). Hanya voucher di luar kartu = voucher toko.
    from radar.marketplaces import get_plugin
    from radar.pages import parse_offers
    from radar.uixml import Bounds, parse_dump
    xml = BLIBLI_FRONT_XML.replace("</node></hierarchy>", """
 <node text="" class="android.view.ViewGroup" clickable="true" package="blibli.mobile.commerce" bounds="[28,1100][692,1366]">
  <node text="Ponsel Pintar Seri A17 [8/256GB]" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[308,1100][685,1131]" />
  <node text="Rp4.369.080" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[308,1138][486,1173]" />
  <node text="Diskon 8%" class="android.widget.TextView" package="blibli.mobile.commerce" bounds="[530,1206][627,1232]" />
 </node>
</node></hierarchy>""")
    root = parse_dump(xml)
    ui = get_plugin("blibli").full_ui
    assert sum(o.kind == "voucher" for o in parse_offers(root, ui)) == 2          # tanpa pengecualian: salah hitung
    store_only = parse_offers(root, ui, exclude=[Bounds(28, 1100, 692, 1366)])
    assert [o.text for o in store_only if o.kind == "voucher"] == \
        ["Diskon 8% (Maks. Rp3.000.000) · Produk tertentu · Tanpa min. transaksi"]


def test_shopee_bundle_deal_label_is_not_a_store_voucher():
    """Dekorasi halaman toko Shopee: kartu produk tanpa kontainer per kartu, label paket diskon per produk
    "Pilih 3, diskon 3%" = bundling (beli N barang dapat X%), bukan voucher toko."""
    from radar.marketplaces import get_plugin
    from radar.pages import parse_offers
    from radar.uixml import parse_dump
    xml = """<?xml version="1.0"?><hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[0,0][720,1530]">
     <node class="android.view.ViewGroup" content-desc="shop_page_shop_tab_decoration" bounds="[15,171][704,601]">
      <node class="android.widget.TextView" text="Celana Panjang Pria Outdoor Reguler Contoh" bounds="[45,384][284,444]"/>
      <node class="android.widget.TextView" text="Rp" bounds="[45,448][70,477]"/>
      <node class="android.widget.TextView" text="165.000" bounds="[70,444][174,479]"/>
      <node class="android.widget.TextView" text="-36%" bounds="[189,450][228,475]"/>
      <node class="android.widget.TextView" text="Pilih 3, diskon 3%" bounds="[53,488][187,513]"/>
      <node class="android.widget.TextView" text="881 terjual" bounds="[126,531][285,556]"/>
     </node>
    </node></hierarchy>"""
    offers = parse_offers(parse_dump(xml), get_plugin("shopee").full_ui)
    assert [(o.kind, o.value_pct, o.text) for o in offers] == [("bundle", 3.0, "Pilih 3, diskon 3%")]
