"""Skor breakout untuk produk dari tab Terbaru, berdasarkan pertumbuhan terjual/ulasan 7-14 hari.

Komponen (masing-masing 0..1, digabung dengan bobot di config):
- velocity       : tambahan terjual per hari selama jendela (skala log terhadap velocity_ref)
- growth         : pertumbuhan relatif terhadap angka awal (produk dari 0 ke 300 lebih kuat dari 10RB ke 10,3RB)
- store_relative : kecepatan dibanding median produk baru di toko yang sama (toko besar tidak otomatis menang)
- freshness      : seberapa baru produk muncul di tab Terbaru sejak radar mulai memantau toko itu
- reviews        : pertumbuhan jumlah ulasan bila terbaca di kartu

Pembulatan angka publik (10RB+, 1 rb+) diperlakukan sebagai batas bawah: kenaikan yang lebih kecil dari
resolusi angka (granularity) dianggap belum pasti dan tidak dihitung.
"""
from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from .config import ScoringConfig
from .storage import SnapshotRow, Storage, parse_iso, utcnow


@dataclass
class ProductScore:
    product_id: int
    marketplace: str
    store_key: str
    store_name: str
    title: str
    first_seen: str
    last_seen: str
    snapshots: int
    span_days: float
    metric: str                     # 'terjual' atau 'ulasan'
    start_value: Optional[int]
    end_value: Optional[int]
    end_text: Optional[str]
    delta: float
    velocity: float                 # per hari
    growth: float
    store_ratio: float
    is_new_listing: bool
    age_days: float
    price: Optional[int]
    rating: Optional[float]
    uncertain: bool
    components: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    label: str = "-"
    screenshot: Optional[str] = None
    bounds: Optional[str] = None


def _log_scale(x: float, ref: float) -> float:
    if x <= 0 or ref <= 0:
        return 0.0
    return min(1.0, math.log1p(x) / math.log1p(ref))


def _series(rows: list[SnapshotRow], attr: str) -> list[tuple[dt.datetime, SnapshotRow]]:
    return [(parse_iso(r.captured_at), r) for r in rows if getattr(r, attr) is not None]


def score_products(rows: list[SnapshotRow], cfg: ScoringConfig, now: Optional[dt.datetime] = None,
                   store_names: Optional[dict[tuple[str, str], str]] = None) -> list[ProductScore]:
    now = now or utcnow()
    store_names = store_names or {}
    by_product: dict[int, list[SnapshotRow]] = defaultdict(list)
    store_first: dict[tuple[str, str], str] = {}
    for r in rows:
        by_product[r.product_id].append(r)
        k = (r.marketplace, r.store_key)
        if k not in store_first or r.captured_at < store_first[k]:
            store_first[k] = r.captured_at

    results: list[ProductScore] = []
    for pid, prs in by_product.items():
        prs.sort(key=lambda r: r.captured_at)
        last_row = prs[-1]
        sold = _series(prs, "sold")
        revs = _series(prs, "reviews")
        metric, series = ("terjual", sold) if len(sold) >= 2 or (sold and not revs) else ("ulasan", revs)
        start_v = end_v = None
        delta = velocity = growth = span = 0.0
        uncertain = False
        end_text = None
        if len(series) >= 2:
            (t0, r0), (t1, r1) = series[0], series[-1]
            span = (t1 - t0).total_seconds() / 86400
            start_v = getattr(r0, "sold" if metric == "terjual" else "reviews")
            end_v = getattr(r1, "sold" if metric == "terjual" else "reviews")
            raw = end_v - start_v
            gran = r1.sold_granularity if metric == "terjual" else 1
            if metric == "terjual" and r0.sold_lower_bound and r1.sold_lower_bound and raw < gran:
                uncertain = True
                raw = 0
            elif 0 < raw < gran:
                uncertain = True
            delta = max(0.0, float(raw))
            if span > 0:
                velocity = delta / span
            growth = delta / max(float(start_v), float(gran), 1.0)
            end_text = r1.sold_text if metric == "terjual" else f"{end_v} ulasan"
        elif series:
            _, r1 = series[-1]
            end_v = getattr(r1, "sold" if metric == "terjual" else "reviews")
            end_text = r1.sold_text if metric == "terjual" else f"{end_v} ulasan"

        first_seen = prs[0].first_seen
        age = (now - parse_iso(first_seen)).total_seconds() / 86400
        baseline = store_first.get((last_row.marketplace, last_row.store_key), first_seen)
        is_new = parse_iso(first_seen) > parse_iso(baseline) + dt.timedelta(hours=12)
        results.append(ProductScore(
            product_id=pid, marketplace=last_row.marketplace, store_key=last_row.store_key,
            store_name=store_names.get((last_row.marketplace, last_row.store_key), last_row.store_key),
            title=last_row.title, first_seen=first_seen, last_seen=last_row.captured_at, snapshots=len(prs),
            span_days=round(span, 2), metric=metric, start_value=start_v, end_value=end_v, end_text=end_text,
            delta=delta, velocity=velocity, growth=growth, store_ratio=0.0, is_new_listing=is_new,
            age_days=round(age, 1), price=last_row.price, rating=last_row.rating, uncertain=uncertain,
            screenshot=last_row.screenshot, bounds=last_row.bounds))

    # median kecepatan per toko (hanya produk yang punya rentang cukup)
    per_store: dict[tuple[str, str], list[float]] = defaultdict(list)
    for s in results:
        if s.span_days >= cfg.min_span_days:
            per_store[(s.marketplace, s.store_key)].append(s.velocity)
    medians = {k: statistics.median(v) for k, v in per_store.items() if v}

    w = cfg.weights
    for s in results:
        enough = s.span_days >= cfg.min_span_days
        ref_v = cfg.velocity_ref if s.metric == "terjual" else cfg.velocity_ref / 10
        med = medians.get((s.marketplace, s.store_key), 0.0)
        s.store_ratio = s.velocity / (med + 0.5) if enough else 0.0
        fresh_base = max(0.0, 1 - s.age_days / cfg.fresh_days)
        comp = {
            "velocity": _log_scale(s.velocity, ref_v) if enough else 0.0,
            "growth": _log_scale(s.growth, cfg.growth_ref) if enough else 0.0,
            "store_relative": _log_scale(s.store_ratio, cfg.store_ratio_ref) if enough else 0.0,
            "freshness": fresh_base if s.is_new_listing else 0.5 * fresh_base,
            "reviews": 0.0,
        }
        s.components = {k: round(v, 3) for k, v in comp.items()}
        s.score = round(100 * sum(w.get(k, 0) * v for k, v in comp.items()), 1)
        assign_label(s, cfg)
    results.sort(key=lambda s: (-s.score, s.title))
    return results


def assign_label(s: ProductScore, cfg: ScoringConfig) -> None:
    enough = s.span_days >= cfg.min_span_days
    if enough and s.score >= cfg.breakout_threshold and s.velocity >= cfg.min_velocity:
        s.label = "BREAKOUT"
    elif enough and s.score >= cfg.rising_threshold and s.delta > 0:
        s.label = "NAIK"
    elif not enough and s.is_new_listing:
        s.label = "BARU"
    else:
        s.label = "-"


def _attach_review_growth(results: list[ProductScore], rows: list[SnapshotRow], cfg: ScoringConfig) -> None:
    """Komponen 'reviews' bila metric utama terjual dan kartu juga menampilkan jumlah ulasan."""
    by_pid: dict[int, list[SnapshotRow]] = defaultdict(list)
    for r in rows:
        if r.reviews is not None:
            by_pid[r.product_id].append(r)
    w = cfg.weights.get("reviews", 0)
    for s in results:
        rs = sorted(by_pid.get(s.product_id, []), key=lambda r: r.captured_at)
        if s.metric != "terjual" or len(rs) < 2:
            continue
        span = (parse_iso(rs[-1].captured_at) - parse_iso(rs[0].captured_at)).total_seconds() / 86400
        if span < cfg.min_span_days:
            continue
        rv = max(0, rs[-1].reviews - rs[0].reviews) / span
        comp = _log_scale(rv, 5.0)
        s.components["reviews"] = round(comp, 3)
        s.score = round(s.score + 100 * w * comp, 1)
        assign_label(s, cfg)


def compute_scores(db: Storage, cfg: ScoringConfig, marketplace: Optional[str] = None,
                   now: Optional[dt.datetime] = None) -> list[ProductScore]:
    now = now or utcnow()
    rows = db.snapshots_since(now - dt.timedelta(days=cfg.window_days), marketplace)
    res = score_products(rows, cfg, now, db.store_names())
    _attach_review_growth(res, rows, cfg)
    res.sort(key=lambda s: (-s.score, s.title))
    return res
