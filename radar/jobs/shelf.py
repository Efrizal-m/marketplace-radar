"""Model 2 — Share of Shelf & Ad Tracking.

Per kata kunci: baca 20 hasil teratas (posisi organik, label iklan, harga, badge toko, terjual, rating).
Dijalankan 2–3 sesi per hari sehingga terlihat:
  - share of shelf per merek (berapa slot di 20 teratas, berbobot posisi),
  - jam tayang iklan (iklan per sesi per jam, dan merek mana yang beriklan kapan),
  - celah kata kunci: permintaan tinggi (angka terjual besar) tetapi rating produk teratas rendah.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..jobstore import insert_search_result, mark_target, rows_as_dicts, target_last_done
from ..session import BaseSession, StoreResult, Target
from ..storage import iso, parse_iso
from .search import brand_aliases, collect_search, match_brand


class ShelfSession(BaseSession):
    job = "shelf"
    target_noun = "kata kunci"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.top_n = int(self.job_opt("top_n", 20))
        self.max_pages = int(self.job_opt("max_pages", 5))
        self.brands = brand_aliases(self.job_opt("brands", {}))

    def order_targets(self, targets: list[Target]) -> list[Target]:
        # Kata kunci yang paling lama tidak dibaca didahulukan: bila jatah halaman habis, sisanya sesi berikut.
        done = target_last_done(self.db, self.job, self.plugin.name)
        return sorted(targets, key=lambda t: done.get(t.key, ""))

    def process(self, target: Target) -> StoreResult:
        kw = target.extra.get("keyword") or target.name
        hits = collect_search(self, target, kw, self.top_n, self.max_pages)
        now = self.clock()
        for h in hits:
            insert_search_result(self.db, self.run_id, self.job, self.plugin.name, kw, now, h.position,
                                 h.organic_position, h.card, match_brand(h.card.title, self.brands), None, h.shot)
        self.db.commit()
        mark_target(self.db, self.job, self.plugin.name, target.key, now, "ok",
                    {"keyword": kw, "results": len(hits), "ads": sum(h.card.is_ad for h in hits)})
        return StoreResult(target, cards=len(hits), pages=self.pages)


# ====================================================================== analisis
def _pos_weight(pos: int) -> float:
    return 1.0 / math.log2(pos + 1)


def _sessions(db, since: dt.datetime, marketplace: Optional[str], job: str = "shelf") -> dict[tuple, list[dict]]:
    sql = "SELECT * FROM search_results WHERE job=? AND captured_at >= ?"
    params: list[Any] = [job, iso(since)]
    if marketplace:
        sql += " AND marketplace=?"
        params.append(marketplace)
    out: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows_as_dicts(db, sql + " ORDER BY captured_at, position", params):
        out[(r["marketplace"], r["keyword"], r["captured_at"])].append(r)
    return out


@dataclass
class BrandShare:
    marketplace: str
    keyword: str
    brand: str
    slots: float            # rata-rata slot di top-N per sesi
    weighted_share: float   # share berbobot posisi (0-1)
    ad_slots: float         # rata-rata slot iklan per sesi
    best_position: Optional[int]
    sessions: int


def share_of_shelf(db, since: dt.datetime, marketplace: Optional[str] = None) -> list[BrandShare]:
    sess = _sessions(db, since, marketplace)
    per_kw: dict[tuple[str, str], list[list[dict]]] = defaultdict(list)
    for (mp, kw, _), rows in sess.items():
        per_kw[(mp, kw)].append(rows)
    out: list[BrandShare] = []
    for (mp, kw), sessions in per_kw.items():
        slots: Counter = Counter()
        ads: Counter = Counter()
        wshare: Counter = Counter()
        best: dict[str, int] = {}
        for rows in sessions:
            total_w = sum(_pos_weight(r["position"]) for r in rows) or 1.0
            for r in rows:
                b = r["brand"] or "(lainnya)"
                slots[b] += 1
                wshare[b] += _pos_weight(r["position"]) / total_w
                if r["is_ad"]:
                    ads[b] += 1
                if b not in best or r["position"] < best[b]:
                    best[b] = r["position"]
        n = len(sessions)
        for b in slots:
            out.append(BrandShare(mp, kw, b, slots[b] / n, wshare[b] / n, ads[b] / n, best.get(b), n))
    out.sort(key=lambda s: (s.marketplace, s.keyword, -s.weighted_share))
    return out


def ad_hours(db, since: dt.datetime, tz: str = "Asia/Jakarta", marketplace: Optional[str] = None) -> dict[str, Any]:
    """Rata-rata jumlah iklan di top-N per sesi menurut jam lokal, total dan per merek."""
    z = ZoneInfo(tz)
    by_hour: dict[int, list[int]] = defaultdict(list)
    brand_hour: dict[str, Counter] = defaultdict(Counter)
    for (mp, kw, at), rows in _sessions(db, since, marketplace).items():
        h = parse_iso(at).astimezone(z).hour
        by_hour[h].append(sum(r["is_ad"] for r in rows))
        for r in rows:
            if r["is_ad"]:
                brand_hour[r["brand"] or "(lainnya)"][h] += 1
    return {"hours": {h: (statistics.mean(v), len(v)) for h, v in sorted(by_hour.items())},
            "brands": {b: dict(c) for b, c in brand_hour.items()}}


@dataclass
class KeywordGap:
    marketplace: str
    keyword: str
    median_sold: float
    median_rating: Optional[float]
    low_rating_share: float
    ad_share: float
    my_slots: float
    gap_score: float
    label: str


def keyword_gaps(db, since: dt.datetime, marketplace: Optional[str] = None, my_brands: Optional[list[str]] = None,
                 demand_ref: float = 1000.0, rating_ok: float = 4.7, low_rating: float = 4.5,
                 top_k: int = 10) -> list[KeywordGap]:
    """Celah = permintaan tinggi (median terjual 10 organik teratas) x kualitas rendah (rating rendah)."""
    my = {b.lower() for b in (my_brands or [])}
    latest: dict[tuple[str, str], list[dict]] = {}
    all_sessions: dict[tuple[str, str], list[list[dict]]] = defaultdict(list)
    for (mp, kw, at), rows in sorted(_sessions(db, since, marketplace).items(), key=lambda x: x[0][2]):
        latest[(mp, kw)] = rows
        all_sessions[(mp, kw)].append(rows)
    out: list[KeywordGap] = []
    for (mp, kw), rows in latest.items():
        org = [r for r in rows if not r["is_ad"]][:top_k]
        solds = [r["sold"] for r in org if r["sold"] is not None]
        ratings = [r["rating"] for r in org if r["rating"]]
        med_sold = statistics.median(solds) if solds else 0.0
        med_rating = statistics.median(ratings) if ratings else None
        low_share = (sum(1 for x in ratings if x < low_rating) / len(ratings)) if ratings else 0.0
        ad_share = sum(r["is_ad"] for r in rows) / len(rows) if rows else 0.0
        my_slots = statistics.mean(sum(1 for r in s if (r["brand"] or "").lower() in my) for s in all_sessions[(mp, kw)])
        demand = min(1.0, math.log10(1 + med_sold) / math.log10(1 + demand_ref)) if med_sold else 0.0
        quality_gap = 0.0
        if med_rating is not None:
            quality_gap = 0.6 * max(0.0, min(1.0, (rating_ok + 0.2 - med_rating) / 0.8)) + 0.4 * low_share
        score = round(100 * demand * quality_gap, 1)
        label = "CELAH" if score >= 25 else ("PANTAU" if score >= 10 else "-")
        out.append(KeywordGap(mp, kw, med_sold, med_rating, round(low_share, 2), round(ad_share, 2),
                              round(my_slots, 2), score, label))
    out.sort(key=lambda g: -g.gap_score)
    return out
