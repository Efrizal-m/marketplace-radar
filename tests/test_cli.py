import os
import shutil

from radar.cli import main
from radar.config import load_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures")


def test_example_config_loads(tmp_path):
    shutil.copy(os.path.join(ROOT, "config.example.toml"), tmp_path / "config.toml")
    cfg = load_config(str(tmp_path / "config.toml"))
    assert len(cfg.stores_for("shopee")) == 2
    assert cfg.storage.db_url == f"sqlite:///{tmp_path}/data/radar.db"
    assert cfg.limits.daily_page_quota == 250


def test_parse_xml_fixtures(capsys):
    for mp in ("shopee", "tokopedia", "blibli"):
        assert main(["-c", "nope.toml", "parse-xml", os.path.join(FIX, mp, "store_newest.xml"), "-m", mp]) == 0
        out = capsys.readouterr().out
        assert "Status layar: ok" in out and "Kartu terbaca: 0" not in out
    main(["-c", "nope.toml", "parse-xml", os.path.join(FIX, "shopee", "captcha.xml"), "-m", "shopee"])
    assert "captcha" in capsys.readouterr().out


def test_collect_dry_run_score_report(tmp_path, capsys):
    shutil.copy(os.path.join(ROOT, "config.example.toml"), tmp_path / "config.toml")
    cfg = str(tmp_path / "config.toml")
    assert main(["-c", cfg, "collect", "-m", "all", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "shopee: 2 toko" in out and "tokopedia: 1 toko" in out
    assert main(["-c", cfg, "score"]) == 0
    assert "belum ada data" in capsys.readouterr().out
    assert main(["-c", cfg, "report", "--out", str(tmp_path / "r.html")]) == 0
    assert (tmp_path / "r.html").exists()
