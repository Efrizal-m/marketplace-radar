"""Buat docs/contoh_laporan.html dari simulasi 10 hari (HP tiruan + screenshot sintetis).

    python tools/demo_report.py
"""
import copy
import datetime as dt
import io
import os
import random
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from PIL import Image, ImageDraw  # noqa: E402

from catalog import SHOPEE_PRODUCTS  # noqa: E402
from fakeapp import FakeDevice, FakeProduct  # noqa: E402
from radar.collector import Collector  # noqa: E402
from radar.config import Config  # noqa: E402
from radar.guardrails import Notifier, Pacer  # noqa: E402
from radar.marketplaces import Store, get_plugin  # noqa: E402
from radar.report import render_html  # noqa: E402
from radar.scoring import compute_scores  # noqa: E402
from radar.storage import Storage  # noqa: E402
from radar.uixml import parse_dump  # noqa: E402


class ShotDevice(FakeDevice):
    """Screenshot sintetis: gambar kotak & teks sesuai posisi node di XML terakhir."""

    def screencap(self):
        img = Image.new("RGB", (1080, 2400), "white")
        d = ImageDraw.Draw(img)
        if self.last_xml:
            for n in parse_dump(self.last_xml).walk():
                b = n.bounds
                if n.cls.endswith("ImageView") and b.height > 200:
                    d.rectangle([b.left, b.top, b.right, b.bottom], fill=(240, 196, 170))
                elif n.label:
                    color = (238, 77, 45) if n.label.startswith("Rp") or n.label[:1].isdigit() else (30, 30, 30)
                    d.text((b.left, b.top), n.label[:40], fill=color, font_size=34)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return buf.getvalue()


SOLD = {"Rak Bumbu": ["37 terjual", "160 terjual", "520 terjual", "1,1RB terjual"],
        "Spatula": ["1,2RB terjual", "1,2RB terjual", "1,3RB terjual", "1,3RB terjual"]}


def main():
    tmp = tempfile.mkdtemp()
    cfg = Config(base_dir=tmp)
    cfg.storage.db_url = f"sqlite:///{tmp}/radar.db"
    cfg.storage.raw_dir = os.path.join(tmp, "raw")
    prods = copy.deepcopy(SHOPEE_PRODUCTS)
    url = "https://shopee.co.id/dapurrapi"
    db = Storage(cfg.storage.db_url)
    t0 = dt.datetime(2026, 12, 1, 2, tzinfo=dt.timezone.utc)
    now = t0
    for i, day in enumerate([0, 3, 7, 10]):
        now = t0 + dt.timedelta(days=day)
        for p in prods:
            for k, seq in SOLD.items():
                if p.title.startswith(k):
                    p.sold = seq[i]
        if day == 7:
            prods.insert(0, FakeProduct("Tatakan Panci Silikon Anti Panas Motif Daun", "22.000", "12 terjual", "5.0"))
        if day == 10:
            prods[0].sold = "95 terjual"
        dev = ShotDevice("shopee", {url: ("Toko Dapur Rapi (contoh)", prods)})
        col = Collector(cfg, dev, db, get_plugin("shopee"), Pacer(cfg.pacing, random.Random(1), sleep=lambda s: None),
                        Notifier("X", "X"), device_name="demo", clock=lambda n=now: n)
        col.run([Store("shopee", "dapurrapi", url, "Toko Dapur Rapi (contoh)")])
    scores = compute_scores(db, cfg.scoring, now=now)
    out = os.path.join(ROOT, "docs", "contoh_laporan.html")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(render_html(scores, db.recent_runs(10), db.recent_events(10), top=20,
                            title="Early Winning Product Radar — CONTOH DATA SIMULASI",
                            subtitle="Data karangan dari HP tiruan, 4 run (hari ke-0, 3, 7, 10). Bukan produk asli."))
    print("ditulis:", out)


if __name__ == "__main__":
    main()
