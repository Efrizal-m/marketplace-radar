"""Ekstraksi kartu produk dari hierarki layar, secara generik (tanpa bergantung resource-id).

Ide: kartu produk = subtree yang memuat tepat satu teks "mirip judul" dan minimal satu harga.
Kita cari node terkecil yang memenuhi itu, lalu naik ke leluhur terbesar yang masih hanya memuat
satu judul (supaya label terjual/rating di luar blok info ikut terbaca).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from . import textparse as tp
from .uixml import Bounds, UiNode


@dataclass
class ProductCard:
    title: str
    price: Optional[int] = None
    original_price: Optional[int] = None
    sold: Optional[tp.SoldCount] = None
    rating: Optional[float] = None
    reviews: Optional[int] = None
    location: Optional[str] = None
    shop: Optional[str] = None                     # nama toko bila kartu menampilkannya (Blibli tv_seller_info)
    badges: list[str] = field(default_factory=list)
    is_ad: bool = False
    bounds: Bounds = field(default_factory=lambda: Bounds(0, 0, 0, 0))
    raw_texts: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return tp.normalize_title(self.title)


@dataclass
class CardRules:
    """Aturan yang bisa di-tuning per marketplace (lewat config)."""
    min_title_len: int = 12
    title_resource_ids: tuple[str, ...] = ()       # bila diketahui, judul diambil dari resource-id ini
    # regex teks yang diabaikan: bukan judul, dan tidak dibaca sebagai terjual/rating/ulasan
    # (mis. "4.8 Penilaian Toko" = rating TOKO di kartu Shopee, bukan rating produk)
    ignore_patterns: tuple[str, ...] = ()
    title_strip_patterns: tuple[str, ...] = ()     # regex yang dibuang dari judul (mis. sisa lencana "Star+")
    strike_price_ids: tuple[str, ...] = ()         # resource-id harga coret yang ditulis tanpa "Rp" (Blibli)
    ignore_resource_ids: tuple[str, ...] = ()      # resource-id label kartu yang bukan judul (Shopee itemCardLabel)
    shop_resource_ids: tuple[str, ...] = ()        # resource-id nama toko di kartu (Blibli tv_seller_info)
    # Judul hanya teks yang berada DI ATAS harga, paling jauh sekian piksel (None = tidak dibatasi). Untuk kartu hasil
    # OCR (Tokopedia): tulisan di dalam foto produk (jauh di atas harga) dan nama toko/promo (di bawah harga) bukan judul.
    title_max_gap: Optional[int] = None
    ad_patterns: tuple[str, ...] = (r"^(ad|ads|iklan)$",)
    min_card_height: int = 120
    viewport_top: int = 0                           # abaikan kartu di atas garis ini (header/tab)
    viewport_bottom: int = 10_000                   # abaikan kartu di bawah garis ini (nav bar bawah)
    require_fully_visible: bool = True


def _merge_split_prices(texts: list[UiNode]) -> list[int]:
    """Shopee sering menulis harga sebagai node 'Rp' + node '35.000' (bisa beda tinggi baris). Gabungkan
    berdasarkan posisi: angka yang berada tepat di kanan 'Rp' dan bertumpuk secara vertikal."""
    prices: list[int] = []
    used: set[int] = set()
    for n in texts:
        p = tp.parse_price(n.label)
        if p is not None:
            prices.append(p)
    for rp in texts:
        if not tp.RP_ONLY_RE.match(rp.label):
            continue
        best = None
        for n in texts:
            if id(n) in used or n is rp:
                continue
            m = tp.PRICE_NUM_ONLY_RE.match(n.label)
            if not m:
                continue
            gap = n.bounds.left - rp.bounds.right
            overlap = min(n.bounds.bottom, rp.bounds.bottom) - max(n.bounds.top, rp.bounds.top)
            if -5 <= gap <= 60 and overlap > 0 and (best is None or gap < best[0]):
                best = (gap, n, int(m.group(1).replace(".", "")))
        if best:
            used.add(id(best[1]))
            prices.append(best[2])
    return prices


class CardExtractor:
    def __init__(self, rules: Optional[CardRules] = None):
        self.rules = rules or CardRules()
        self._ignore = [re.compile(p, re.I) for p in self.rules.ignore_patterns]
        self._ad = [re.compile(p, re.I) for p in self.rules.ad_patterns]
        self._strip = [re.compile(p) for p in self.rules.title_strip_patterns]

    def clean_title(self, title: str) -> str:
        for rx in self._strip:
            title = rx.sub("", title)
        return title.strip()

    # -------------------------------------------------------------- helpers
    def _ignored(self, n: UiNode) -> bool:
        if n.resource_id and any(n.resource_id.endswith(r) for r in self.rules.ignore_resource_ids):
            return True
        return any(rx.search(n.label) for rx in self._ignore)

    def _is_title(self, n: UiNode) -> bool:
        if self.rules.title_resource_ids and n.resource_id:
            return any(n.resource_id.endswith(r) for r in self.rules.title_resource_ids)
        lab = n.label
        if self._ignored(n):
            return False
        return tp.is_title_like(lab, self.rules.min_title_len)

    def _titles(self, node: UiNode) -> list[UiNode]:
        cands = [n for n in node.walk() if n.label and self._is_title(n)]
        gap = self.rules.title_max_gap
        if gap is None or not cands:
            return cands
        prices = [n for n in node.walk() if n.label and tp.parse_price(n.label) is not None]
        if not prices:
            return cands
        return [t for t in cands
                if any(t.bounds.bottom <= p.bounds.top + 8 and p.bounds.top - t.bounds.bottom <= gap for p in prices)]

    def _qualifies(self, node: UiNode) -> bool:
        titles = self._titles(node)
        if len(titles) != 1:
            return False
        return bool(_merge_split_prices(node.texts()))

    # -------------------------------------------------------------- main
    def extract(self, root: UiNode) -> list[ProductCard]:
        qualifying = [n for n in root.walk() if n is not root and self._qualifies(n)]
        qset = {id(n) for n in qualifying}
        minimal = [n for n in qualifying
                   if not any(id(d) in qset for d in n.walk() if d is not n)]
        cards: list[ProductCard] = []
        seen_containers: set[int] = set()
        for node in minimal:
            container = node
            for anc in node.ancestors():
                if anc is root or anc.cls == "hierarchy":
                    break
                if len(self._titles(anc)) == 1 and _merge_split_prices(anc.texts()):
                    container = anc
                else:
                    break
            if id(container) in seen_containers:
                continue
            seen_containers.add(id(container))
            card = self._build(container)
            if card and self._in_viewport(card.bounds):
                cards.append(card)
        cards.sort(key=lambda c: (c.bounds.top, c.bounds.left))
        return cards

    def _in_viewport(self, b: Bounds) -> bool:
        r = self.rules
        if b.height < r.min_card_height:
            return False
        if r.require_fully_visible:
            return b.top >= r.viewport_top and b.bottom <= r.viewport_bottom
        return b.bottom > r.viewport_top and b.top < r.viewport_bottom

    def _build(self, container: UiNode) -> Optional[ProductCard]:
        texts = container.texts()
        allowed = {id(n) for n in self._titles(container)}
        titles = [n for n in texts if id(n) in allowed]
        if not titles:
            return None
        title_node = max(titles, key=lambda n: len(n.label))
        prices = _merge_split_prices(texts)
        card = ProductCard(title=self.clean_title(title_node.label), bounds=container.bounds,
                           raw_texts=[n.label for n in texts])
        if prices:
            card.price = min(prices)
            if len(prices) > 1 and max(prices) > card.price:
                card.original_price = max(prices)
        for n in texts:
            if self.rules.strike_price_ids and any(n.resource_id.endswith(r) for r in self.rules.strike_price_ids):
                m = tp.PRICE_NUM_ONLY_RE.match(n.label)
                strike = tp.parse_price(n.label) or (int(m.group(1).replace(".", "")) if m else None)
                if strike and card.price and strike > card.price:
                    card.original_price = strike
        for n in texts:
            lab = n.label
            if n is titles[0] or n is title_node or lab == title_node.label:
                continue
            if self.rules.shop_resource_ids and n.resource_id and \
                    any(n.resource_id.endswith(r) for r in self.rules.shop_resource_ids):
                # Blibli: toko resmi/flagship menulis namanya, penjual biasa hanya kotanya ("Kota Jakarta Selatan")
                if tp.LOCATION_RE.match(lab.strip()):
                    card.location = card.location or lab.strip()
                else:
                    card.shop = card.shop or lab.strip()
                continue
            # teks yang diabaikan (mis. "4.8 Penilaian Toko" = rating TOKO) tidak dibaca sebagai terjual/rating/
            # ulasan/lokasi, tetapi tetap boleh tercatat sebagai lencana
            if not self._ignored(n):
                if card.sold is None:
                    card.sold = tp.parse_sold(lab)
                if card.rating is None and not tp.is_price(lab):
                    card.rating = tp.parse_rating(lab)
                if card.reviews is None:
                    card.reviews = tp.parse_reviews(lab)
                if card.location is None and tp.LOCATION_RE.match(lab):
                    card.location = lab
            if any(rx.match(lab) for rx in self._ad):
                card.is_ad = True
            # baris lencana hasil OCR bisa berisi beberapa lencana: "Bisa COD | Lebih hemat s.d. 8%"
            for part in re.split(r"\s*\|\s*", lab):
                if part.lower() in tp.BADGE_WORDS:
                    card.badges.append(part)
        return card


def extract_cards(root: UiNode, rules: Optional[CardRules] = None) -> list[ProductCard]:
    return CardExtractor(rules).extract(root)


def dedupe(cards: Iterable[ProductCard]) -> list[ProductCard]:
    out: list[ProductCard] = []
    seen: set[str] = set()
    for c in cards:
        if c.key and c.key not in seen:
            seen.add(c.key)
            out.append(c)
    return out
