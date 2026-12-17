import datetime as dt

from fakejobs import FakeItem, FakeShop
from helpers import Clock, make_cfg, make_session

from radar.jobs import load_targets
from radar.jobs.search import match_brand
from radar.jobs.shelf import ShelfSession, ad_hours, keyword_gaps, share_of_shelf
from radar.session import Target


def catalog(prefix="https://shopee.co.id/p"):
    items = {
        f"{prefix}1": FakeItem("KaosKu Kaos Polos Pria Cotton Combed 30s", 45000, "10RB+ terjual", "4.9", ad=True),
        f"{prefix}2": FakeItem("Kaos Polos Pria Lengan Pendek Murah Grosir", 19000, "10RB+ terjual", "4.3"),
        f"{prefix}3": FakeItem("Lokalpride Kaos Polos Premium Oversize", 65000, "5RB+ terjual", "4.8", badge="Star+"),
        f"{prefix}4": FakeItem("KaosKu Kaos Polos Pria Basic Tee Hitam", 49000, "3RB terjual", "4.8"),
        f"{prefix}5": FakeItem("Kaos Polos Anak Laki Cotton Lembut", 25000, "8RB terjual", "4.4"),
        f"{prefix}6": FakeItem("Lokalpride Kaos Polos Pria Heavy Cotton", 89000, "1RB terjual", "4.9", ad=True),
        f"{prefix}7": FakeItem("Kaos Oblong Polos Pria Bahan Adem", 22000, "6RB terjual", "4.2"),
        f"{prefix}8": FakeItem("Kaos Polos Pria Lengan Panjang Slim Fit", 39000, "2RB terjual", "4.5"),
    }
    return items, {"kaos polos pria": list(items)}


def run_once(tmp_path, clock, db=None, **opts):
    items, searches = catalog()
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"shelf": {"top_n": 20, "max_pages": 6, "brands": {"KaosKu": ["kaosku"], "Lokalpride": ["lokalpride"]},
                          **opts}}
    dev = FakeShop("shopee", items=items, searches=searches)
    s, db = make_session(ShelfSession, cfg, dev, "shopee", clock, db=db)
    res = s.run([Target("shopee", "kaos-polos-pria", "", "kaos polos pria", "", {"keyword": "kaos polos pria"})])
    return res, db, dev


def test_shelf_reads_positions_ads_and_brands(tmp_path):
    res, db, dev = run_once(tmp_path, Clock())
    assert res.status == "ok"
    rows = db.query("SELECT position, organic_position, is_ad, brand, price, sold, rating FROM search_results "
                    "ORDER BY position")
    assert len(rows) == 8
    assert rows[0][:4] == (1, None, 1, "KaosKu")       # iklan: tanpa posisi organik
    assert rows[1][:3] == (2, 1, 0)                     # organik pertama
    assert [r[2] for r in rows].count(1) == 2
    assert dev.opened[0] == "https://shopee.co.id/search?keyword=kaos%20polos%20pria"
    assert dev.forbidden_taps == [] and not any(t for t in dev.taps)   # pencarian tidak perlu tap sama sekali


def test_share_ads_and_gap(tmp_path):
    clock = Clock(dt.datetime(2026, 12, 1, 2, 0, tzinfo=dt.timezone.utc))      # 09:00 WIB
    _, db, _ = run_once(tmp_path, clock)
    clock.advance(hours=11)                                                     # 20:00 WIB
    run_once(tmp_path, clock, db=db)
    since = clock.now - dt.timedelta(days=7)
    sos = {s.brand: s for s in share_of_shelf(db, since)}
    assert sos["KaosKu"].slots == 2 and sos["KaosKu"].ad_slots == 1 and sos["KaosKu"].best_position == 1
    assert sos["Lokalpride"].sessions == 2
    assert abs(sum(s.weighted_share for s in sos.values()) - 1.0) < 1e-6
    hrs = ad_hours(db, since)
    assert set(hrs["hours"]) == {9, 20} and hrs["hours"][9][0] == 2
    assert hrs["brands"]["KaosKu"] == {9: 1, 20: 1}
    gaps = keyword_gaps(db, since, my_brands=["KaosKu"])
    g = gaps[0]
    assert g.keyword == "kaos polos pria" and g.median_sold >= 2000 and g.median_rating < 4.7
    assert g.label in ("CELAH", "PANTAU") and g.my_slots == 2


def test_shelf_daily_page_cap_rotates_keywords(tmp_path):
    items, searches = catalog()
    searches.update({"kaos oversize": list(items)[:4], "kaos anak": list(items)[4:]})
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"shelf": {"daily_page_cap": 3, "top_n": 20}}
    clock = Clock()
    dev = FakeShop("shopee", items=items, searches=searches)
    targets = [Target("shopee", k.replace(" ", "-"), "", k, "", {"keyword": k}) for k in searches]
    s, db = make_session(ShelfSession, cfg, dev, "shopee", clock)
    r1 = s.run(targets)
    assert r1.status == "quota"
    done1 = {x.store.key for x in r1.stores if x.status == "ok"}
    clock.advance(days=1)
    s2, _ = make_session(ShelfSession, cfg, dev, "shopee", clock, db=db)
    r2 = s2.run(targets)
    first = r2.stores[0].store.key
    assert first not in done1                       # yang belum terbaca kemarin didahulukan


def test_match_brand_and_keywords_config(tmp_path):
    b = {"KaosKu": ["kaosku"], "Lokal Pride": ["lokal pride", "lokalpride"]}
    assert match_brand("Kaos LOKALPRIDE heavy", b) == "Lokal Pride"
    assert match_brand("Kaos biasa", b) is None
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"shelf": {"keywords": ["kaos polos pria", "kaos oversize"], "marketplaces": ["shopee", "tokopedia"]}}
    assert [t.extra["keyword"] for t in load_targets(cfg, "shelf", "tokopedia")] == ["kaos polos pria", "kaos oversize"]
    assert load_targets(cfg, "shelf", "blibli") == []


import pytest


@pytest.mark.parametrize("mp,prefix", [("tokopedia", "https://www.tokopedia.com/t/p"), ("blibli", "https://www.blibli.com/p/x")])
def test_shelf_other_marketplaces(tmp_path, mp, prefix):
    items, searches = catalog(prefix)
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"shelf": {"top_n": 20, "max_pages": 6}}
    dev = FakeShop(mp, items=items, searches=searches)
    s, db = make_session(ShelfSession, cfg, dev, mp, Clock())
    res = s.run([Target(mp, "k", "", "kaos polos pria", "", {"keyword": "kaos polos pria"})])
    assert res.status == "ok"
    rows = db.query("SELECT is_ad, title, price FROM search_results ORDER BY position")
    assert len(rows) == 8 and sum(r[0] for r in rows) == 2
    assert rows[1][2] == 19000
