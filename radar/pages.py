"""Parser halaman selain daftar produk: detail produk, ulasan, varian/stok, dan blok promo toko.

Semua bekerja dari hierarki uiautomator (teks + content-desc + posisi), dengan regex dari plugin.ui,
sehingga bisa disetel ulang dari config tanpa mengubah kode.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from . import textparse as tp
from .uixml import Bounds, UiNode


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


def _any(patterns, text: str) -> bool:
    return any(re.search(p, text, re.I) for p in (patterns or []))


# ====================================================================== detail produk
@dataclass
class ProductInfo:
    title: str = ""
    price: Optional[int] = None
    original_price: Optional[int] = None
    store_name: Optional[str] = None
    location: Optional[str] = None
    sold: Optional[tp.SoldCount] = None
    rating: Optional[float] = None


def parse_product_page(root: UiNode, ui: dict[str, Any]) -> ProductInfo:
    texts = root.texts()
    info = ProductInfo()
    ignore = ui.get("product_ignore") or []
    titles = [n for n in texts if tp.is_title_like(n.label, 15) and not _any(ignore, n.label)
              and not re.search(ui.get("store_anchor") or "$^", n.label, re.I)]
    # Judul = teks mirip judul paling panjang di 60% layar atas (di bawahnya biasanya rekomendasi).
    h = root.bounds.height or 2400
    top_titles = [n for n in titles if n.bounds.top < h * 0.6] or titles
    if top_titles:
        info.title = max(top_titles[:4], key=lambda n: len(n.label)).label
    prices = [p for p in (tp.parse_price(n.label) for n in texts) if p]
    if prices:
        info.price = prices[0]
        bigger = [p for p in prices[1:3] if p > prices[0]]
        if bigger:
            info.original_price = bigger[0]
    for n in texts:
        if info.sold is None:
            info.sold = tp.parse_sold(n.label)
        if info.location is None and tp.LOCATION_RE.match(n.label):
            info.location = n.label
    info.store_name = parse_store_name(root, ui)
    return info


def parse_store_name(root: UiNode, ui: dict[str, Any]) -> Optional[str]:
    anchor_rx = ui.get("store_anchor")
    if not anchor_rx:
        return None
    ignore = ui.get("store_ignore") or []
    for a in [n for n in root.texts() if re.search(anchor_rx, n.label, re.I)]:
        band = [n for n in root.texts()
                if n is not a and n.bounds.bottom <= a.bounds.bottom + 30 and n.bounds.top >= a.bounds.top - 220
                and n.bounds.left < a.bounds.left and not _any(ignore, n.label) and re.search(r"[A-Za-z]", n.label)
                and not tp.is_price(n.label)]
        if band:
            # Nama toko biasanya sebaris dengan tombol "Kunjungi Toko": pilih yang paling dekat secara vertikal.
            ay = a.bounds.center[1]
            band.sort(key=lambda n: (abs(n.bounds.center[1] - ay), n.bounds.left))
            return band[0].label
    return None


# ====================================================================== ulasan
@dataclass
class ReviewItem:
    text: str
    variant: Optional[str] = None
    date: Optional[str] = None
    rating: Optional[int] = None
    bounds: Bounds = field(default_factory=lambda: Bounds(0, 0, 0, 0))


_MASKED_NAME = re.compile(r"^\S{0,3}\*{2,}\S{0,3}$")


def looks_like_name(label: str) -> bool:
    """Nama pengulas: 'a***z' (disamarkan) atau 1–3 kata pendek berhuruf kapital tanpa tanda baca kalimat."""
    t = label.strip()
    if _MASKED_NAME.match(t) or "***" in t:
        return True
    words = t.split()
    if not (1 <= len(words) <= 3) or len(t) > 25:
        return False
    if re.search(r"[,!?:;]", t):
        return False
    return all(w[0].isupper() or w.endswith(".") and len(w) <= 3 for w in words if w)


def parse_reviews(root: UiNode, ui: dict[str, Any], default_rating: Optional[int] = None) -> list[ReviewItem]:
    """Satu ulasan = blok terbesar yang memuat tepat satu tanggal. Nama pengulas TIDAK diambil."""
    date_rx = _rx(ui["review_date"])
    var_rx = _rx(ui["review_variant"])
    rate_rx = _rx(ui["review_rating"])
    ignore = ui.get("review_ignore") or []

    def dates_in(node: UiNode) -> int:
        return sum(1 for n in node.walk() if n.label and date_rx.search(n.label))

    items: list[ReviewItem] = []
    seen: set[int] = set()
    for d in [n for n in root.texts() if date_rx.search(n.label)]:
        block = d
        for anc in d.ancestors():
            if anc is root or anc.cls == "hierarchy" or anc.scrollable or dates_in(anc) != 1:
                break
            block = anc
        if id(block) in seen:
            continue
        seen.add(id(block))
        variant = None
        rating = None
        parts: list[str] = []
        for n in block.walk():
            for lab in {n.text.strip(), n.content_desc.strip()} - {""}:
                if rating is None:
                    m = rate_rx.search(lab)
                    if m and len(lab) <= 30:
                        rating = int(m.group(1) or m.group(2))
                        continue
        for n in block.texts():
            lab = n.label
            if date_rx.search(lab) and len(lab) <= 40:
                continue
            m = var_rx.match(lab)
            if m:
                variant = m.group(1).strip()
                continue
            if rate_rx.search(lab) and len(lab) <= 30:
                continue
            if re.match(r"(?i)^(respon|balasan|tanggapan) penjual", lab):
                break   # balasan penjual & sesudahnya bukan isi ulasan
            if _any(ignore, lab) or looks_like_name(lab) or not re.search(r"[A-Za-z]", lab):
                continue
            parts.append(lab)
        text = " ".join(parts).strip()
        if not text:
            continue
        items.append(ReviewItem(text=text, variant=variant, date=d.label,
                                rating=rating or default_rating, bounds=block.bounds))
    items.sort(key=lambda r: r.bounds.top)
    return items


def is_review_end(root: UiNode, ui: dict[str, Any]) -> bool:
    return any(_any(ui.get("review_end"), n.label) for n in root.texts())


# ====================================================================== varian & stok
@dataclass
class VariantChip:
    group: str
    label: str
    available: bool
    node: UiNode = field(repr=False, default=None)  # type: ignore[assignment]


def parse_variants(root: UiNode, ui: dict[str, Any]) -> list[VariantChip]:
    """Chip varian = node clickable bertulisan pendek di antara judul grup (Warna/Ukuran/...) dan batas
    berikutnya (judul grup lain, baris Stok/Jumlah, atau tombol). Chip nonaktif / bertulisan Habis = kosong."""
    head_rx, stop_rx = _rx(ui["variant_header"]), _rx(ui["variant_stop"])
    out_rx = _rx(ui["variant_out"])
    texts = root.texts()
    headers = [n for n in texts if head_rx.search(n.label) and len(n.label) <= 40 and not n.clickable]
    stops = [n for n in texts if stop_rx.search(n.label)]
    from .session import is_forbidden_label
    buttons = [n for n in root.walk() if n.clickable and is_forbidden_label(" ".join(t.label for t in n.texts()))]
    chips: list[VariantChip] = []
    used: set[int] = set()
    for h in headers:
        top = h.bounds.bottom - 5
        lims = [n.bounds.top for n in headers + stops + buttons if n.bounds.top > h.bounds.top + 10]
        bottom = min(lims) if lims else root.bounds.bottom or 10_000
        group = re.sub(r"\s*[:(].*$", "", h.label).strip()
        cands: list[VariantChip] = []
        for n in root.walk():
            if not n.clickable or id(n) in used:
                continue
            if not (n.bounds.top >= top and n.bounds.bottom <= bottom + 5):
                continue
            labs = [t.label for t in n.texts()]
            if not labs:
                continue
            names = [x for x in labs if not out_rx.fullmatch(x.strip())] or labs
            lab = names[0]
            labs = [lab] + [x for x in labs if x is not lab]
            if len(lab) > 40 or tp.is_price(lab) or head_rx.search(lab) or is_forbidden_label(lab):
                continue
            if any(id(a) in {id(c.node) for c in cands} for a in n.ancestors()):
                continue
            extra = " ".join(labs[1:])
            available = n.enabled and not out_rx.search(extra) and not out_rx.search(n.content_desc or "")
            cands.append(VariantChip(group=group, label=lab, available=available, node=n))
        # Panel varian sering menumpuk di atas halaman produk: ambil hanya chip yang satu kontainer
        # (terdekat) dengan judul grup, supaya tombol halaman di belakang panel tidak ikut terbaca.
        for anc in h.ancestors():
            inside = {id(x) for x in anc.walk()}
            sub = [c for c in cands if id(c.node) in inside]
            if sub:
                cands = sub
                break
        for c in cands:
            used.add(id(c.node))
        chips.extend(cands)
    return chips


@dataclass
class StockReading:
    stock: Optional[int] = None
    text: Optional[str] = None
    available: Optional[bool] = None


def parse_stock(root: UiNode, ui: dict[str, Any]) -> StockReading:
    out_rx = _rx(ui["stock_out"])
    for n in root.texts():
        lab = n.label
        if n.clickable or any(a.clickable and a.bounds.height < 300 for a in n.ancestors()):
            continue   # teks di dalam chip varian (mis. label 'Habis' kecil) bukan status stok halaman
        if out_rx.search(lab):
            return StockReading(0, lab, False)
        for p in ui["stock_count"]:
            m = re.search(p, lab, re.I)
            if m:
                val = int(m.group(1).replace(".", ""))
                return StockReading(val, lab, val > 0)
    return StockReading()


# ====================================================================== promo
@dataclass
class Offer:
    kind: str                         # voucher | flash_sale | bundle | gift | free_shipping
    text: str
    value_pct: Optional[float] = None
    value_amount: Optional[int] = None
    min_spend: Optional[int] = None
    max_discount: Optional[int] = None
    ends_in_s: Optional[int] = None
    starts_at: Optional[str] = None   # "HH:MM" (jam lokal) untuk flash sale yang akan datang


def parse_amount(s: str) -> Optional[int]:
    m = re.match(r"\s*([\d.,]+)\s*(rb|k|jt)?", s or "", re.I)
    if not m:
        return None
    num, unit = m.group(1), (m.group(2) or "").lower()
    if unit in ("rb", "k"):
        return int(round(float(num.replace(".", "").replace(",", ".")) * 1000)) if "," in num else int(num.replace(".", "")) * 1000
    if unit == "jt":
        return int(round(float(num.replace(",", ".")) * 1_000_000))
    return int(num.replace(".", "").replace(",", ""))


_CONDITION = re.compile(r"^\s*(min|maks|s\.?d\.?|berlaku|kuota|syarat)", re.I)
_ACTION = re.compile(r"^(klaim|pakai|gunakan|simpan|ambil|ikuti|lihat|beli|\+?\s*keranjang|chat)\b", re.I)


def _offer_from_text(lab: str, ui: dict[str, Any]) -> Optional[Offer]:
    low = lab.lower()
    if _CONDITION.match(low):          # baris syarat ("Min. belanja…", "Maks. potongan…") bukan penawaran baru
        return None
    m = re.search(ui["voucher"], low, re.I)
    if m:
        val = m.group(2)
        o = Offer("voucher", lab)
        if "%" in val:
            o.value_pct = float(re.sub(r"[^\d]", "", val))
        else:
            o.value_amount = parse_amount(re.sub(r"^rp\s?", "", val, flags=re.I))
        mm = re.search(ui["voucher_min"], low, re.I)
        if mm:
            o.min_spend = parse_amount(mm.group(1))
        mx = re.search(ui["voucher_max"], low, re.I)
        if mx:
            o.max_discount = parse_amount(mx.group(1))
        if re.search(r"ongkir", low):
            o.kind = "free_shipping"
        return o
    if re.search(ui["flash_sale"], low, re.I):
        # penanda berupa ID ("shop_page_shop_tab_flash_sale_ongoing_session"): tulis sebagai teks yang terbaca
        text = lab if not re.fullmatch(r"[a-z0-9_.]+", low) else \
            ("Flash sale (sedang berlangsung)" if "ongoing" in low else "Flash sale")
        o = Offer("flash_sale", text)
        c = re.search(ui["countdown"], lab)
        if c:
            o.ends_in_s = int(c.group(1)) * 3600 + int(c.group(2)) * 60 + int(c.group(3))
        u = re.search(ui["flash_upcoming"], low, re.I)
        if u:
            o.starts_at = f"{int(u.group(3)):02d}:{u.group(4)}"
        return o
    if re.search(ui["bundle"], low, re.I) and len(lab) <= 80 and not tp.is_title_like(lab, 45):
        return Offer("bundle", lab)
    return None


def _small_block(n: UiNode, max_texts: int = 6) -> Optional[list[UiNode]]:
    """Teks dalam kontainer terkecil di atas `n` yang masih berupa satu kartu (≤ max_texts teks, tidak scrollable)."""
    best = None
    for anc in n.ancestors():
        if anc.scrollable:
            break
        ts = anc.texts()
        if len(ts) > max_texts:
            break
        best = ts
    return best if best and len(best) > 1 else None


def parse_offers(root: UiNode, ui: dict[str, Any], exclude: Optional[list] = None) -> list[Offer]:
    """Voucher toko, flash sale (+ hitung mundur), paket/bundling yang tampil sebagai banner/label.
    `exclude`: kotak kartu produk di layar yang sama; label promo per produk di dalamnya (Blibli "Diskon 8%")
    bukan penawaran toko."""
    offers: list[Offer] = []
    texts = root.texts()
    if exclude:
        def outside(n: UiNode) -> bool:
            x, y = n.bounds.center
            return not any(b.left <= x < b.right and b.top <= y < b.bottom for b in exclude)
        texts = [n for n in texts if outside(n)]
    used: set[int] = set()
    for i, n in enumerate(texts):
        if id(n) in used:
            continue
        lab = n.label
        o = _offer_from_text(lab, ui)
        if o is None:
            continue
        # Syarat voucher / hitung mundur ada di node tetangga: ambil dari blok kecil yang sama (kartu voucher);
        # bila tidak ada blok, pakai baris yang sejajar atau tepat di bawahnya.
        if o.kind in ("voucher", "free_shipping", "flash_sale"):
            block = _small_block(n)
            if block:
                neigh = [m for m in block if m is not n]
            else:
                neigh = []
                for m in texts[i + 1:i + 4]:
                    if m.bounds.top - n.bounds.bottom > 90 or _offer_from_text(m.label, ui):
                        break
                    neigh.append(m)
            if o.kind == "flash_sale" and o.ends_in_s is None:
                # hitung mundur di sebelah kanan, sebaris (Blibli: "Berakhir dalam" | "08 : 00 : 32")
                cy = n.bounds.center[1]
                neigh += [m for m in texts if m is not n and m not in neigh and m.bounds.left >= n.bounds.left
                          and abs(m.bounds.center[1] - cy) <= max(15, n.bounds.height)
                          and re.search(ui["countdown"], m.label)]
            for m in neigh:
                # ":" dan digit tunggal = potongan jam hitung mundur (Shopee/Blibli), bukan keterangan penawaran
                if id(m) in used or _ACTION.match(m.label.strip()) or len(m.label.strip()) < 3:
                    continue
                if block and _offer_from_text(m.label, ui):
                    continue
                used.add(id(m))
                low = m.label.lower()
                if o.min_spend is None:
                    mm = re.search(ui["voucher_min"], low, re.I)
                    if mm:
                        o.min_spend = parse_amount(mm.group(1))
                if o.max_discount is None:
                    mx = re.search(ui["voucher_max"], low, re.I)
                    if mx:
                        o.max_discount = parse_amount(mx.group(1))
                if o.ends_in_s is None:
                    c = re.search(ui["countdown"], m.label)
                    if c:
                        o.ends_in_s = int(c.group(1)) * 3600 + int(c.group(2)) * 60 + int(c.group(3))
                if o.starts_at is None:
                    u = re.search(ui["flash_upcoming"], low, re.I)
                    if u:
                        o.starts_at = f"{int(u.group(3)):02d}:{u.group(4)}"
                o.text += " · " + m.label
        offers.append(o)
    # buang duplikat persis (banner yang sama terbaca 2x saat scroll)
    uniq: dict[tuple, Offer] = {}
    for o in offers:
        uniq.setdefault((o.kind, o.text.lower()), o)
    return list(uniq.values())
