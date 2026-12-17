import copy
import datetime as dt

from catalog import SHOPEE_PRODUCTS
from fakeapp import FakeDevice, FakeProduct
from helpers import Clock, make_cfg, make_collector, store

from radar.report import format_table, render_html, write_csv
from radar.scoring import compute_scores

URL = "https://shopee.co.id/dapurrapi"
URL2 = "https://shopee.co.id/rumahku.id"

# terjual per hari ke-0, 3, 7, 10 (jadwal 2x seminggu: Selasa & Jumat)
SOLD = {
    "Rak Bumbu": ["37 terjual", "160 terjual", "520 terjual", "1,1RB terjual"],
    "Spatula": ["1,2RB terjual", "1,2RB terjual", "1,3RB terjual", "1,3RB terjual"],
    "Talenan": ["10RB+ terjual"] * 4,
    "Saringan": ["88 terjual", "89 terjual", "91 terjual", "93 terjual"],
}


def _set(products, prefix, text):
    for p in products:
        if p.title.startswith(prefix):
            p.sold = text


def simulate(tmp_path):
    cfg = make_cfg(tmp_path)
    prods = copy.deepcopy(SHOPEE_PRODUCTS)
    other = [FakeProduct(f"Keranjang Lipat Serbaguna Model {i:02d} Warna Pastel", f"{25 + i}.000",
                         f"{i * 3} terjual", "4.8") for i in range(1, 5)]
    stores = {URL: ("Toko Dapur Rapi Official", prods), URL2: ("Rumahku ID", other)}
    clock = Clock(dt.datetime(2026, 12, 1, 2, 0, tzinfo=dt.timezone.utc))
    db = None
    for i, day in enumerate([0, 3, 7, 10]):
        clock.now = dt.datetime(2026, 12, 1, 2, 0, tzinfo=dt.timezone.utc) + dt.timedelta(days=day)
        for prefix, seq in SOLD.items():
            _set(prods, prefix, seq[i])
        for j, p in enumerate(other):
            p.sold = f"{(j + 1) * 3 + i} terjual"
        if day == 7:
            prods.insert(0, FakeProduct("Tatakan Panci Silikon Anti Panas Motif Daun", "22.000", "12 terjual", "5.0"))
        if day == 10:
            _set(prods, "Tatakan Panci", "95 terjual")
            prods.insert(0, FakeProduct("Organizer Laci Dapur Expandable Bambu", "99.000", None, None))
        dev = FakeDevice("shopee", stores)
        col, db = make_collector(cfg, dev, "shopee", clock, db=db)
        res = col.run([store("shopee", "dapurrapi", URL, "Toko Dapur Rapi"), store("shopee", "rumahku", URL2)])
        assert res.status == "ok", res
    return cfg, db, clock


def test_breakout_detection(tmp_path):
    cfg, db, clock = simulate(tmp_path)
    scores = compute_scores(db, cfg.scoring, "shopee", now=clock.now)
    by = {s.title.split(" ")[0] + " " + s.title.split(" ")[1]: s for s in scores}
    top = scores[0]
    assert top.title.startswith("Rak Bumbu") and top.label == "BREAKOUT"
    assert round(top.velocity) == round((1100 - 37) / 10)
    assert top.store_name == "Toko Dapur Rapi"
    # produk baru di tab Terbaru (muncul hari ke-7) yang langsung laku
    tat = by["Tatakan Panci"]
    assert tat.is_new_listing and tat.label in ("BREAKOUT", "NAIK") and tat.span_days == 3.0
    # angka dibulatkan 10RB+ yang tidak berubah: tidak dianggap naik, ditandai belum pasti
    tal = by["Talenan Kayu"]
    assert tal.delta == 0 and tal.uncertain and tal.label == "-"
    # produk yang baru muncul di run terakhir: BARU (belum ada rentang waktu)
    assert by["Organizer Laci"].label == "BARU"
    # produk stagnan tidak masuk
    assert by["Saringan Minyak"].label == "-"
    # urutan skor: Rak Bumbu > Tatakan > Spatula
    order = [s.title.split()[0] for s in scores]
    assert order.index("Rak") < order.index("Tatakan") < order.index("Spatula")
    # semua 4 run tercatat
    assert len(db.recent_runs(10)) == 4


def test_window_excludes_old(tmp_path):
    cfg, db, clock = simulate(tmp_path)
    cfg.scoring.window_days = 5   # hanya run hari ke-7 dan ke-10
    s = {x.title[:9]: x for x in compute_scores(db, cfg.scoring, now=clock.now)}
    assert s["Rak Bumbu"].start_value == 520 and s["Rak Bumbu"].span_days == 3.0


def test_reports(tmp_path):
    cfg, db, clock = simulate(tmp_path)
    scores = compute_scores(db, cfg.scoring, now=clock.now)
    txt = format_table(scores, 5)
    assert "BREAKOUT" in txt and "Rak Bumbu" in txt
    write_csv(scores, str(tmp_path / "out.csv"))
    assert (tmp_path / "out.csv").read_text().count("\n") == len(scores) + 1
    page = render_html(scores, db.recent_runs(5), db.recent_events(5))
    assert "<table>" in page and "Rak Bumbu" in page and "BREAKOUT" in page


def test_truncated_title_matches_same_product(tmp_path):
    from radar.cards import ProductCard
    from radar.storage import Storage, utcnow
    db = Storage(f"sqlite:///{tmp_path}/t.db")
    full = ProductCard(title="Rak Bumbu Dapur Putar 360 Derajat 2 Susun Anti Karat")
    cut = ProductCard(title="Rak Bumbu Dapur Putar 360 Derajat 2 Su...")
    a = db.match_or_create_product("shopee", "x", cut, utcnow())
    b = db.match_or_create_product("shopee", "x", full, utcnow())
    assert a == b
    assert db.query("SELECT title FROM products WHERE id=?", (a,))[0][0] == full.title
    other = db.match_or_create_product("shopee", "y", full, utcnow())
    assert other != a
