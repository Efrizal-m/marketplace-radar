"""Laporan HTML/CSV tiap model + perintah CLI (dry-run, kunci HP)."""
import datetime as dt
import os

import pytest
import test_brand
import test_promo
import test_reviews
import test_shelf
import test_stock
from helpers import Clock, make_session

from radar.cli import main
from radar.jobs.brand import BrandSession
from radar.jobs.report import build_sections, render_job_html, write_job_csv
from radar.lock import DeviceBusy, device_lock
from radar.session import Target

NOW = dt.datetime(2026, 12, 13, 2, 0, tzinfo=dt.timezone.utc)


def data(tmp_path, job):
    if job == "reviews":
        _, db, *_ = test_reviews.run(tmp_path)
        return db, test_reviews.make_cfg(tmp_path)
    if job == "shelf":
        clock = Clock()
        _, db, _ = test_shelf.run_once(tmp_path, clock)
        clock.advance(hours=11)
        test_shelf.run_once(tmp_path, clock, db=db)
        return db, test_shelf.make_cfg(tmp_path)
    if job == "brand":
        cfg, dev = test_brand.setup(tmp_path)
        s, db = make_session(BrandSession, cfg, dev, "shopee", Clock())
        s.run(test_brand.brand_targets(cfg, "shopee"))
        return db, cfg
    if job == "stock":
        clock = Clock()
        _, db, _, _ = test_stock.run(tmp_path, "shopee", [("Hitam", 23), ("Abu", 4)], clock)
        clock.advance(days=1)
        test_stock.run(tmp_path, "shopee", [("Hitam", 0), ("Abu", 3)], clock, db=db)
        return db, test_stock.make_cfg(tmp_path)
    clock = Clock(dt.datetime(2026, 12, 12, 13, 0, tzinfo=dt.timezone.utc))
    _, db, _ = test_promo.run(tmp_path, "shopee", clock)
    return db, test_promo.make_cfg(tmp_path)


EXPECT = {"reviews": "Bahan", "shelf": "KaosKu", "brand": "DUGAAN PALSU", "stock": "HABIS", "promo": "bundling di judul"}


@pytest.mark.parametrize("job", list(EXPECT))
def test_job_report_html_and_csv(tmp_path, job):
    db, cfg = data(tmp_path, job)
    secs = build_sections(job, db, cfg, 30, None, now=NOW)
    assert all(s.rows for s in secs[:1]), [s.title for s in secs if not s.rows]
    page = render_job_html(job, secs, db.recent_runs_for(job), "uji")
    assert EXPECT[job] in page and "<script" not in page
    paths = write_job_csv(secs, str(tmp_path / "csv"), "x")
    assert len(paths) == len(secs) and all(os.path.getsize(p) > 0 for p in paths)


def test_cli_dry_run_and_report(tmp_path, capsys):
    cfg = tmp_path / "config.toml"
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg.write_text(open(os.path.join(root, "config.example.toml"), encoding="utf-8").read(), encoding="utf-8")
    assert main(["-c", str(cfg), "jobs"]) == 0
    assert main(["-c", str(cfg), "shelf", "collect", "--dry-run", "-m", "tokopedia"]) == 0
    out = capsys.readouterr().out
    assert "shelf/tokopedia: 3 target" in out
    for job in EXPECT:
        assert main(["-c", str(cfg), job, "report", "--out", str(tmp_path / f"{job}.html")]) == 0
        assert (tmp_path / f"{job}.html").exists()
    assert main(["-c", str(cfg), "reviews", "classify"]) == 0


def test_device_lock(tmp_path):
    p = str(tmp_path / "d.lock")
    with device_lock(p):
        with pytest.raises(DeviceBusy):
            with device_lock(p):
                pass
    with device_lock(p):
        pass


def test_parse_xml_page_modes(tmp_path, capsys):
    from fakejobs import FakeShop
    import test_promo as tp_
    st, its = tp_.store("shopee")
    dev = FakeShop("shopee", items=its, stores={tp_.STORE["shopee"]: st})
    dev.open_url(tp_.STORE["shopee"], dev.pkg)
    f = tmp_path / "toko.xml"
    f.write_text(dev.dump_ui(), encoding="utf-8")
    assert main(["-c", str(tmp_path / "tidak-ada.toml"), "parse-xml", str(f), "-m", "shopee", "--page", "offers"]) == 0
    out = capsys.readouterr().out
    assert "voucher: Diskon 10%" in out and "min=100000" in out and "sisa_detik=8130" in out
