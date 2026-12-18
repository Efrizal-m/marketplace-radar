"""Model 4 — Brand Protection & MAP Monitoring.

Per merek: cari 5–15 kata kunci merek, baca hasil teratas, tandai listing yang memakai nama merek dengan
harga di bawah MAP (minimum advertised price) atau ciri barang palsu (kata 'KW/replika/grade ori',
atau harga jauh di bawah MAP). Hanya listing mencurigakan yang dibuka halaman detailnya (dibatasi
`max_detail_per_keyword`) untuk mengambil nama toko, lokasi, dan screenshot bukti; lalu kembali.

Ini alat pemantauan internal. Tindak lanjut (laporan ke marketplace, teguran ke reseller) tetap
keputusan dan langkah manual pemilik merek.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Optional

from ..config import Config
from ..jobstore import insert_many, insert_search_result, mark_target, rows_as_dicts, target_last_done
from ..pages import parse_product_page, parse_store_name
from ..session import BaseSession, Observation, StoreResult, Target
from ..storage import iso
from ..uixml import all_labels
from .search import SearchHit, collect_search

DEFAULT_COUNTERFEIT_WORDS = [r"\bkw\b", r"\bkw\s?\d", r"\breplika\b", r"\bgrade ori", r"\bmirror\b", r"\bsuper copy",
                             r"\bpremium copy", r"\b1:1\b", r"\bnon ori", r"\bbukan ori", r"\boem\b", r"\bsimilar\b"]


@dataclass
class BrandSpec:
    name: str
    aliases: list[str]
    map_price: Optional[int]
    map_rules: list[tuple[str, int]]       # (substring judul, MAP) untuk varian/ukuran berbeda
    official_stores: list[str]
    tolerance_pct: float = 0.0

    def map_for(self, title: str) -> Optional[int]:
        t = title.lower()
        for sub, price in self.map_rules:
            if sub.lower() in t:
                return price
        return self.map_price

    def mentions(self, title: str) -> bool:
        t = f" {title.lower()} "
        return any(re.search(r"(^|\W)" + re.escape(a.lower()) + r"(\W|$)", t) for a in self.aliases)

    def is_official(self, store: Optional[str]) -> bool:
        s = (store or "").lower()
        return bool(s) and any(o.lower() in s for o in self.official_stores)


def brand_specs(cfg: Config) -> dict[str, BrandSpec]:
    out = {}
    for b in cfg.jobs.get("brand", {}).get("brands", []):
        out[b["name"]] = BrandSpec(
            name=b["name"], aliases=[a.lower() for a in b.get("aliases", [b["name"]])],
            map_price=b.get("map_price"),
            map_rules=[(r["match"], int(r["map_price"])) for r in b.get("map_rules", [])],
            official_stores=b.get("official_stores", []), tolerance_pct=float(b.get("tolerance_pct", 0)))
    return out


def brand_targets(cfg: Config, marketplace: str) -> list[Target]:
    out: list[Target] = []
    for b in cfg.jobs.get("brand", {}).get("brands", []):
        mps = [m.lower() for m in b.get("marketplaces", ["shopee", "tokopedia", "blibli"])]
        if marketplace not in mps:
            continue
        for kw in b.get("keywords", [b["name"]]):
            key = re.sub(r"[^a-z0-9]+", "-", f"{b['name']} {kw}".lower()).strip("-")[:60]
            out.append(Target(marketplace, key, "", kw, "", {"keyword": kw, "brand": b["name"]}))
    return out


def counterfeit_patterns(words: list[str]) -> list[str]:
    """Kata di config ("kw", "grade ori") dicocokkan sebagai kata utuh: "kw" tidak boleh menandai "Kwalitas".
    Entri yang sudah berupa regex (mengandung "\\") dipakai apa adanya."""
    return [w if "\\" in w else r"\b" + re.escape(w) + r"\b" for w in words]


def _word_label(pattern: str) -> str:
    """Kata/regex pemicu dalam bentuk yang terbaca di laporan: "\\bkw\\s?\\d" -> "kw<angka>"."""
    return re.sub(r"\\(.)", r"\1", re.sub(r"\\b|\\s\?", "", pattern).replace("\\d", "<angka>"))


@dataclass
class Verdict:
    kind: str                 # under_map | counterfeit_suspect | official_under_map | ok
    map_price: Optional[int]
    gap_pct: Optional[float]
    reason: str


def judge(spec: BrandSpec, title: str, price: Optional[int], counterfeit_words: list[str],
          counterfeit_ratio: float) -> Verdict:
    mp = spec.map_for(title)
    gap = None
    reasons = []
    if mp and price:
        gap = round(100 * (price - mp) / mp, 1)
    fake_words = [w for w in counterfeit_words if re.search(w, title, re.I)]
    if fake_words:
        reasons.append("judul memuat " + ", ".join(_word_label(w) for w in fake_words[:3]))
    if mp and price and price < mp * counterfeit_ratio:
        reasons.append(f"harga {abs(gap):.0f}% di bawah MAP (wajar dicurigai palsu)")
    if reasons:
        return Verdict("counterfeit_suspect", mp, gap, "; ".join(reasons))
    if mp and price and price < mp * (1 - spec.tolerance_pct / 100):
        return Verdict("under_map", mp, gap, f"harga {abs(gap):.1f}% di bawah MAP")
    return Verdict("ok", mp, gap, "")


class BrandSession(BaseSession):
    job = "brand"
    target_noun = "kata kunci merek"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.specs = brand_specs(self.cfg)
        self.top_n = int(self.job_opt("top_n", 40))
        self.max_pages = int(self.job_opt("max_pages", 6))
        self.max_detail = int(self.job_opt("max_detail_per_keyword", 5))
        self.cf_words = counterfeit_patterns(self.job_opt("counterfeit_words", DEFAULT_COUNTERFEIT_WORDS))
        self.cf_ratio = float(self.job_opt("counterfeit_price_ratio", 0.6))
        self.detail_scrolls = int(self.job_opt("detail_scrolls", 3))

    def content_count(self, root, cards) -> int:
        return len(cards) + sum(1 for n in root.texts() if len(n.label) >= 25)

    def order_targets(self, targets: list[Target]) -> list[Target]:
        done = target_last_done(self.db, self.job, self.plugin.name)
        return sorted(targets, key=lambda t: done.get(t.key, ""))

    def _card_in_place(self, root, h: SearchHit) -> bool:
        """Kartu hasil pencarian `h` masih tampil di posisi yang sama (daftar belum berpindah)."""
        return root is not None and any(c.key == h.card.key and abs(c.bounds.top - h.card.bounds.top) <= 12
                                        for c in self.extractor.extract(root))

    def _open_detail(self, target: Target, h: SearchHit) -> dict[str, Any]:
        """Ketuk kartu -> harga & judul dari layar pertama -> gulir (maks. `detail_scrolls`) sampai nama toko
        terbaca -> kembali SEKALI ke daftar hasil. Kartu bukan tombol, jadi aman diketuk.

        HP asli (Des 2026): bagian toko ±1 layar di bawah judul (Shopee, Tokopedia); di Tokopedia bagian itu tanpa
        teks sehingga dibaca dengan OCR. Setelah kembali, daftar hasil tetap di posisi yang sama. Harga/lokasi
        tidak diambil dari layar yang sudah digulir (isinya kartu rekomendasi produk lain)."""
        b = h.card.bounds
        if b.height < 120:
            return {}
        ui = self.plugin.full_ui
        x, y = self.pacer.jitter_point(b)
        self.device.tap(x, y)
        self.pacer.wait()
        screen = self.wait_ready(lambda r, cards: not self._card_in_place(r, h) and len(all_labels(r)) >= 8)
        if screen is not None and self._card_in_place(screen.root, h):
            return {}       # halaman produk tidak terbuka: JANGAN tekan kembali (bisa keluar dari halaman pencarian)
        obs = self.observe(target, f"detail_{h.position}", screenshot=True, screen=screen)
        info = parse_product_page(obs.root, ui)
        store, shot = info.store_name, obs.shot
        tries = 0
        while not store and tries < self.detail_scrolls:
            tries += 1
            self.scroll_search()
            more = self.observe(target, f"detail_{h.position}_s{tries}", screenshot=True,
                                screen=self._read_screen(force_ocr=True))
            store = parse_store_name(more.root, ui)
            if store:
                shot = more.shot
        self.back()
        return {"store": store, "location": info.location, "shot": shot, "price": info.price}

    def process(self, target: Target) -> StoreResult:
        spec = self.specs[target.extra["brand"]]
        kw = target.extra["keyword"]
        findings: list[dict[str, Any]] = []
        details = 0
        now = self.clock()

        def on_page(obs: Observation, new: list[SearchHit]) -> None:
            nonlocal details
            opened = False
            for h in new:
                if not spec.mentions(h.card.title):
                    continue
                v = judge(spec, h.card.title, h.card.price, self.cf_words, self.cf_ratio)
                row = {"run_id": self.run_id, "marketplace": self.plugin.name, "brand": spec.name, "keyword": kw,
                       "captured_at": iso(now), "kind": v.kind, "title": h.card.title, "product_key": h.card.key,
                       "price": h.card.price, "map_price": v.map_price, "gap_pct": v.gap_pct,
                       "shop_name": h.card.shop,          # Blibli: nama toko tertulis di kartu hasil pencarian
                       "location": h.card.location, "reason": v.reason, "evidence_search": h.shot,
                       "evidence_detail": None, "bounds": h.card.bounds.as_str()}
                if v.kind != "ok" and not row["shop_name"] and details < self.max_detail:
                    # setelah membuka detail lain di layar ini: pastikan daftar belum berpindah sebelum mengetuk
                    if not opened or self._card_in_place(self._read_screen().root, h):
                        details += 1
                        opened = True
                        d = self._open_detail(target, h)
                        row["shop_name"] = d.get("store")
                        row["location"] = d.get("location") or row["location"]
                        row["evidence_detail"] = d.get("shot")
                if v.kind != "ok" and spec.is_official(row["shop_name"]):
                    row["kind"] = "official_under_map" if v.kind == "under_map" else "official_check"
                findings.append(row)

        hits = collect_search(self, target, kw, self.top_n, self.max_pages, on_page=on_page)
        for h in hits:
            insert_search_result(self.db, self.run_id, self.job, self.plugin.name, kw, now, h.position,
                                 h.organic_position, h.card, spec.name if spec.mentions(h.card.title) else None,
                                 None, h.shot)
        insert_many(self.db, "brand_findings", findings)
        self.db.commit()
        viol = sum(1 for f in findings if f["kind"] in ("under_map", "counterfeit_suspect"))
        mark_target(self.db, self.job, self.plugin.name, target.key, now, "ok",
                    {"brand": spec.name, "listings": len(findings), "violations": viol})
        return StoreResult(target, cards=len(findings), pages=self.pages)

    def after_run(self, result) -> None:
        rows = self.db.query("SELECT brand, kind, COUNT(*) FROM brand_findings WHERE run_id=? AND kind IN "
                             "('under_map','counterfeit_suspect') GROUP BY brand, kind", (self.run_id,))
        if rows:
            parts = [f"{b}: {n} {'di bawah MAP' if k == 'under_map' else 'diduga palsu'}" for b, k, n in rows]
            msg = f"[radar/brand] {self.plugin.name}: " + "; ".join(parts) + ". Bukti ada di laporan brand."
            result.alerts.append(msg)
            self.notifier.send(msg)


# ====================================================================== analisis
def violations(db, since: dt.datetime, marketplace: Optional[str] = None,
               kinds=("under_map", "counterfeit_suspect", "official_under_map")) -> list[dict[str, Any]]:
    sql = (f"SELECT * FROM brand_findings WHERE captured_at >= ? AND kind IN ({', '.join('?' for _ in kinds)})")
    params: list[Any] = [iso(since), *kinds]
    if marketplace:
        sql += " AND marketplace=?"
        params.append(marketplace)
    rows = rows_as_dicts(db, sql + " ORDER BY captured_at DESC", params)
    # Satu baris per (marketplace, produk, toko): ambil yang terbaru, hitung berapa kali terlihat.
    latest: dict[tuple, dict] = {}
    for r in rows:
        k = (r["marketplace"], r["brand"], r["product_key"], r["shop_name"] or "")
        if k in latest:
            latest[k]["seen"] += 1
        else:
            latest[k] = dict(r, seen=1)
    return sorted(latest.values(), key=lambda r: (r["kind"] != "counterfeit_suspect", r["gap_pct"] or 0))


def seller_census(db, since: dt.datetime) -> dict[str, list[dict[str, Any]]]:
    """Per merek: toko yang terlihat menjual (dari halaman detail), harga terendah, jumlah pelanggaran."""
    rows = rows_as_dicts(db, "SELECT * FROM brand_findings WHERE captured_at >= ? AND shop_name IS NOT NULL", [iso(since)])
    agg: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in rows:
        s = agg[r["brand"]].setdefault(r["shop_name"], {"shop": r["shop_name"], "marketplace": r["marketplace"],
                                                         "location": r["location"], "min_price": r["price"],
                                                         "violations": 0, "listings": set()})
        s["listings"].add(r["product_key"])
        if r["price"] and (s["min_price"] is None or r["price"] < s["min_price"]):
            s["min_price"] = r["price"]
        if r["kind"] in ("under_map", "counterfeit_suspect"):
            s["violations"] += 1
    return {b: sorted(({**v, "listings": len(v["listings"])} for v in shops.values()),
                      key=lambda v: -v["violations"]) for b, shops in agg.items()}
