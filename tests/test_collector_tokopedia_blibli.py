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
