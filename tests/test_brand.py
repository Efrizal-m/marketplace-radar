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
