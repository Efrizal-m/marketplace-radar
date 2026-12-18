import pytest

from radar import textparse as tp


@pytest.mark.parametrize("text,value", [
    ("Rp35.000", 35000), ("Rp 1.250.000", 1250000), ("Rp35.000 - Rp50.000", 35000), ("Rp999", 999),
    ("Rp12.500,00", 12500),
])
def test_price(text, value):
    assert tp.parse_price(text) == value


@pytest.mark.parametrize("text", ["Diskon Rp10RB", "Min. Blj Rp50RB", "35.000", "Rp", "Hemat 20%"])
def test_not_price(text):
    assert tp.parse_price(text) is None


@pytest.mark.parametrize("text,value,lb,gran,period", [
    ("10RB+ terjual", 10000, True, 1000, "total"),
    ("1,2RB terjual", 1200, False, 100, "total"),
    ("250 terjual", 250, False, 1, "total"),
    ("250+ terjual", 250, True, 100, "total"),
    ("Terjual 1 rb+", 1000, True, 1000, "total"),
    ("terjual 1,5 rb", 1500, False, 100, "total"),
    ("• 750+ terjual", 750, True, 100, "total"),
    ("4.9 | 10RB+ terjual", 10000, True, 1000, "total"),
    ("1,2jt+ terjual", 1200000, True, 100000, "total"),
    ("5RB+ terjual/bln", 5000, True, 1000, "month"),
    ("Terjual 1.234", 1234, False, 1, "total"),
    ("12 terjual", 12, False, 1, "total"),
])
def test_sold(text, value, lb, gran, period):
    s = tp.parse_sold(text)
    assert s is not None
    assert (s.value, s.is_lower_bound, s.granularity, s.period) == (value, lb, gran, period)


def test_sold_none():
    assert tp.parse_sold("Kaos Polos Hitam") is None


@pytest.mark.parametrize("text,value", [("4.9", 4.9), ("4,8", 4.8), ("★ 4.7", 4.7), ("4.9 • 250+ terjual", 4.9),
                                        ("5", 5.0)])
def test_rating(text, value):
    assert tp.parse_rating(text) == value


@pytest.mark.parametrize("text", ["1,2RB terjual", "Rp35.000", "10RB+ terjual", "7.5"])
def test_rating_none(text):
    assert tp.parse_rating(text) is None


@pytest.mark.parametrize("text,value", [("(120)", 120), ("1,2rb ulasan", 1200), ("35 ulasan", 35)])
def test_reviews(text, value):
    assert tp.parse_reviews(text) == value


def test_title_like_and_noise():
    assert tp.is_title_like("Rak Bumbu Dapur Putar 360 Derajat Serbaguna")
    for noise in ["KOTA JAKARTA BARAT", "Jakarta Barat", "Kab. Tangerang", "-20%", "Gratis Ongkir", "Rp35.000",
                  "10RB+ terjual", "Official Store"]:
        assert not tp.is_title_like(noise), noise


def test_normalize_title():
    assert tp.normalize_title("🔥 Rak Bumbu  Putar 360°!!") == "rak bumbu putar 360"
    assert tp.normalize_title("Rak Bumbu Dapur Putar 360 Derajat Serba...") == "rak bumbu dapur putar 360 derajat serba"
    assert tp.is_truncated("Rak Bumbu...") and not tp.is_truncated("Rak Bumbu")


def test_rating_with_dot_separator():
    # Blibli: "5 · Terjual 10" (rating bulat di depan pemisah titik tengah)
    assert tp.parse_rating("5 · Terjual 10") == 5.0
    assert tp.parse_rating("4,8 · Terjual 64") == 4.8
    assert tp.parse_sold("5 · Terjual 10").value == 10
    assert tp.parse_rating("Terjual 2") is None and tp.parse_rating("12 · Terjual 3") is None
