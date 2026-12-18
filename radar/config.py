"""Baca config TOML (stdlib tomllib, Python 3.11+)."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from typing import Any, Optional

from .adb import UI_BACKENDS
from .guardrails import PacingConfig
from .marketplaces import Store


@dataclass
class DeviceConfig:
    serial: Optional[str] = None
    adb_path: str = "adb"
    min_battery: int = 25
    max_temp_c: float = 42.0
    ui_backend: str = "auto"          # "auto" | "uiautomator2" | "cli" (lihat radar/adb.py)
    idle_timeout_ms: int = 1500       # uiautomator2: batas tunggu layar diam sebelum tiap baca


@dataclass
class StorageConfig:
    db_url: str = "sqlite:///data/radar.db"
    raw_dir: str = "data/raw"
    save_screenshots: bool = True
    save_xml: bool = True


@dataclass
class LimitsConfig:
    daily_page_quota: int = 250          # laporan: batas aman 150-400 halaman/hari/HP; jangan dinaikkan dulu
    max_pages_per_store: Optional[int] = None   # None = pakai default plugin
    cooldown_hours_after_stop: int = 48  # setelah CAPTCHA/peringatan akun, run ditahan sekian jam
    max_soft_errors: int = 5             # toko gagal beruntun sebelum run dihentikan
    timezone: str = "Asia/Jakarta"       # batas "hari" untuk kuota harian


@dataclass
class ScoringConfig:
    window_days: int = 14
    min_span_days: float = 3.0
    fresh_days: int = 21
    velocity_ref: float = 100.0         # terjual/hari yang dianggap sudah "penuh" (skor 1), skala log
    growth_ref: float = 3.0             # pertumbuhan relatif (x lipat) yang dianggap penuh
    store_ratio_ref: float = 8.0        # kecepatan vs median toko yang dianggap penuh
    weights: dict[str, float] = field(default_factory=lambda: {
        "velocity": 0.40, "growth": 0.20, "store_relative": 0.25, "freshness": 0.10, "reviews": 0.05})
    breakout_threshold: float = 60.0
    rising_threshold: float = 35.0
    min_velocity: float = 2.0           # minimal terjual/hari untuk label BREAKOUT


@dataclass
class Config:
    device: DeviceConfig = field(default_factory=DeviceConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    pacing: PacingConfig = field(default_factory=PacingConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    scoring: ScoringConfig = field(default_factory=ScoringConfig)
    stores: list[Store] = field(default_factory=list)
    marketplaces: dict[str, dict[str, Any]] = field(default_factory=dict)
    notify: dict[str, str] = field(default_factory=dict)
    jobs: dict[str, dict[str, Any]] = field(default_factory=dict)   # [jobs.<model>] + targetnya
    base_dir: str = "."

    def stores_for(self, marketplace: str) -> list[Store]:
        return [s for s in self.stores if s.marketplace == marketplace]

    def path(self, p: str) -> str:
        return p if os.path.isabs(p) else os.path.join(self.base_dir, p)


def _fill(dc, data: dict[str, Any]):
    for k, v in (data or {}).items():
        if not hasattr(dc, k):
            raise ValueError(f"Kunci config tidak dikenal: {k}")
        cur = getattr(dc, k)
        if isinstance(cur, tuple) and isinstance(v, list):
            v = tuple(v)
        setattr(dc, k, v)
    return dc


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


def load_config(path: str) -> Config:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    cfg = Config(base_dir=os.path.dirname(os.path.abspath(path)))
    _fill(cfg.device, data.get("device", {}))
    _fill(cfg.storage, data.get("storage", {}))
    _fill(cfg.pacing, data.get("pacing", {}))
    _fill(cfg.limits, data.get("limits", {}))
    _fill(cfg.scoring, data.get("scoring", {}))
    cfg.marketplaces = data.get("marketplaces", {})
    cfg.notify = data.get("notify", {})
    cfg.jobs = data.get("jobs", {})
    if os.environ.get("RADAR_ADB_SERIAL"):
        cfg.device.serial = os.environ["RADAR_ADB_SERIAL"]
    if cfg.device.ui_backend not in UI_BACKENDS:
        raise ValueError(f"[device] ui_backend harus salah satu dari {', '.join(UI_BACKENDS)}, "
                         f"bukan {cfg.device.ui_backend!r}")
    if cfg.storage.db_url.startswith("sqlite:///") and not cfg.storage.db_url.startswith("sqlite:////"):
        rel = cfg.storage.db_url[len("sqlite:///"):]
        if rel != ":memory:":
            cfg.storage.db_url = "sqlite:///" + cfg.path(rel)
    seen: set[tuple[str, str]] = set()
    for s in data.get("stores", []):
        mp = s["marketplace"].lower()
        key = s.get("key") or _slug(s.get("name") or s["url"].rstrip("/").split("/")[-1])
        if (mp, key) in seen:
            raise ValueError(f"Toko ganda di config: {mp}/{key}")
        seen.add((mp, key))
        cfg.stores.append(Store(marketplace=mp, key=key, url=s["url"], name=s.get("name", key),
                                category=s.get("category", "")))
    return cfg
