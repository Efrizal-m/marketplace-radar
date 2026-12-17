import datetime as dt
import random

from radar.collector import Collector
from radar.config import Config
from radar.guardrails import Notifier, Pacer
from radar.marketplaces import Store, get_plugin
from radar.storage import Storage


class Clock:
    def __init__(self, start=dt.datetime(2026, 12, 1, 2, 0, tzinfo=dt.timezone.utc)):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now = self.now + dt.timedelta(**kw)


def make_cfg(tmp_path, **limits):
    cfg = Config(base_dir=str(tmp_path))
    cfg.storage.db_url = f"sqlite:///{tmp_path}/radar.db"
    cfg.storage.raw_dir = str(tmp_path / "raw")
    for k, v in limits.items():
        setattr(cfg.limits, k, v)
    return cfg


def make_collector(cfg, device, marketplace, clock, db=None, notifier=None):
    db = db or Storage(cfg.storage.db_url)
    sleeps = []
    pacer = Pacer(cfg.pacing, rng=random.Random(7), sleep=sleeps.append)
    col = Collector(cfg, device, db, get_plugin(marketplace), pacer, notifier or Notifier("X_NONE", "X_NONE"),
                    device_name="fake", clock=clock)
    col.sleeps = sleeps
    return col, db


def store(mp, key, url, name=None):
    return Store(marketplace=mp, key=key, url=url, name=name or key)


def make_session(cls, cfg, device, marketplace, clock, db=None, notifier=None, **kw):
    """Sesi model lain (reviews/shelf/brand/stock/promo) dengan pacer tanpa tidur."""
    db = db or Storage(cfg.storage.db_url)
    sleeps = []
    pacer = Pacer(cfg.pacing, rng=random.Random(11), sleep=sleeps.append)
    s = cls(cfg, device, db, get_plugin(marketplace, cfg.marketplaces.get(marketplace)), pacer,
            notifier or Notifier("X_NONE", "X_NONE"), device_name="fake", clock=clock, **kw)
    s.sleeps = sleeps
    return s, db
