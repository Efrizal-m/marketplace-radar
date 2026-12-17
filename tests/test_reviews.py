import json

from fakejobs import FakeItem, FakeReview, FakeShop
from helpers import Clock, make_cfg, make_session

from radar.classify import ClaudeClassifier, RuleClassifier
from radar.jobs import load_targets
from radar.jobs.reviews import ReviewSession, category_summary, complaint_map
from radar.session import Target

URL = "https://shopee.co.id/Kaos-Polos-Cotton-Combed-30s-i.11.22"


def kaos(reviews=None):
    return FakeItem("Kaos Polos Cotton Combed 30s Unisex Premium", 39000, store="Kaos Kita Official",
                    reviews=reviews if reviews is not None else [
                        FakeReview(1, "Bahannya tipis banget, baru dicuci sekali udah melar. Kecewa", "Hitam, XL",
                                   reply="Mohon maaf kak, silakan chat kami ya"),
                        FakeReview(1, "Warna beda dengan foto, yang datang abu tua bukan abu muda", "Abu, L"),
                        FakeReview(2, "Ukurannya kekecilan, size chart tidak sesuai", "Putih, M", date="2 minggu lalu"),
                        FakeReview(3, "Pengiriman lama sekali, kurir juga telat 4 hari", "Hitam, L"),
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


def test_reviews_scrolls_to_find_review_section_and_uses_near(tmp_path):
    res, db, dev, s, _ = run(tmp_path)
    # Ada 2 tombol 'Lihat Semua'; yang di-tap harus milik bagian Penilaian Produk (buka daftar ulasan).
    assert any(t[2] == "Lihat Semua" for t in dev.taps)
    assert dev.swipes, "harus scroll untuk menemukan bagian ulasan"
    assert any(t[2].startswith("1 Bintang") for t in dev.taps)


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
