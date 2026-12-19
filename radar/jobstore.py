"""Tabel untuk model 1, 2, 4, 5, 6 (model 3 memakai tabel products/snapshots di storage.py).

Prinsip yang sama: data mentah per run, waktu ISO-8601 UTC, kolom JSON sebagai teks agar jalan di
SQLite dan PostgreSQL. Nama pengulas TIDAK disimpan (hanya hash isi ulasan untuk membuang duplikat).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from typing import Any, Iterable, Optional

JOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id {pk},
    run_id INTEGER,
    marketplace TEXT NOT NULL,
    target_key TEXT NOT NULL,
    product_title TEXT,
    category TEXT,
    captured_at TEXT NOT NULL,
    review_hash TEXT NOT NULL,
    rating INTEGER,
    variant TEXT,
    review_date TEXT,
    text TEXT,
    categories TEXT,
    classifier TEXT,
    screenshot TEXT,
    bounds TEXT,
    UNIQUE (marketplace, target_key, review_hash)
);
CREATE TABLE IF NOT EXISTS search_results (
    id {pk},
    run_id INTEGER,
    job TEXT NOT NULL,
    marketplace TEXT NOT NULL,
    keyword TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    position INTEGER NOT NULL,
    organic_position INTEGER,
    is_ad INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    product_key TEXT,
    price INTEGER,
    original_price INTEGER,
    sold INTEGER,
    sold_text TEXT,
    rating REAL,
    reviews INTEGER,
    location TEXT,
    shop_name TEXT,
    badges TEXT,
    brand TEXT,
    screenshot TEXT,
    bounds TEXT,
    raw_texts TEXT
);
CREATE INDEX IF NOT EXISTS idx_search_kw_time ON search_results (job, marketplace, keyword, captured_at);
CREATE TABLE IF NOT EXISTS brand_findings (
    id {pk},
    run_id INTEGER,
    marketplace TEXT NOT NULL,
    brand TEXT NOT NULL,
    keyword TEXT,
    captured_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT,
    product_key TEXT,
    price INTEGER,
    map_price INTEGER,
    gap_pct REAL,
    shop_name TEXT,
    location TEXT,
    reason TEXT,
    evidence_search TEXT,
    evidence_detail TEXT,
    bounds TEXT
);
CREATE TABLE IF NOT EXISTS stock_snapshots (
    id {pk},
    run_id INTEGER,
    marketplace TEXT NOT NULL,
    target_key TEXT NOT NULL,
    product_title TEXT,
    captured_at TEXT NOT NULL,
    variant TEXT NOT NULL,
    available INTEGER,
    stock INTEGER,
    stock_text TEXT,
    price INTEGER,
    screenshot TEXT
);
CREATE INDEX IF NOT EXISTS idx_stock_target_time ON stock_snapshots (marketplace, target_key, variant, captured_at);
CREATE TABLE IF NOT EXISTS stock_alerts (
    id {pk},
    run_id INTEGER,
    marketplace TEXT NOT NULL,
    target_key TEXT NOT NULL,
    variant TEXT,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT
);
CREATE TABLE IF NOT EXISTS promo_offers (
    id {pk},
    run_id INTEGER,
    marketplace TEXT NOT NULL,
    target_key TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    moment TEXT,
    kind TEXT NOT NULL,
    text TEXT,
    value_pct REAL,
    value_amount INTEGER,
    min_spend INTEGER,
    max_discount INTEGER,
    ends_in_s INTEGER,
    starts_at TEXT
);
CREATE TABLE IF NOT EXISTS promo_cards (
    id {pk},
    run_id INTEGER,
    marketplace TEXT NOT NULL,
    target_key TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    moment TEXT,
    rank INTEGER,
    title TEXT,
    price INTEGER,
    original_price INTEGER,
    discount_pct REAL,
    sold INTEGER,
    sold_text TEXT,
    rating REAL,
    badges TEXT,
    tags TEXT,
    screenshot TEXT,
    bounds TEXT,
    dominant_color TEXT
);
CREATE TABLE IF NOT EXISTS target_state (
    job TEXT NOT NULL,
    marketplace TEXT NOT NULL,
    target_key TEXT NOT NULL,
    last_done TEXT,
    last_status TEXT,
    info TEXT,
    PRIMARY KEY (job, marketplace, target_key)
)
"""


def _iso(t: dt.datetime) -> str:
    from .storage import iso
    return iso(t)


_RELATIVE_DATE = re.compile(r"(lalu|ago)\s*$|^\s*(hari ini|kemarin)\s*$", re.I)


def review_hash(text: str, variant: Optional[str], date: Optional[str], rating: Optional[int]) -> str:
    # Tanggal relatif ("2 minggu lalu", Tokopedia) berubah tiap pemindaian ulang: tidak ikut kunci, supaya ulasan
    # yang sama tidak tersimpan lagi minggu depan sebagai "3 minggu lalu".
    when = "" if date and _RELATIVE_DATE.search(date) else (date or "")
    raw = "|".join([" ".join((text or "").lower().split()), variant or "", when, str(rating or "")])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def insert_review(db, run_id: Optional[int], marketplace: str, target_key: str, product_title: str,
                  category: str, at: dt.datetime, rating: Optional[int], variant: Optional[str],
                  review_date: Optional[str], text: str, screenshot: Optional[str], bounds: str) -> bool:
    """Simpan satu ulasan. False bila sudah ada (ulasan yang sama dari run sebelumnya)."""
    h = review_hash(text, variant, review_date, rating)
    if db.query("SELECT 1 FROM reviews WHERE marketplace=? AND target_key=? AND review_hash=?",
                (marketplace, target_key, h)):
        return False
    db.execute("INSERT INTO reviews (run_id, marketplace, target_key, product_title, category, captured_at, "
               "review_hash, rating, variant, review_date, text, screenshot, bounds) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (run_id, marketplace, target_key, product_title, category, _iso(at), h, rating, variant,
                review_date, text, screenshot, bounds))
    return True


def insert_search_result(db, run_id: Optional[int], job: str, marketplace: str, keyword: str, at: dt.datetime,
                         position: int, organic_position: Optional[int], card, brand: Optional[str],
                         shop_name: Optional[str], screenshot: Optional[str]) -> None:
    s = card.sold
    db.execute(
        "INSERT INTO search_results (run_id, job, marketplace, keyword, captured_at, position, organic_position, "
        "is_ad, title, product_key, price, original_price, sold, sold_text, rating, reviews, location, shop_name, "
        "badges, brand, screenshot, bounds, raw_texts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?, ?, ?, ?, ?, ?)",
        (run_id, job, marketplace, keyword, _iso(at), position, organic_position, int(card.is_ad), card.title,
         card.key, card.price, card.original_price, s.value if s else None, s.raw if s else None, card.rating,
         card.reviews, card.location, shop_name, json.dumps(card.badges, ensure_ascii=False), brand, screenshot,
         card.bounds.as_str(), json.dumps(card.raw_texts, ensure_ascii=False)))


def insert_many(db, table: str, rows: Iterable[dict[str, Any]]) -> int:
    n = 0
    for r in rows:
        cols = list(r)
        db.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                   [r[c] for c in cols])
        n += 1
    return n


def rows_as_dicts(db, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    cur = db.execute(sql, params)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def mark_target(db, job: str, marketplace: str, key: str, at: dt.datetime, status: str,
                info: Optional[dict[str, Any]] = None) -> None:
    db.execute(
        "INSERT INTO target_state (job, marketplace, target_key, last_done, last_status, info) VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (job, marketplace, target_key) DO UPDATE SET last_done=excluded.last_done, "
        "last_status=excluded.last_status, info=excluded.info",
        (job, marketplace, key, _iso(at), status, json.dumps(info or {}, ensure_ascii=False)))
    db.commit()


def target_last_done(db, job: str, marketplace: str) -> dict[str, str]:
    return {r[0]: r[1] for r in db.query(
        "SELECT target_key, last_done FROM target_state WHERE job=? AND marketplace=? AND last_status='ok'",
        (job, marketplace))}
