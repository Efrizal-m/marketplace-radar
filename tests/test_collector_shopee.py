import os

from catalog import SHOPEE_PRODUCTS
from fakeapp import FakeDevice, FakeProduct
from helpers import Clock, make_cfg, make_collector, store

URL_A = "https://shopee.co.id/dapurrapi"
URL_B = "https://shopee.co.id/rumahku.id"


def _stores():
    return {URL_A: ("Toko Dapur Rapi Official", SHOPEE_PRODUCTS),
            URL_B: ("Rumahku ID", [FakeProduct(f"Keranjang Lipat Serbaguna Model {i:02d} Warna Pastel", f"{25 + i}.000",
                                               f"{i * 3} terjual", "4.8") for i in range(1, 7)])}


def test_shopee_end_to_end(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = FakeDevice("shopee", _stores())
    clock = Clock()
    col, db = make_collector(cfg, dev, "shopee", clock)
    res = col.run([store("shopee", "dapurrapi", URL_A), store("shopee", "rumahku", URL_B)])
    assert res.status == "ok", res
    assert [s.status for s in res.stores] == ["ok", "ok"]
    # navigasi: tab Produk lalu Terbaru, semua tap jatuh di tombol yang benar
    assert [t[2] for t in dev.taps[:2]] == ["Produk", "Terbaru"]
    # semua 9 produk toko A terbaca (3 layar, scroll), tanpa duplikat, urutan sesuai tab Terbaru
    rows = db.query("SELECT p.title, s.rank, s.sold, s.price FROM snapshots s JOIN products p ON p.id=s.product_id "
                    "WHERE p.store_key='dapurrapi' ORDER BY s.rank")
    assert [r[0] for r in rows] == [p.title for p in SHOPEE_PRODUCTS]
    assert rows[3][2] == 10000 and rows[0][3] == 89000
    assert res.cards == 9 + 6
    # data mentah tersimpan (XML per halaman)
    raw = [f for _, _, fs in os.walk(cfg.storage.raw_dir) for f in fs]
    assert any(f.endswith("_p1.xml") for f in raw)
    run = db.recent_runs(1)[0]
    assert run[5] == "ok" and run[6] == res.pages and res.pages >= 8
    # ada jeda acak di antara aksi dan antar toko
    assert len(col.sleeps) >= 8 and all(s >= cfg.pacing.min_delay_s for s in col.sleeps)


def test_partial_card_replaced_by_complete_one(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = FakeDevice("shopee", _stores())
    col, db = make_collector(cfg, dev, "shopee", Clock())
    col.run([store("shopee", "dapurrapi", URL_A)])
    # baris ke-2 terpotong di layar 1 (lokasi tak terlihat), lalu utuh di layar 2: yang utuh yang disimpan
    raw = db.query("SELECT s.raw_texts FROM snapshots s JOIN products p ON p.id=s.product_id "
                   "WHERE p.title LIKE 'Wadah Bumbu%'")[0][0]
    assert "KAB. BANDUNG" in raw


def test_captcha_stops_run_notifies_and_cooldown(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = FakeDevice("shopee", _stores(), interrupt_at_dump=4, interrupt="captcha")
    clock = Clock()
    col, db = make_collector(cfg, dev, "shopee", clock)
    res = col.run([store("shopee", "dapurrapi", URL_A), store("shopee", "rumahku", URL_B)])
    assert res.status == "stopped:captcha"
    assert len(dev.opened) == 1                      # toko kedua tidak disentuh
    assert col.notifier.sent and "captcha" in col.notifier.sent[0]
    ev = db.query("SELECT level, kind FROM events")
    assert ("hard_stop", "captcha") in ev
    # run berikutnya (6 jam kemudian) ditahan karena masa jeda
    clock.advance(hours=6)
    dev2 = FakeDevice("shopee", _stores())
    col2, _ = make_collector(cfg, dev2, "shopee", clock, db=db)
    res2 = col2.run([store("shopee", "dapurrapi", URL_A)])
    assert res2.status == "skipped" and "jeda" in res2.note and dev2.opened == []
    # setelah 48 jam boleh jalan lagi
    clock.advance(hours=43)
    col3, _ = make_collector(cfg, dev2, "shopee", clock, db=db)
    assert col3.run([store("shopee", "dapurrapi", URL_A)]).status == "ok"


def test_login_wall_is_hard_stop(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = FakeDevice("shopee", _stores(), interrupt_at_dump=1, interrupt="login")
    col, _ = make_collector(cfg, dev, "shopee", Clock())
    assert col.run([store("shopee", "dapurrapi", URL_A)]).status == "stopped:login_wall"


def test_blank_screen_is_hard_stop(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = FakeDevice("shopee", _stores(), interrupt_at_dump=2, interrupt="blank")
    col, _ = make_collector(cfg, dev, "shopee", Clock())
    assert col.run([store("shopee", "dapurrapi", URL_A)]).status == "stopped:blank"


def test_preflight_wakes_screen(tmp_path):
    # HP tidak dicas: layar sudah mati saat jadwal mulai
    dev = FakeDevice("shopee", _stores(), screen_on=False)
    col, _ = make_collector(make_cfg(tmp_path), dev, "shopee", Clock())
    assert col.preflight() is None and dev.health().screen_on


def test_screen_off_mid_run_is_woken_not_hard_stop(tmp_path):
    # layar mati sendiri saat jeda di tengah sesi: dibangunkan lagi, bukan dikira layar hitam (jeda 48 jam)
    dev = FakeDevice("shopee", _stores(), screen_off_after_dump=3)
    col, _ = make_collector(make_cfg(tmp_path), dev, "shopee", Clock())
    res = col.run([store("shopee", "dapurrapi", URL_A)])
    assert res.status == "ok", res
    assert res.cards == 9 and dev.wakes >= dev.dumps


def test_daily_quota(tmp_path):
    cfg = make_cfg(tmp_path, daily_page_quota=6)
    dev = FakeDevice("shopee", _stores())
    clock = Clock()
    col, db = make_collector(cfg, dev, "shopee", clock)
    res = col.run([store("shopee", "dapurrapi", URL_A), store("shopee", "rumahku", URL_B)])
    assert res.status == "quota" and res.pages <= 6
    clock.advance(hours=1)
    col2, _ = make_collector(cfg, dev, "shopee", clock, db=db)
    assert col2.run([store("shopee", "rumahku", URL_B)]).status == "skipped"
    # hari berikutnya (zona Asia/Jakarta) kuota kembali; toko yang belum pernah diambil didahulukan
    clock.advance(days=1)
    col3, _ = make_collector(cfg, dev, "shopee", clock, db=db)
    dev.opened.clear()
    col3.run([store("shopee", "dapurrapi", URL_A), store("shopee", "rumahku", URL_B)])
    assert dev.opened[0] == URL_B


def test_preflight_keyguard_battery_and_app(tmp_path):
    cfg = make_cfg(tmp_path)
    for kw, word in [({"keyguard": True}, "terkunci"), ({"battery": 10}, "Baterai"), ({"temp": 47.0}, "Suhu")]:
        dev = FakeDevice("shopee", _stores(), **kw)
        col, _ = make_collector(cfg, dev, "shopee", Clock())
        res = col.run([store("shopee", "dapurrapi", URL_A)])
        assert res.status == "skipped" and word in res.note
    dev = FakeDevice("tokopedia", {})
    col, _ = make_collector(cfg, dev, "shopee", Clock())
    assert "belum terpasang" in col.run([store("shopee", "dapurrapi", URL_A)]).note


def test_wrong_domain_and_nav_failure_are_soft_skips(tmp_path):
    cfg = make_cfg(tmp_path)
    stores = _stores()
    stores["https://shopee.co.id/kosong"] = ("Toko Kosong", [])
    dev = FakeDevice("shopee", stores)
    col, db = make_collector(cfg, dev, "shopee", Clock())
    res = col.run([store("shopee", "salah", "https://www.tokopedia.com/abc"),
                   store("shopee", "kosong", "https://shopee.co.id/kosong"),
                   store("shopee", "dapurrapi", URL_A)])
    st = {s.store.key: s.status for s in res.stores}
    assert st == {"salah": "skipped", "kosong": "skipped", "dapurrapi": "ok"}
    assert res.status == "ok"
    assert db.query("SELECT COUNT(*) FROM events WHERE kind='store_skipped'")[0][0] == 2


def _visible_png() -> bytes:
    """Screenshot yang jelas tidak hitam (garis merah di atas putih)."""
    from io import BytesIO

    from PIL import Image
    img = Image.new("RGB", (108, 240), "white")
    for x in range(0, 108, 6):
        for y in range(240):
            img.putpixel((x, y), (200, 0, 0))
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_dump_failure_with_visible_screen_is_soft_skip(tmp_path):
    class Dev(FakeDevice):
        def dump_ui(self):
            self.dumps += 1
            return ""

        def screencap(self):
            return _visible_png()

    cfg = make_cfg(tmp_path)
    dev = Dev("shopee", _stores())
    col, db = make_collector(cfg, dev, "shopee", Clock())
    res = col.run([store("shopee", "dapurrapi", URL_A)])
    assert res.status == "ok" and res.stores[0].status == "skipped"
    assert "uiautomator gagal" in res.stores[0].detail


def test_slow_loading_pages_are_waited_for(tmp_path):
    # HP murah: halaman toko & daftar Terbaru baru termuat beberapa detik setelah buka link / tap (spinner dulu)
    cfg = make_cfg(tmp_path)
    fast = make_collector(cfg, FakeDevice("shopee", _stores()), "shopee", Clock())[0].run(
        [store("shopee", "dapurrapi", URL_A)])
    dev = FakeDevice("shopee", _stores(), load_dumps=3)
    col, _ = make_collector(cfg, dev, "shopee", Clock())
    res = col.run([store("shopee", "dapurrapi", URL_A)])
    assert res.status == "ok" and res.stores[0].status == "ok", res
    assert res.cards == 9 and [t[2] for t in dev.taps[:2]] == ["Produk", "Terbaru"]
    # bacaan selama menunggu tidak dihitung ke kuota halaman (halaman yang sama, tanpa permintaan baru)
    assert res.pages == fast.pages and dev.dumps >= res.pages + 9
    assert cfg.pacing.load_poll_s in col.sleeps


def test_page_that_never_loads_is_skipped_not_hard_stop(tmp_path):
    # spinner terus (mis. sinyal buruk): toko dilewati setelah batas tunggu, bukan dikira layar hitam (jeda 48 jam)
    class Dev(FakeDevice):
        def screencap(self):
            return _visible_png()

    cfg = make_cfg(tmp_path)
    dev = Dev("shopee", _stores(), load_dumps=10_000)
    col, db = make_collector(cfg, dev, "shopee", Clock())
    res = col.run([store("shopee", "dapurrapi", URL_A)])
    assert res.status == "ok" and res.stores[0].status == "skipped", res
    assert "belum termuat" in res.stores[0].detail
    assert dev.dumps <= cfg.pacing.load_timeout_s / cfg.pacing.load_poll_s + 1
    assert db.query("SELECT COUNT(*) FROM events WHERE level='hard_stop'")[0][0] == 0


def test_captcha_while_waiting_stops_at_once(tmp_path):
    dev = FakeDevice("shopee", _stores(), load_dumps=5, interrupt_at_dump=2, interrupt="captcha")
    col, _ = make_collector(make_cfg(tmp_path), dev, "shopee", Clock())
    res = col.run([store("shopee", "dapurrapi", URL_A)])
    assert res.status == "stopped:captcha"
    assert dev.dumps == 2                            # layar CAPTCHA tidak dibaca berulang-ulang
