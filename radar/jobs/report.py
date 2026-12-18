"""Laporan per model: tabel-tabel (Section) → HTML mandiri atau CSV."""
from __future__ import annotations

import csv
import datetime as dt
import html
import os
from dataclasses import dataclass, field
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..classify import CATEGORY_KEYS, category_label
from ..config import Config
from ..report import _CSS, card_thumbnail
from . import JOB_NAMES


@dataclass
class Section:
    title: str
    columns: list[tuple[str, str]]          # (kunci baris, judul kolom)
    rows: list[dict[str, Any]]
    note: str = ""
    csv_name: str = ""
    image_key: str = ""                     # kolom berisi (screenshot, bounds) → thumbnail di HTML
    extra_css: dict[str, str] = field(default_factory=dict)


def _rp(v) -> str:
    return "-" if v in (None, "") else "Rp" + f"{int(v):,}".replace(",", ".")


def _pct(v) -> str:
    return "-" if v is None else f"{100 * v:.0f}%"


# ====================================================================== bagian per model
def sections_reviews(db, cfg: Config, since: dt.datetime, mp: Optional[str]) -> list[Section]:
    from .reviews import category_summary, complaint_map
    prods = complaint_map(db, since, mp)
    rows = []
    for p in prods:
        tops = sorted(((k, v) for k, v in p.counts.items()), key=lambda x: -x[1])[:3]
        rows.append({"marketplace": p.marketplace, "produk": p.title, "kategori": p.category or "-",
                     "ulasan": p.total, "bintang": " ".join(f"{s}★:{n}" for s, n in sorted(p.by_star.items())),
                     "keluhan": "; ".join(f"{category_label(k)} {v}" for k, v in tops),
                     "varian": "; ".join(f"{v} ({n})" for v, n in p.top_variants) or "-",
                     "contoh": " | ".join(p.examples.get(p.top_issue, [])[:2])})
    cats = []
    for cat, info in category_summary(prods).items():
        for k, v, share in info["issues"][:5]:
            cats.append({"kategori": cat, "keluhan": category_label(k), "jumlah": v, "porsi": _pct(share),
                         "total": info["total"]})
    matrix = []
    for p in prods:
        r = {"produk": p.title[:50], "marketplace": p.marketplace}
        for k in CATEGORY_KEYS:
            r[k] = p.counts.get(k, 0) or ""
        matrix.append(r)
    return [
        Section("Peta keluhan per kategori produk", [("kategori", "Kategori"), ("keluhan", "Keluhan"),
                ("jumlah", "Jumlah"), ("porsi", "Porsi"), ("total", "Ulasan 1–3★")], cats,
                "Keluhan yang dominan di satu kategori = celah yang bisa dijawab produk atau listing Anda.",
                "reviews_kategori"),
        Section("Keluhan per produk pesaing", [("marketplace", "MP"), ("produk", "Produk"), ("kategori", "Kategori"),
                ("ulasan", "Ulasan"), ("bintang", "Bintang"), ("keluhan", "Keluhan teratas"),
                ("varian", "Varian dikeluhkan"), ("contoh", "Contoh kalimat")], rows,
                "Nama pengulas tidak disimpan. Contoh kalimat dipotong 160 karakter.", "reviews_produk"),
        Section("Matriks keluhan (jumlah ulasan)", [("produk", "Produk"), ("marketplace", "MP")] +
                [(k, category_label(k)) for k in CATEGORY_KEYS], matrix, "", "reviews_matriks"),
    ]


def sections_shelf(db, cfg: Config, since: dt.datetime, mp: Optional[str]) -> list[Section]:
    from .shelf import ad_hours, keyword_gaps, share_of_shelf
    jc = cfg.jobs.get("shelf", {})
    share = [{"marketplace": s.marketplace, "keyword": s.keyword, "brand": s.brand, "share": _pct(s.weighted_share),
              "slots": round(s.slots, 1), "ads": round(s.ad_slots, 1), "best": s.best_position or "-",
              "sessions": s.sessions} for s in share_of_shelf(db, since, mp)]
    ah = ad_hours(db, since, cfg.limits.timezone, mp)
    hours = [{"jam": f"{h:02d}:00", "iklan": round(m, 1), "sesi": n} for h, (m, n) in ah["hours"].items()]
    brands = sorted(ah["brands"].items(), key=lambda x: -sum(x[1].values()))
    bh = [{"brand": b, "total": sum(c.values()),
           "jam": ", ".join(f"{h:02d}:00×{n}" for h, n in sorted(c.items(), key=lambda x: -x[1])[:4])}
          for b, c in brands]
    gaps = [{"marketplace": g.marketplace, "keyword": g.keyword, "label": g.label, "skor": g.gap_score,
             "sold": int(g.median_sold), "rating": g.median_rating or "-", "low": _pct(g.low_rating_share),
             "ads": _pct(g.ad_share), "mine": g.my_slots}
            for g in keyword_gaps(db, since, mp, jc.get("my_brands", []))]
    return [
        Section("Celah kata kunci (permintaan tinggi × rating pemain rendah)",
                [("label", "Label"), ("skor", "Skor"), ("marketplace", "MP"), ("keyword", "Kata kunci"),
                 ("sold", "Median terjual top-10"), ("rating", "Median rating"), ("low", "Rating < 4,5"),
                 ("ads", "Porsi iklan"), ("mine", "Slot merek Anda")], gaps,
                "CELAH ≥ 25, PANTAU ≥ 10. Angka terjual adalah angka publik yang dibulatkan marketplace.", "shelf_celah"),
        Section("Share of shelf per kata kunci", [("marketplace", "MP"), ("keyword", "Kata kunci"), ("brand", "Merek"),
                ("share", "Share berbobot posisi"), ("slots", "Slot/sesi"), ("ads", "Iklan/sesi"),
                ("best", "Posisi terbaik"), ("sessions", "Sesi")], share,
                "Share berbobot: posisi 1 bernilai paling besar (1/log2(posisi+1)). Merek dikenali dari alias di config.",
                "shelf_share"),
        Section("Kepadatan iklan per jam (WIB)", [("jam", "Jam"), ("iklan", "Iklan rata-rata di top-N"),
                ("sesi", "Sesi")], hours, "", "shelf_jam_iklan"),
        Section("Merek yang paling sering beriklan", [("brand", "Merek"), ("total", "Slot iklan"),
                ("jam", "Jam terbanyak")], bh, "", "shelf_merek_iklan"),
    ]


def sections_brand(db, cfg: Config, since: dt.datetime, mp: Optional[str]) -> list[Section]:
    from .brand import seller_census, violations
    kind_lab = {"counterfeit_suspect": "DUGAAN PALSU", "under_map": "DI BAWAH MAP",
                "official_under_map": "TOKO RESMI < MAP"}
    v = [{"jenis": kind_lab.get(r["kind"], r["kind"]), "marketplace": r["marketplace"], "brand": r["brand"],
          "title": r["title"], "price": _rp(r["price"]), "map": _rp(r["map_price"]),
          "gap": "-" if r["gap_pct"] is None else f"{r['gap_pct']:.0f}%", "shop": r["shop_name"] or ("(tidak terbaca)" if r.get("evidence_detail") else "(belum dibuka)"),
          "loc": r["location"] or "-", "reason": r["reason"], "seen": r["seen"], "at": r["captured_at"][:16],
          "img": (r["evidence_search"], r["bounds"]), "detail": r["evidence_detail"] or "-"}
         for r in violations(db, since, mp)]
    census = []
    for b, shops in seller_census(db, since).items():
        for s in shops:
            census.append({"brand": b, "shop": s["shop"], "marketplace": s["marketplace"], "loc": s["location"] or "-",
                           "min": _rp(s["min_price"]), "listings": s["listings"], "viol": s["violations"]})
    return [
        Section("Temuan yang perlu ditindaklanjuti", [("jenis", "Jenis"), ("img", "Bukti"), ("brand", "Merek"),
                ("title", "Listing"), ("price", "Harga"), ("map", "MAP"), ("gap", "Selisih"), ("shop", "Toko"),
                ("loc", "Lokasi"), ("reason", "Alasan"), ("seen", "Terlihat"), ("at", "Terakhir (UTC)"),
                ("detail", "Screenshot detail")], v,
                "Ini dugaan otomatis. Periksa manual sebelum melapor ke marketplace; pelaporan tetap dilakukan sendiri.",
                "brand_temuan", image_key="img"),
        Section("Sensus penjual per merek", [("brand", "Merek"), ("shop", "Toko"), ("marketplace", "MP"),
                ("loc", "Lokasi"), ("min", "Harga terendah"), ("listings", "Listing"), ("viol", "Pelanggaran")],
                census, "Hanya toko yang namanya terbaca: dari halaman detail listing yang mencurigakan, atau langsung "
                         "dari kartu hasil pencarian (Blibli, toko resmi/flagship).", "brand_penjual"),
    ]


def sections_stock(db, cfg: Config, since: dt.datetime, mp: Optional[str]) -> list[Section]:
    from ..jobstore import rows_as_dicts
    from ..storage import iso
    from .stock import stock_board
    board = [{"marketplace": r["marketplace"], "produk": r["product_title"], "varian": r["variant"],
              "status": "HABIS" if not r["available"] else ("menipis" if (r["stock"] or 99) <= int(
                  cfg.jobs.get("stock", {}).get("low_stock", 10)) else "ada"),
              "stok": "-" if r["stock"] is None else r["stock"],
              "sebelum": "-" if r["prev_stock"] is None else r["prev_stock"],
              "laku": "-" if r["sold_est_per_day"] is None else r["sold_est_per_day"],
              "harga": _rp(r["price"]), "at": r["captured_at"][:16]} for r in stock_board(db, mp)]
    sql = "SELECT * FROM stock_alerts WHERE at >= ?" + (" AND marketplace=?" if mp else "") + " ORDER BY at DESC"
    alerts = [{"at": a["at"][:16], "marketplace": a["marketplace"], "kind": a["kind"], "msg": a["message"]}
              for a in rows_as_dicts(db, sql, [iso(since)] + ([mp] if mp else []))]
    return [
        Section("Peringatan stok", [("at", "Waktu (UTC)"), ("marketplace", "MP"), ("kind", "Jenis"),
                ("msg", "Pesan")], alerts, "", "stock_peringatan"),
        Section("Papan stok per varian", [("marketplace", "MP"), ("produk", "Produk"), ("varian", "Varian"),
                ("status", "Status"), ("stok", "Stok"), ("sebelum", "Cek sebelumnya"), ("laku", "Perkiraan laku/hari"),
                ("harga", "Harga"), ("at", "Dicek (UTC)")], board,
                "Laku/hari = selisih angka stok publik dibagi jarak waktu; restock membuatnya kosong.", "stock_papan"),
    ]


def sections_promo(db, cfg: Config, since: dt.datetime, mp: Optional[str]) -> list[Section]:
    from .promo import flash_schedule, moment_summary, offers_table, pattern_lift
    lift = [{"tag": t.tag.replace("_", " "), "win": _pct(t.winners_share), "other": _pct(t.others_share),
             "lift": "baru di pemenang" if t.lift is None else f"{t.lift:.1f}×", "n": t.n_winners}
            for t in pattern_lift(db, since, mp)]
    offers = [{"marketplace": o["marketplace"], "target": o["target_key"], "moment": o["moment"], "kind": o["kind"],
               "text": o["text"], "nilai": f"{o['value_pct']:.0f}%" if o["value_pct"] else _rp(o["value_amount"]),
               "min": _rp(o["min_spend"]), "maks": _rp(o["max_discount"]), "end": o["ends_local"] or o["starts_at"] or "-",
               "seen": o["seen_local"]} for o in offers_table(db, since, cfg.limits.timezone)
              if not mp or o["marketplace"] == mp]
    flash = [{"toko": k, "jadwal": ", ".join(v)} for k, v in flash_schedule(db, since, cfg.limits.timezone).items()]
    moments = [{"moment": m["moment"].replace("+", " + ").replace("_", " "), "disc": m["avg_discount"] or "-",
                "v": m["vouchers"], "vp": m["avg_voucher_pct"] or "-", "f": m["flash_sales"], "b": m["bundles"]}
               for m in moment_summary(db, since)]
    sql = ("SELECT marketplace, target_key, title, price, discount_pct, sold_text, tags, screenshot, bounds, rank "
           "FROM promo_cards WHERE captured_at >= ?" + (" AND marketplace=?" if mp else "") +
           " ORDER BY sold DESC LIMIT 30")
    from ..storage import iso
    import json
    top = [{"img": (r[7], r[8]), "marketplace": r[0], "target": r[1], "title": r[2], "price": _rp(r[3]),
            "disc": "-" if r[4] is None else f"{r[4]:.0f}%", "sold": r[5] or "-",
            "tags": ", ".join(t.replace("_", " ") for t in json.loads(r[6] or "[]"))}
           for r in db.query(sql, [iso(since)] + ([mp] if mp else []))]
    return [
        Section("Pola di kartu terlaris vs kartu lain", [("tag", "Pola"), ("win", "Di kartu terlaris"),
                ("other", "Di kartu lain"), ("lift", "Lift"), ("n", "Jumlah kartu terlaris")], lift,
                "Kartu terlaris = 25% teratas menurut angka terjual. Lift tinggi = pola yang layak diuji di listing Anda; "
                "ini korelasi, bukan bukti sebab.", "promo_pola"),
        Section("Kedalaman promo per momen", [("moment", "Momen"), ("disc", "Rata-rata diskon kartu (%)"),
                ("v", "Voucher"), ("vp", "Rata-rata voucher (%)"), ("f", "Flash sale"), ("b", "Paket")], moments,
                "Momen: tanggal kembar (mis. 12.12), gajian (25–3), prime time (19–22 WIB).", "promo_momen"),
        Section("Jadwal flash sale pesaing (WIB)", [("toko", "Toko"), ("jadwal", "Jam terbaca")], flash, "",
                "promo_flash"),
        Section("Voucher & penawaran toko", [("seen", "Terlihat"), ("marketplace", "MP"), ("target", "Toko"),
                ("moment", "Momen"), ("kind", "Jenis"), ("nilai", "Nilai"), ("min", "Min. belanja"), ("maks", "Maks."),
                ("end", "Berakhir/mulai"), ("text", "Teks")], offers, "", "promo_penawaran"),
        Section("Kartu terlaris yang tertangkap", [("img", "Kartu"), ("marketplace", "MP"), ("target", "Sumber"),
                ("title", "Judul"), ("price", "Harga"), ("disc", "Diskon"), ("sold", "Terjual"), ("tags", "Pola")],
                top, "", "promo_kartu", image_key="img"),
    ]


BUILDERS = {"reviews": sections_reviews, "shelf": sections_shelf, "brand": sections_brand,
            "stock": sections_stock, "promo": sections_promo}


def build_sections(job: str, db, cfg: Config, days: int, marketplace: Optional[str] = None,
                   now: Optional[dt.datetime] = None) -> list[Section]:
    now = now or dt.datetime.now(dt.timezone.utc)
    return BUILDERS[job](db, cfg, now - dt.timedelta(days=days), marketplace)


# ====================================================================== render
def _cell(v: Any, image: bool) -> str:
    if image:
        shot, bounds = v if isinstance(v, tuple) else (v, "")
        thumb = card_thumbnail(shot, bounds) if shot and bounds else None
        return f'<img src="{thumb}" width="90">' if thumb else ""
    s = "" if v is None else str(v)
    lab = {"CELAH": "BREAKOUT", "PANTAU": "NAIK", "HABIS": "BREAKOUT", "menipis": "NAIK", "DUGAAN PALSU": "BREAKOUT",
           "DI BAWAH MAP": "NAIK", "TOKO RESMI < MAP": "BARU"}.get(s)
    if lab:
        return f"<span class='lb {lab}'>{html.escape(s)}</span>"
    cls = " class='n'" if isinstance(v, (int, float)) else ""
    return f"<span{cls}>{html.escape(s)}</span>"


def render_job_html(job: str, sections: list[Section], runs: list[tuple] = (), subtitle: str = "") -> str:
    e = html.escape
    parts = []
    for sec in sections:
        head = "".join(f"<th>{e(h)}</th>" for _, h in sec.columns)
        body = "".join("<tr>" + "".join(f"<td>{_cell(r.get(k), k == sec.image_key)}</td>" for k, _ in sec.columns)
                       + "</tr>" for r in sec.rows)
        if not body:
            body = f"<tr><td colspan='{len(sec.columns)}'>Belum ada data.</td></tr>"
        note = f"<p class='muted'>{e(sec.note)}</p>" if sec.note else ""
        parts.append(f"<section><h3>{e(sec.title)}</h3>{note}<table><thead><tr>{head}</tr></thead>"
                     f"<tbody>{body}</tbody></table></section>")
    run_rows = "".join(
        f"<tr><td>{r[0]}</td><td>{e(str(r[1]))}</td><td>{e(str(r[3]))}</td><td>{e(str(r[5]))}</td>"
        f"<td class='n'>{r[6]}</td><td>{e(str(r[8] or ''))}</td></tr>" for r in runs)
    title = JOB_NAMES.get(job, job)
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)}</title><style>{_CSS}</style></head>
<body><h1>{e(title)}</h1><div class="sub">{e(subtitle)}</div>{''.join(parts)}
<section><h3>Run terakhir</h3><table><thead><tr><th>#</th><th>Marketplace</th><th>Mulai (UTC)</th><th>Status</th>
<th>Halaman</th><th>Catatan</th></tr></thead><tbody>{run_rows}</tbody></table></section>
</body></html>"""


def write_job_csv(sections: list[Section], out_dir: str, stamp: str = "") -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for sec in sections:
        cols = [(k, h) for k, h in sec.columns if k != sec.image_key]
        path = os.path.join(out_dir, f"{sec.csv_name or 'tabel'}{('_' + stamp) if stamp else ''}.csv")
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([h for _, h in cols])
            for r in sec.rows:
                w.writerow(["" if r.get(k) is None else r.get(k) for k, _ in cols])
        paths.append(path)
    return paths


def local_now(cfg: Config) -> dt.datetime:
    return dt.datetime.now(ZoneInfo(cfg.limits.timezone))
