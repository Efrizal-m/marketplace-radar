"""Baca N teratas hasil pencarian satu kata kunci (dipakai model 2, 4, dan 6).

Urutan yang tercatat = urutan tampil (kiri-ke-kanan, atas-ke-bawah). Iklan diberi posisi organik None,
sehingga posisi organik dan posisi iklan bisa dianalisis terpisah.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from ..cards import ProductCard
from ..session import BaseSession, Observation, Target
from ..uixml import all_labels


@dataclass
class SearchHit:
    position: int
    organic_position: Optional[int]
    card: ProductCard
    shot: Optional[str]
    page: int


def collect_search(sess: BaseSession, target: Target, keyword: str, top_n: int = 20,
                   max_pages: Optional[int] = None,
                   on_page: Optional[Callable[[Observation, list[SearchHit]], None]] = None) -> list[SearchHit]:
    max_pages = max_pages or int(sess.plugin.ui_get("search_max_pages") or 3)
    sess.open(sess.plugin.search_url(keyword))
    hits: list[SearchHit] = []
    seen: set[tuple[str, bool]] = set()
    organic = 0
    for page in range(max_pages):
        # halaman 1: tunggu hasil pencarian termuat (HP murah butuh beberapa detik; Tokopedia dibaca lewat OCR)
        screen = sess.wait_ready(lambda r, cards: bool(cards)) if page == 0 else None
        obs = sess.observe(target, f"search_p{page}", expect_cards=True, screen=screen)
        new: list[SearchHit] = []
        for c in obs.cards:
            k = (c.key, c.is_ad)
            if not c.key or k in seen:
                continue
            seen.add(k)
            org = None
            if not c.is_ad:
                organic += 1
                org = organic
            h = SearchHit(len(hits) + 1, org, c, obs.shot, page)
            hits.append(h)
            new.append(h)
            if len(hits) >= top_n:
                break
        if on_page and new:
            on_page(obs, new)
        if len(hits) >= top_n or not new or sess.plugin.is_end_of_list(all_labels(obs.root)):
            break
        sess.scroll()
    return hits


def match_brand(title: str, brands: dict[str, list[str]]) -> Optional[str]:
    """brands: nama tampilan -> alias (huruf kecil). Alias terpanjang yang cocok menang."""
    t = f" {title.lower()} "
    best = None
    for name, aliases in brands.items():
        for a in aliases or [name]:
            a = a.lower().strip()
            if a and (f" {a} " in t or f" {a}" in t and len(a) >= 5):
                if best is None or len(a) > best[1]:
                    best = (name, len(a))
    return best[0] if best else None


def brand_aliases(spec) -> dict[str, list[str]]:
    """Terima ["BrandKu", ...] atau {"BrandKu": ["brandku", "brand ku"], ...}."""
    if isinstance(spec, dict):
        return {k: [a.lower() for a in (v or [k])] for k, v in spec.items()}
    return {b: [b.lower()] for b in (spec or [])}
