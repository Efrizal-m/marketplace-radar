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
