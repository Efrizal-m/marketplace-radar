"""Model 1 — Review & Pain-Point Mining.

Per produk target: buka halaman produk -> daftar ulasan -> filter bintang 1, 2, 3 -> baca 1–2 layar per
bintang. Simpan teks ulasan + varian yang dibeli + tanggal (TANPA nama pengulas), lalu petakan keluhan
(rusak, ukuran, warna beda, pengiriman, palsu, ...) dengan aturan offline atau Claude (opsional).

Beban HP sangat rendah: tiap produk dipindai ulang paling cepat `rescan_days` hari sekali, dan jatah
halaman harian model ini dibatasi `daily_page_cap`, sehingga 30 produk tersebar dalam beberapa hari.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from ..classify import CATEGORY_KEYS, OTHER, RuleClassifier, category_label, make_classifier
from ..jobstore import insert_review, mark_target, rows_as_dicts, target_last_done
from ..pages import is_review_end, parse_product_page, parse_reviews
from ..session import BaseSession, RunResult, StoreResult, Target
from ..storage import iso, parse_iso


class ReviewSession(BaseSession):
    job = "reviews"
    target_noun = "produk"

    def __init__(self, *a, classifier=None, **kw):
        super().__init__(*a, **kw)
        self.classifier = classifier or make_classifier(self.job_cfg)
        self.stars = [int(s) for s in self.job_opt("stars", [1, 2, 3])]
        self.pages_per_star = int(self.job_opt("pages_per_star", 2))
        self.rescan_days = float(self.job_opt("rescan_days", 7))

    def content_count(self, root, cards) -> int:
        # Halaman produk/ulasan bukan daftar kartu: hitung blok ulasan + teks panjang sebagai "konten".
        return len(cards) + sum(1 for n in root.texts() if len(n.label) >= 25)

    def order_targets(self, targets: list[Target]) -> list[Target]:
        done = target_last_done(self.db, self.job, self.plugin.name)
        now = self.clock()
        due = [t for t in targets
               if t.key not in done or (now - parse_iso(done[t.key])).total_seconds() >= self.rescan_days * 86400 - 3600]
        return sorted(due, key=lambda t: done.get(t.key, ""))

    def _tap_star(self, target: Target, n: int):
        pat = self.plugin.ui_get("star_filter").format(n=n)
        for attempt in range(self.pages_per_star + 2):
            obs = self.observe(target, f"star{n}_find{attempt}", screenshot=False)
            if self.tap_text(obs.root, pat):
                return True
            if attempt == 0:
                continue
            self.scroll_up()
        return False

    def process(self, target: Target) -> StoreResult:
        self.plugin.validate_url(target.url)
        self.open(target.url)
        obs = self.observe(target, "product")
        ui = self.plugin.full_ui
        info = parse_product_page(obs.root, ui)
        title = info.title or target.name
        self.run_nav(target, self.plugin.ui_steps("review_open"), "toreviews")
        saved = 0
        seen_texts: set[str] = set()
        filters_ok = True
        for n in self.stars:
            if not self._tap_star(target, n):
                filters_ok = False
                break
            for page in range(self.pages_per_star):
                obs = self.observe(target, f"star{n}_p{page}")
                items = parse_reviews(obs.root, ui, default_rating=n)
                fresh = [r for r in items if r.text not in seen_texts]
                for r in fresh:
                    seen_texts.add(r.text)
                    if insert_review(self.db, self.run_id, self.plugin.name, target.key, title, target.category,
                                     self.clock(), r.rating, r.variant, r.date, r.text, obs.shot, r.bounds.as_str()):
                        saved += 1
                self.db.commit()
                if not fresh or is_review_end(obs.root, ui) or page == self.pages_per_star - 1:
                    break
                self.scroll()
        if not filters_ok:
            # Filter bintang tidak ditemukan: baca daftar apa adanya dan simpan hanya ulasan berbintang rendah.
            self.db.log_event(self.run_id, "warn", "star_filter_missing",
                              f"{target.key}: chip filter bintang tidak ketemu; membaca daftar tanpa filter", self.clock())
            for page in range(self.pages_per_star * len(self.stars)):
                obs = self.observe(target, f"all_p{page}")
                items = [r for r in parse_reviews(obs.root, ui) if r.rating and r.rating <= max(self.stars)]
                for r in items:
                    if r.text in seen_texts:
                        continue
                    seen_texts.add(r.text)
                    if insert_review(self.db, self.run_id, self.plugin.name, target.key, title, target.category,
                                     self.clock(), r.rating, r.variant, r.date, r.text, obs.shot, r.bounds.as_str()):
                        saved += 1
                self.db.commit()
                if is_review_end(obs.root, ui):
                    break
                self.scroll()
        mark_target(self.db, self.job, self.plugin.name, target.key, self.clock(), "ok",
                    {"title": title, "new_reviews": saved, "star_filter": filters_ok})
        return StoreResult(target, cards=saved, pages=self.pages)

    def after_run(self, result: RunResult) -> None:
        classify_pending(self.db, self.classifier, self.run_id)


def classify_pending(db, classifier, run_id: Optional[int] = None) -> int:
    """Isi kolom categories untuk ulasan yang belum diklasifikasi. Kembalikan jumlahnya."""
    sql = "SELECT id, text, variant FROM reviews WHERE categories IS NULL"
    params: list[Any] = []
    if run_id is not None:
        sql += " AND run_id = ?"
        params.append(run_id)
    rows = db.query(sql, params)
    if not rows:
        return 0
    cats = classifier.classify([{"text": r[1], "variant": r[2]} for r in rows])
    used = getattr(classifier, "name", "rules")
    fb = getattr(classifier, "used_fallback", 0)
    for (rid, _, _), c in zip(rows, cats):
        db.execute("UPDATE reviews SET categories=?, classifier=? WHERE id=?",
                   (json.dumps(c), used if not fb else f"{used}+rules", rid))
    db.commit()
    return len(rows)


def reclassify_all(db, classifier) -> int:
    db.execute("UPDATE reviews SET categories=NULL")
    db.commit()
    return classify_pending(db, classifier)


# ====================================================================== analisis
@dataclass
class ProductComplaints:
    marketplace: str
    target_key: str
    title: str
    category: str
    total: int
    by_star: dict[int, int]
    counts: dict[str, int]
    top_variants: list[tuple[str, int]]
    examples: dict[str, list[str]] = field(default_factory=dict)
    last_seen: str = ""

    @property
    def top_issue(self) -> str:
        real = {k: v for k, v in self.counts.items() if k != OTHER}
        return max(real, key=real.get) if real else OTHER


def complaint_map(db, since: Optional[dt.datetime] = None, marketplace: Optional[str] = None,
                  examples_per_cat: int = 2) -> list[ProductComplaints]:
    sql = "SELECT * FROM reviews WHERE 1=1"
    params: list[Any] = []
    if since:
        sql += " AND captured_at >= ?"
        params.append(iso(since))
    if marketplace:
        sql += " AND marketplace = ?"
        params.append(marketplace)
    rows = rows_as_dicts(db, sql + " ORDER BY captured_at DESC", params)
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["marketplace"], r["target_key"])].append(r)
    rules = RuleClassifier()
    out: list[ProductComplaints] = []
    for (mp, key), rs in groups.items():
        counts: Counter = Counter()
        examples: dict[str, list[str]] = defaultdict(list)
        variants: Counter = Counter()
        stars: Counter = Counter()
        for r in rs:
            cats = json.loads(r["categories"]) if r["categories"] else rules.classify_text(r["text"] or "")
            for c in cats:
                counts[c] += 1
                if len(examples[c]) < examples_per_cat:
                    examples[c].append((r["text"] or "")[:160])
            if r["variant"]:
                variants[r["variant"]] += 1
            if r["rating"]:
                stars[int(r["rating"])] += 1
        out.append(ProductComplaints(mp, key, rs[0]["product_title"] or key, rs[0]["category"] or "", len(rs),
                                     dict(stars), dict(counts), variants.most_common(3), dict(examples),
                                     max(r["captured_at"] for r in rs)))
    out.sort(key=lambda p: -p.total)
    return out


def category_summary(products: list[ProductComplaints]) -> dict[str, dict[str, Any]]:
    """Gabungan per kategori produk: keluhan dominan = celah yang bisa dijawab produk/listing kita."""
    agg: dict[str, Counter] = defaultdict(Counter)
    totals: Counter = Counter()
    for p in products:
        cat = p.category or "(tanpa kategori)"
        agg[cat].update(p.counts)
        totals[cat] += p.total
    return {cat: {"total": totals[cat],
                  "issues": [(k, v, v / totals[cat]) for k, v in agg[cat].most_common() if totals[cat]]}
            for cat in agg}


def to_rows(products: list[ProductComplaints]) -> list[dict[str, Any]]:
    rows = []
    for p in products:
        row = {"marketplace": p.marketplace, "produk": p.title, "kategori": p.category, "ulasan_1_3": p.total,
               "keluhan_utama": category_label(p.top_issue),
               "varian_terbanyak": "; ".join(f"{v} ({n})" for v, n in p.top_variants)}
        for k in CATEGORY_KEYS:
            row[k] = p.counts.get(k, 0)
        rows.append(row)
    return rows
