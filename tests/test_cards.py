from catalog import SHOPEE_PRODUCTS
from fakeapp import FakeProduct, N, blibli_screen, shopee_screen, to_xml, tokopedia_screen

from radar.cards import CardExtractor, CardRules, extract_cards
from radar.marketplaces import get_plugin
from radar.uixml import find_clickable_by_text, parse_dump


def _cards(mp, xml):
    return extract_cards(parse_dump(xml), get_plugin(mp).card_rules)


def test_shopee_newest_first_screen():
    cards = _cards("shopee", shopee_screen("newest", "Toko Dapur Rapi Official", SHOPEE_PRODUCTS))
    titles = [c.title for c in cards]
    # baris 1-2 penuh, baris 3 terpotong di bawah layar tapi judul & harga terlihat
    assert titles[:4] == [p.title for p in SHOPEE_PRODUCTS[:4]]
    first = cards[0]
    assert first.price == 89000                      # 'Rp' + '89.000' digabung
    assert first.sold.value == 37 and first.rating == 4.9
    assert first.location == "KOTA JAKARTA BARAT"
    assert cards[1].sold.value == 1200 and cards[1].sold.granularity == 100
    assert cards[3].sold.is_lower_bound and cards[3].sold.value == 10000
    assert cards[2].rating == 5.0 and cards[2].location is None   # baris 2 terpotong: lokasi di luar layar
    # header toko, voucher, tab, dan urutan tidak dianggap produk
    assert not any("Voucher" in t or "Pengikut" in t or t == "Terbaru" for t in titles)


def test_shopee_scrolled_and_missing_fields():
    cards = _cards("shopee", shopee_screen("newest", "Toko", SHOPEE_PRODUCTS, offset=2 * 836))
    by_title = {c.title: c for c in cards}
    celemek = by_title["Celemek Masak Anti Air Motif Kotak Unisex"]
    assert celemek.sold is None and celemek.rating is None and celemek.price == 39000


def test_shopee_nav_targets_found():
    home = parse_dump(shopee_screen("home", "Toko", SHOPEE_PRODUCTS))
    assert find_clickable_by_text(home, r"^Produk$").bounds.as_str() == "[360,560][720,680]"
    pop = parse_dump(shopee_screen("popular", "Toko", SHOPEE_PRODUCTS))
    assert find_clickable_by_text(pop, r"^Terbaru$").bounds.as_str() == "[270,690][540,800]"


def test_tokopedia_cards():
    prods = [FakeProduct("Botol Minum Stainless 1 Liter Tahan Panas Dingin", "Rp89.000", "250+ terjual", "4.9",
                         original_price="Rp120.000", discount="26%", location="Jakarta Barat"),
             FakeProduct("Tumbler Kopi Kaca Double Wall 350ml", "Rp65.000", "terjual 1 rb+", "4.8",
                         location="Kab. Tangerang"),
             FakeProduct("Lunch Box Bento 3 Sekat Microwave Safe", "Rp49.900", None, None, location="Surabaya")]
    cards = _cards("tokopedia", tokopedia_screen("newest", "Toko Botol Kita", prods))
    assert [c.title for c in cards] == [p.title for p in prods]
    assert cards[0].price == 89000 and cards[0].original_price == 120000
    assert cards[0].sold.value == 250 and cards[0].sold.is_lower_bound
    assert cards[1].sold.value == 1000 and cards[1].location == "Kab. Tangerang"
    assert cards[2].sold is None


def test_blibli_title_from_content_desc_and_reviews():
    prods = [FakeProduct("Blender Kaca 1.5L 600 Watt Garansi Resmi", "Rp459.000", "Terjual 1,2 rb", "4.8",
                         reviews="(120)", original_price="Rp599.000", discount="23%")]
    cards = _cards("blibli", blibli_screen("newest", "Elektronik Rumah Official Store", prods))
    assert len(cards) == 1
    c = cards[0]
    assert c.title.startswith("Blender Kaca") and c.reviews == 120 and c.sold.value == 1200
    assert c.price == 459000 and c.original_price == 599000


def test_ad_flag():
    xml = shopee_screen("newest", "Toko", [FakeProduct("Produk Sponsor Ini Pakai Label Iklan", "10.000",
                                                        "Ad", None)])
    cards = _cards("shopee", xml)
    assert cards and cards[0].is_ad


def test_title_resource_id_rule():
    prods = [FakeProduct("Botol Minum Stainless 1 Liter", "Rp89.000", "250+ terjual", "4.9")]
    rules = CardRules(title_resource_ids=("textViewProductName",))
    cards = extract_cards(parse_dump(tokopedia_screen("newest", "Toko", prods)), rules)
    assert [c.title for c in cards] == ["Botol Minum Stainless 1 Liter"]


def test_shopee_real_card_layout_star_badge_and_store_rating():
    # Struktur kartu Shopee 3.87 di HP asli (Des 2026): judul diawali "00" (lencana gambar Star+), rating TOKO
    # "4.8 Penilaian Toko" di bawah blok info; baris tanpa label "Produk Baru" punya blok info pendek (< 120 px),
    # jadi kartu hanya terbaca bila parser bisa naik ke kartu utuh.
    def card(x, title, price, extra):
        info = N("android.view.ViewGroup", b=(x, 1172, x + 344, 1280), children=[
            N("android.widget.TextView", title, (x + 14, 1186, x + 330, 1245)),
            N("android.widget.TextView", "Rp", (x + 14, 1250, x + 39, 1279)),
            N("android.widget.TextView", price, (x + 39, 1246, x + 143, 1280)),
            N("android.widget.TextView", "-59%", (x + 158, 1252, x + 197, 1277))])
        return N("android.view.ViewGroup", b=(x, 828, x + 344, 1343), clickable=True,
                 children=[N("android.widget.ImageView", b=(x, 828, x + 344, 1172)), info, *extra])

    left = card(11, "00RIMBAWAN Official - Tongkat Trekking Lipat Aluminium", "165.000",
                [N("android.widget.TextView", "4.8 Penilaian Toko", (57, 1296, 203, 1323))])
    right = card(365, "00RIMBAWAN STAR - Sarung Tangan Outdoor + Handwarmer", "42.500",
                 [N("android.widget.TextView", "5.0", (411, 1296, 436, 1323)),
                  N("android.widget.TextView", "4 terjual", (460, 1297, 696, 1322))])
    root = N("android.widget.FrameLayout", b=(0, 0, 720, 1600),
             children=[N("android.view.ViewGroup", b=(0, 828, 720, 1343), children=[left, right])])
    cards = _cards("shopee", to_xml(root, "com.shopee.id"))
    assert [c.title for c in cards] == ["RIMBAWAN Official - Tongkat Trekking Lipat Aluminium",
                                        "RIMBAWAN STAR - Sarung Tangan Outdoor + Handwarmer"]
    assert cards[0].price == 165000 and cards[0].rating is None      # 4.8 = rating toko, bukan rating produk
    assert cards[0].bounds.top == 828                                 # kartu utuh (dengan gambar)
    assert cards[1].rating == 5.0 and cards[1].sold.value == 4 and cards[1].price == 42500


def test_shopee_badge_prefix_strips_only_placeholder_zeros():
    ex = CardExtractor(get_plugin("shopee").card_rules)
    assert ex.clean_title("00Masker Penutup Wajah Balaclava") == "Masker Penutup Wajah Balaclava"
    assert ex.clean_title("00[SPECIAL PICK] Hand Warmer") == "[SPECIAL PICK] Hand Warmer"
    assert ex.clean_title("007 Parfum Agen Rahasia") == "007 Parfum Agen Rahasia"
    assert ex.clean_title("0.5mm Pulpen Gel Hitam") == "0.5mm Pulpen Gel Hitam"
    assert ex.clean_title("100 Pcs Plastik Klip") == "100 Pcs Plastik Klip"


BLIBLI_CARD_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node text="" class="androidx.recyclerview.widget.StaggeredGridLayoutManager" package="blibli.mobile.commerce" bounds="[0,312][720,1530]">
 <node text="" class="android.view.ViewGroup" clickable="true" resource-id="blibli.mobile.commerce:id/cl_parent" package="blibli.mobile.commerce" bounds="[28,476][692,742]">
  <node text="" class="android.widget.ImageView" resource-id="blibli.mobile.commerce:id/siv_product" package="blibli.mobile.commerce" bounds="[28,476][294,742]" />
  <node text="Baru" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tvLabel" package="blibli.mobile.commerce" bounds="[44,488][92,516]" />
  <node text="Ponsel Pintar Seri A07 [4/128GB]" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_product_name" package="blibli.mobile.commerce" bounds="[308,476][685,507]" />
  <node text="Rp2.989.080" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_final_price" package="blibli.mobile.commerce" bounds="[308,514][486,549]" />
  <node text="3.299.000" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_strike_through_price" package="blibli.mobile.commerce" bounds="[486,519][585,545]" />
  <node text="9%" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tvLabel" package="blibli.mobile.commerce" bounds="[596,518][631,546]" />
  <node text="mulai Rp135 rb/bln" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_price_additional_info" package="blibli.mobile.commerce" bounds="[308,549][479,575]" />
  <node text="07:58:36" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_promo_label_1" package="blibli.mobile.commerce" bounds="[308,582][416,607]" />
  <node text="Cicilan 0%" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_promo_label_2" package="blibli.mobile.commerce" bounds="[423,582][523,608]" />
  <node text="1–3 hari" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_product_special_attribute" package="blibli.mobile.commerce" bounds="[308,614][629,638]" />
  <node text="5 · Terjual 10" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_rating" package="blibli.mobile.commerce" bounds="[308,645][458,673]" />
 </node>
 <node text="" class="android.view.ViewGroup" clickable="true" resource-id="blibli.mobile.commerce:id/cl_parent" package="blibli.mobile.commerce" bounds="[28,770][692,1036]">
  <node text="Tablet Seri Baru WiFi [8/256] Layar Lebar" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_product_name" package="blibli.mobile.commerce" bounds="[308,770][685,832]" />
  <node text="Rp4.691.080" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_final_price" package="blibli.mobile.commerce" bounds="[308,840][486,875]" />
  <node text="4,8 · Terjual 64" class="android.widget.TextView" resource-id="blibli.mobile.commerce:id/tv_rating" package="blibli.mobile.commerce" bounds="[308,971][476,999]" />
 </node>
</node></hierarchy>"""


def test_blibli_real_card_layout():
    # Kartu daftar Blibli (aplikasi Des 2026): harga coret tanpa "Rp", cicilan "mulai Rp.. rb/bln" bukan judul,
    # rating "5 · Terjual 10" = rating 5 dan terjual 10, lencana "Baru"
    cards = _cards("blibli", BLIBLI_CARD_XML)
    assert [c.title for c in cards] == ["Ponsel Pintar Seri A07 [4/128GB]", "Tablet Seri Baru WiFi [8/256] Layar Lebar"]
    a, b = cards
    assert (a.price, a.original_price, a.sold.value, a.rating) == (2989080, 3299000, 10, 5.0)
    assert "Baru" in a.badges and a.bounds.as_str() == "[28,476][692,742]"
    assert (b.price, b.original_price, b.sold.value, b.rating) == (4691080, None, 64, 4.8)


def test_tokopedia_discount_badge_not_part_of_title():
    """Toko Tokopedia (Des 2026): lencana merah "Harga diskon" di bawah judul, ikonnya terbaca "22" oleh OCR.
    Barisnya tidak boleh digabung ke judul (judul berubah saat promo selesai = produk dikira baru)."""
    from radar.cards import CardExtractor
    from radar.marketplaces import get_plugin
    from radar.ocr import default_breaker
    rules = get_plugin("tokopedia").card_rules
    assert default_breaker(rules.ignore_patterns)("22 Harga diskon")
    ex = CardExtractor(rules)
    assert ex.clean_title("MerekContoh Jaket Rompi Outer Pria Wanita Vest Original 22 Harga diskon") == \
        "MerekContoh Jaket Rompi Outer Pria Wanita Vest Original"
