"""Model 6 — Promo & Visual Offer Analytics.

Dijalankan pada momen ramai (tanggal gajian 25–3, tanggal kembar 11.11/12.12, jam prime time 19–22):
  - halaman depan toko pesaing: voucher toko (nilai, minimal belanja, maks), flash sale + hitung mundur,
    paket/bundling, dan kartu produk terlaris (dengan screenshot);
  - opsional: N kartu teratas hasil pencarian kata kunci.
Analisis: pola yang lebih sering muncul di kartu "pemenang" (angka terjual kuartil teratas) dibanding
sisanya (lift): diskon besar, harga coret, badge Mall/Star, gratis ongkir, bundling di judul, bonus, warna
dominan thumbnail; serta jadwal flash sale dan kedalaman voucher per momen.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..cards import ProductCard
from ..jobstore import insert_many, mark_target, rows_as_dicts, target_last_done
from ..pages import parse_offers
from ..session import BaseSession, StoreResult, Target
from ..storage import iso, parse_iso
from .search import collect_search


def moment_of(local: dt.datetime, payday_days=(25, 26, 27, 28, 29, 30, 31, 1, 2, 3), prime=(19, 22)) -> str:
    tags = []
    if local.day == local.month:
        tags.append("tanggal_kembar")
    if local.day in payday_days:
        tags.append("gajian")
    if prime[0] <= local.hour <= prime[1]:
        tags.append("prime_time")
    return "+".join(tags) or "biasa"


_DISC = re.compile(r"^-?\s?(\d{1,2})\s?%(\s*off)?$", re.I)


def discount_of(card: ProductCard) -> Optional[float]:
    """Persen diskon: dari harga coret, atau dari label "-51%" bila harga coret tidak ditampilkan (Shopee)."""
    if card.original_price and card.price and card.original_price > card.price:
        return round(100 * (1 - card.price / card.original_price), 1)
    for t in card.raw_texts:
        m = _DISC.match(t.strip())
        if m:
            return float(m.group(1))
    return None


def card_tags(card: ProductCard, ui: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    pct = discount_of(card)
    if pct:
        if card.original_price:
            tags.append("harga_coret")
        tags.append("diskon_50+" if pct >= 50 else "diskon_30-49" if pct >= 30 else "diskon_10-29" if pct >= 10 else "diskon_<10")
    texts = " | ".join(card.raw_texts).lower()
    badges = {b.lower() for b in card.badges}
    if badges & {"mall", "shopee mall", "official store", "star", "star+", "power merchant", "power merchant pro",
                 "blibli verified", "dilayani tokopedia"}:
        tags.append("badge_toko")
    if re.search(r"gratis ongkir|bebas ongkir|free ongkir", texts):
        tags.append("gratis_ongkir")
    if re.search(r"\bcod\b", texts):
        tags.append("cod")
    if re.search(ui["flash_sale"], texts):
        tags.append("flash_sale")
    if re.search(r"terlaris|best seller|\bhot\b", texts):
        tags.append("label_terlaris")
    title = card.title.lower()
    if re.search(ui["bundle"], title):
        tags.append("bundling_di_judul")
    if re.search(ui["gift"], title):
        tags.append("bonus_di_judul")
    if re.search(r"\b(promo|murah|termurah|diskon|sale|hemat)\b", title):
        tags.append("kata_promo_di_judul")
    if re.search(r"[A-Z]{4,}", card.title):
        tags.append("judul_huruf_kapital")
    if card.is_ad:
        tags.append("iklan")
    return tags


def dominant_color(screenshot: Optional[str], bounds: str) -> Optional[str]:
    """Warna dominan area gambar kartu (setengah atas kartu) sebagai proxy 'visual hook'. Butuh Pillow."""
    if not screenshot:
        return None
    try:
        from PIL import Image
        from ..uixml import Bounds
        b = Bounds.parse(bounds)
        with Image.open(screenshot) as im:
            crop = im.convert("RGB").crop((b.left, b.top, b.right, b.top + max(1, b.height // 2))).resize((24, 24))
            r, g, bl = [int(statistics.mean(ch)) for ch in zip(*crop.getdata())]
    except Exception:
        return None
    mx, mn = max(r, g, bl), min(r, g, bl)
    if mx - mn < 25:
        return "putih/terang" if mx > 200 else "hitam/gelap" if mx < 60 else "abu/netral"
    if r == mx:
        return "merah/oranye" if g < 160 else "kuning"
    return "hijau" if g == mx else "biru/ungu"


class PromoSession(BaseSession):
    job = "promo"
    target_noun = "toko/kata kunci"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.pages_per_store = int(self.job_opt("pages_per_store", 3))
        self.top_n = int(self.job_opt("top_n", 12))
        self.max_search_pages = int(self.job_opt("max_search_pages", 3))
        self.tz = ZoneInfo(self.cfg.limits.timezone)

    def order_targets(self, targets: list[Target]) -> list[Target]:
        done = target_last_done(self.db, self.job, self.plugin.name)
        return sorted(targets, key=lambda t: done.get(t.key, ""))

    def moment(self) -> str:
        days = tuple(self.job_opt("payday_days", [25, 26, 27, 28, 29, 30, 31, 1, 2, 3]))
        prime = tuple(self.job_opt("prime_hours", [19, 22]))
        return moment_of(self.clock().astimezone(self.tz), days, prime)

    def _card_rows(self, target: Target, cards: list[tuple[int, ProductCard, Optional[str]]], now: dt.datetime,
                   moment: str) -> list[dict[str, Any]]:
        ui = self.plugin.full_ui
        rows = []
        for rank, c, shot in cards:
            disc = discount_of(c)
            rows.append({"run_id": self.run_id, "marketplace": self.plugin.name, "target_key": target.key,
                         "captured_at": iso(now), "moment": moment, "rank": rank, "title": c.title, "price": c.price,
                         "original_price": c.original_price, "discount_pct": disc,
                         "sold": c.sold.value if c.sold else None, "sold_text": c.sold.raw if c.sold else None,
                         "rating": c.rating, "badges": json.dumps(c.badges, ensure_ascii=False),
                         "tags": json.dumps(card_tags(c, ui)), "screenshot": shot, "bounds": c.bounds.as_str(),
                         "dominant_color": dominant_color(shot, c.bounds.as_str())})
        return rows

    def process(self, target: Target) -> StoreResult:
        now = self.clock()
        moment = self.moment()
        ui = self.plugin.full_ui
        offers = []
        cards: list[tuple[int, ProductCard, Optional[str]]] = []
        if target.url:
            self.plugin.validate_url(target.url)
            self.open(target.url)
            seen: set[str] = set()
            for page in range(self.pages_per_store):
                # layar pertama: tunggu halaman toko termuat (ada kartu produk atau penawaran)
                screen = self.wait_ready(lambda r, cards: bool(cards) or bool(parse_offers(r, ui))) \
                    if page == 0 else None
                obs = self.observe(target, f"store_p{page}", expect_cards=True, screenshot=True, screen=screen)
                offers += parse_offers(obs.root, ui, exclude=[c.bounds for c in obs.cards])
                new = 0
                for c in obs.cards:
                    if c.key and c.key not in seen:
                        seen.add(c.key)
                        cards.append((len(cards) + 1, c, obs.shot))
                        new += 1
                if page and not new:
                    break
                if page < self.pages_per_store - 1:
                    self.scroll()
        else:
            kw = target.extra.get("keyword") or target.name
            hits = collect_search(self, target, kw, self.top_n, self.max_search_pages)
            cards = [(h.position, h.card, h.shot) for h in hits]
        uniq = {(o.kind, o.text.lower()): o for o in offers}
        offer_rows = [{"run_id": self.run_id, "marketplace": self.plugin.name, "target_key": target.key,
                       "captured_at": iso(now), "moment": moment, "kind": o.kind, "text": o.text,
                       "value_pct": o.value_pct, "value_amount": o.value_amount, "min_spend": o.min_spend,
                       "max_discount": o.max_discount, "ends_in_s": o.ends_in_s, "starts_at": o.starts_at}
                      for o in uniq.values()]
        insert_many(self.db, "promo_offers", offer_rows)
        insert_many(self.db, "promo_cards", self._card_rows(target, cards, now, moment))
        self.db.commit()
        mark_target(self.db, self.job, self.plugin.name, target.key, now, "ok",
                    {"offers": len(offer_rows), "cards": len(cards), "moment": moment})
        return StoreResult(target, cards=len(cards) + len(offer_rows), pages=self.pages)


# ====================================================================== analisis
@dataclass
class TagLift:
    tag: str
    winners_share: float
    others_share: float
    lift: Optional[float]
    n_winners: int


def pattern_lift(db, since: dt.datetime, marketplace: Optional[str] = None, top_quantile: float = 0.25) -> list[TagLift]:
    """Bandingkan frekuensi tiap pola di kartu pemenang (terjual kuartil teratas) vs kartu lain."""
    sql = "SELECT tags, sold, dominant_color FROM promo_cards WHERE captured_at >= ? AND sold IS NOT NULL"
    params: list[Any] = [iso(since)]
    if marketplace:
        sql += " AND marketplace=?"
        params.append(marketplace)
    rows = db.query(sql, params)
    if len(rows) < 4:
        return []
    solds = sorted(r[1] for r in rows)
    cut = solds[min(len(solds) - 1, int(len(solds) * (1 - top_quantile)))]
    win = [r for r in rows if r[1] >= cut]
    rest = [r for r in rows if r[1] < cut] or rows
    def tagset(r):
        t = set(json.loads(r[0] or "[]"))
        if r[2]:
            t.add("warna_" + r[2])
        return t
    wc, rc = Counter(), Counter()
    for r in win:
        wc.update(tagset(r))
    for r in rest:
        rc.update(tagset(r))
    out = []
    for tag in set(wc) | set(rc):
        ws, os_ = wc[tag] / len(win), rc[tag] / len(rest)
        out.append(TagLift(tag, round(ws, 2), round(os_, 2), round(ws / os_, 2) if os_ else None, len(win)))
    out.sort(key=lambda t: (-(t.lift if t.lift is not None else 99), -t.winners_share))
    return out


def offers_table(db, since: dt.datetime, tz: str = "Asia/Jakarta") -> list[dict[str, Any]]:
    z = ZoneInfo(tz)
    rows = rows_as_dicts(db, "SELECT * FROM promo_offers WHERE captured_at >= ? ORDER BY captured_at DESC", [iso(since)])
    for r in rows:
        at = parse_iso(r["captured_at"]).astimezone(z)
        r["seen_local"] = at.strftime("%d %b %H:%M")
        r["ends_local"] = (at + dt.timedelta(seconds=r["ends_in_s"])).strftime("%d %b %H:%M") if r["ends_in_s"] else None
    return rows


def flash_schedule(db, since: dt.datetime, tz: str = "Asia/Jakarta") -> dict[str, list[str]]:
    """Perkiraan jam berakhir / mulai flash sale per toko (jam lokal) dari hitung mundur yang terbaca."""
    out: dict[str, set[str]] = defaultdict(set)
    for r in offers_table(db, since, tz):
        if r["kind"] != "flash_sale":
            continue
        k = f"{r['marketplace']}/{r['target_key']}"
        if r["ends_local"]:
            out[k].add("berakhir " + r["ends_local"][-5:])
        if r["starts_at"]:
            out[k].add("mulai " + r["starts_at"])
    return {k: sorted(v) for k, v in out.items()}


def moment_summary(db, since: dt.datetime) -> list[dict[str, Any]]:
    """Kedalaman promo per momen: rata-rata diskon kartu & jumlah/nilai voucher."""
    cards = db.query("SELECT moment, discount_pct FROM promo_cards WHERE captured_at >= ?", (iso(since),))
    offers = db.query("SELECT moment, kind, value_pct, value_amount FROM promo_offers WHERE captured_at >= ?", (iso(since),))
    agg: dict[str, dict[str, Any]] = defaultdict(lambda: {"discounts": [], "vouchers": 0, "voucher_pct": [],
                                                          "flash": 0, "bundle": 0})
    for m, d in cards:
        if d is not None:
            agg[m]["discounts"].append(d)
    for m, kind, pct, amt in offers:
        if kind in ("voucher", "free_shipping"):
            agg[m]["vouchers"] += 1
            if pct:
                agg[m]["voucher_pct"].append(pct)
        elif kind == "flash_sale":
            agg[m]["flash"] += 1
        elif kind == "bundle":
            agg[m]["bundle"] += 1
    return [{"moment": m, "avg_discount": round(statistics.mean(v["discounts"]), 1) if v["discounts"] else None,
             "vouchers": v["vouchers"], "avg_voucher_pct": round(statistics.mean(v["voucher_pct"]), 1) if v["voucher_pct"] else None,
             "flash_sales": v["flash"], "bundles": v["bundle"]} for m, v in sorted(agg.items())]
