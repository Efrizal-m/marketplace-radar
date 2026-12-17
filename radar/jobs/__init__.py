"""Model analytics selain radar produk baru. Setiap model = satu `BaseSession` turunan + analisis + laporan.

  reviews  : 1 Review & Pain-Point Mining
  shelf    : 2 Share of Shelf & Ad Tracking
  brand    : 4 Brand Protection & MAP Monitoring
  stock    : 5 Stockout Alert
  promo    : 6 Promo & Visual Offer Analytics

Target tiap model ditulis di config sebagai [[jobs.<model>.targets]] (lihat config.example.toml).
"""
from __future__ import annotations

import re
from typing import Any

from ..config import Config
from ..marketplaces import get_plugin
from ..session import Target

JOB_NAMES = {
    "reviews": "Review & Pain-Point Mining",
    "shelf": "Share of Shelf & Ad Tracking",
    "brand": "Brand Protection & MAP Monitoring",
    "stock": "Stockout Alert",
    "promo": "Promo & Visual Offer Analytics",
}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60]


def load_targets(cfg: Config, job: str, marketplace: str) -> list[Target]:
    """[[jobs.<job>.targets]] untuk satu marketplace. Kata kunci boleh berupa daftar `keywords` di
    [jobs.<job>] yang berlaku untuk semua marketplace di `marketplaces`."""
    jc: dict[str, Any] = cfg.jobs.get(job, {})
    plugin = get_plugin(marketplace, cfg.marketplaces.get(marketplace))
    out: list[Target] = []
    seen: set[str] = set()
    for t in jc.get("targets", []):
        if str(t.get("marketplace", "")).lower() != marketplace:
            continue
        url = t.get("url", "")
        kw = t.get("keyword", "")
        if url:
            plugin.validate_url(url)
        key = t.get("key") or slug(t.get("name") or kw or url.rstrip("/").split("/")[-1].split("?")[0])
        if key in seen:
            raise ValueError(f"Target ganda di [jobs.{job}]: {marketplace}/{key}")
        seen.add(key)
        extra = {k: v for k, v in t.items() if k not in ("marketplace", "key", "url", "name", "category")}
        out.append(Target(marketplace, key, url, t.get("name", kw or key), t.get("category", ""), extra))
    mps = [m.lower() for m in jc.get("marketplaces", [])]
    if marketplace in mps:
        for kw in jc.get("keywords", []):
            key = slug(kw)
            if key in seen:
                continue
            seen.add(key)
            out.append(Target(marketplace, key, "", kw, "", {"keyword": kw}))
    return out
