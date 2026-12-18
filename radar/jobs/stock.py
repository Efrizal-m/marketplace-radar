"""Model 5 — Stockout Alert.

Cek harian 5–15 SKU andalan pesaing: ketersediaan tiap varian, dengan menyentuh chip/foto varian satu per satu
(`per_variant = true`) lalu membaca status di halaman produk atau panel varian. Tombol Beli/Keranjang dan
panelnya tidak pernah disentuh. Bila sebuah varian berubah dari tersedia menjadi habis, kirim peringatan:
saat itu kesempatan menaikkan iklan pada kata kunci yang sama.

Aplikasi asli (Des 2026) jarang menampilkan angka stok: Tokopedia "Stok tersedia" (angka hanya saat menipis),
Shopee & Blibli tidak sama sekali. Yang andal adalah status habis/tersedia per varian.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Optional

from ..jobstore import insert_many, mark_target, rows_as_dicts
from ..pages import StockReading, VariantChip, parse_product_page, parse_stock, parse_variants, selected_variant
from ..session import BaseSession, RunResult, StoreResult, Target
from ..storage import iso
from ..uixml import all_labels

NO_VARIANT = "(tanpa varian)"


def _same(a: str, b: str) -> bool:
    """Nama varian sama: abaikan huruf besar/kecil, spasi ganda, dan spasi di ujung ("Navy " = "Navy")."""
    norm = lambda x: " ".join((x or "").lower().split())  # noqa: E731
    return bool(norm(a)) and norm(a) == norm(b)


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

    def _open_variants(self, target: Target, obs):
        """Buka panel varian bila aplikasinya menaruh varian di balik satu baris (Tokopedia "6 Warna ›").
        `obs` = bacaan halaman produk (langkah pertama memakainya, tidak membaca ulang)."""
        for i, step in enumerate(self.plugin.ui_steps("variant_open")):
            if i:
                obs = self.observe(target, f"variant_open{i}", screenshot=False)
            found = self.tap_step(obs.root, step)
            tries = 0
            while not found and tries < step.scrolls:
                tries += 1
                self.scroll_search()
                obs = self.observe(target, f"variant_open{i}s{tries}", screenshot=False)
                found = self.tap_step(obs.root, step)
        return obs

    def _previous_variants(self, target: Target) -> list[str]:
        """Nama varian run sebelumnya, urut seperti chip di layar (cadangan nama chip foto yang tidak bisa dipilih)."""
        mp = self.plugin.name
        return [r[0] for r in self.db.query(
            "SELECT variant FROM stock_snapshots WHERE marketplace=? AND target_key=? AND captured_at=("
            "SELECT MAX(captured_at) FROM stock_snapshots WHERE marketplace=? AND target_key=?) ORDER BY id",
            (mp, target.key, mp, target.key))]

    @staticmethod
    def _refind(chips: list[VariantChip], chip: VariantChip, index: int) -> VariantChip:
        """Chip yang sama di bacaan layar terbaru: lewat namanya, atau urutannya bila chip berupa foto."""
        if chip.label:
            return next((c for c in chips if c.group == chip.group and _same(c.label, chip.label)), chip)
        photos = [c for c in chips if c.group == chip.group and not c.label]
        return photos[index] if index < len(photos) else chip

    def process(self, target: Target) -> StoreResult:
        self.plugin.validate_url(target.url)
        ui = self.plugin.full_ui
        self.open(target.url)
        steps = self.plugin.ui_steps("variant_open")

        def has_variants(r, cards=None) -> bool:
            return bool(parse_variants(r, ui)) or any(self.find_step(r, st) is not None for st in steps)

        # halaman produk termuat (HP murah: beberapa detik): tunggu bagian varian dulu (bisa tampil belakangan
        # dari teks lain), baru terima halaman tanpa varian bila teksnya sudah cukup banyak
        screen = self.wait_ready(has_variants, timeout_s=min(12.0, self.cfg.pacing.load_timeout_s))
        if screen is None or screen.root is None or not has_variants(screen.root):
            screen = self.wait_ready(lambda r, cards: len(all_labels(r)) >= 10) or screen
        obs = self.observe(target, "product", screen=screen)
        info = parse_product_page(obs.root, ui)
        # judul bersih dari sisa lencana (Shopee: "0Tas Selempang ..." -> "Tas Selempang ...")
        title = self.extractor.clean_title(info.title or "") or target.name
        if steps:
            self._open_variants(target, obs)
            screen = self.wait_ready(lambda r, cards: bool(parse_variants(r, ui)), timeout_s=10)
            obs = self.observe(target, "variants", screen=screen)
        chips = parse_variants(obs.root, ui)
        if not chips and not steps:
            # judul varian di bawah layar pertama (judul produk panjang, banner promo): gulir sekali mencarinya
            self.scroll_search()
            again = self.observe(target, "variants_s1")
            if parse_variants(again.root, ui):
                obs, chips = again, parse_variants(again.root, ui)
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
            multi = len({c.group for c in chips}) > 1
            prev = self._previous_variants(target)
            prev = prev if len(prev) == len(chips) else []
            # Varian yang sudah terpilih saat halaman dibuka (Blibli bisa memilih chip terakhir): dibaca dari layar awal,
            # tidak diketuk (mengetuk lagi bisa membatalkan pilihannya, dan menghemat satu halaman).
            start: dict[int, tuple[StockReading, Optional[int], Optional[str]]] = {}
            for g in {c.group for c in chips}:
                cur = selected_variant(obs.root, ui, g)
                pre = next((c for c in chips if c.group == g and c.label and cur and _same(cur, c.label)), None)
                if pre is not None:
                    start[id(pre)] = (parse_stock(obs.root, ui), parse_product_page(obs.root, ui).price, obs.shot)
            taps = 0
            for i, chip in enumerate(chips):
                photos = [c for c in chips if c.group == chip.group and not c.label]
                index = next((k for k, c in enumerate(photos) if c is chip), 0)
                fallback = prev[i] if prev else f"#{i + 1}"
                current = selected_variant(obs.root, ui, chip.group)
                if id(chip) in start:
                    picked, name, (r, price0, shot0) = True, chip.label, start[id(chip)]
                elif chip.label and current and _same(current, chip.label):
                    picked, name, r = True, chip.label, parse_stock(obs.root, ui)
                elif self.per_variant and taps < self.max_taps:
                    fresh = self._refind(parse_variants(obs.root, ui), chip, index)
                    self.tap_node(fresh.node, fresh.label or f"varian {i + 1}")
                    taps += 1
                    obs = self.observe(target, f"variant_{taps}", screenshot=taps == 1)
                    after = selected_variant(obs.root, ui, chip.group)
                    # terpilih = judul grup kini menyebut chip ini (chip foto: judulnya berubah)
                    picked = bool(after) and (_same(after, chip.label) if chip.label else not _same(after, current or ""))
                    name = chip.label or (after if picked else "")
                    r = parse_stock(obs.root, ui) if picked else StockReading()
                else:
                    picked, name, r = False, chip.label, StockReading()
                if not chip.available:
                    avail: Optional[bool] = False
                    r = StockReading(0, r.text or "chip nonaktif / Habis", False)
                elif r.available is not None:
                    avail = r.available
                else:
                    avail = True if (picked or chip.label) else None
                label = (f"{chip.group}: {name}" if multi else name) if name else fallback
                if id(chip) in start:
                    row(label, avail, r, price0, shot0)
                    continue
                price = parse_product_page(obs.root, ui).price if picked else None
                row(label, avail, r, price, obs.shot)
        # Tokopedia menempelkan varian terpilih di ujung judul ("... | TCB - Hitam"): buang agar judul tetap sama
        names = {r["variant"].split(": ")[-1] for r in rows}
        base = next((title[: -len(f" - {n}")] for n in names if n and title.endswith(f" - {n}")), title)
        for r in rows:
            r["product_title"] = base
        insert_many(self.db, "stock_snapshots", rows)
        self.db.commit()
        self.processed.append(target)
        mark_target(self.db, self.job, self.plugin.name, target.key, now, "ok",
                    {"title": base, "variants": len(rows), "out": sum(1 for r in rows if r["available"] == 0)})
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
