import json

from fakejobs import FakeItem, FakeReview, FakeShop
from helpers import Clock, make_cfg, make_session

from radar.classify import ClaudeClassifier, RuleClassifier
from radar.jobs import load_targets
from radar.jobs.reviews import ReviewSession, category_summary, complaint_map
from radar.marketplaces import get_plugin
from radar.marketplaces.ui import COMMON_UI
from radar.pages import next_review_scroll, parse_reviews
from radar.session import Target
from radar.uixml import parse_dump

URL = "https://shopee.co.id/Kaos-Polos-Cotton-Combed-30s-i.11.22"


def kaos(reviews=None):
    return FakeItem("Kaos Polos Cotton Combed 30s Unisex Premium", 39000, store="Kaos Kita Official",
                    reviews=reviews if reviews is not None else [
                        FakeReview(1, "Bahannya tipis banget, baru dicuci sekali udah melar. Kecewa", "Hitam, XL",
                                   reply="Mohon maaf kak, silakan chat kami ya", media=True),
                        FakeReview(1, "Warna beda dengan foto, yang datang abu tua bukan abu muda", "Abu, L"),
                        FakeReview(2, "Ukurannya kekecilan, size chart tidak sesuai", "Putih, M", date="2 minggu lalu"),
                        FakeReview(3, "Pengiriman lama sekali, kurir juga telat 4 hari", "Hitam, L", media=True),
                        FakeReview(3, "lumayan sih untuk harga segini", None, name="Budi S."),
                        FakeReview(5, "Mantap sesuai pesanan, bahan adem", "Hitam, XL"),
                        FakeReview(4, "Bagus, pengiriman cepat", "Navy, L"),
                    ])


def run(tmp_path, mp="shopee", url=URL, item=None, **opts):
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"reviews": {"stars": [1, 2, 3], "pages_per_star": 2, **opts}}
    dev = FakeShop(mp, items={url: item or kaos()})
    clock = Clock()
    s, db = make_session(ReviewSession, cfg, dev, mp, clock)
    res = s.run([Target(mp, "kaos", url, "Kaos", "fashion")])
    return res, db, dev, s, clock


def test_reviews_low_stars_only_no_names(tmp_path):
    res, db, dev, s, _ = run(tmp_path)
    assert res.status == "ok", res
    rows = db.query("SELECT rating, variant, text, categories FROM reviews ORDER BY rating, id")
    assert [r[0] for r in rows] == [1, 1, 2, 3, 3]
    texts = " ".join(r[2] for r in rows)
    assert "Mantap" not in texts and "pengiriman cepat" not in texts      # bintang 4-5 tidak diambil
    assert "a***r" not in texts and "Budi S." not in texts               # nama pengulas tidak disimpan
    assert "Mohon maaf kak" not in texts                                  # balasan penjual dibuang
    assert rows[0][1] == "Hitam, XL"
    cats = {r[2][:12]: json.loads(r[3]) for r in rows}
    assert "kualitas_bahan" in cats["Bahannya tip"]
    assert "warna_beda" in cats["Warna beda d"]
    assert "ukuran" in cats["Ukurannya ke"]
    assert "pengiriman" in cats["Pengiriman l"]
    assert dev.forbidden_taps == []                                       # tidak pernah menyentuh Beli/Keranjang/Chat


def test_reviews_shopee_header_and_star_popup(tmp_path):
    res, db, dev, s, _ = run(tmp_path)
    labels = [t[2] for t in dev.taps]
    # Shopee 3.87: bagian ulasan tanpa 'Lihat Semua'; judul "Penilaian Produk" yang diketuk (setelah scroll)
    assert "Penilaian Produk" in labels and "Lihat Semua" not in labels
    assert dev.drags[0][1] - dev.drags[0][3] > 1000, "harus menggulir (seret-tahan) untuk menemukan bagian ulasan"
    # popup bintang: satu bintang per kali; tombol filternya lalu bertuliskan "1 Bintang", "2 Bintang"
    flow = [lab for lab in labels if "Bintang" in lab or lab.startswith("select_star") or lab == "OK"]
    assert flow == ["Bintang", "select_star_1", "OK", "1 Bintang", "select_star_2", "OK",
                    "2 Bintang", "select_star_3", "OK"]
    info = json.loads(db.query("SELECT info FROM target_state WHERE job='reviews'")[0][0])
    assert info["star_filter"] is True and info["new_reviews"] == 5
    # daftar digeser dengan seret-tahan; titik sentuh awal (y1 + 48) selalu di dalam daftar, bukan di bilah Beli
    assert dev.drags and all(258 < d[1] + 48 < 2169 for d in dev.drags)
    assert dev.forbidden_taps == []


def test_reviews_shopee_reads_every_card_whole(tmp_path):
    """Kartu ulasan tinggi (video) + nama pengguna huruf kecil: tiap kartu terbaca utuh (bintang dari ikon,
    varian, teks), tidak ada yang terpotong atau terlewat, dan nama pengguna tidak pernah tersimpan."""
    def date(i):                    # ulasan tahun ini ditulis tanpa tahun ("06 Mar")
        return f"{10 + i} Mar" if i % 2 else f"{10 + i} Mei 2024"
    revs = [FakeReview(1 + i % 3, f"Ulasan ke-{i}: jahitan lepas setelah dipakai {i + 2} hari, kecewa berat",
                       f"Hitam, {38 + i}", date=date(i), name=f"pembelisetia{i}", media=i % 2 == 0,
                       reply="Mohon maaf kak, silakan hubungi kami" if i % 3 == 0 else None,
                       update="Ternyata jahitannya lepas lagi minggu ini" if i == 4 else None)
            for i in range(9)]
    revs.append(FakeReview(5, "Mantap sekali, sesuai deskripsi dan cepat sampai", "Hitam, 40", name="puassekali"))
    res, db, dev, s, clock = run(tmp_path, item=kaos(revs), pages_per_star=3)
    assert res.status == "ok", res
    rows = db.query("SELECT rating, variant, review_date, text FROM reviews ORDER BY rating, id")
    expect = sorted(range(9), key=lambda i: (1 + i % 3, i))
    # tanggal tanpa tahun disimpan dengan tahun berjalan (jam uji: Des 2026): "11 Mar" -> "11 Mar 2026"
    stored = [date(i) if i % 2 == 0 else f"{date(i)} {clock.now.year}" for i in expect]
    assert [(r[0], r[1], r[2]) for r in rows] == [(1 + i % 3, f"Hitam, {38 + i}", d) for i, d in zip(expect, stored)]
    texts = " ".join(r[3] for r in rows)
    assert all(f"Ulasan ke-{i}:" in texts for i in range(9))
    # Update Penilaian digabung ke ulasan aslinya (satu baris), balasan penjual dibuang
    upd = [r[3] for r in rows if "Ulasan ke-4:" in r[3]]
    assert upd == ["Ulasan ke-4: jahitan lepas setelah dipakai 6 hari, kecewa berat | Update: "
                   "Ternyata jahitannya lepas lagi minggu ini"]
    assert "Mohon maaf" not in texts and "Respon Penjual" not in texts
    for leaked in ("pembelisetia", "puassekali", "pembeli_video", "k*****w", "Lihat Lainnya", "Membantu", "0:11"):
        assert leaked not in texts
    assert dev.forbidden_taps == []


def test_reviews_shopee_star_filter_not_applied_falls_back(tmp_path):
    """Popup tertutup tapi filternya tidak terpasang: baca daftar apa adanya, simpan hanya bintang 1–3 yang jelas."""
    class StuckFilter(FakeShop):
        def _apply_stars(self, stars):
            self.cur.update(popup=False)
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"reviews": {"stars": [1, 2, 3], "pages_per_star": 2}}
    dev = StuckFilter("shopee", items={URL: kaos()})
    s, db = make_session(ReviewSession, cfg, dev, "shopee", Clock())
    res = s.run([Target("shopee", "kaos", URL, "Kaos", "fashion")])
    assert res.status == "ok", res
    assert sorted(r[0] for r in db.query("SELECT rating FROM reviews")) == [1, 1, 2, 3, 3]
    assert ("warn", "star_filter_missing") in db.query("SELECT level, kind FROM events")
    assert json.loads(db.query("SELECT info FROM target_state")[0][0])["star_filter"] is False


def test_reviews_dedupe_and_rescan_interval(tmp_path):
    res, db, dev, s, clock = run(tmp_path)
    n1 = db.query("SELECT COUNT(*) FROM reviews")[0][0]
    s2, _ = make_session(ReviewSession, s.cfg, dev, "shopee", clock, db=db)
    r2 = s2.run([Target("shopee", "kaos", URL, "Kaos", "fashion")])
    assert r2.note.startswith("0/0") or r2.cards == 0           # belum 7 hari: produk tidak dipindai ulang
    clock.advance(days=8)
    s3, _ = make_session(ReviewSession, s.cfg, dev, "shopee", clock, db=db)
    r3 = s3.run([Target("shopee", "kaos", URL, "Kaos", "fashion")])
    assert r3.status == "ok" and r3.cards == 0                  # ulasan sama tidak disimpan dua kali
    assert db.query("SELECT COUNT(*) FROM reviews")[0][0] == n1


def test_reviews_tokopedia_star_chips(tmp_path):
    url = "https://www.tokopedia.com/kaoskita/kaos-polos"
    res, db, dev, s, _ = run(tmp_path, mp="tokopedia", url=url)
    assert res.status == "ok"
    assert db.query("SELECT COUNT(*) FROM reviews")[0][0] == 5
    # Ada 2 tombol 'Lihat Semua' (setelah scroll); yang di-tap milik bagian Ulasan Pembeli, lalu chip bintang
    assert [t[2] for t in dev.taps].count("Lihat Semua") == 1 and dev.drags
    assert any(t[2] == "★ 2" for t in dev.taps)


def test_reviews_captcha_stops(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = FakeShop("shopee", items={URL: kaos()}, interrupt_at_dump=3)
    s, db = make_session(ReviewSession, cfg, dev, "shopee", Clock())
    res = s.run([Target("shopee", "kaos", URL, "Kaos")])
    assert res.status == "stopped:captcha"


def test_complaint_map(tmp_path):
    res, db, *_ = run(tmp_path)
    cm = complaint_map(db)
    assert len(cm) == 1
    p = cm[0]
    assert p.total == 5 and p.by_star == {1: 2, 2: 1, 3: 2}
    assert p.counts["kualitas_bahan"] >= 1 and p.examples["warna_beda"]
    summ = category_summary(cm)
    assert summ["fashion"]["total"] == 5


def test_rule_classifier_slang():
    c = RuleClassifier()
    assert "palsu_kw" in c.classify_text("ini barang KW, bukan ori sama sekali")
    assert "tidak_berfungsi" in c.classify_text("baru seminggu udah mati total gak bisa nyala")
    assert "kemasan" in c.classify_text("packing asal, botolnya bocor semua")
    assert c.classify_text("biasa aja") == ["lainnya"]
    # dari ulasan asli (Des 2026) yang sebelumnya jatuh ke "lainnya" / kehilangan kategori
    assert "ukuran" in c.classify_text("Tas nya kecil banget terus selendang nya ga bisa di panjangin")
    assert "ukuran" in c.classify_text("Kapasitas: ke besaran kain dalam mudah sobek")
    assert "tidak_sesuai" in c.classify_text("produk yg dikirim ternyata tidak sesuai yg dipesan, beda dr pilihan nya")


class _Resp:
    def __init__(self, text, stop="end_turn"):
        self.content = [type("B", (), {"type": "text", "text": text})()]
        self.stop_reason = stop


class _FakeClient:
    def __init__(self, payload=None, fail=False):
        self.payload, self.fail, self.calls = payload, fail, []
        outer = self

        class _M:
            def create(self, **kw):
                outer.calls.append(kw)
                if outer.fail:
                    raise ConnectionError("offline")
                return _Resp(json.dumps(outer.payload))
        self.messages = _M()
        self.beta = type("Beta", (), {"messages": _M()})()


def test_claude_classifier_structured_output_and_fallback():
    items = [{"text": "bahan tipis"}, {"text": "kurir lama"}]
    cl = ClaudeClassifier(client=_FakeClient({"results": [{"i": 0, "categories": ["kualitas_bahan"]},
                                                          {"i": 1, "categories": ["pengiriman", "bukan_kategori"]}]}))
    out = cl.classify(items)
    assert out == [["kualitas_bahan"], ["pengiriman"]]
    kw = cl._client.calls[0]
    assert kw["model"] == "claude-opus-5-5" and "thinking" not in kw
    assert kw["output_config"]["format"]["schema"]["additionalProperties"] is False
    off = ClaudeClassifier(client=_FakeClient(fail=True))
    assert off.classify(items)[1] == ["pengiriman"] and off.used_fallback == 2


def test_load_targets_from_config(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"reviews": {"targets": [
        {"marketplace": "shopee", "url": URL, "name": "Kaos A", "category": "fashion"},
        {"marketplace": "tokopedia", "url": "https://www.tokopedia.com/a/b", "name": "Kaos B"}]}}
    ts = load_targets(cfg, "reviews", "shopee")
    assert [t.key for t in ts] == ["kaos-a"] and ts[0].category == "fashion"


# ---------------------------------------------------------------- kartu ulasan Shopee asli (disamarkan)
SHOPEE_CARD = """<?xml version="1.0"?><hierarchy rotation="0">
<node class="android.widget.FrameLayout" bounds="[0,0][720,1530]">
 <node resource-id="rating_list" class="android.widget.ScrollView" scrollable="true" bounds="[0,172][720,1446]">
  <node resource-id="comment_text" class="android.view.ViewGroup" bounds="[0,400][720,1200]">
   <node resource-id="rating_card" class="android.view.ViewGroup" bounds="[0,400][720,1200]">
    <node resource-id="user_name" class="android.view.ViewGroup" clickable="true" bounds="[77,430][190,455]">
     <node resource-id="author_username" class="android.widget.TextView" text="pembelisetia" bounds="[77,430][190,455]"/>
    </node>
    <node resource-id="icon_star1" class="android.view.ViewGroup" bounds="[21,484][147,505]"/>
    <node class="android.widget.TextView" text="Variasi: Hitam" bounds="[21,526][178,554]"/>
    <node resource-id="comment_text" class="android.view.ViewGroup" bounds="[21,568][699,757]">
     <node resource-id="highlighted_text" class="android.widget.TextView" text="Udah 2x dikecewain, jahitannya lepas" bounds="[21,568][699,673]"/>
     <node class="android.widget.TextView" text="Desain: Kecewa" bounds="[21,687][197,722]"/>
     <node class="android.widget.TextView" text="Lihat Lainnya" bounds="[551,722][699,757]"/>
    </node>
    <node class="android.widget.TextView" text="0:09" bounds="[317,1109][351,1134]"/>
    <node resource-id="timestamp" class="android.widget.TextView" text="04 Mei 2024" bounds="[21,1150][137,1175]"/>
    <node resource-id="like_number_label" class="android.widget.TextView" text="Membantu (3)" bounds="[508,1150][664,1175]"/>
   </node>
  </node>
  <node resource-id="rating_card" class="android.view.ViewGroup" bounds="[0,1200][720,1446]">
   <node resource-id="icon_star2" class="android.view.ViewGroup" bounds="[21,1284][147,1305]"/>
  </node>
 </node>
</node></hierarchy>"""


def test_parse_shopee_review_card_rating_icon_and_no_username():
    root = parse_dump(SHOPEE_CARD)
    items = parse_reviews(root, get_plugin("shopee").full_ui)
    assert [(r.rating, r.variant, r.date, r.text) for r in items] == \
        [(1, "Hitam", "04 Mei 2024", "Udah 2x dikecewain, jahitannya lepas Desain: Kecewa")]
    assert items[0].area.top == 172 and items[0].area.bottom == 1446
    # tanpa review_ignore_ids nama pengguna huruf kecil lolos sebagai teks ulasan: itu sebabnya dibuang lewat id
    assert "pembelisetia" in parse_reviews(root, COMMON_UI)[0].text


def test_next_review_scroll_brings_first_cut_card_to_top():
    root = parse_dump(SHOPEE_CARD)
    ui = get_plugin("shopee").full_ui
    items = parse_reviews(root, ui)
    # kartu kedua (mulai y=1200) terpotong di bawah daftar: dibawa ke atas daftar (172) dengan sisa 24 px
    dist, area = next_review_scroll(root, items, ui)
    assert dist == 1200 - 172 - 24 and (area.top, area.bottom) == (172, 1446)
    # tanpa id kartu: ulasan terakhir yang terbaca digeser keluar layar
    dist, _ = next_review_scroll(root, items, COMMON_UI)
    assert dist == 1200 - 172 - 24
    # kartu yang belum utuh sudah di atas daftar (lebih tinggi dari daftar): tidak ada patokan
    tall = parse_dump(SHOPEE_CARD.replace('bounds="[0,1200][720,1446]"', 'bounds="[0,180][720,1446]"'))
    assert next_review_scroll(tall, parse_reviews(tall, ui), ui)[0] is None


# kartu asli dengan "Update Penilaian": dua tanggal & dua balasan penjual dalam satu rating_card (disamarkan)
SHOPEE_UPDATE_CARD = """<?xml version="1.0"?><hierarchy rotation="0">
<node class="android.widget.FrameLayout" bounds="[0,0][720,1530]">
 <node resource-id="rating_list" class="android.widget.ScrollView" scrollable="true" bounds="[0,172][720,1446]">
  <node resource-id="rating_card" class="android.view.ViewGroup" bounds="[0,196][720,1427]">
   <node resource-id="user_name" class="android.view.ViewGroup" clickable="true" bounds="[77,226][200,251]">
    <node resource-id="author_username" class="android.widget.TextView" text="pembeli875" bounds="[77,226][200,251]"/>
   </node>
   <node resource-id="icon_star3" class="android.view.ViewGroup" bounds="[21,280][147,301]"/>
   <node class="android.widget.TextView" text="Variasi: Hitam" bounds="[21,322][178,350]"/>
   <node resource-id="comment_text" class="android.view.ViewGroup" bounds="[21,364][699,1024]">
    <node resource-id="highlighted_text" class="android.widget.TextView" text="Barang bagus sesuai harga, resleting kuat" bounds="[21,364][699,434]"/>
    <node class="android.widget.TextView" text="Kenyamanan: nyaman dipakai harian" bounds="[21,448][699,518]"/>
    <node class="android.widget.TextView" text="Lihat Lainnya" bounds="[551,518][699,553]"/>
    <node class="android.widget.TextView" text="0:16" bounds="[431,989][465,1014]"/>
   </node>
   <node resource-id="comment_text" class="android.view.ViewGroup" bounds="[21,1024][699,1154]">
    <node resource-id="timestamp" class="android.widget.TextView" text="06 Mar" bounds="[21,1047][86,1072]"/>
    <node resource-id="like_number_label" class="android.widget.TextView" text="Membantu" bounds="[563,1047][664,1072]"/>
    <node class="android.widget.TextView" text="Respon Penjual: Hallo Kak, mohon maaf atas kendalanya" bounds="[35,1108][627,1140]"/>
   </node>
   <node resource-id="comment_text" class="android.view.ViewGroup" bounds="[21,1153][699,1405]">
    <node class="android.widget.TextView" text="Update Penilaian" bounds="[35,1174][220,1202]"/>
    <node resource-id="highlighted_text" class="android.widget.TextView" text="Ternyata jahitan bawah cepat lepas" bounds="[21,1209][699,1279]"/>
    <node class="android.widget.TextView" text="Lihat Lainnya" bounds="[551,1244][699,1279]"/>
    <node resource-id="timestamp" class="android.widget.TextView" text="07 Mar" bounds="[21,1300][86,1325]"/>
    <node class="android.widget.TextView" text="Respon Penjual: Hallo Kak, mohon maaf atas kendalanya" bounds="[35,1360][627,1391]"/>
   </node>
  </node>
  <node resource-id="rating_card" class="android.view.ViewGroup" bounds="[0,1427][720,1446]"/>
 </node>
</node></hierarchy>"""


def test_parse_shopee_card_with_update_is_one_review():
    root = parse_dump(SHOPEE_UPDATE_CARD)
    items = parse_reviews(root, get_plugin("shopee").full_ui)
    assert [(r.rating, r.variant, r.date, r.text) for r in items] == [
        (3, "Hitam", "06 Mar", "Barang bagus sesuai harga, resleting kuat Kenyamanan: nyaman dipakai harian "
                               "| Update: Ternyata jahitan bawah cepat lepas")]
    # kartu yang terpotong di bawah daftar (belum utuh) tidak dibaca sebagai ulasan ...
    ui = get_plugin("shopee").full_ui
    cut = parse_dump(SHOPEE_UPDATE_CARD.replace('bounds="[0,196][720,1427]"', 'bounds="[0,196][720,1446]"'))
    assert parse_reviews(cut, ui) == []
    # ... kecuali diminta sebagai potongan (untuk disambung): kartu ini sudah di puncak daftar, jadi lebih tinggi
    # dari daftar; gulir berikutnya memakai jarak bawaan (tumpang-tindih) agar sambungannya tidak terputus
    part = parse_reviews(cut, ui, partial=True)
    assert [(r.cut, r.rating, r.date) for r in part] == [("bottom", 3, "06 Mar")]
    assert next_review_scroll(cut, [], ui)[0] is None


def test_reviews_shopee_card_taller_than_list_is_stitched(tmp_path):
    """Kartu lebih tinggi dari daftar (teks panjang + video + balasan + Update): bagian atasnya (bintang, varian,
    teks) dan bawahnya (tanggal, Update) terbaca di dua layar lalu disambung jadi satu ulasan."""
    long = "Ulasan panjang: " + "bahan tipis dan jahitan mudah lepas, " * 20 + "kecewa."
    revs = [FakeReview(1, "Resleting macet setelah seminggu dipakai", "Abu, M", date="05 Mar"),
            FakeReview(1, long, "Hitam, L", date="12 Mar", name="pembelikecewa", media=True,
                       reply="Mohon maaf kak", update="Sudah dikomplain tapi belum ada solusi", update_date="20 Mar"),
            FakeReview(2, "Warna agak beda dengan foto di etalase", "Navy, S", date="13 Mar")]
    res, db, dev, s, _ = run(tmp_path, item=kaos(revs), pages_per_star=4)
    assert res.status == "ok", res
    rows = db.query("SELECT rating, variant, review_date, text FROM reviews ORDER BY id")
    assert [(r[0], r[1], r[2]) for r in rows] == [(1, "Abu, M", "05 Mar 2026"), (1, "Hitam, L", "12 Mar 2026"),
                                                  (2, "Navy, S", "13 Mar 2026")]
    assert rows[1][3] == long + " | Update: Sudah dikomplain tapi belum ada solusi"


def test_reviews_product_title_without_badge_leftover(tmp_path):
    item = kaos()
    item.title = "0" + item.title           # sisa lencana Shopee di depan judul halaman produk ("0Tas ...")
    res, db, *_ = run(tmp_path, item=item)
    assert db.query("SELECT DISTINCT product_title FROM reviews")[0][0] == "Kaos Polos Cotton Combed 30s Unisex Premium"
