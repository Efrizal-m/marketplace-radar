"""Output radar: tabel teks (CLI), CSV, JSON, dan HTML mandiri (bisa dibuka tanpa server)."""
from __future__ import annotations

import base64
import csv
import html
import io
import json
import os
from dataclasses import asdict
from typing import Iterable, Optional

from .scoring import ProductScore
from .uixml import Bounds

COLUMNS = ["label", "score", "marketplace", "store_name", "title", "end_text", "delta", "velocity", "span_days",
           "growth", "store_ratio", "price", "rating", "age_days", "is_new_listing", "uncertain", "first_seen",
           "last_seen", "metric"]


def _fmt_rp(v: Optional[int]) -> str:
    return "-" if v is None else "Rp" + f"{v:,}".replace(",", ".")


def format_table(scores: list[ProductScore], top: int = 30) -> str:
    lines = [f"{'LABEL':9} {'SKOR':>5}  {'MP':9} {'TOKO':16} {'+/HARI':>7} {'TAMBAH':>7} {'HARI':>5}  {'HARGA':>11}  PRODUK"]
    for s in scores[:top]:
        lines.append(
            f"{s.label:9} {s.score:5.1f}  {s.marketplace[:9]:9} {s.store_name[:16]:16} {s.velocity:7.1f} "
            f"{s.delta:7.0f} {s.span_days:5.1f}  {_fmt_rp(s.price):>11}  {s.title[:60]}"
            + ("  (?)" if s.uncertain else ""))
    if not scores:
        lines.append("(belum ada data — jalankan `radar collect` minimal 2x dengan jarak beberapa hari)")
    return "\n".join(lines)


def write_csv(scores: Iterable[ProductScore], path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for s in scores:
            d = asdict(s)
            w.writerow([d[c] for c in COLUMNS])


def to_json(scores: Iterable[ProductScore]) -> str:
    return json.dumps([asdict(s) for s in scores], ensure_ascii=False, indent=2)


def card_thumbnail(screenshot: Optional[str], bounds: Optional[str], width: int = 160) -> Optional[str]:
    """Potong kartu produk dari screenshot halaman sebagai bukti visual (data URI JPEG). Butuh Pillow."""
    if not screenshot or not bounds or not os.path.exists(screenshot):
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    b = Bounds.parse(bounds)
    try:
        img = Image.open(screenshot).convert("RGB")
        box = (max(0, b.left), max(0, b.top), min(img.width, b.right), min(img.height, b.bottom))
        if box[2] - box[0] < 10 or box[3] - box[1] < 10:
            return None
        crop = img.crop(box)
        crop.thumbnail((width, width * 2))
        buf = io.BytesIO()
        crop.save(buf, "JPEG", quality=78)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:24px;color:#1d1d1f;background:#fafafa}
h1{font-size:22px;margin:0 0 4px} .sub{color:#666;margin-bottom:18px;font-size:13px}
table{border-collapse:collapse;width:100%;background:#fff;font-size:13px}
th,td{padding:8px 10px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
th{background:#f3f3f5;position:sticky;top:0;font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums}
.lb{display:inline-block;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:700}
.BREAKOUT{background:#ffe1d6;color:#b3261e}.NAIK{background:#fff1c2;color:#7a5900}.BARU{background:#dcefff;color:#0b5394}
.lb-{background:#eee;color:#777} img{border-radius:6px;border:1px solid #ddd}
.filters{margin:10px 0 14px} .filters a{margin-right:10px} .muted{color:#888;font-size:12px}
section{margin-top:28px} .bar{height:6px;background:#eee;border-radius:3px;width:80px}
.bar>div{height:6px;border-radius:3px;background:#e4572e}
"""


def render_html(scores: list[ProductScore], runs: list[tuple] = (), events: list[tuple] = (),
                title: str = "Early Winning Product Radar", subtitle: str = "", top: int = 100,
                thumbnails: bool = True, filter_links: Optional[list[tuple[str, str]]] = None) -> str:
    e = html.escape
    rows = []
    for s in scores[:top]:
        thumb = card_thumbnail(s.screenshot, s.bounds) if thumbnails else None
        img = f'<img src="{thumb}" width="90">' if thumb else ""
        lab = s.label if s.label != "-" else "lb-"
        comp = ", ".join(f"{k} {v:.2f}" for k, v in s.components.items())
        rows.append(
            f"<tr><td><span class='lb {lab}'>{e(s.label)}</span></td>"
            f"<td class='n'><b>{s.score:.1f}</b><div class='bar'><div style='width:{min(100, s.score):.0f}%'></div></div></td>"
            f"<td>{img}</td>"
            f"<td><b>{e(s.title)}</b><div class='muted'>{e(s.marketplace)} · {e(s.store_name)} · "
            f"pertama terlihat {e(s.first_seen[:10])}{' · produk baru' if s.is_new_listing else ''}</div>"
            f"<div class='muted'>{e(comp)}</div></td>"
            f"<td class='n'>{e(s.end_text or '-')}{' (?)' if s.uncertain else ''}<div class='muted'>{s.metric}</div></td>"
            f"<td class='n'>+{s.delta:.0f}<div class='muted'>{s.span_days:.1f} hari</div></td>"
            f"<td class='n'>{s.velocity:.1f}</td><td class='n'>{s.store_ratio:.1f}×</td>"
            f"<td class='n'>{e(_fmt_rp(s.price))}</td><td class='n'>{s.rating if s.rating else '-'}</td></tr>")
    if not rows:
        rows.append("<tr><td colspan='10'>Belum ada data. Jalankan pengambilan minimal 2 kali dengan jarak beberapa hari.</td></tr>")
    flt = ""
    if filter_links:
        flt = "<div class='filters'>" + "".join(f"<a href='{e(h)}'>{e(t)}</a>" for t, h in filter_links) + "</div>"
    run_rows = "".join(
        f"<tr><td>{r[0]}</td><td>{e(str(r[1]))}</td><td>{e(str(r[3]))}</td><td>{e(str(r[5]))}</td>"
        f"<td class='n'>{r[6]}</td><td class='n'>{r[7]}</td><td>{e(str(r[8] or ''))}</td></tr>" for r in runs)
    ev_rows = "".join(
        f"<tr><td>{e(str(v[0]))}</td><td>{e(str(v[1]))}</td><td>{e(str(v[2]))}</td><td>{e(str(v[3] or ''))}</td></tr>"
        for v in events)
    return f"""<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)}</title><style>{_CSS}</style></head>
<body><h1>{e(title)}</h1><div class="sub">{e(subtitle)}</div>{flt}
<table><thead><tr><th>Label</th><th>Skor</th><th>Kartu</th><th>Produk</th><th>Terjual/ulasan</th><th>Tambah</th>
<th>/hari</th><th>vs toko</th><th>Harga</th><th>Rating</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<section><h3>Run terakhir</h3><table><thead><tr><th>#</th><th>Marketplace</th><th>Mulai (UTC)</th><th>Status</th>
<th>Halaman</th><th>Kartu</th><th>Catatan</th></tr></thead><tbody>{run_rows}</tbody></table></section>
<section><h3>Kejadian</h3><table><thead><tr><th>Waktu (UTC)</th><th>Level</th><th>Jenis</th><th>Pesan</th></tr></thead>
<tbody>{ev_rows}</tbody></table></section>
<p class="muted">(?) = angka publik dibulatkan; kenaikan lebih kecil dari resolusinya belum pasti.</p>
</body></html>"""
