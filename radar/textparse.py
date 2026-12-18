"""Parsing teks kartu produk: harga, angka terjual (termasuk pembulatan 10RB+ / 1 rb+), rating, ulasan."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

# ---------------------------------------------------------------- harga
PRICE_FULL_RE = re.compile(r"^\s*Rp\s?(\d{1,3}(?:[.\s]\d{3})+|\d+)(?:,\d{1,2})?\s*(?:[-–]\s*Rp\s?[\d.]+)?\s*$", re.I)
PRICE_NUM_ONLY_RE = re.compile(r"^\s*(\d{1,3}(?:\.\d{3})+|\d{3,})\s*$")
RP_ONLY_RE = re.compile(r"^\s*Rp\.?\s*$", re.I)


def parse_price(text: str) -> Optional[int]:
    """'Rp35.000' -> 35000; 'Rp35.000 - Rp50.000' -> 35000 (harga terendah). None jika bukan harga."""
    m = PRICE_FULL_RE.match(text or "")
    if not m:
        return None
    return int(re.sub(r"[.\s]", "", m.group(1)))


def is_price(text: str) -> bool:
    return parse_price(text) is not None


# ---------------------------------------------------------------- terjual
@dataclass
class SoldCount:
    value: int               # batas bawah / nilai yang terbaca
    is_lower_bound: bool     # True jika ada tanda '+' (mis. 10RB+)
    granularity: int         # resolusi angka (mis. 1,2RB -> 100; 10RB+ -> 1000)
    period: str              # 'total' atau 'month' (".../bln")
    raw: str


_NUM = r"(\d+(?:[.,]\d+)?)"
_UNIT = r"(rb|ribu|k|jt|juta)?"
SOLD_RES = [
    re.compile(_NUM + r"\s*" + _UNIT + r"\s*(\+)?\s*terjual(\s*/\s*(?:bln|bulan))?", re.I),
    re.compile(r"terjual\s*" + _NUM + r"\s*" + _UNIT + r"\s*(\+)?(\s*/\s*(?:bln|bulan))?", re.I),
]
_UNIT_MULT = {"rb": 1000, "ribu": 1000, "k": 1000, "jt": 1_000_000, "juta": 1_000_000}


def _num_with_unit(num: str, unit: Optional[str]) -> tuple[int, int]:
    unit = (unit or "").lower()
    mult = _UNIT_MULT.get(unit, 1)
    if mult == 1:
        # tanpa satuan: titik/koma = pemisah ribuan (mis. 1.234 terjual)
        digits = re.sub(r"[.,]", "", num)
        return int(digits), 1
    if "," in num or "." in num:
        whole, frac = re.split(r"[.,]", num, maxsplit=1)
        val = float(f"{whole}.{frac}")
        gran = int(mult / (10 ** len(frac)))
        return int(round(val * mult)), max(1, gran)
    return int(num) * mult, mult


def parse_sold(text: str) -> Optional[SoldCount]:
    if not text:
        return None
    for rx in SOLD_RES:
        m = rx.search(text)
        if m:
            num, unit, plus, per = m.group(1), m.group(2), m.group(3), m.group(4)
            value, gran = _num_with_unit(num, unit)
            if plus and gran == 1:
                # bucket tanpa satuan, mis. Tokopedia "250+ terjual": resolusi ~ 10^(digit-1)
                gran = max(1, 10 ** (len(str(value)) - 1))
            return SoldCount(value=value, is_lower_bound=bool(plus), granularity=gran,
                             period="month" if per else "total", raw=m.group(0).strip())
    return None


# ---------------------------------------------------------------- rating & ulasan
RATING_RE = re.compile(r"(?:^|[\s★⭐|•(])([0-5][.,]\d)(?=$|[\s|•)/])")
RATING_FULL_RE = re.compile(r"^\s*★?\s*([0-5](?:[.,]\d)?)\s*$")
RATING_SEP_RE = re.compile(r"^\s*★?\s*([0-5](?:[.,]\d)?)\s*[·•]\s")     # Blibli "5 · Terjual 10"
REVIEWS_RE = re.compile(r"(?:\((\d+(?:[.,]\d+)?)\s*(rb|jt)?\+?\)|(\d+(?:[.,]\d+)?)\s*(rb|jt)?\+?\s*ulasan)", re.I)


def parse_rating(text: str) -> Optional[float]:
    if not text:
        return None
    m = RATING_FULL_RE.match(text) or RATING_SEP_RE.match(text) or RATING_RE.search(text)
    if not m:
        return None
    val = float(m.group(1).replace(",", "."))
    return val if 0 < val <= 5 else None


def parse_reviews(text: str) -> Optional[int]:
    if not text:
        return None
    m = REVIEWS_RE.search(text)
    if not m:
        return None
    num = m.group(1) or m.group(3)
    unit = m.group(2) or m.group(4)
    value, _ = _num_with_unit(num, unit)
    return value


# ---------------------------------------------------------------- teks non-judul
DISCOUNT_RE = re.compile(r"^-?\s*\d{1,2}\s*%(\s*off)?$", re.I)
_PLACES = (r"kota|kab\.?|kabupaten|jakarta|bandung|surabaya|medan|semarang|yogyakarta|tangerang|bekasi|depok|bogor|"
           r"malang|makassar|denpasar|palembang|batam|solo|surakarta|sidoarjo|cirebon|pekanbaru|balikpapan|pontianak|"
           r"luar negeri|overseas")
# awal teks berupa lokasi, walau diikuti teks lain (baris OCR yang tergabung: "Kab. Bekasi (+3 lokasi) 4.8 ...")
LOCATION_PREFIX_RE = re.compile(rf"^({_PLACES})\b", re.I)
LOCATION_RE = re.compile(
    rf"^({_PLACES})\b[\w .,'-]{{0,30}}$",
    re.I,
)
BADGE_WORDS = {
    "ad", "ads", "iklan", "cod", "star", "star+", "mall", "shopee mall", "official store", "power merchant",
    "power merchant pro", "gratis ongkir", "gratis ongkir+", "garansi tepat waktu", "cashback", "terlaris",
    "terbaru", "pilih", "preorder", "pre-order", "sisa sedikit", "stok habis", "habis", "bebas ongkir",
    "diskon", "hemat", "flash sale", "promo", "baru", "dilayani tokopedia", "blibli verified",
    "dikirim dari luar negeri", "bisa cod", "produk terbaru", "+ keranjang", "beli",
}


def is_noise_text(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return True
    low = t.lower()
    if low in BADGE_WORDS:
        return True
    if is_price(t) or RP_ONLY_RE.match(t) or PRICE_NUM_ONLY_RE.match(t):
        return True
    if parse_sold(t) or DISCOUNT_RE.match(t) or RATING_FULL_RE.match(t):
        return True
    if LOCATION_RE.match(t):
        return True
    if not re.search(r"[A-Za-z]", t):
        return True
    return False


def is_title_like(text: str, min_len: int = 12) -> bool:
    t = (text or "").strip()
    return len(t) >= min_len and not is_noise_text(t)


# ---------------------------------------------------------------- normalisasi judul
def normalize_title(title: str) -> str:
    t = unicodedata.normalize("NFKC", title or "").lower()
    t = re.sub(r"(\.\.\.|…)\s*$", "", t)
    t = re.sub(r"[^\w\s]", " ", t)       # buang emoji & tanda baca
    t = re.sub(r"_", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def is_truncated(title: str) -> bool:
    return bool(re.search(r"(\.\.\.|…)\s*$", title or ""))
