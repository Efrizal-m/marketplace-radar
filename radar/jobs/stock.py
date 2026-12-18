"""Model 5 — Stockout Alert.

Cek harian 5–15 SKU andalan pesaing: ketersediaan tiap varian (chip varian yang nonaktif/bertulisan Habis)
dan, bila `per_variant = true`, sisa stok per varian dengan menyentuh chip varian satu per satu (hanya
chip; tombol Beli/Keranjang tidak pernah disentuh). Bila sebuah varian berubah dari tersedia menjadi
habis, kirim peringatan: saat itu kesempatan menaikkan iklan pada kata kunci yang sama.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Optional

from ..jobstore import insert_many, mark_target, rows_as_dicts
from ..pages import StockReading, parse_product_page, parse_stock, parse_variants
from ..session import BaseSession, RunResult, StoreResult, Target
from ..storage import iso

NO_VARIANT = "(tanpa varian)"


class StockSession(BaseSession):
    job = "stock"
    target_noun = "SKU"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.per_variant = bool(self.job_opt("per_variant", True))
        self.max_taps = int(self.job_opt("max_variant_taps", 8))
        self.low_stock = int(self.job_opt("low_stock", 10))
        self.processed: list[Target] = []

    def content_count(self, root, cards) -> int:
        return len(cards) + sum(1 for n in root.texts() if len(n.label) >= 25)

    def _open_variants(self, target: Target):
        """Buka panel varian bila aplikasi menyembunyikannya di balik baris 'Pilih Variasi'."""
        obs = None
        for i, step in enumerate(self.plugin.ui_steps("variant_open")):
            obs = self.observe(target, f"variant_open{i}", screenshot=False)
            found = self.tap_step(obs.root, step)
            tries = 0
            while not found and tries < step.scrolls:
                tries += 1
                self.scroll_search()
                obs = self.observe(target, f"variant_open{i}s{tries}", screenshot=False)
                found = self.tap_step(obs.root, step)
        return obs

    def process(self, target: Target) -> StoreResult:
        self.plugin.validate_url(target.url)
        ui = self.plugin.full_ui
        self.open(target.url)
        obs = self.observe(target, "product")
        info = parse_product_page(obs.root, ui)
        # judul bersih dari sisa lencana (Shopee: "0Tas Selempang ..." -> "Tas Selempang ...")
        title = self.extractor.clean_title(info.title or "") or target.name
        self._open_variants(target)
        obs = self.observe(target, "variants")
        chips = parse_variants(obs.root, ui)
        now = self.clock()
        rows: list[dict[str, Any]] = []

        def row(variant: str, available: Optional[bool], r: StockReading, price=None, shot=None):
            rows.append({"run_id": self.run_id, "marketplace": self.plugin.name, "target_key": target.key,
                         "product_title": title, "captured_at": iso(now), "variant": variant,
                         "available": None if available is None else int(available), "stock": r.stock,
                         "stock_text": r.text, "price": price, "screenshot": shot})

        if not chips:
            r = parse_stock(obs.root, ui)
            row(NO_VARIANT, r.available if r.available is not None else True, r, info.price, obs.shot)
        else:
            taps = 0
            for chip in chips:
                name = f"{chip.group}: {chip.label}" if len({c.group for c in chips}) > 1 else chip.label
                if not chip.available:
                    row(name, False, StockReading(0, "chip nonaktif / Habis", False), None, obs.shot)
                    continue
                if not self.per_variant or taps >= self.max_taps:
                    row(name, True, StockReading(), None, obs.shot)
                    continue
                # Cari ulang chip di layar terbaru (posisi bisa bergeser setelah memilih varian lain).
                fresh = next((c for c in parse_variants(obs.root, ui) if c.label == chip.label), chip)
                self.tap_node(fresh.node, fresh.label)
                taps += 1
                obs = self.observe(target, f"variant_{taps}", screenshot=taps == 1)
                r = parse_stock(obs.root, ui)
                avail = r.available if r.available is not None else True
                row(name, avail, r, parse_product_page(obs.root, ui).price, obs.shot)
        insert_many(self.db, "stock_snapshots", rows)
        self.db.commit()
        self.processed.append(target)
        mark_target(self.db, self.job, self.plugin.name, target.key, now, "ok",
                    {"title": title, "variants": len(rows), "out": sum(1 for r in rows if r["available"] == 0)})
        return StoreResult(target, cards=len(rows), pages=self.pages)

    def after_run(self, result: RunResult) -> None:
        for t in self.processed:
            for a in detect_alerts(self.db, self.plugin.name, t.key, self.low_stock):
                kw = t.extra.get("keyword")
                msg = (f"[radar/stock] {self.plugin.name}: {a.message}"
                       + (f" Saran: pertimbangkan menaikkan iklan untuk kata kunci '{kw}'." if kw and a.kind in
                          ("habis", "semua_habis") else ""))
                self.db.execute("INSERT INTO stock_alerts (run_id, marketplace, target_key, variant, at, kind, message) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (self.run_id, self.plugin.name, t.key, a.variant, iso(self.clock()), a.kind, msg))
                result.alerts.append(msg)
                if a.kind in ("habis", "semua_habis", "menipis"):
                    self.notifier.send(msg)
        self.db.commit()


@dataclass
class StockAlert:
    kind: str           # habis | semua_habis | menipis | restock
    variant: Optional[str]
    message: str


def _last_two_runs(db, marketplace: str, key: str) -> tuple[list[dict], list[dict]]:
    times = [r[0] for r in db.query("SELECT DISTINCT captured_at FROM stock_snapshots WHERE marketplace=? AND "
                                    "target_key=? ORDER BY captured_at DESC LIMIT 2", (marketplace, key))]
    if not times:
        return [], []
    get = lambda t: rows_as_dicts(db, "SELECT * FROM stock_snapshots WHERE marketplace=? AND target_key=? AND "  # noqa: E731
                                      "captured_at=?", (marketplace, key, t))
    return get(times[0]), (get(times[1]) if len(times) > 1 else [])


def detect_alerts(db, marketplace: str, key: str, low_stock: int = 10) -> list[StockAlert]:
    now, prev = _last_two_runs(db, marketplace, key)
    if not now or not prev:
        return []
    title = now[0]["product_title"]
    p = {r["variant"]: r for r in prev}
    out: list[StockAlert] = []
    for r in now:
        before = p.get(r["variant"])
        if not before:
            continue
        was = before["available"] != 0
        is_ = r["available"] != 0
        if was and not is_:
            out.append(StockAlert("habis", r["variant"], f"'{title}' varian {r['variant']} HABIS."))
        elif not was and is_:
            out.append(StockAlert("restock", r["variant"], f"'{title}' varian {r['variant']} tersedia lagi."))
        elif is_ and r["stock"] is not None and r["stock"] <= low_stock and (before["stock"] is None or before["stock"] > low_stock):
            out.append(StockAlert("menipis", r["variant"], f"'{title}' varian {r['variant']} tinggal {r['stock']}."))
    if all(r["available"] == 0 for r in now) and any(r["available"] != 0 for r in prev):
        out.append(StockAlert("semua_habis", None, f"'{title}' HABIS di semua varian."))
    return out


def stock_board(db, marketplace: Optional[str] = None) -> list[dict[str, Any]]:
    """Status terbaru per SKU + varian, dengan perubahan stok vs cek sebelumnya (perkiraan laku/hari)."""
    keys = db.query("SELECT DISTINCT marketplace, target_key FROM stock_snapshots" +
                    (" WHERE marketplace=?" if marketplace else ""), (marketplace,) if marketplace else ())
    out = []
    for mp, key in keys:
        now, prev = _last_two_runs(db, mp, key)
        p = {r["variant"]: r for r in prev}
        for r in now:
            b = p.get(r["variant"])
            delta = per_day = None
            if b and b["stock"] is not None and r["stock"] is not None:
                delta = b["stock"] - r["stock"]
                hours = (dt.datetime.fromisoformat(r["captured_at"].replace("Z", "+00:00")) -
                         dt.datetime.fromisoformat(b["captured_at"].replace("Z", "+00:00"))).total_seconds() / 3600
                if hours > 0 and delta >= 0:
                    per_day = round(delta * 24 / hours, 1)
            out.append({**r, "prev_stock": b["stock"] if b else None, "prev_available": b["available"] if b else None,
                        "sold_est_per_day": per_day})
    out.sort(key=lambda r: (r["marketplace"], r["target_key"], r["available"] != 0, r["variant"]))
    return out
