import datetime as dt

from fakejobs import FakeItem, FakeShop
from helpers import Clock, make_cfg, make_session

from radar.jobs.brand import BrandSession, brand_specs, brand_targets, judge, seller_census, violations

P = "https://shopee.co.id/x"


def setup(tmp_path, max_detail=5):
    items = {
        f"{P}1": FakeItem("Glowia Serum Vitamin C 20ml Original BPOM", 150000, "2RB terjual", "4.9",
                          store="Glowia Official Shop", badge="Mall"),
        f"{P}2": FakeItem("Glowia Serum Vitamin C 20ml Murah Promo", 119000, "500 terjual", "4.8",
                          store="Cantik Store Jkt", location="KOTA JAKARTA UTARA"),
        f"{P}3": FakeItem("Serum Glowia Vit C KW Super Grade Ori 20ml", 45000, "300 terjual", "4.1",
                          store="Grosir Kosmetik88", location="KAB. BOGOR"),
        f"{P}4": FakeItem("Glowia Serum Vitamin C 50ml Big Size", 270000, "100 terjual", "4.9", store="Reseller Resmi"),
        f"{P}5": FakeItem("Serum Vitamin C Lain Merek Bukan Glowia Ya", 30000, "9RB terjual", "4.6", store="Toko Lain"),
        f"{P}6": FakeItem("Somethinc Vitamin C Serum 20ml", 99000, "10RB+ terjual", "4.9", store="Somethinc"),
    }
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"brand": {"max_detail_per_keyword": max_detail, "top_n": 40, "brands": [
        {"name": "Glowia", "aliases": ["glowia"], "map_price": 145000,
         "map_rules": [{"match": "50ml", "map_price": 280000}],
         "official_stores": ["Glowia Official"], "keywords": ["glowia serum vitamin c"], "marketplaces": ["shopee"]}]}}
    dev = FakeShop("shopee", items=items, searches={"glowia serum vitamin c": list(items)})
    return cfg, dev


def test_brand_flags_under_map_and_counterfeit_with_evidence(tmp_path):
    cfg, dev = setup(tmp_path)
    notes = []
    clock = Clock()
    s, db = make_session(BrandSession, cfg, dev, "shopee", clock)
    s.notifier.send = notes.append
    res = s.run(brand_targets(cfg, "shopee"))
    assert res.status == "ok", res
    rows = {r[0]: r[1:] for r in db.query(
        "SELECT title, kind, shop_name, gap_pct, location FROM brand_findings ORDER BY id")}
    assert rows["Glowia Serum Vitamin C 20ml Original BPOM"][0] == "ok"          # sesuai MAP: detail tidak dibuka
    assert rows["Glowia Serum Vitamin C 20ml Original BPOM"][1] is None
    murah = rows["Glowia Serum Vitamin C 20ml Murah Promo"]
    assert murah[0] == "under_map" and murah[1] == "Cantik Store Jkt" and murah[2] == -17.9
    kw = rows["Serum Glowia Vit C KW Super Grade Ori 20ml"]
    assert kw[0] == "counterfeit_suspect" and kw[1] == "Grosir Kosmetik88" and kw[3] == "KAB. BOGOR"
    assert rows["Glowia Serum Vitamin C 50ml Big Size"][0] == "under_map"       # MAP khusus 50ml (Rp280.000)
    # Judul yang menumpang nama merek dengan harga jauh di bawah MAP ikut ditandai untuk dicek manual.
    assert rows["Serum Vitamin C Lain Merek Bukan Glowia Ya"][0] == "counterfeit_suspect"
    assert not any("Somethinc" in t for t in rows)                              # merek lain diabaikan
    assert dev.forbidden_taps == []
    assert len([t for t in dev.taps if t[2]]) == 4                              # hanya listing mencurigakan dibuka
    assert notes and "di bawah MAP" in notes[0] and "diduga palsu" in notes[0]
    v = violations(db, clock.now - dt.timedelta(days=1))
    assert v[0]["kind"] == "counterfeit_suspect"
    census = seller_census(db, clock.now - dt.timedelta(days=1))["Glowia"]
    assert {c["shop"] for c in census} == {"Cantik Store Jkt", "Grosir Kosmetik88", "Reseller Resmi", "Toko Lain"}


def test_brand_detail_cap(tmp_path):
    cfg, dev = setup(tmp_path, max_detail=1)
    s, db = make_session(BrandSession, cfg, dev, "shopee", Clock())
    s.run(brand_targets(cfg, "shopee"))
    assert db.query("SELECT COUNT(*) FROM brand_findings WHERE shop_name IS NOT NULL")[0][0] == 1
    assert db.query("SELECT COUNT(*) FROM brand_findings WHERE kind != 'ok'")[0][0] == 4


def test_judge_rules(tmp_path):
    cfg, _ = setup(tmp_path)
    spec = brand_specs(cfg)["Glowia"]
    assert judge(spec, "Glowia serum 20ml", 150000, [r"\bkw\b"], 0.6).kind == "ok"
    assert judge(spec, "Glowia serum 20ml", 80000, [r"\bkw\b"], 0.6).kind == "counterfeit_suspect"
    assert spec.mentions("serum GLOWIA asli") and not spec.mentions("glowiaxyz serum")


def _items_for(mp_url):
    return {
        f"{mp_url}1": FakeItem("Glowia Serum Vitamin C 20ml Original BPOM", 150000, store="Glowia Official Shop"),
        f"{mp_url}2": FakeItem("Glowia Serum Vitamin C 20ml Murah Promo", 119000, store="Cantik Store Jkt",
                               location="KOTA JAKARTA UTARA"),
        f"{mp_url}3": FakeItem("Serum Glowia Vit C KW Super Grade Ori 20ml", 45000, store="Grosir Kosmetik88",
                               location="KAB. BOGOR"),
    }


def _run_mp(tmp_path, mp, url, dev_cls=FakeShop):
    items = _items_for(url)
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"brand": {"max_detail_per_keyword": 5, "top_n": 40, "brands": [
        {"name": "Glowia", "aliases": ["glowia"], "map_price": 145000, "official_stores": ["Glowia Official"],
         "keywords": ["glowia serum vitamin c"], "marketplaces": [mp]}]}}
    dev = dev_cls(mp, items=items, searches={"glowia serum vitamin c": list(items)})
    s, db = make_session(BrandSession, cfg, dev, mp, Clock())
    res = s.run(brand_targets(cfg, mp))
    rows = {r[0]: r[1:] for r in db.query("SELECT title, kind, shop_name, evidence_detail FROM brand_findings")}
    return res, rows, dev


def test_blibli_seller_slot_name_or_city(tmp_path):
    """Kartu hasil pencarian Blibli (tv_seller_info): toko resmi menulis namanya (tidak perlu membuka detail),
    penjual biasa hanya kotanya -> detail dibuka untuk listing mencurigakan (nama dari tv_supplier_name)."""
    res, rows, dev = _run_mp(tmp_path, "blibli", "https://www.blibli.com/p/serum/ps--GLW-")
    assert res.status == "ok", res
    assert rows["Glowia Serum Vitamin C 20ml Original BPOM"][1] == "Glowia Official Shop"
    assert rows["Glowia Serum Vitamin C 20ml Murah Promo"][:2] == ("under_map", "Cantik Store Jkt")
    assert rows["Serum Glowia Vit C KW Super Grade Ori 20ml"][:2] == ("counterfeit_suspect", "Grosir Kosmetik88")
    assert [t[2] for t in dev.taps] == ["Glowia Serum Vitamin C 20ml Murah Promo", "Serum Glowia Vit C KW Super Grade Ori 20ml"]
    assert dev.forbidden_taps == []


def test_tokopedia_store_section_below_first_screen(tmp_path):
    res, rows, dev = _run_mp(tmp_path, "tokopedia", "https://www.tokopedia.com/toko/serum-")
    assert rows["Glowia Serum Vitamin C 20ml Murah Promo"][1] == "Cantik Store Jkt"
    assert rows["Serum Glowia Vit C KW Super Grade Ori 20ml"][1] == "Grosir Kosmetik88"
    assert dev.drags and dev.forbidden_taps == []          # digulir ke bagian toko; "Follow" tidak pernah disentuh


def test_detail_that_does_not_open_does_not_press_back(tmp_path):
    """Ketukan kartu yang tidak membuka halaman produk: jangan tekan kembali (bisa keluar dari hasil pencarian)."""
    class DeadCards(FakeShop):
        def _push(self, screen):
            if screen.get("kind") != "product":
                super()._push(screen)
    backs = []

    class Counting(DeadCards):
        def back(self):
            backs.append(1)
            super().back()
    res, rows, dev = _run_mp(tmp_path, "shopee", "https://shopee.co.id/x", dev_cls=Counting)
    assert res.status == "ok", res
    assert backs == [] and rows["Glowia Serum Vitamin C 20ml Murah Promo"][1] is None


def test_list_moved_after_back_skips_next_detail(tmp_path):
    """Daftar hasil berpindah setelah kembali dari detail: kartu berikutnya tidak diketuk (posisinya tidak lagi
    tepat), supaya nama toko produk lain tidak tercatat sebagai bukti."""
    class Shifty(FakeShop):
        def back(self):
            was_product = self.stack and self.cur["kind"] == "product"
            super().back()
            if was_product:
                self.cur["offset"] = self.cur.get("offset", 0) + 250
    res, rows, dev = _run_mp(tmp_path, "shopee", "https://shopee.co.id/x", dev_cls=Shifty)
    shops = {t: r[1] for t, r in rows.items()}
    assert shops["Glowia Serum Vitamin C 20ml Murah Promo"] == "Cantik Store Jkt"     # detail pertama dibuka
    assert shops["Serum Glowia Vit C KW Super Grade Ori 20ml"] is None                # yang berikutnya dilewati


TOPED_STORE_OCR = """<?xml version="1.0"?><hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[0,0][720,1530]">
 <node class="android.widget.TextView" text="Rp" bounds="[21,295][50,323]"/>
 <node class="android.widget.TextView" text="132.000" bounds="[50,280][192,326]"/>
 <node class="android.view.View" bounds="[0,700][720,900]">
  <node class="android.widget.TextView" resource-id="radar:ocr" text="fal TOKO CONTOH JAYA" bounds="[35,738][591,787]"/>
  <node class="android.widget.TextView" resource-id="radar:ocr" text="Kab. Tangerang (+1 lokasi)" bounds="[107,779][352,799]"/>
  <node class="android.widget.TextView" resource-id="radar:ocr" text="3.7 (3)" bounds="[57,823][123,846]"/>
  <node class="android.widget.TextView" resource-id="radar:ocr" text="0 total barang" bounds="[57,858][200,879]"/>
 </node>
 <node class="android.widget.TextView" resource-id="radar:ocr" text="Lainnya di toko ini" bounds="[23,950][269,978]"/>
 <node class="android.widget.TextView" resource-id="radar:ocr" text="Kab. Bogor" bounds="[23,1300][200,1320]"/>
 <node class="android.widget.TextView" resource-id="radar:ocr" text="Topi Contoh Kanvas" bounds="[23,1260][300,1290]"/>
</node></hierarchy>"""


def test_parse_tokopedia_store_from_ocr_location_line():
    """Bagian toko Tokopedia dibaca OCR; tombol "Follow" tidak terbaca. Nama toko = baris di atas lokasi toko
    (yang di bawahnya ada "total barang"); sisa ikon toko ("fal ") dibuang. Lokasi kartu rekomendasi diabaikan."""
    from radar.marketplaces import get_plugin
    from radar.pages import parse_store_name
    from radar.uixml import parse_dump
    root = parse_dump(TOPED_STORE_OCR)
    assert parse_store_name(root, get_plugin("tokopedia").full_ui) == "TOKO CONTOH JAYA"


def test_counterfeit_words_from_config_are_whole_words(tmp_path):
    """Kata di config ("kw") tidak boleh menandai "Kwalitas"; label alasannya terbaca."""
    from radar.jobs.brand import counterfeit_patterns
    cfg, _ = setup(tmp_path)
    spec = brand_specs(cfg)["Glowia"]
    words = counterfeit_patterns(["kw", "grade ori", r"\bkw\s?\d"])
    assert judge(spec, "Glowia serum 20ml Kwalitas Premium", 150000, words, 0.6).kind == "ok"
    v = judge(spec, "Glowia serum 20ml KW2 grade ori", 150000, words, 0.6)
    assert v.kind == "counterfeit_suspect" and v.reason == "judul memuat grade ori, kw<angka>"


TOPED_OFFICIAL_OCR = """<?xml version="1.0"?><hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[0,0][720,1530]">
 <node class="android.widget.TextView" resource-id="radar:ocr" text="TOKO RESMI CONTOH" bounds="[189,921][367,941]"/>
 <node class="android.widget.TextView" resource-id="radar:ocr" text="TOKCRESMI" bounds="[28,952][84,958]"/>
 <node class="android.widget.TextView" resource-id="radar:ocr" text="Kab. Bekasi {+3 lokasi) 4.8 (147 rb) 319 total barang" bounds="[56,958][316,1059]"/>
 <node class="android.widget.TextView" resource-id="radar:ocr" text="Pasti Ori" bounds="[16,1076][141,1100]"/>
</node></hierarchy>"""


def test_parse_tokopedia_official_store_merged_ocr_lines():
    """Toko resmi (Mall): nama menjorok setelah lencana "Mall", baris lokasi + rating + jumlah barang tergabung jadi
    satu teks OCR, dan teks logo kecil ("TOKCRESMI") di kiri tidak dianggap nama toko."""
    from radar.marketplaces import get_plugin
    from radar.pages import parse_store_name
    from radar.uixml import parse_dump
    assert parse_store_name(parse_dump(TOPED_OFFICIAL_OCR), get_plugin("tokopedia").full_ui) == "TOKO RESMI CONTOH"
