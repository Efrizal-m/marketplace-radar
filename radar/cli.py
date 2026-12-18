"""CLI: python -m radar <perintah>.  Lihat README.md."""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import re
import subprocess
import sys

from .adb import AdbDevice, AdbError
from .collector import Collector
from .config import Config, load_config
from .guardrails import Notifier, Pacer
from .marketplaces import REGISTRY, get_plugin
from .ocr import TesseractOcr, apply_ocr, default_breaker
from .report import format_table, render_html, to_json, write_csv
from .scoring import compute_scores
from .storage import Storage, utcnow
from .lock import DeviceBusy, device_lock, lock_path
from .uixml import UiDumpError, parse_dump, to_xml


def _cfg(args) -> Config:
    return load_config(args.config)


def _device(cfg: Config) -> AdbDevice:
    return AdbDevice(cfg.device.serial, cfg.device.adb_path, ui_backend=cfg.device.ui_backend,
                     idle_timeout_ms=cfg.device.idle_timeout_ms)


def _ui_reader(cfg: Config) -> tuple[str, bool]:
    """(keterangan cara baca layar, siap?) untuk doctor."""
    if cfg.device.ui_backend == "cli":
        return 'uiautomator dump (ui_backend = "cli")', True
    try:
        from importlib.metadata import PackageNotFoundError, version
        return f"uiautomator2 {version('uiautomator2')} (server dijalankan di HP selama sesi)", True
    except PackageNotFoundError:
        if cfg.device.ui_backend == "uiautomator2":
            return 'paket uiautomator2 BELUM TERPASANG (ui_backend = "uiautomator2")', False
        return "uiautomator dump (paket uiautomator2 tidak terpasang)", True


def _notifier(cfg: Config) -> Notifier:
    return Notifier(cfg.notify.get("telegram_token_env", "RADAR_TG_TOKEN"),
                    cfg.notify.get("telegram_chat_env", "RADAR_TG_CHAT"))


def cmd_doctor(args) -> int:
    cfg = _cfg(args)
    ok = True
    print(f"Config     : {os.path.abspath(args.config)}")
    print(f"Database   : {cfg.storage.db_url.split('@')[-1]}")
    try:
        ver = subprocess.run([cfg.device.adb_path, "version"], capture_output=True, text=True, timeout=10)
        print(f"adb        : {ver.stdout.splitlines()[0] if ver.stdout else ver.stderr.strip()}")
    except (FileNotFoundError, subprocess.TimeoutExpired):
        print(f"adb        : TIDAK DITEMUKAN ({cfg.device.adb_path}). Pasang Android platform-tools.")
        return 2
    dev = _device(cfg)
    try:
        dev.connect()
        h = dev.health()
        w, hgt = dev.screen_size()
        print(f"Device     : {cfg.device.serial or '(default)'} OK, layar {w}x{hgt}")
        print(f"Baterai    : {h.battery_level}%  suhu {h.battery_temp_c}°C  layar {'nyala' if h.screen_on else 'mati'}"
              f"  terkunci={h.keyguard_showing}  fokus={h.focused_package}")
        if h.keyguard_showing:
            ok = False
            print("  ! Layar terkunci: radar tidak akan jalan sampai kunci dibuka.")
    except AdbError as e:
        print(f"Device     : GAGAL — {e}")
        return 2
    reader, reader_ok = _ui_reader(cfg)
    ok &= reader_ok
    print(f"Baca layar : {reader}")
    mps = sorted({s.marketplace for s in cfg.stores}) or list(REGISTRY)
    for mp in mps:
        p = get_plugin(mp, cfg.marketplaces.get(mp))
        inst = dev.is_installed(p.package)
        ok &= inst
        print(f"{mp:10} : app {p.package} {'terpasang' if inst else 'BELUM TERPASANG'}; "
              f"{len(cfg.stores_for(mp))} toko di config")
        o = p.ocr_options
        if o.enabled:
            eng = TesseractOcr.from_options(o.engine)
            ver = eng.version() if eng.available() else None
            ok &= ver is not None
            print(f"{'':10}   OCR ({o.mode}): " + (f"{ver}, bahasa {eng.lang}" if ver else
                  "tesseract BELUM TERPASANG (paket tesseract-ocr + tesseract-ocr-ind)"))
    db = Storage(cfg.storage.db_url)
    c = Collector(cfg, dev, db, get_plugin(mps[0], cfg.marketplaces.get(mps[0])),
                  Pacer(cfg.pacing), device_name=cfg.device.serial or "default")
    print(f"Kuota hari ini: {c.pages_used_today()}/{cfg.limits.daily_page_quota} halaman")
    stop = db.last_hard_stop(utcnow() - dt.timedelta(hours=cfg.limits.cooldown_hours_after_stop))
    if stop:
        ok = False
        print(f"  ! Masa jeda aktif sejak {stop[0]}: {stop[2]}")
    print("SIAP" if ok else "ADA YANG PERLU DICEK")
    return 0 if ok else 1


def cmd_collect(args) -> int:
    cfg = _cfg(args)
    if args.dry_run:
        return _collect(cfg, args)
    try:
        with device_lock(lock_path(cfg)):
            return _collect(cfg, args)
    except DeviceBusy as e:
        print(f"{e}. Coba lagi nanti.")
        return 4


def _collect(cfg: Config, args) -> int:
    mps = list(REGISTRY) if args.marketplace == "all" else [args.marketplace]
    dev = _device(cfg)
    if not args.dry_run:
        try:
            dev.connect()
        except AdbError as e:
            print(f"ADB: {e}")
            _notifier(cfg).send(f"[radar] gagal terhubung ke HP: {e}")
            return 2
    db = Storage(cfg.storage.db_url)
    rc = 0
    try:
        for mp in mps:
            stores = cfg.stores_for(mp)
            if args.store:
                stores = [s for s in stores if s.key in args.store]
            if args.max_stores:
                stores = stores[: args.max_stores]
            if not stores:
                print(f"{mp}: tidak ada toko di config, dilewati.")
                continue
            plugin = get_plugin(mp, cfg.marketplaces.get(mp))
            if args.dry_run:
                print(f"{mp}: {len(stores)} toko -> " + ", ".join(s.key for s in stores))
                continue
            col = Collector(cfg, dev, db, plugin, Pacer(cfg.pacing), _notifier(cfg),
                            device_name=cfg.device.serial or "default")
            res = col.run(stores, force=args.force)
            print(f"{mp}: status={res.status} halaman={res.pages} kartu={res.cards} {res.note}")
            for s in res.stores:
                if s.status != "ok":
                    print(f"   - {s.store.key}: {s.status} {s.detail}")
            if res.status.startswith("stopped"):
                rc = 3
                break  # berhenti total: jangan lanjut ke marketplace lain setelah CAPTCHA/peringatan
    finally:
        dev.close()  # matikan server uiautomator2 di HP
    return rc


def cmd_score(args) -> int:
    cfg = _cfg(args)
    db = Storage(cfg.storage.db_url)
    if args.window:
        cfg.scoring.window_days = args.window
    scores = compute_scores(db, cfg.scoring, None if args.marketplace == "all" else args.marketplace)
    if args.label:
        scores = [s for s in scores if s.label in args.label]
    if args.format == "csv":
        out = args.out or "reports/radar.csv"
        write_csv(scores, out)
        print(f"CSV: {out} ({len(scores)} baris)")
    elif args.format == "json":
        data = to_json(scores[: args.top])
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(data)
        else:
            print(data)
    else:
        print(format_table(scores, args.top))
    return 0


def cmd_report(args) -> int:
    cfg = _cfg(args)
    db = Storage(cfg.storage.db_url)
    mp = None if args.marketplace == "all" else args.marketplace
    scores = compute_scores(db, cfg.scoring, mp)
    out = args.out or os.path.join("reports", f"radar_{dt.date.today():%Y%m%d}.html")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(render_html(scores, db.recent_runs(10), db.recent_events(10), top=args.top,
                            subtitle=f"Dibuat {dt.datetime.now():%d %b %Y %H:%M} · jendela "
                                     f"{cfg.scoring.window_days} hari · {mp or 'semua marketplace'}"))
    print(f"Laporan HTML: {out}")
    return 0


def cmd_serve(args) -> int:
    from .web import serve
    serve(_cfg(args), args.host, args.port)
    return 0


def cmd_capture(args) -> int:
    """Simpan XML + screenshot layar saat ini (untuk menyetel selector / membuat fixture)."""
    cfg = _cfg(args)
    dev = _device(cfg)
    dev.connect()
    os.makedirs(args.out, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    base = os.path.join(args.out, f"{args.name}_{stamp}")
    try:
        xml = dev.dump_ui()
    finally:
        dev.close()
    with open(base + ".xml", "w", encoding="utf-8") as f:
        f.write(xml)
    with open(base + ".png", "wb") as f:
        f.write(dev.screencap())
    print(f"Tersimpan: {base}.xml dan {base}.png")
    if args.marketplace:
        args.file, args.png = base + ".xml", base + ".png"
        return cmd_parse_xml(args)
    return 0


def cmd_parse_xml(args) -> int:
    cfg = load_config(args.config) if args.config and os.path.exists(args.config) else Config()
    plugin = get_plugin(args.marketplace, cfg.marketplaces.get(args.marketplace))
    from .cards import CardExtractor
    with open(args.file, encoding="utf-8") as f:
        xml = f.read()
    try:
        root = parse_dump(xml)
    except UiDumpError as e:
        print(f"XML tidak valid: {e}")
        return 2
    png = getattr(args, "png", None)
    o = plugin.ocr_options
    if png and o.enabled and o.needed(root):
        # teks tidak diekspos ke aksesibilitas (Tokopedia 45.x): baca dari screenshot, simpan pohon + teks OCR
        eng = TesseractOcr.from_options(o.engine)
        with open(png, "rb") as f:
            n = apply_ocr(root, f.read(), eng, o, default_breaker(plugin.card_rules.ignore_patterns))
        out = re.sub(r"\.xml$", "", args.file) + "_ocr.xml"
        with open(out, "w", encoding="utf-8") as f:
            f.write(to_xml(root))
        print(f"OCR: {n} node teks dari {png} -> {out}")
    elif o.enabled and o.needed(root):
        print("Layar ini tanpa teks aksesibilitas: tambahkan --png <screenshot> untuk membacanya dengan OCR.")
    cards = CardExtractor(plugin.card_rules).extract(root)
    state, detail = plugin.detector().classify(root, len(cards))
    print(f"Status layar: {state.value} {detail}")
    if getattr(args, "page", None):
        return _print_page(root, plugin, args.page)
    print(f"Kartu terbaca: {len(cards)}")
    for i, c in enumerate(cards, 1):
        sold = f"{c.sold.raw} (={c.sold.value}{'+' if c.sold.is_lower_bound else ''})" if c.sold else "-"
        print(f"{i:2}. {c.title[:70]}\n    harga={c.price} coret={c.original_price} terjual={sold} "
              f"rating={c.rating} ulasan={c.reviews} iklan={c.is_ad} bounds={c.bounds.as_str()}")
    for step in plugin.nav_steps:
        from .uixml import find_clickable_by_text
        n = find_clickable_by_text(root, step.pattern)
        print(f"Navigasi '{step.pattern}': {'ada di ' + n.bounds.as_str() if n else 'tidak ada di layar ini'}")
    return 0


def _print_page(root, plugin, kind: str) -> int:
    """Uji parser model lain pada satu layar hasil `capture` (untuk menyetel [marketplaces.X.ui])."""
    from . import pages
    ui = plugin.full_ui
    if kind == "product":
        print(pages.parse_product_page(root, ui))
    elif kind == "reviews":
        items = pages.parse_reviews(root, ui)
        print(f"Ulasan terbaca: {len(items)}")
        for r in items:
            print(f"  {r.rating}★ {r.date or '-'} varian={r.variant or '-'}: {r.text[:100]}")
    elif kind == "variants":
        for c in pages.parse_variants(root, ui):
            print(f"  [{c.group}] {c.label} {'ada' if c.available else 'HABIS'} di {c.node.bounds.as_str()}")
        print(f"Stok terbaca: {pages.parse_stock(root, ui)}")
    elif kind == "offers":
        for o in pages.parse_offers(root, ui):
            print(f"  {o.kind}: {o.text} | %={o.value_pct} rp={o.value_amount} min={o.min_spend} "
                  f"maks={o.max_discount} sisa_detik={o.ends_in_s} mulai={o.starts_at}")
    return 0


def cmd_init_db(args) -> int:
    cfg = _cfg(args)
    Storage(cfg.storage.db_url).close()
    print("Database siap.")
    return 0


# ====================================================================== model analytics lain (reviews, shelf, ...)
def _job_classes():
    from .jobs.brand import BrandSession
    from .jobs.promo import PromoSession
    from .jobs.reviews import ReviewSession
    from .jobs.shelf import ShelfSession
    from .jobs.stock import StockSession
    return {"reviews": ReviewSession, "shelf": ShelfSession, "brand": BrandSession, "stock": StockSession,
            "promo": PromoSession}


def _job_targets(cfg: Config, job: str, mp: str):
    if job == "brand":
        from .jobs.brand import brand_targets
        return brand_targets(cfg, mp)
    from .jobs import load_targets
    return load_targets(cfg, job, mp)


def _job_mps(cfg: Config, job: str, choice: str) -> list[str]:
    if choice != "all":
        return [choice]
    return [mp for mp in REGISTRY if _job_targets(cfg, job, mp)]


def cmd_job_collect(args) -> int:
    cfg = _cfg(args)
    job = args.job
    if job == "promo" and args.only_moments:
        from .jobs.promo import moment_of
        from .jobs.report import local_now
        jc = cfg.jobs.get("promo", {})
        m = moment_of(local_now(cfg), tuple(jc.get("payday_days", [25, 26, 27, 28, 29, 30, 31, 1, 2, 3])),
                      tuple(jc.get("prime_hours", [19, 22])))
        if m == "biasa" or (m == "prime_time" and not jc.get("prime_time_every_day", False)):
            print(f"promo: bukan momen promo ({m}), dilewati. Pakai tanpa --only-moments untuk memaksa.")
            return 0
    mps = _job_mps(cfg, job, args.marketplace)
    if not mps:
        print(f"Belum ada target untuk [{job}] di config. Lihat config.example.toml bagian [jobs.{job}].")
        return 0
    plan = {}
    for mp in mps:
        ts = _job_targets(cfg, job, mp)
        if args.target:
            ts = [t for t in ts if t.key in args.target]
        if args.max_targets:
            ts = ts[: args.max_targets]
        plan[mp] = ts
    if args.dry_run:
        for mp, ts in plan.items():
            print(f"{job}/{mp}: {len(ts)} target -> " + ", ".join(t.key for t in ts))
        return 0
    try:
        with device_lock(lock_path(cfg)):
            return _job_collect(cfg, job, plan, args.force)
    except DeviceBusy as e:
        print(f"{e}. Coba lagi nanti.")
        return 4


def _job_collect(cfg: Config, job: str, plan, force: bool) -> int:
    dev = _device(cfg)
    try:
        dev.connect()
    except AdbError as e:
        print(f"ADB: {e}")
        _notifier(cfg).send(f"[radar/{job}] gagal terhubung ke HP: {e}")
        return 2
    db = Storage(cfg.storage.db_url)
    cls = _job_classes()[job]
    rc = 0
    try:
        for mp, targets in plan.items():
            if not targets:
                continue
            sess = cls(cfg, dev, db, get_plugin(mp, cfg.marketplaces.get(mp)), Pacer(cfg.pacing), _notifier(cfg),
                       device_name=cfg.device.serial or "default")
            res = sess.run(targets, force=force)
            print(f"{job}/{mp}: status={res.status} halaman={res.pages} data={res.cards} {res.note}")
            for s in res.stores:
                if s.status != "ok":
                    print(f"   - {s.store.key}: {s.status} {s.detail}")
            for a in res.alerts:
                print(f"   ! {a}")
            if res.status.startswith("stopped"):
                rc = 3
                break
    finally:
        dev.close()  # matikan server uiautomator2 di HP
    return rc


def cmd_job_report(args) -> int:
    from .jobs.report import build_sections, render_job_html, write_job_csv
    cfg = _cfg(args)
    db = Storage(cfg.storage.db_url)
    mp = None if args.marketplace == "all" else args.marketplace
    secs = build_sections(args.job, db, cfg, args.days, mp)
    stamp = f"{dt.date.today():%Y%m%d}"
    if args.action == "csv":
        out = args.out or os.path.join("reports", args.job)
        for p in write_job_csv(secs, out, stamp):
            print(f"CSV: {p}")
        return 0
    out = args.out or os.path.join("reports", f"{args.job}_{stamp}.html")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(render_job_html(args.job, secs, db.recent_runs_for(args.job, 10),
                                f"Dibuat {dt.datetime.now():%d %b %Y %H:%M} · {args.days} hari terakhir · "
                                f"{mp or 'semua marketplace'}"))
    print(f"Laporan HTML: {out}")
    return 0


def cmd_reviews_classify(args) -> int:
    from .classify import make_classifier
    from .jobs.reviews import classify_pending, reclassify_all
    cfg = _cfg(args)
    db = Storage(cfg.storage.db_url)
    clf = make_classifier(cfg.jobs.get("reviews", {}))
    n = reclassify_all(db, clf) if args.action == "reclassify" else classify_pending(db, clf)
    fb = getattr(clf, "used_fallback", 0)
    print(f"{n} ulasan diklasifikasi dengan {type(clf).__name__}" + (f" ({fb} lewat aturan cadangan)" if fb else ""))
    return 0


def cmd_jobs(args) -> int:
    from .jobs import JOB_NAMES
    cfg = _cfg(args)
    for job, name in JOB_NAMES.items():
        counts = {mp: len(_job_targets(cfg, job, mp)) for mp in REGISTRY}
        cap = cfg.jobs.get(job, {}).get("daily_page_cap", "-")
        print(f"{job:8} {name:38} target: " + ", ".join(f"{m} {n}" for m, n in counts.items()) + f" · jatah/hari {cap}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="radar", description="Early Winning Product Radar (ADB)")
    p.add_argument("-c", "--config", default=os.environ.get("RADAR_CONFIG", "config.toml"))
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    mps = list(REGISTRY) + ["all"]

    sub.add_parser("doctor", help="cek adb, HP, aplikasi, kuota").set_defaults(func=cmd_doctor)
    sub.add_parser("init-db", help="buat tabel database").set_defaults(func=cmd_init_db)

    c = sub.add_parser("collect", help="ambil data tab Terbaru dari toko benchmark")
    c.add_argument("-m", "--marketplace", choices=mps, default="shopee")
    c.add_argument("--store", nargs="*", help="hanya toko dengan key ini")
    c.add_argument("--max-stores", type=int)
    c.add_argument("--dry-run", action="store_true", help="tampilkan toko tanpa menyentuh HP")
    c.add_argument("--force", action="store_true", help="abaikan masa jeda setelah CAPTCHA (setelah dicek manual)")
    c.set_defaults(func=cmd_collect)

    s = sub.add_parser("score", help="hitung skor breakout")
    s.add_argument("-m", "--marketplace", choices=mps, default="all")
    s.add_argument("--top", type=int, default=30)
    s.add_argument("--window", type=int)
    s.add_argument("--label", nargs="*", choices=["BREAKOUT", "NAIK", "BARU", "-"])
    s.add_argument("--format", choices=["table", "csv", "json"], default="table")
    s.add_argument("--out")
    s.set_defaults(func=cmd_score)

    r = sub.add_parser("report", help="buat laporan HTML")
    r.add_argument("-m", "--marketplace", choices=mps, default="all")
    r.add_argument("--top", type=int, default=100)
    r.add_argument("--out")
    r.set_defaults(func=cmd_report)

    w = sub.add_parser("serve", help="dashboard web lokal")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8080)
    w.set_defaults(func=cmd_serve)

    cp = sub.add_parser("capture", help="simpan XML+screenshot layar HP saat ini")
    cp.add_argument("--out", default="captures")
    cp.add_argument("--name", default="screen")
    cp.add_argument("-m", "--marketplace", choices=list(REGISTRY), help="sekalian uji parser")
    cp.add_argument("--page", choices=["product", "reviews", "variants", "offers"])
    cp.set_defaults(func=cmd_capture)

    px = sub.add_parser("parse-xml", help="uji parser pada file XML uiautomator")
    px.add_argument("file")
    px.add_argument("--png", help="screenshot layar yang sama: dibaca dengan OCR bila XML tanpa teks (Tokopedia)")
    px.add_argument("-m", "--marketplace", choices=list(REGISTRY), default="shopee")
    px.add_argument("--page", choices=["product", "reviews", "variants", "offers"],
                    help="uji parser model lain (halaman produk, ulasan, panel varian, voucher toko)")
    px.set_defaults(func=cmd_parse_xml)

    from .jobs import JOB_NAMES
    sub.add_parser("jobs", help="daftar model & jumlah target di config").set_defaults(func=cmd_jobs)
    for job, name in JOB_NAMES.items():
        jp = sub.add_parser(job, help=name)
        jsub = jp.add_subparsers(dest="action", required=True)
        jc = jsub.add_parser("collect", help="ambil data dari HP")
        jc.add_argument("-m", "--marketplace", choices=mps, default="all")
        jc.add_argument("--target", nargs="*", help="hanya target dengan key ini")
        jc.add_argument("--max-targets", type=int)
        jc.add_argument("--dry-run", action="store_true", help="tampilkan target tanpa menyentuh HP")
        jc.add_argument("--force", action="store_true", help="abaikan masa jeda setelah CAPTCHA (setelah dicek manual)")
        if job == "promo":
            jc.add_argument("--only-moments", action="store_true",
                            help="hanya jalan pada tanggal kembar / tanggal gajian")
        jc.set_defaults(func=cmd_job_collect, job=job, only_moments=False)
        for action in ("report", "csv"):
            jr = jsub.add_parser(action, help="laporan HTML" if action == "report" else "ekspor CSV per tabel")
            jr.add_argument("-m", "--marketplace", choices=mps, default="all")
            jr.add_argument("--days", type=int, default=30 if job != "shelf" else 14)
            jr.add_argument("--out")
            jr.set_defaults(func=cmd_job_report, job=job)
        if job == "reviews":
            for action in ("classify", "reclassify"):
                jsub.add_parser(action, help="klasifikasi ulasan yang belum / semua ulang").set_defaults(
                    func=cmd_reviews_classify)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
