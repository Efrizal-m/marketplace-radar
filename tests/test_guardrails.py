import random

from fakeapp import CAPTCHA_XML, LOGIN_XML, shopee_screen
from catalog import SHOPEE_PRODUCTS

from radar.guardrails import Detector, Pacer, PacingConfig, ScreenState, png_looks_blank
from radar.uixml import Bounds, parse_dump

PKG = "com.shopee.id"


def test_detect_ok_captcha_login_blank_foreign():
    d = Detector(PKG)
    assert d.classify(parse_dump(shopee_screen("newest", "Toko", SHOPEE_PRODUCTS)), 4)[0] == ScreenState.OK
    assert d.classify(parse_dump(CAPTCHA_XML.format(pkg=PKG)))[0] == ScreenState.CAPTCHA
    assert d.classify(parse_dump(LOGIN_XML.format(pkg=PKG)), 0)[0] == ScreenState.LOGIN_WALL
    assert d.classify(None)[0] == ScreenState.BLANK
    other = shopee_screen("newest", "Toko", SHOPEE_PRODUCTS).replace(PKG, "com.android.chrome")
    assert d.classify(parse_dump(other), 4)[0] == ScreenState.FOREIGN_APP


def test_detect_account_warning_and_network():
    d = Detector(PKG)
    xml = CAPTCHA_XML.format(pkg=PKG).replace("Verifikasi keamanan", "Akun kamu dibatasi sementara") \
        .replace("Geser kepingan puzzle untuk melanjutkan", "Hubungi CS")
    assert d.classify(parse_dump(xml))[0] == ScreenState.ACCOUNT_WARNING
    xml = CAPTCHA_XML.format(pkg=PKG).replace("Verifikasi keamanan", "Tidak ada koneksi internet") \
        .replace("Geser kepingan puzzle untuk melanjutkan", "Coba lagi")
    assert d.classify(parse_dump(xml))[0] == ScreenState.NETWORK_ERROR


def test_login_word_on_product_page_is_not_wall():
    # Halaman produk yang punya tombol 'Masuk' di pojok tetap OK bila kartu produk terbaca
    d = Detector(PKG)
    xml = shopee_screen("newest", "Toko", SHOPEE_PRODUCTS).replace('text="Chat"', 'text="Masuk"')
    assert d.classify(parse_dump(xml), 4)[0] == ScreenState.OK


def test_pacer_delays_and_jitter():
    sleeps = []
    cfg = PacingConfig(min_delay_s=2, max_delay_s=5, long_pause_every=3, long_pause_min_s=10, long_pause_max_s=20)
    p = Pacer(cfg, random.Random(1), sleep=sleeps.append)
    for _ in range(6):
        p.wait()
    assert all(2 <= s <= 5 for i, s in enumerate(sleeps) if (i + 1) % 3)
    assert all(12 <= sleeps[i] <= 25 for i in (2, 5))
    b = Bounds(270, 690, 540, 800)
    pts = {p.jitter_point(b) for _ in range(50)}
    assert len(pts) > 10
    assert all(b.left < x < b.right and b.top < y < b.bottom for x, y in pts)
    x1, y1, x2, y2, dur = p.scroll_gesture(1080, 2400)
    assert y1 > y2 and 350 <= dur <= 750 and 0 < x1 < 1080


def test_png_blank():
    from io import BytesIO

    from PIL import Image
    black = BytesIO(); Image.new("RGB", (100, 200), "black").save(black, "PNG")
    assert png_looks_blank(black.getvalue()) is True
    img = Image.new("RGB", (100, 200), "white")
    for x in range(0, 100, 10):
        for y in range(200):
            img.putpixel((x, y), (0, 0, 0))
    busy = BytesIO(); img.save(busy, "PNG")
    assert png_looks_blank(busy.getvalue()) is False


def test_lockscreen_only_systemui_is_foreign():
    xml = CAPTCHA_XML.format(pkg="com.android.systemui").replace("Verifikasi keamanan", "12:30") \
        .replace("Geser kepingan puzzle untuk melanjutkan", "Geser ke atas untuk membuka")
    assert Detector(PKG).classify(parse_dump(xml))[0] == ScreenState.FOREIGN_APP
