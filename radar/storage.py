"""Penyimpanan snapshot harian. SQLite untuk prototype; PostgreSQL di VPS (opsional, butuh `psycopg`).

db_url:
  sqlite:///data/radar.db              (path relatif terhadap folder kerja)
  sqlite:////abs/path/radar.db
  postgresql://user:pass@host:5432/radar   (pass sebaiknya lewat env RADAR_DB_URL, bukan file config)
Waktu disimpan sebagai teks ISO-8601 UTC agar portabel di kedua database.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from . import textparse as tp
from .cards import ProductCard

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id {pk},
    marketplace TEXT NOT NULL,
    device TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    pages INTEGER NOT NULL DEFAULT 0,
    cards INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    job TEXT NOT NULL DEFAULT 'radar'
);
CREATE TABLE IF NOT EXISTS stores (
    marketplace TEXT NOT NULL,
    store_key TEXT NOT NULL,
    name TEXT,
    url TEXT,
    category TEXT,
    PRIMARY KEY (marketplace, store_key)
);
CREATE TABLE IF NOT EXISTS products (
    id {pk},
    marketplace TEXT NOT NULL,
    store_key TEXT NOT NULL,
    product_key TEXT NOT NULL,
    title TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    first_rank INTEGER,
    UNIQUE (marketplace, store_key, product_key)
);
CREATE TABLE IF NOT EXISTS snapshots (
    id {pk},
    run_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    captured_at TEXT NOT NULL,
    price INTEGER,
    original_price INTEGER,
    sold INTEGER,
    sold_text TEXT,
    sold_lower_bound INTEGER NOT NULL DEFAULT 0,
    sold_granularity INTEGER NOT NULL DEFAULT 1,
    sold_period TEXT,
    rating REAL,
    reviews INTEGER,
    rank INTEGER,
    page INTEGER,
    is_ad INTEGER NOT NULL DEFAULT 0,
    screenshot TEXT,
    bounds TEXT,
    raw_texts TEXT
);
CREATE INDEX IF NOT EXISTS idx_snap_product_time ON snapshots (product_id, captured_at);
CREATE TABLE IF NOT EXISTS events (
    id {pk},
    run_id INTEGER,
    at TEXT NOT NULL,
    level TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT
);
"""


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(t: dt.datetime) -> str:
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


@dataclass
class SnapshotRow:
    product_id: int
    marketplace: str
    store_key: str
    title: str
    first_seen: str
    first_rank: Optional[int]
    captured_at: str
    price: Optional[int]
    sold: Optional[int]
    sold_text: Optional[str]
    sold_lower_bound: bool
    sold_granularity: int
    rating: Optional[float]
    reviews: Optional[int]
    rank: Optional[int]
    screenshot: Optional[str]
    bounds: Optional[str]


class Storage:
    def __init__(self, db_url: str):
        db_url = os.environ.get("RADAR_DB_URL", db_url)
        self.db_url = db_url
        if db_url.startswith("sqlite:///"):
            path = db_url[len("sqlite:///"):]
            if path != ":memory:":
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self.conn = sqlite3.connect(path)
            self.kind = "sqlite"
            if path != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL")
        elif db_url.startswith(("postgresql://", "postgres://")):
            try:
                import psycopg  # type: ignore
            except ImportError as e:
                raise RuntimeError("PostgreSQL butuh paket psycopg: pip install 'psycopg[binary]'") from e
            self.conn = psycopg.connect(db_url)
            self.kind = "postgres"
        else:
            raise ValueError(f"db_url tidak dikenal: {db_url}")
        self.init_schema()

    # ------------------------------------------------------------ low level
    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.kind == "postgres" else sql

    def execute(self, sql: str, params: Iterable[Any] = ()) -> Any:
        cur = self.conn.cursor()
        cur.execute(self._sql(sql), tuple(params))
        return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[tuple]:
        return list(self.execute(sql, params).fetchall())

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def init_schema(self) -> None:
        pk = "INTEGER PRIMARY KEY AUTOINCREMENT" if self.kind == "sqlite" else "BIGSERIAL PRIMARY KEY"
        for stmt in SCHEMA.format(pk=pk).split(";"):
            if stmt.strip():
                self.execute(stmt)
        self._migrate()
        from .jobstore import JOB_SCHEMA  # tabel model 1, 2, 4, 5, 6
        for stmt in JOB_SCHEMA.format(pk=pk).split(";"):
            if stmt.strip():
                self.execute(stmt)
        self.commit()

    def _columns(self, table: str) -> set[str]:
        if self.kind == "sqlite":
            return {r[1] for r in self.query(f"PRAGMA table_info({table})")}
        return {r[0] for r in self.query(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?", (table,))}

    def _migrate(self) -> None:
        """Database dari versi radar sebelumnya: tambah kolom runs.job."""
        if "job" not in self._columns("runs"):
            self.execute("ALTER TABLE runs ADD COLUMN job TEXT NOT NULL DEFAULT 'radar'")

    # ------------------------------------------------------------ runs & events
    def start_run(self, marketplace: str, device: str, at: Optional[dt.datetime] = None, job: str = "radar") -> int:
        cur = self.execute("INSERT INTO runs (marketplace, device, started_at, job) VALUES (?, ?, ?, ?) RETURNING id",
                           (marketplace, device, iso(at or utcnow()), job))
        run_id = cur.fetchone()[0]
        self.commit()
        return run_id

    def finish_run(self, run_id: int, status: str, pages: int, cards: int, note: str = "",
                   at: Optional[dt.datetime] = None) -> None:
        self.execute("UPDATE runs SET finished_at=?, status=?, pages=?, cards=?, note=? WHERE id=?",
                     (iso(at or utcnow()), status, pages, cards, note, run_id))
        self.commit()

    def log_event(self, run_id: Optional[int], level: str, kind: str, message: str,
                  at: Optional[dt.datetime] = None) -> None:
        self.execute("INSERT INTO events (run_id, at, level, kind, message) VALUES (?, ?, ?, ?, ?)",
                     (run_id, iso(at or utcnow()), level, kind, message))
        self.commit()

    def last_hard_stop(self, since: dt.datetime) -> Optional[tuple]:
        rows = self.query("SELECT at, kind, message FROM events WHERE level='hard_stop' AND at >= ? "
                          "ORDER BY at DESC LIMIT 1", (iso(since),))
        return rows[0] if rows else None

    def pages_since(self, since: dt.datetime, device: Optional[str] = None, job: Optional[str] = None) -> int:
        """Halaman yang sudah dibaca sejak `since`. Tanpa `job` = semua model (kuota HP dibagi bersama)."""
        sql = "SELECT COALESCE(SUM(pages), 0) FROM runs WHERE started_at >= ?"
        params: list[Any] = [iso(since)]
        if device:
            sql += " AND device = ?"
            params.append(device)
        if job:
            sql += " AND job = ?"
            params.append(job)
        return int(self.query(sql, params)[0][0])

    def add_pages(self, run_id: int, n: int = 1) -> None:
        self.execute("UPDATE runs SET pages = pages + ? WHERE id = ?", (n, run_id))
        self.commit()

    # ------------------------------------------------------------ stores & products
    def upsert_store(self, marketplace: str, key: str, name: str = "", url: str = "", category: str = "") -> None:
        self.execute(
            "INSERT INTO stores (marketplace, store_key, name, url, category) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (marketplace, store_key) DO UPDATE SET name=excluded.name, url=excluded.url, "
            "category=excluded.category",
            (marketplace, key, name, url, category))
        self.commit()

    def match_or_create_product(self, marketplace: str, store_key: str, card: ProductCard,
                                seen_at: dt.datetime, rank: Optional[int] = None) -> int:
        key = card.key
        rows = self.query("SELECT id, product_key FROM products WHERE marketplace=? AND store_key=? AND product_key=?",
                          (marketplace, store_key, key))
        if not rows and len(key) >= 20:
            # Judul terpotong ('...') di salah satu snapshot: cocokkan berdasarkan awalan.
            cands = self.query("SELECT id, product_key FROM products WHERE marketplace=? AND store_key=?",
                               (marketplace, store_key))
            rows = [r for r in cands if len(r[1]) >= 20 and (r[1].startswith(key) or key.startswith(r[1]))]
        if rows:
            pid = rows[0][0]
            self.execute("UPDATE products SET last_seen=? WHERE id=?", (iso(seen_at), pid))
            if not tp.is_truncated(card.title):
                self.execute("UPDATE products SET title=? WHERE id=? AND LENGTH(title) < ?",
                             (card.title, pid, len(card.title)))
            return pid
        cur = self.execute(
            "INSERT INTO products (marketplace, store_key, product_key, title, first_seen, last_seen, first_rank) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (marketplace, store_key, key, card.title, iso(seen_at), iso(seen_at), rank))
        return cur.fetchone()[0]

    def add_snapshot(self, run_id: int, product_id: int, captured_at: dt.datetime, card: ProductCard,
                     rank: int, page: int, screenshot: Optional[str] = None) -> None:
        s = card.sold
        self.execute(
            "INSERT INTO snapshots (run_id, product_id, captured_at, price, original_price, sold, sold_text, "
            "sold_lower_bound, sold_granularity, sold_period, rating, reviews, rank, page, is_ad, screenshot, "
            "bounds, raw_texts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, product_id, iso(captured_at), card.price, card.original_price,
             s.value if s else None, s.raw if s else None, int(bool(s and s.is_lower_bound)),
             s.granularity if s else 1, s.period if s else None, card.rating, card.reviews, rank, page,
             int(card.is_ad), screenshot, card.bounds.as_str(), json.dumps(card.raw_texts, ensure_ascii=False)))

    # ------------------------------------------------------------ baca untuk skor
    def snapshots_since(self, since: dt.datetime, marketplace: Optional[str] = None) -> list[SnapshotRow]:
        sql = ("SELECT p.id, p.marketplace, p.store_key, p.title, p.first_seen, p.first_rank, s.captured_at, "
               "s.price, s.sold, s.sold_text, s.sold_lower_bound, s.sold_granularity, s.rating, s.reviews, s.rank, "
               "s.screenshot, s.bounds FROM snapshots s JOIN products p ON p.id = s.product_id "
               "WHERE s.captured_at >= ?")
        params: list[Any] = [iso(since)]
        if marketplace:
            sql += " AND p.marketplace = ?"
            params.append(marketplace)
        sql += " ORDER BY p.id, s.captured_at"
        return [SnapshotRow(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], bool(r[10]), r[11] or 1,
                            r[12], r[13], r[14], r[15], r[16]) for r in self.query(sql, params)]

    def store_names(self) -> dict[tuple[str, str], str]:
        return {(r[0], r[1]): (r[2] or r[1]) for r in self.query("SELECT marketplace, store_key, name FROM stores")}

    def recent_runs(self, limit: int = 20) -> list[tuple]:
        return self.query("SELECT id, marketplace, device, started_at, finished_at, status, pages, cards, note, job "
                          "FROM runs ORDER BY id DESC LIMIT ?", (limit,))

    def recent_runs_for(self, job: str, limit: int = 20) -> list[tuple]:
        return self.query("SELECT id, marketplace, device, started_at, finished_at, status, pages, cards, note, job "
                          "FROM runs WHERE job = ? ORDER BY id DESC LIMIT ?", (job, limit))

    def recent_events(self, limit: int = 20) -> list[tuple]:
        return self.query("SELECT at, level, kind, message, run_id FROM events ORDER BY id DESC LIMIT ?", (limit,))
