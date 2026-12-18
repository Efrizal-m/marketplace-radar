"""OCR untuk aplikasi yang tidak mengekspos teks ke aksesibilitas (Tokopedia 45.x).

Simulator: dump hanya berisi kotak (teks & content-desc dikosongkan), teksnya "dibaca" OCR tiruan dari XML
lengkap simulator. Judul panjang dipecah jadi 2 baris seperti di layar asli, lalu harus tergabung lagi.
"""
import os
import re
from io import BytesIO

import pytest
from fakeapp import FakeDevice
from helpers import Clock, make_cfg, make_collector, store
from PIL import Image
from test_collector_tokopedia_blibli import TOPED_URL, toped_products

from radar.cards import extract_cards
from radar.marketplaces import get_plugin
from radar.ocr import OcrLine, OcrOptions, augment, default_breaker, image_masks, merge_paragraphs, parse_tsv
from radar.uixml import Bounds, parse_dump, to_xml


def _png() -> bytes:
    img = Image.new("RGB", (108, 240), "white")
    for x in range(0, 108, 6):
        for y in range(240):
            img.putpixel((x, y), (40, 160, 80))
    buf = BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


PNG = _png()


class NoTextDevice(FakeDevice):
    """Seperti Tokopedia 45.x: dump hanya berisi kotak; teksnya hanya ada di screenshot."""
    full_xml = ""

    def dump_ui(self):
        self.full_xml = super().dump_ui()
        return re.sub(r' (text|content-desc)="[^"]*"', r' \1=""', self.full_xml)

    def screencap(self):
        return PNG


class FakeOcr:
    """'Membaca' screenshot dari XML lengkap simulator; judul panjang jadi 2 baris seperti di layar asli."""

    def __init__(self, dev, ok=True):
        self.dev, self.ok = dev, ok
        self.calls = 0
        self.masks: list[list[Bounds]] = []

    def available(self):
        return self.ok

    def read(self, png, masks=()):
        assert png == PNG
        self.calls += 1
        self.masks.append(list(masks))
        lines = []
        for n in parse_dump(self.dev.full_xml).texts():
            b, words = n.bounds, n.label.split()
            if len(n.label) > 30 and len(words) > 3:
                half, mid = len(words) // 2, (b.top + b.bottom) // 2
                lines += [OcrLine(" ".join(words[:half]), Bounds(b.left, b.top, b.right, mid), 93),
                          OcrLine(" ".join(words[half:]), Bounds(b.left, mid, b.right - 40, b.bottom), 91)]
            else:
                lines.append(OcrLine(n.label, b, 95))
        return lines


def test_tokopedia_without_accessibility_text_is_read_by_ocr(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = NoTextDevice("tokopedia", {TOPED_URL: ("Toko Botol Kita", toped_products())})
    col, db = make_collector(cfg, dev, "tokopedia", Clock())
    col.ocr = ocr = FakeOcr(dev)
    res = col.run([store("tokopedia", "botolkita", TOPED_URL)])
    assert res.status == "ok", res
    # tombol ditemukan lewat teks OCR, tap jatuh di tombol yang benar
    assert [t[2] for t in dev.taps] == ["Produk", "Urutkan", "Terbaru", "Terapkan"]
    rows = db.query("SELECT p.title, s.sold, s.sold_lower_bound, s.price FROM snapshots s "
                    "JOIN products p ON p.id = s.product_id ORDER BY s.rank")
    assert [r[0] for r in rows] == [p.title for p in toped_products()]   # judul 2 baris digabung lagi
    assert rows[0][1:] == (10, 1, 61000) and rows[2][1] is None
    # gambar produk ditutup sebelum OCR; pohon + teks OCR disimpan untuk parse-xml tanpa HP
    assert ocr.calls >= res.pages and any(ocr.masks)
    raw = [f for _, _, fs in os.walk(cfg.storage.raw_dir) for f in fs]
    assert any(f.endswith("_p1_ocr.xml") for f in raw) and any(f.endswith("_p1.xml") for f in raw)


def test_tokopedia_with_accessibility_text_skips_ocr(tmp_path):
    # aplikasi versi lama / bila Tokopedia mengekspos teks lagi: mode "auto" tidak menjalankan OCR
    dev = FakeDevice("tokopedia", {TOPED_URL: ("Toko Botol Kita", toped_products())})
    col, _ = make_collector(make_cfg(tmp_path), dev, "tokopedia", Clock())
    col.ocr = ocr = FakeOcr(dev)
    assert col.run([store("tokopedia", "botolkita", TOPED_URL)]).status == "ok"
    assert ocr.calls == 0


def test_missing_tesseract(tmp_path):
    cfg = make_cfg(tmp_path)
    dev = NoTextDevice("tokopedia", {TOPED_URL: ("Toko Botol Kita", toped_products())})
    col, db = make_collector(cfg, dev, "tokopedia", Clock())
    col.ocr = FakeOcr(dev, ok=False)
    res = col.run([store("tokopedia", "botolkita", TOPED_URL)])
    # mode auto: baru ketahuan saat layar tanpa teks -> toko dilewati dengan alasan jelas, bukan henti 48 jam
    assert res.status == "ok" and res.stores[0].status == "skipped" and "tesseract" in res.stores[0].detail
    assert db.query("SELECT COUNT(*) FROM events WHERE level='hard_stop'")[0][0] == 0
    # mode always: run tidak dimulai sama sekali
    col2, _ = make_collector(cfg, dev, "tokopedia", Clock(), db=db)
    col2.ocr, col2.ocr_opts = FakeOcr(dev, ok=False), OcrOptions.from_dict({"mode": "always"})
    res2 = col2.run([store("tokopedia", "botolkita", TOPED_URL)])
    assert res2.status == "skipped" and "tesseract" in res2.note


def test_parse_tsv_groups_words_splits_wide_gaps_and_drops_low_confidence():
    head = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    rows = [
        (4, 1, 1, 1, 1, 0, 45, 514, 300, 17, -1, ""),            # level 4 (baris) diabaikan
        (5, 1, 1, 1, 1, 1, 45, 514, 92, 17, 92, "Untukmu"),
        (5, 1, 1, 1, 1, 2, 213, 514, 76, 17, 93, "Terlaris"),     # celah 76 px > 1,6 x tinggi: node terpisah
        (5, 1, 2, 1, 1, 1, 358, 572, 140, 18, 94, "RIMBAWAN"),
        (5, 1, 2, 1, 1, 2, 505, 572, 70, 18, 96, "Official"),     # celah 7 px: satu baris
        (5, 1, 3, 1, 1, 1, 321, 1522, 30, 8, 32, "AK"),           # baris terpotong di tepi layar
        (5, 1, 3, 1, 1, 2, 369, 1520, 98, 15, 40, "tarinal"),
    ]
    tsv = head + "\n" + "\n".join("\t".join(map(str, r)) for r in rows)
    lines = parse_tsv(tsv, min_conf=60)
    assert [ln.text for ln in lines] == ["Untukmu", "Terlaris", "RIMBAWAN Official"]
    assert lines[2].bounds.as_str() == "[358,572][575,590]" and lines[2].conf == 95
    # gambar diperbesar 2x untuk OCR: kotak dikembalikan ke koordinat layar
    assert parse_tsv(tsv, scale=2.0, min_conf=60)[2].bounds.as_str() == "[179,286][288,295]"


def _ln(text, l, t, r, b):
    return OcrLine(text, Bounds(l, t, r, b))


def test_merge_title_lines_but_not_badges_prices_or_side_by_side_words():
    br = default_breaker(get_plugin("tokopedia").card_rules.ignore_patterns)
    lines = [_ln("RIMBAWAN Official - Hand", 358, 572, 650, 590),
             _ln("Warmer Penghangat Tangan Natural ...", 295, 608, 693, 630),
             _ln("Bisa COD | Lebih hemat s.d. 8%", 302, 645, 568, 673),
             _ln("4.8 © 96,5 rb terjual online", 319, 682, 540, 700),
             _ln("Rp9.900", 294, 751, 366, 769),
             _ln("Rp8.000", 295, 793, 419, 819),
             _ln("Untukmu", 45, 514, 137, 531), _ln("Terlaris", 213, 514, 289, 531)]
    assert [p.text for p in merge_paragraphs(lines, br)] == [
        "Untukmu", "Terlaris", "RIMBAWAN Official - Hand Warmer Penghangat Tangan Natural ...",
        "Bisa COD | Lebih hemat s.d. 8%", "4.8 © 96,5 rb terjual online", "Rp9.900", "Rp8.000"]


# Kartu Tokopedia 45.4 seperti dump asli: kotak kartu, gambar ("product cover image"), ikon, tombol keranjang.
TOPED_TREE = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node text="" class="android.widget.FrameLayout" package="com.tokopedia.tkpd" content-desc="" bounds="[0,0][720,1600]">
 <node text="" class="android.widget.LinearLayout" package="com.tokopedia.tkpd" content-desc="" bounds="[0,496][720,550]" />
 <node text="" class="android.view.ViewGroup" package="com.tokopedia.tkpd" content-desc="" bounds="[21,565][699,822]">
  <node text="" class="android.view.ViewGroup" package="com.tokopedia.tkpd" content-desc="product cover image" bounds="[21,565][278,822]" />
  <node text="" class="android.widget.ImageView" package="com.tokopedia.tkpd" content-desc="" bounds="[294,678][317,701]" />
  <node text="" class="android.view.ViewGroup" package="com.tokopedia.tkpd" content-desc="add to cart button" bounds="[638,761][699,822]">
   <node text="" class="android.widget.ImageView" package="com.tokopedia.tkpd" content-desc="" bounds="[651,774][685,809]" />
  </node>
 </node>
 <node text="" class="android.view.ViewGroup" package="com.tokopedia.tkpd" content-desc="" bounds="[21,845][699,1102]">
  <node text="" class="android.view.ViewGroup" package="com.tokopedia.tkpd" content-desc="product cover image" bounds="[21,845][278,1102]" />
 </node>
</node></hierarchy>"""


def test_ocr_lines_become_text_nodes_and_a_card():
    plugin = get_plugin("tokopedia")
    root = parse_dump(TOPED_TREE)
    opts = plugin.ocr_options
    assert opts.needed(root) is True                                    # tidak ada node bertext sama sekali
    masks = {b.as_str() for b in image_masks(root, opts)}
    assert {"[21,565][278,822]", "[294,678][317,701]", "[651,774][685,809]"} <= masks
    br = default_breaker(plugin.card_rules.ignore_patterns)
    added = augment(root, [_ln("Untukmu", 45, 514, 137, 531), _ln("Terbaru", 364, 514, 442, 531),
                           _ln("RIMBAWAN Official - Hand", 358, 572, 650, 590),
                           _ln("Warmer Penghangat Tangan Natural ...", 295, 608, 693, 630),
                           _ln("Bisa COD | Lebih hemat s.d. 8%", 302, 645, 568, 673),
                           _ln("4.8 © 96,5 rb terjual online", 319, 682, 540, 700),
                           _ln("Rp9.900", 294, 751, 366, 769), _ln("Rp8.000", 295, 793, 419, 819),
                           _ln("[CREATOR'S PICK] RIMBAWAN", 360, 851, 691, 874),
                           _ln("Official - Dompet Kulit Pria Series No...", 295, 887, 686, 910),
                           _ln("4.8 © 203,1 rb terjual online", 319, 962, 551, 980),
                           _ln("Rp9.900", 295, 1073, 397, 1099)], br)
    assert added == 10                                                   # judul 2 baris jadi 1 node
    sort_row = root.children[0].children[0]
    assert [c.text for c in sort_row.children] == ["Untukmu", "Terbaru"]
    # XML dengan teks OCR bisa dibaca ulang tanpa HP (radar parse-xml run<id>_<label>_ocr.xml)
    cards = extract_cards(parse_dump(to_xml(root)), plugin.card_rules)
    assert [c.title for c in cards] == ["RIMBAWAN Official - Hand Warmer Penghangat Tangan Natural ...",
                                        "[CREATOR'S PICK] RIMBAWAN Official - Dompet Kulit Pria Series No..."]
    c = cards[0]
    assert (c.price, c.original_price, c.sold.value, c.rating) == (8000, 9900, 96500, 4.8)
    assert c.badges == ["Bisa COD"] and c.bounds.as_str() == "[21,565][699,822]"
    assert (cards[1].price, cards[1].original_price, cards[1].sold.value) == (9900, None, 203100)


def test_ocr_modes_and_fixups():
    assert OcrOptions.from_dict({}).mode == "off" and not OcrOptions.from_dict(None).enabled
    assert OcrOptions.from_dict({"enabled": True}).mode == "always"
    with pytest.raises(ValueError):
        OcrOptions.from_dict({"mode": "kadang"})
    auto = OcrOptions.from_dict({"mode": "auto"})
    few = parse_dump('<hierarchy rotation="0"><node text="" bounds="[0,0][9,9]"><node text="Urutkan" bounds="[0,0][5,5]"/>'
                     '<node text="Terapkan" bounds="[0,5][5,9]"/></node></hierarchy>')
    assert auto.needed(few) is False                                     # layar kecil yang sah, bukan "tanpa teks"
    # config bisa mematikan OCR atau mengganti bahasa tanpa mengubah kode
    off = get_plugin("tokopedia", {"ocr": {"mode": "off"}}).ocr_options
    assert off.mode == "off"
    eng = get_plugin("tokopedia", {"ocr": {"lang": "eng"}}).ocr_options
    assert eng.mode == "auto" and eng.engine["lang"] == "eng" and eng.fixups
    from radar.ocr import apply_fixups
    fx = get_plugin("tokopedia").ocr_options.fixups
    assert [apply_fixups(t, fx) for t in ["Rp8.000z", "rp23.000zz", "Rp9-909", "Rps5.000"]] == \
        ["Rp8.000", "Rp23.000", "Rp9-909", "Rps5.000"]                   # yang salah baca tetap ditolak parser


def test_full_screen_background_image_is_not_masked():
    # Tokopedia (hasil pencarian): ImageView selayar penuh di belakang daftar; bila ikut ditutup, OCR tidak membaca apa pun
    root = parse_dump('<hierarchy rotation="0"><node text="" class="android.widget.FrameLayout" bounds="[0,0][720,1600]">'
                      '<node text="" class="android.widget.ImageView" bounds="[0,0][720,1600]"/>'
                      '<node text="" class="android.widget.ImageView" bounds="[366,1385][710,1530]"/></node></hierarchy>')
    masks = {b.as_str() for b in image_masks(root, get_plugin("tokopedia").ocr_options)}
    assert masks == {"[366,1385][710,1530]"}


# Grid hasil pencarian Tokopedia (teks dari OCR): tulisan di dalam foto, judul, harga, rating, nama toko, promo.
TOPED_SEARCH_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation="0">
<node text="" class="androidx.recyclerview.widget.RecyclerView" package="com.tokopedia.tkpd" bounds="[0,230][720,1530]">
 <node text="" class="android.view.ViewGroup" package="com.tokopedia.tkpd" bounds="[10,345][354,910]">
  <node text="TULISAN DI FOTO PRODUK" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[40,375][300,400]" />
  <node text="Merek Pertama Tas Ransel Pria Backpack Cordura" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[18,703][331,753]" />
  <node text="Rp132.000" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[18,770][250,795]" />
  <node text="4.8 4,8 rb terjual" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[19,847][191,865]" />
  <node text="Toko Contoh Clothing" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[18,876][183,894]" />
 </node>
 <node text="" class="android.view.ViewGroup" package="com.tokopedia.tkpd" bounds="[365,950][709,1530]">
  <node text="RANSEL SEKOLAH WANITA" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[382,1020][524,1065]" />
  <node text="Merek Kedua Tas Sekolah Korean Style Tas Ransel" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[373,1308][680,1358]" />
  <node text="Rp179.000" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[373,1375][630,1400]" />
  <node text="+2 lagi, diskon 3%" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[378,1456][528,1472]" />
  <node text="4.8 27,8 rb terjual" class="android.widget.TextView" resource-id="radar:ocr" package="com.tokopedia.tkpd" bounds="[374,1487][555,1505]" />
 </node>
</node></hierarchy>"""


def test_ocr_search_cards_ignore_text_in_photo_and_below_price():
    cards = extract_cards(parse_dump(TOPED_SEARCH_XML), get_plugin("tokopedia").card_rules)
    assert [c.title for c in cards] == ["Merek Pertama Tas Ransel Pria Backpack Cordura",
                                        "Merek Kedua Tas Sekolah Korean Style Tas Ransel"]
    assert [(c.price, c.sold.value, c.rating) for c in cards] == [(132000, 4800, 4.8), (179000, 27800, 4.8)]
