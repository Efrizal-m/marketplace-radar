import pytest
from fakejobs import FakeItem, FakeShop
from helpers import Clock, make_cfg, make_session

from radar.jobs.stock import NO_VARIANT, StockSession, detect_alerts, stock_board
from radar.session import Target

URLS = {"shopee": "https://shopee.co.id/hoodie-i.1.2", "tokopedia": "https://www.tokopedia.com/toko/hoodie",
        "blibli": "https://www.blibli.com/p/hoodie/ps--ABC"}


def hoodie(variants):
    return FakeItem("Hoodie Polos Fleece Tebal Unisex Premium", 129000, store="Hoodie Corner",
                    variant_group="Warna", variants=variants)


def run(tmp_path, mp, variants, clock, db=None, **opts):
    cfg = make_cfg(tmp_path)
    cfg.jobs = {"stock": {"per_variant": True, "max_variant_taps": 8, "low_stock": 10, **opts}}
    dev = FakeShop(mp, items={URLS[mp]: hoodie(variants)})
    s, db = make_session(StockSession, cfg, dev, mp, clock, db=db)
    notes = []
    s.notifier.send = notes.append
    res = s.run([Target(mp, "hoodie", URLS[mp], "Hoodie pesaing", "", {"keyword": "hoodie polos"})])
    return res, db, dev, notes


@pytest.mark.parametrize("mp", ["shopee", "tokopedia", "blibli"])
def test_stock_reads_each_variant(tmp_path, mp):
    res, db, dev, _ = run(tmp_path, mp, [("Hitam", 23), ("Abu", 0), ("Navy", 5)], Clock())
    assert res.status == "ok", res
    rows = {r[0]: r[1:] for r in db.query("SELECT variant, available, stock FROM stock_snapshots")}
    assert rows["Hitam"] == (1, 23)
    assert rows["Abu"] == (0, 0)
    assert rows["Navy"] == (1, 5)
    assert dev.forbidden_taps == []
    assert not any(t[2] == "Abu" for t in dev.taps)          # chip habis tidak disentuh


def test_stockout_alert_and_ads_hint(tmp_path):
    clock = Clock()
    _, db, _, notes = run(tmp_path, "shopee", [("Hitam", 23), ("Abu", 4), ("Navy", 15)], clock)
    assert notes == []                                       # cek pertama: belum ada pembanding
    clock.advance(days=1)
    res, db, _, notes = run(tmp_path, "shopee", [("Hitam", 0), ("Abu", 4), ("Navy", 8)], clock, db=db)
    kinds = sorted(a.split("varian ")[1].split(" ")[0] for a in res.alerts)
    assert kinds == ["Hitam", "Navy"]
    assert any("HABIS" in n and "hoodie polos" in n for n in notes)
    assert any("tinggal 8" in n for n in notes)
    assert db.query("SELECT COUNT(*) FROM stock_alerts")[0][0] == 2
    board = {r["variant"]: r for r in stock_board(db)}
    assert board["Navy"]["sold_est_per_day"] == 7.0 and board["Hitam"]["available"] == 0
    clock.advance(days=1)
    res, db, _, notes = run(tmp_path, "shopee", [("Hitam", 0), ("Abu", 0), ("Navy", 0)], clock, db=db)
    assert any("semua varian" in a for a in res.alerts)


def test_no_variant_product(tmp_path):
    res, db, dev, _ = run(tmp_path, "tokopedia", [], Clock())
    assert res.status == "ok"
    assert db.query("SELECT variant, available FROM stock_snapshots") == [(NO_VARIANT, 1)]


def test_variant_tap_cap(tmp_path):
    res, db, dev, _ = run(tmp_path, "tokopedia", [(f"V{i}", 10 + i) for i in range(6)], Clock(), max_variant_taps=2)
    rows = db.query("SELECT variant, stock FROM stock_snapshots ORDER BY id")
    assert [r[1] for r in rows] == [10, 11, None, None, None, None]


@pytest.mark.parametrize("mp", ["shopee", "tokopedia", "blibli"])
def test_small_variant_sheet_ignores_page_buttons_behind(tmp_path, mp):
    # panel 2 varian lebih pendek: tombol halaman produk di belakangnya tidak boleh terbaca sebagai varian
    res, db, dev, _ = run(tmp_path, mp, [("Hitam", 23), ("Abu", 4)], Clock())
    assert sorted(r[0] for r in db.query("SELECT variant FROM stock_snapshots")) == ["Abu", "Hitam"]
