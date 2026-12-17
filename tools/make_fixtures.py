"""Tulis ulang file contoh XML di tests/fixtures/ dari simulator (untuk dibandingkan dengan dump asli HP).

    python tools/make_fixtures.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from catalog import SHOPEE_PRODUCTS  # noqa: E402
from fakeapp import CAPTCHA_XML, LOGIN_XML, PACKAGES, FakeProduct, RENDER  # noqa: E402

TOPED = [
    FakeProduct("Botol Minum Stainless 1 Liter Tahan Panas Dingin", "Rp89.000", "250+ terjual", "4.9",
                original_price="Rp120.000", discount="26%", location="Jakarta Barat"),
    FakeProduct("Tumbler Kopi Kaca Double Wall 350ml", "Rp65.000", "terjual 1 rb+", "4.8", location="Kab. Tangerang"),
    FakeProduct("Lunch Box Bento 3 Sekat Microwave Safe", "Rp49.900", "12 terjual", None, location="Surabaya"),
    FakeProduct("Sedotan Stainless Set 4 Pcs Plus Sikat", "Rp19.000", "750+ terjual", "4.9", location="Bekasi"),
]
BLIBLI = [
    FakeProduct("Blender Kaca 1.5L 600 Watt Garansi Resmi", "Rp459.000", "Terjual 1,2 rb", "4.8", reviews="(120)",
                original_price="Rp599.000", discount="23%"),
    FakeProduct("Rice Cooker Digital 1.8L Anti Lengket", "Rp649.000", None, "4.9", reviews="(48)"),
    FakeProduct("Air Fryer 4 Liter Low Watt Digital", "Rp899.000", "Terjual 320", "4.7", reviews="(75)"),
]
DATA = {"shopee": ("Toko Dapur Rapi Official", SHOPEE_PRODUCTS), "tokopedia": ("Toko Botol Kita", TOPED),
        "blibli": ("Elektronik Rumah Official Store", BLIBLI)}


def main():
    for mp, (name, prods) in DATA.items():
        d = os.path.join(ROOT, "tests", "fixtures", mp)
        os.makedirs(d, exist_ok=True)
        screens = ["home", "popular", "newest"] + (["sort_sheet"] if mp != "shopee" else [])
        for sc in screens:
            with open(os.path.join(d, f"store_{sc}.xml"), "w", encoding="utf-8") as f:
                f.write(RENDER[mp](sc, name, prods))
        with open(os.path.join(d, "store_newest_scrolled.xml"), "w", encoding="utf-8") as f:
            f.write(RENDER[mp]("newest", name, prods, offset=900))
        with open(os.path.join(d, "captcha.xml"), "w", encoding="utf-8") as f:
            f.write(CAPTCHA_XML.format(pkg=PACKAGES[mp]))
        with open(os.path.join(d, "login.xml"), "w", encoding="utf-8") as f:
            f.write(LOGIN_XML.format(pkg=PACKAGES[mp]))
        print("ditulis:", d)


if __name__ == "__main__":
    main()
