"""Model 1 — Review & Pain-Point Mining.

Per produk target: buka halaman produk -> daftar ulasan -> filter bintang 1, 2, 3 -> baca 1–2 layar per
bintang. Simpan teks ulasan + varian yang dibeli + tanggal (TANPA nama pengulas), lalu petakan keluhan
(rusak, ukuran, warna beda, pengiriman, palsu, ...) dengan aturan offline atau Claude (opsional).

Beban HP sangat rendah: tiap produk dipindai ulang paling cepat `rescan_days` hari sekali, dan jatah
halaman harian model ini dibatasi `daily_page_cap`, sehingga 30 produk tersebar dalam beberapa hari.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from ..classify import CATEGORY_KEYS, OTHER, RuleClassifier, category_label, make_classifier
from ..jobstore import insert_review, mark_target, rows_as_dicts, target_last_done
from ..marketplaces import NavigationError, NavStep
from ..pages import (_any, _rx, _scroll_area, expand_zone, is_review_end, merge_review_parts, next_review_scroll,
                     parse_product_page, parse_reviews, review_blocks, review_ratings)
from ..session import BaseSession, RunResult, StoreResult, Target, is_forbidden_label
from ..storage import iso, parse_iso
from ..uixml import Bounds, UiNode, all_labels


# Shopee menulis tanggal ulasan tahun berjalan tanpa tahun ("06 Mei"); tahun lalu dengan tahun ("06 Mei 2025").
_NO_YEAR = re.compile(r"^\d{1,2}\s+[A-Za-z]+\.?$")


class ReviewSession(BaseSession):
    job = "reviews"
    target_noun = "produk"

    def __init__(self, *a, classifier=None, **kw):
        super().__init__(*a, **kw)
        self.classifier = classifier or make_classifier(self.job_cfg)
        self.stars = [int(s) for s in self.job_opt("stars", [1, 2, 3])]
        self.pages_per_star = int(self.job_opt("pages_per_star", 2))
        self.rescan_days = float(self.job_opt("rescan_days", 7))
        self._ready: Any = None             # bacaan layar yang sudah siap untuk halaman pertama daftar ulasan

    def content_count(self, root, cards) -> int:
        # Halaman produk/ulasan bukan daftar kartu: hitung blok ulasan + teks panjang sebagai "konten".
        return len(cards) + sum(1 for n in root.texts() if len(n.label) >= 25)

    def order_targets(self, targets: list[Target]) -> list[Target]:
        done = target_last_done(self.db, self.job, self.plugin.name)
        now = self.clock()
        due = [t for t in targets
               if t.key not in done or (now - parse_iso(done[t.key])).total_seconds() >= self.rescan_days * 86400 - 3600]
        return sorted(due, key=lambda t: done.get(t.key, ""))

    def _tap_star(self, target: Target, n: int):
        pat = self.plugin.ui_get("star_filter").format(n=n)
        for attempt in range(self.pages_per_star + 2):
            obs = self.observe(target, f"star{n}_find{attempt}", screenshot=False)
            if self.tap_text(obs.root, pat):
                return True
            if attempt == 0:
                continue
            self.scroll_up()
        return False

    @staticmethod
    def _step(spec: dict, n: Optional[int] = None) -> NavStep:
        d = {k: (v.format(n=n) if isinstance(v, str) and n is not None else v) for k, v in spec.items()}
        return NavStep(**d)

    def _labels_of(self, root, step: NavStep) -> Optional[tuple[str, ...]]:
        node = self.find_step(root, step)
        return None if node is None else tuple(n.label for n in node.walk() if n.label)

    def _select_stars(self, target: Target, spec: dict, ns: list[int], first: bool) -> bool:
        """Filter bintang berupa popup/lembar: buka, pilih bintang `ns`, konfirmasi. Pilihan tunggal (Shopee,
        Blibli): satu bintang per kali; pilihan ganda (`multi`, Tokopedia): semua bintang sekaligus.
        Tombol filternya di atas daftar: setelah daftar digulir, gulir balik ke atas sampai tampil lagi.
        True bila filter terpasang: tulisan tombol filternya berubah ("Bintang · Semua" -> "1 Bintang (59)",
        "Rating" -> "3 Rating"), atau, dengan `verify = "rating"` (tulisan tombolnya tetap, Blibli), semua
        ulasan yang tampil berbintang `ns`."""
        ui = self.plugin.full_ui
        opener = self._step(spec["open"])
        # Bacaan untuk mencari tombol filter (gulir balik ke atas) dan popup tidak dihitung ke kuota halaman:
        # isinya sudah termuat, tidak ada permintaan baru ke marketplace. Satu bacaan tetap lewat observe()
        # (pengaman CAPTCHA/login + bukti mentah).
        screen = (self.wait_ready(lambda r, cards: self.find_step(r, opener) is not None) if first else None) \
            or self._read_screen()
        tries = 0
        while (screen.root is None or self.find_step(screen.root, opener) is None) and tries < self.pages_per_star + 2:
            tries += 1
            self.scroll_up()
            screen = self._read_screen()
        obs = self.observe(target, f"star{''.join(str(n) for n in ns)}_open", screenshot=False, screen=screen)
        before = self._labels_of(obs.root, opener)
        if before is None or not self.tap_step(obs.root, opener):
            return False
        picks = [self._step(spec["pick"], n) for n in ns]
        screen = self.wait_ready(lambda r, cards: self.find_step(r, picks[0]) is not None, timeout_s=10) \
            or self._read_screen()
        for i, pick in enumerate(picks):
            if i:
                screen = self._read_screen()    # pilihan sebelumnya bisa mengubah lembarnya (muncul "Reset")
            if screen.root is None or not self.tap_step(screen.root, pick):
                self.back()                     # tutup popup
                return False
        # Baca ulang sebelum mengetuk konfirmasi: bila popup sudah menutup sendiri, posisi tombol OK yang lama
        # bisa jatuh di bilah Beli di bawah daftar.
        now = self._read_screen()
        if now.root is not None and self.find_step(now.root, picks[-1]) is not None:
            if not self.tap_step(now.root, self._step(spec["confirm"])):
                self.back()
                return False

        def applied(r: UiNode) -> bool:
            if spec.get("verify") == "rating":
                if self.find_step(r, picks[-1]) is not None:
                    return False                # lembarnya masih terbuka
                stars = review_ratings(r, ui)
                return all(s in ns for s in stars) if stars else is_review_end(r, ui)
            return self._labels_of(r, opener) not in (None, before)

        # daftar dimuat ulang: tunggu filternya terlihat terpasang dan ulasan pertamanya (atau tanda kosong) tampil
        screen = self.wait_ready(lambda r, cards: applied(r) and (self._list_shown(r) or is_review_end(r, ui)),
                                 timeout_s=15) or self._read_screen()
        if screen.root is None:
            return False
        if applied(screen.root):
            self._ready = screen
            return True
        if self.find_step(screen.root, picks[-1]) is not None:
            self.back()                         # popup masih terbuka (OK tidak terketuk): tutup dulu
        return False

    def _list_shown(self, root) -> bool:
        ui = self.plugin.full_ui
        date_rx = _rx(ui["review_date"])
        card_rx = _rx(ui["review_card_id"]) if ui.get("review_card_id") else None
        return any((card_rx is not None and n.resource_id and card_rx.search(n.resource_id))
                   or (n.label and date_rx.search(n.label)) for n in root.walk())

    def _full_date(self, date: Optional[str]) -> Optional[str]:
        """Lengkapi tanggal tanpa tahun dengan tahun berjalan (waktu lokal), supaya ulasan yang sama tetap satu
        baris saat aplikasi mulai menulis tahunnya (kunci deduplikasi memuat tanggal)."""
        if date and _NO_YEAR.match(date.strip()):
            return f"{date.strip()} {self.clock().astimezone(ZoneInfo(self.cfg.limits.timezone)).year}"
        return date

    @staticmethod
    def _seen(text: str, seen_texts: set[str]) -> bool:
        """Sudah pernah dibaca: teks sama persis, atau potongan dari ulasan yang sudah dibaca utuh (kartu yang
        sebagian masih terlihat di atas daftar setelah digulir)."""
        return text in seen_texts or (len(text) >= 20 and any(text in t for t in seen_texts))

    def _expand_targets(self, root: UiNode) -> list[Bounds]:
        """Titik ketuk "Selengkapnya" di dalam ulasan yang aman: tombol review_expand (Tokopedia web), atau ujung
        kanan baris terakhir teks yang berakhiran review_expand_inline (Blibli). Seluruhnya di dalam daftar dan
        tidak tertumpuk bilah melayang/menempel (review_overlays: bilah filter, "back to top", "Paling membantu")
        atau tombol transaksi (bilah Beli) yang letaknya di luar ulasan."""
        ui = self.plugin.full_ui
        rx = _rx(ui["review_expand"]) if ui.get("review_expand") else None
        inline_rx = _rx(ui["review_expand_inline"]) if ui.get("review_expand_inline") else None
        blocks = review_blocks(root, ui)
        inside = {id(n) for b, _, _ in blocks for n in b.walk()}
        covers = [n.bounds for n in root.walk() if id(n) not in inside and n.label
                  and (is_forbidden_label(n.label) or _any(ui.get("review_overlays"), n.label))]
        out = []
        for block, _, _ in blocks:
            area = _scroll_area(block)
            for n in block.texts():
                if rx is not None and rx.search(n.label):
                    b = n.bounds
                elif inline_rx is not None and inline_rx.search(n.label):
                    b = expand_zone(n.bounds)
                else:
                    continue
                if area is not None and (b.top < area.top + 4 or b.bottom > area.bottom - 4):
                    continue
                if not any(b.left < c.right and c.left < b.right and b.top < c.bottom and c.top < b.bottom
                           for c in covers):
                    out.append(b)
        return out

    def _drag_area(self, root: Optional[UiNode], area: Optional[Bounds]) -> Optional[Bounds]:
        """Bagian daftar yang aman disentuh saat menyeret: di atas tombol melayang di bawah (bilah Beli, "back to
        top", "Paling membantu") dan di bawah bilah yang menempel di atas (filter). Daftar yang tidak tertutup
        apa pun (Shopee: bilah Beli di luar daftar) tidak berubah."""
        if area is None or root is None:
            return area
        ui = self.plugin.full_ui
        inside = {id(n) for b, _, _ in review_blocks(root, ui) for n in b.walk()}
        top, bottom = area.top, area.bottom
        mid = (area.top + area.bottom) // 2
        for n in root.walk():
            if id(n) in inside or not n.label or not (is_forbidden_label(n.label)
                                                      or _any(ui.get("review_overlays"), n.label)):
                continue
            b = n.bounds
            if b.bottom <= area.top or b.top >= area.bottom:
                continue
            if b.top >= mid:
                bottom = min(bottom, b.top)
            elif b.bottom <= mid:
                top = max(top, b.bottom)
        return Bounds(area.left, top, area.right, bottom) if bottom - top >= 300 else area

    def _expand_reviews(self, screen):
        """Ketuk tombol "Selengkapnya" yang aman di layar (dari bawah ke atas, supaya tombol yang belum diketuk
        tidak bergeser), lalu kembalikan None agar layar dibaca ulang. Teksnya terbuka di tempat (halaman yang
        sama, tanpa permintaan baru), jadi tidak dihitung ke kuota halaman."""
        if screen is None or screen.root is None:
            screen = self._read_screen()
        if screen.root is None:
            return screen
        targets = self._expand_targets(screen.root)
        for b in sorted(targets, key=lambda b: -b.top):
            x, y = self.pacer.jitter_point(b)
            self.device.tap(x, y)
            self.pacer.wait()
        return None if targets else screen

    def _read_list(self, target: Target, title: str, label: str, pages: int, seen_texts: set[str],
                   keep: Callable[[Any], bool], default_rating: Optional[int] = None) -> int:
        """Baca daftar ulasan layar demi layar, simpan yang lolos `keep`. Kembalikan jumlah ulasan baru.

        Gulir per ulasan (next_review_scroll + drag_scroll): ulasan yang belum utuh dibawa ke atas daftar
        sehingga bintang, varian, dan teksnya terbaca lengkap. Teks yang dipotong ("Selengkapnya", Tokopedia web)
        dibuka dulu; bila tombolnya masih tertutup bilah melayang, ulasannya dibaca di layar berikutnya setelah
        digulir ke tengah. Berhenti bila ada tanda akhir daftar, layar tidak berubah lagi setelah digulir, atau
        dua layar berturut-turut tanpa ulasan baru (layar pertama Shopee bisa tanpa ulasan utuh: galeri video &
        tombol kata kunci di atas daftar)."""
        ui = self.plugin.full_ui
        expand = bool(ui.get("review_expand") or ui.get("review_expand_inline"))
        saved = stale = 0
        last: Optional[tuple[str, ...]] = None
        pending = None                      # kartu lebih tinggi dari daftar: bagian atasnya, menunggu sambungan
        if self._ready is not None and self._ready.root is not None \
                and not parse_reviews(self._ready.root, ui, default_rating=default_rating):
            # Layar pertama setelah filter belum memuat kartu utuh (galeri video & kata kunci di atas daftar):
            # bawa kartu pertama ke atas daftar dulu, baru layar yang dihitung & disimpan.
            dist, area = next_review_scroll(self._ready.root, [], ui)
            if dist is not None:
                self.drag_scroll(dist, self._drag_area(self._ready.root, area))
                self._ready = None
        for page in range(pages):
            screen, self._ready = (self._ready, None) if page == 0 else (None, None)
            if expand:
                screen = self._expand_reviews(screen)
            obs = self.observe(target, f"{label}_p{page}", screen=screen)
            items = parse_reviews(obs.root, ui, default_rating=default_rating, partial=True)
            items, pending = self._stitch(items, pending)
            # Teks terpotong yang tombolnya belum bisa diketuk (di bagian bawah daftar, tertutup bilah Beli atau
            # "back to top"): ulasan itu dan sesudahnya dibaca lagi setelah digulir. Yang sudah di bagian atas
            # tapi tetap terpotong disimpan apa adanya (tidak menunggu tanpa akhir).
            hold = next((r for r in items if r.more is not None and r.area is not None
                         and r.bounds.top - r.area.top > r.area.height * 0.4), None)
            fresh = 0
            for r in items:
                if hold is not None and r.bounds.top >= hold.bounds.top:
                    continue
                if self._seen(r.text, seen_texts):
                    continue
                seen_texts.add(r.text)
                fresh += 1
                if keep(r) and insert_review(self.db, self.run_id, self.plugin.name, target.key, title,
                                             target.category, self.clock(), r.rating, r.variant,
                                             self._full_date(r.date), r.text, obs.shot, r.bounds.as_str()):
                    saved += 1
            self.db.commit()
            shown = tuple(n.label for n in obs.root.texts())
            stale = 0 if fresh or pending is not None or hold is not None else stale + 1
            if is_review_end(obs.root, ui) and hold is None or shown == last or stale >= 2 or page == pages - 1:
                break
            last = shown
            if hold is not None:
                area: Optional[Bounds] = hold.area
                dist: Optional[int] = hold.bounds.top - hold.area.top - int(hold.area.height * 0.3)
            else:
                dist, area = next_review_scroll(obs.root, items, ui)
            if dist is None:
                dist = int((area.height if area else self.device.screen_size()[1] * 0.75) * 0.75)
            self.drag_scroll(dist, self._drag_area(obs.root, area))
        return saved

    @staticmethod
    def _stitch(items: list, pending):
        """Pilah hasil baca kartu (partial=True): kartu utuh disimpan; kartu yang terpotong di bawah dibaca setelah
        digulir ke atas, KECUALI sudah di puncak daftar (lebih tinggi dari daftar): bagian atasnya disimpan
        sebagai `pending` lalu disambung dengan kartu pertama yang terpotong di atas pada layar berikutnya."""
        out: list = []
        nxt = None
        for r in items:
            near_top = r.area is not None and r.bounds.top - r.area.top < 72
            if r.cut in ("top", "both") and pending is not None:
                r, pending = merge_review_parts(pending, r), None
            if r.cut == "both" or (r.cut == "bottom" and near_top):
                nxt = r                         # masih berlanjut di bawah daftar
            elif r.cut == "bottom":
                continue                        # dibaca utuh setelah digulir ke atas
            elif r.date or r.cut == "":
                out.append(r)
        if pending is not None and pending.date:    # sambungannya tidak ketemu: simpan seadanya
            out.append(pending)
        return out, nxt

    def _goto_reviews(self, target: Target, steps: list[NavStep]) -> bool:
        """Dari halaman produk ke daftar ulasan (seperti run_nav). False = produk belum punya ulasan produk: tanda
        review_none (Blibli "Ulasan lain buat seller ini") tampil sebelum tombol ulasannya ketemu."""
        none = self.plugin.ui_get("review_none") or []
        for i, step in enumerate(steps):
            obs = self.observe(target, f"toreviews{i}")
            tries = 0
            while not self.tap_step(obs.root, step):
                if none and any(_any(none, n.label) for n in obs.root.texts()):
                    return False
                if tries >= step.scrolls:
                    if step.optional:
                        break
                    raise NavigationError(f"Tidak menemukan '{step.pattern}' ({step.note}). "
                                          f"Lihat XML mentah lalu sesuaikan langkah navigasi di config.")
                tries += 1
                self.scroll_search()
                obs = self.observe(target, f"toreviews{i}s{tries}")
        return True

    def _page_title(self, root: UiNode) -> Optional[str]:
        pat = self.plugin.ui_get("review_title")
        if not pat:
            return None
        rx = _rx(pat)
        for n in root.texts():
            m = rx.search(n.label)
            if m:
                return m.group(1).strip()
        return None

    def process(self, target: Target) -> StoreResult:
        self.plugin.validate_url(target.url)
        ui = self.plugin.full_ui
        star_spec = self.plugin.ui_get("star_select")
        review_url = self.plugin.ui_get("review_url")
        if review_url:
            # Daftar ulasan dibuka langsung (Tokopedia: halaman web <produk>/review di dalam aplikasi)
            self.open(review_url.format(url=target.url.split("?")[0].rstrip("/")))
            opener = self._step(star_spec["open"]) if star_spec else None
            screen = self.wait_ready(lambda r, cards: self._list_shown(r) or is_review_end(r, ui)
                                     or (opener is not None and self.find_step(r, opener) is not None))
            obs = self.observe(target, "reviews", screen=screen)
            title = self.extractor.clean_title(self._page_title(obs.root) or "") or target.name
        else:
            self.open(target.url)
            review_steps = self.plugin.ui_steps("review_open")
            # halaman produk termuat (HP murah: beberapa detik): cukup banyak teks, atau tombol ulasan sudah tampil
            screen = self.wait_ready(lambda r, cards: len(all_labels(r)) >= 10
                                     or any(self.find_step(r, s) is not None for s in review_steps))
            obs = self.observe(target, "product", screen=screen)
            info = parse_product_page(obs.root, ui)
            # judul bersih dari sisa lencana (Shopee: "0Tas Selempang ..." -> "Tas Selempang ...")
            title = self.extractor.clean_title(info.title or "") or target.name
            if not self._goto_reviews(target, review_steps):
                mark_target(self.db, self.job, self.plugin.name, target.key, self.clock(), "ok",
                            {"title": title, "new_reviews": 0, "star_filter": None, "no_reviews": True})
                return StoreResult(target, cards=0, pages=self.pages, detail="belum ada ulasan produk")
        self._ready = None
        seen_texts: set[str] = set()
        top = max(self.stars)
        saved = 0
        if star_spec and star_spec.get("multi"):
            # Pilihan ganda (Tokopedia): semua bintang sekaligus, satu daftar; bintang tiap ulasan dari kartunya.
            filters_ok = self._select_stars(target, star_spec, self.stars, first=True)
            if filters_ok:
                saved += self._read_list(target, title, "stars", self.pages_per_star * len(self.stars), seen_texts,
                                         keep=lambda r: r.rating is not None and r.rating <= top)
        elif star_spec:
            # Popup bintang pilihan tunggal (Shopee, Blibli): satu bintang per kali; rating tiap ulasan dibaca dari
            # kartunya (ikon/RatingBar).
            ok = 0
            for i, n in enumerate(self.stars):
                if not self._select_stars(target, star_spec, [n], first=i == 0):
                    self.db.log_event(self.run_id, "warn", "star_filter_missing",
                                      f"{target.key}: filter {n} bintang tidak terpasang", self.clock())
                    continue
                ok += 1
                saved += self._read_list(target, title, f"star{n}", self.pages_per_star, seen_texts,
                                         keep=lambda r: r.rating is not None and r.rating <= top, default_rating=n)
            filters_ok = ok > 0
        else:
            filters_ok = True
            for n in self.stars:
                if not self._tap_star(target, n):
                    filters_ok = False
                    break
                saved += self._read_list(target, title, f"star{n}", self.pages_per_star, seen_texts,
                                         keep=lambda r: True, default_rating=n)
        if not filters_ok:
            # Filter bintang tidak ditemukan: baca daftar apa adanya dan simpan hanya ulasan berbintang rendah.
            self.db.log_event(self.run_id, "warn", "star_filter_missing",
                              f"{target.key}: filter bintang tidak ketemu/terpasang; membaca daftar tanpa filter",
                              self.clock())
            saved += self._read_list(target, title, "all", self.pages_per_star * len(self.stars), seen_texts,
                                     keep=lambda r: bool(r.rating) and r.rating <= top)
        mark_target(self.db, self.job, self.plugin.name, target.key, self.clock(), "ok",
                    {"title": title, "new_reviews": saved, "star_filter": filters_ok})
        return StoreResult(target, cards=saved, pages=self.pages)

    def after_run(self, result: RunResult) -> None:
        classify_pending(self.db, self.classifier, self.run_id)


def classify_pending(db, classifier, run_id: Optional[int] = None) -> int:
    """Isi kolom categories untuk ulasan yang belum diklasifikasi. Kembalikan jumlahnya."""
    sql = "SELECT id, text, variant FROM reviews WHERE categories IS NULL"
    params: list[Any] = []
    if run_id is not None:
        sql += " AND run_id = ?"
        params.append(run_id)
    rows = db.query(sql, params)
    if not rows:
        return 0
    cats = classifier.classify([{"text": r[1], "variant": r[2]} for r in rows])
    used = getattr(classifier, "name", "rules")
    fb = getattr(classifier, "used_fallback", 0)
    for (rid, _, _), c in zip(rows, cats):
        db.execute("UPDATE reviews SET categories=?, classifier=? WHERE id=?",
                   (json.dumps(c), used if not fb else f"{used}+rules", rid))
    db.commit()
    return len(rows)


def reclassify_all(db, classifier) -> int:
    db.execute("UPDATE reviews SET categories=NULL")
    db.commit()
    return classify_pending(db, classifier)


# ====================================================================== analisis
@dataclass
class ProductComplaints:
    marketplace: str
    target_key: str
    title: str
    category: str
    total: int
    by_star: dict[int, int]
    counts: dict[str, int]
    top_variants: list[tuple[str, int]]
    examples: dict[str, list[str]] = field(default_factory=dict)
    last_seen: str = ""

    @property
    def top_issue(self) -> str:
        real = {k: v for k, v in self.counts.items() if k != OTHER}
        return max(real, key=real.get) if real else OTHER


def complaint_map(db, since: Optional[dt.datetime] = None, marketplace: Optional[str] = None,
                  examples_per_cat: int = 2) -> list[ProductComplaints]:
    sql = "SELECT * FROM reviews WHERE 1=1"
    params: list[Any] = []
    if since:
        sql += " AND captured_at >= ?"
        params.append(iso(since))
    if marketplace:
        sql += " AND marketplace = ?"
        params.append(marketplace)
    rows = rows_as_dicts(db, sql + " ORDER BY captured_at DESC", params)
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["marketplace"], r["target_key"])].append(r)
    rules = RuleClassifier()
    out: list[ProductComplaints] = []
    for (mp, key), rs in groups.items():
        counts: Counter = Counter()
        examples: dict[str, list[str]] = defaultdict(list)
        variants: Counter = Counter()
        stars: Counter = Counter()
        for r in rs:
            cats = json.loads(r["categories"]) if r["categories"] else rules.classify_text(r["text"] or "")
            for c in cats:
                counts[c] += 1
                if len(examples[c]) < examples_per_cat:
                    examples[c].append((r["text"] or "")[:160])
            if r["variant"]:
                variants[r["variant"]] += 1
            if r["rating"]:
                stars[int(r["rating"])] += 1
        out.append(ProductComplaints(mp, key, rs[0]["product_title"] or key, rs[0]["category"] or "", len(rs),
                                     dict(stars), dict(counts), variants.most_common(3), dict(examples),
                                     max(r["captured_at"] for r in rs)))
    out.sort(key=lambda p: -p.total)
    return out


def category_summary(products: list[ProductComplaints]) -> dict[str, dict[str, Any]]:
    """Gabungan per kategori produk: keluhan dominan = celah yang bisa dijawab produk/listing kita."""
    agg: dict[str, Counter] = defaultdict(Counter)
    totals: Counter = Counter()
    for p in products:
        cat = p.category or "(tanpa kategori)"
        agg[cat].update(p.counts)
        totals[cat] += p.total
    return {cat: {"total": totals[cat],
                  "issues": [(k, v, v / totals[cat]) for k, v in agg[cat].most_common() if totals[cat]]}
            for cat in agg}


def to_rows(products: list[ProductComplaints]) -> list[dict[str, Any]]:
    rows = []
    for p in products:
        row = {"marketplace": p.marketplace, "produk": p.title, "kategori": p.category, "ulasan_1_3": p.total,
               "keluhan_utama": category_label(p.top_issue),
               "varian_terbanyak": "; ".join(f"{v} ({n})" for v, n in p.top_variants)}
        for k in CATEGORY_KEYS:
            row[k] = p.counts.get(k, 0)
        rows.append(row)
    return rows
