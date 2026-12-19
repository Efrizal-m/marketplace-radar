"""Parser halaman selain daftar produk: detail produk, ulasan, varian/stok, dan blok promo toko.

Semua bekerja dari hierarki uiautomator (teks + content-desc + posisi), dengan regex dari plugin.ui,
sehingga bisa disetel ulang dari config tanpa mengubah kode.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from . import textparse as tp
from .ocr import OCR_RESOURCE_ID
from .uixml import Bounds, UiNode


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern, re.I)


def _any(patterns, text: str) -> bool:
    return any(re.search(p, text, re.I) for p in (patterns or []))


# ====================================================================== detail produk
@dataclass
class ProductInfo:
    title: str = ""
    price: Optional[int] = None
    original_price: Optional[int] = None
    store_name: Optional[str] = None
    location: Optional[str] = None
    sold: Optional[tp.SoldCount] = None
    rating: Optional[float] = None


def _page_prices(texts: list[UiNode]) -> list[tuple[tuple[int, int], int]]:
    """Harga di layar menurut urutan baca (atas ke bawah, kiri ke kanan). "Rp" yang terpisah dari angkanya
    (Shopee, panel varian Tokopedia: "Rp" + "49.000") digabung dengan angka di sebelah kanannya."""
    out: list[tuple[tuple[int, int], int]] = []
    used: set[int] = set()
    for n in texts:
        if re.fullmatch(r"(?i)rp\.?", n.label.strip()):
            cy = (n.bounds.top + n.bounds.bottom) / 2
            nums = [m for m in texts if m is not n and re.fullmatch(r"\d{1,3}(\.\d{3})+|\d{1,6}", m.label.strip())
                    and abs((m.bounds.top + m.bounds.bottom) / 2 - cy) <= 20 and -4 <= m.bounds.left - n.bounds.right < 30]
            if nums:
                m = min(nums, key=lambda m: m.bounds.left)
                used.add(id(m))
                value = tp.parse_price("Rp" + m.label.strip())
                if value:
                    out.append(((n.bounds.top, n.bounds.left), value))
    for n in texts:
        if id(n) in used:
            continue
        value = tp.parse_price(n.label)
        if value:
            out.append(((n.bounds.top, n.bounds.left), value))
    return sorted(out, key=lambda x: x[0])


def parse_product_page(root: UiNode, ui: dict[str, Any]) -> ProductInfo:
    texts = root.texts()
    info = ProductInfo()
    ignore = ui.get("product_ignore") or []
    titles = [n for n in texts if tp.is_title_like(n.label, 15) and not _any(ignore, n.label)
              and not re.search(ui.get("store_anchor") or "$^", n.label, re.I)]
    # Judul = teks mirip judul paling panjang di 60% layar atas (di bawahnya biasanya rekomendasi).
    h = root.bounds.height or 2400
    top_titles = [n for n in titles if n.bounds.top < h * 0.6] or titles
    if top_titles:
        # "￼" = gambar lencana di dalam teks judul (Mall/Official): dibuang
        info.title = " ".join(max(top_titles[:4], key=lambda n: len(n.label)).label.replace("\ufffc", " ").split())
    prices = [p for _, p in _page_prices(texts)]
    if prices:
        info.price = prices[0]
        bigger = [p for p in prices[1:3] if p > prices[0]]
        if bigger:
            info.original_price = bigger[0]
    for n in texts:
        if info.sold is None:
            info.sold = tp.parse_sold(n.label)
        if info.location is None and tp.LOCATION_RE.match(n.label):
            info.location = n.label
    info.store_name = parse_store_name(root, ui)
    return info


def parse_store_name(root: UiNode, ui: dict[str, Any]) -> Optional[str]:
    """Nama toko di halaman produk: lewat resource-id (`store_name_ids`), atau teks di kiri/atas tombol
    "Kunjungi"/"Follow" (`store_anchor`)."""
    ids = tuple(ui.get("store_name_ids") or ())
    if ids:
        for n in root.texts():
            if n.resource_id and n.resource_id.endswith(ids):
                name = " ".join(n.label.split())
                if name:
                    return name
    anchor_rx = ui.get("store_anchor")
    ignore = ui.get("store_ignore") or []
    texts = root.texts()
    for a in [n for n in texts if anchor_rx and re.search(anchor_rx, n.label, re.I)]:
        band = [n for n in texts
                if n is not a and n.bounds.bottom <= a.bounds.bottom + 30 and n.bounds.top >= a.bounds.top - 220
                and n.bounds.left < a.bounds.left and not _any(ignore, n.label) and re.search(r"[A-Za-z]", n.label)
                and not tp.is_price(n.label)]
        if band:
            # Nama toko biasanya sebaris dengan tombol "Kunjungi Toko": pilih yang paling dekat secara vertikal.
            ay = a.bounds.center[1]
            band.sort(key=lambda n: (abs(n.bounds.center[1] - ay), n.bounds.left))
            return _store_label(band[0])
    hint = ui.get("store_below_hint")
    if hint:
        # Tokopedia: bagian toko tanpa teks (dibaca OCR) dan tombol "Follow"-nya sering tak terbaca. Nama toko =
        # baris tepat di atas baris lokasi toko ("Kab. Tangerang (+1 lokasi)"), asalkan di bawahnya ada ciri
        # bagian toko ("0 total barang", "Rating toko") supaya lokasi di kartu rekomendasi tidak ikut.
        for loc in texts:
            # OCR bisa menggabungkan baris lokasi + rating + jumlah barang jadi satu teks: cukup diawali lokasi
            if not tp.LOCATION_PREFIX_RE.match(loc.label):
                continue
            if not (re.search(hint, loc.label, re.I) or any(
                    re.search(hint, n.label, re.I) and 0 <= n.bounds.top - loc.bounds.bottom <= 120 for n in texts)):
                continue
            # kotak OCR bisa sedikit bertumpuk dengan baris di bawahnya (nama 738–787, lokasi 779–799); nama toko
            # resmi menjorok ke kanan setelah lencana "Mall": cukup bertumpang tindih secara mendatar
            above = [n for n in texts if n is not loc and -20 <= loc.bounds.top - n.bounds.bottom <= 40
                     and n.bounds.top < loc.bounds.top - 10 and n.bounds.height >= 12
                     and n.bounds.left < loc.bounds.right and n.bounds.right > loc.bounds.left
                     and re.search(r"[A-Za-z]{2}", n.label) and not _any(ignore, n.label) and not tp.is_price(n.label)]
            if above:
                return _store_label(max(above, key=lambda n: n.bounds.bottom))
    return None


def _store_label(n: UiNode) -> str:
    """Nama toko apa adanya; dari OCR, buang sisa ikon toko yang ikut terbaca di depannya ("fal NAMA TOKO")."""
    name = " ".join(n.label.replace("\ufffc", " ").split())
    if n.resource_id == OCR_RESOURCE_ID:
        name = re.sub(r"^[a-z]{1,3}\s+(?=[A-Z0-9])", "", name)
    return name


# ====================================================================== ulasan
@dataclass
class ReviewItem:
    text: str
    variant: Optional[str] = None
    date: Optional[str] = None
    rating: Optional[int] = None
    bounds: Bounds = field(default_factory=lambda: Bounds(0, 0, 0, 0))
    area: Optional[Bounds] = None       # batas daftar (node scrollable) tempat ulasan ini tampil
    cut: str = ""                       # kartu terpotong batas daftar: "top", "bottom", "both"; "" = utuh
    parts: list[str] = field(default_factory=list, repr=False)  # potongan teks (untuk menyambung kartu tinggi)
    more: Optional[Bounds] = None       # tombol review_expand ("Selengkapnya") yang belum diketuk: teks terpotong


_MASKED_NAME = re.compile(r"^\S{0,3}\*{2,}\S{0,3}$")


def variant_text(label: str) -> str:
    """Isi label varian, atribut diurutkan menurut namanya supaya varian yang sama terhitung sama:
    'Variasi: 8GB+256GB • Warna: Black' dan 'Warna: Black • Variasi: 8GB+256GB' -> '8GB+256GB, Black' (Blibli);
    'Variasi: Hitam, XL' -> 'Hitam, XL'."""
    pairs = []
    for part in re.split(r"\s+[•·|]\s+", label.strip()):
        k, sep, v = part.partition(":")
        if sep and v.strip():
            pairs.append((k.strip().lower(), " ".join(v.split())))
    return ", ".join(v for _, v in sorted(pairs)) if pairs else label.strip()


def expand_zone(b: Bounds) -> Bounds:
    """Titik ketuk tautan "Selengkapnya" yang menempel di ujung baris terakhir teks (Blibli): pojok kanan bawah."""
    return Bounds(max(b.left, b.right - 96), max(b.top, b.bottom - 28), max(b.left, b.right - 16),
                  max(b.top, b.bottom - 6))


def _cut_of(node: UiNode) -> str:
    area = _scroll_area(node)
    top_cut = area is not None and node.bounds.top <= area.top + 2
    bottom_cut = area is not None and node.bounds.bottom >= area.bottom - 2
    return "both" if top_cut and bottom_cut else "top" if top_cut else "bottom" if bottom_cut else ""


def review_blocks(root: UiNode, ui: dict[str, Any]) -> list[tuple[UiNode, Optional[UiNode], str]]:
    """Blok ulasan di layar: (blok, node tanggalnya, terpotong). Dengan `review_card_id` satu kartu = satu blok
    (urutan pohon); tanpa itu, blok terbesar yang memuat tepat satu tanggal, tanpa naik melewati daftar
    (scrollable) atau ringkasan/bilah filter (review_block_stop). Terpotong: "top"/"bottom"/"both" bila blok
    menyentuh batas daftar (sebagian di luar layar); "" = utuh."""
    date_rx = _rx(ui["review_date"])
    card_rx = _rx(ui["review_card_id"]) if ui.get("review_card_id") else None
    out: list[tuple[UiNode, Optional[UiNode], str]] = []
    if card_rx is not None:
        for c in root.walk():
            if c.resource_id and card_rx.search(c.resource_id):
                dates = [n for n in c.texts() if date_rx.search(n.label)]
                out.append((c, dates[0] if dates else None, _cut_of(c)))
        return out
    stops = [_rx(p) for p in ui.get("review_block_stop") or []]

    def dates_in(node: UiNode) -> int:
        return sum(1 for n in node.walk() if n.label and date_rx.search(n.label))

    def stopped(node: UiNode) -> bool:
        return bool(stops) and any(rx.search(n.label) for n in node.texts() for rx in stops)

    seen: set[int] = set()
    for d in [n for n in root.texts() if date_rx.search(n.label)]:
        block = d
        for anc in d.ancestors():
            if anc is root or anc.cls == "hierarchy" or anc.scrollable or dates_in(anc) != 1 or stopped(anc):
                break
            block = anc
        if id(block) not in seen:
            seen.add(id(block))
            out.append((block, d, _cut_of(block)))
    return out


def block_rating(block: UiNode, ui: dict[str, Any]) -> Optional[int]:
    """Bintang satu ulasan: ikon ber-id (Shopee icon_starN), RatingBar (Blibli rb_quality, nilai progres dibagi
    review_rating_bar_scale), atau teks/content-desc pendek ("rating 1", "1 bintang")."""
    rate_rx = _rx(ui["review_rating"])
    rate_id_rx = _rx(ui["review_rating_id"]) if ui.get("review_rating_id") else None
    bar_rx = _rx(ui["review_rating_bar_id"]) if ui.get("review_rating_bar_id") else None
    scale = float(ui.get("review_rating_bar_scale") or 1)
    for n in block.walk():
        if rate_id_rx is not None and n.resource_id:
            m = rate_id_rx.search(n.resource_id)
            if m:
                return int(m.group(1))
        if bar_rx is not None and n.resource_id and bar_rx.search(n.resource_id):
            try:
                v = int(float((n.text or "").replace(",", ".")) / scale + 0.5)
            except ValueError:
                v = 0
            if 1 <= v <= 5:
                return v
        for lab in {n.text.strip(), n.content_desc.strip()} - {""}:
            m = rate_rx.search(lab)
            if m and len(lab) <= 30:
                return int(m.group(1) or m.group(2))
    return None


def review_ratings(root: UiNode, ui: dict[str, Any]) -> list[int]:
    """Bintang tiap ulasan yang tampil, termasuk ulasan tanpa teks: untuk memastikan filter bintang terpasang
    bila tulisan tombol filternya tidak berubah (Blibli)."""
    out = []
    for block, _, _ in review_blocks(root, ui):
        r = block_rating(block, ui)
        if r is not None:
            out.append(r)
    return out


def looks_like_name(label: str) -> bool:
    """Nama pengulas: 'a***z' (disamarkan) atau 1–3 kata pendek berhuruf kapital tanpa tanda baca kalimat."""
    t = label.strip()
    if _MASKED_NAME.match(t) or "***" in t:
        return True
    words = t.split()
    if not (1 <= len(words) <= 3) or len(t) > 25:
        return False
    if re.search(r"[,!?:;]", t):
        return False
    return all(w[0].isupper() or w.endswith(".") and len(w) <= 3 for w in words if w)


def parse_reviews(root: UiNode, ui: dict[str, Any], default_rating: Optional[int] = None,
                  partial: bool = False) -> list[ReviewItem]:
    """Satu ulasan = blok terbesar yang memuat tepat satu tanggal; atau, bila `review_card_id` diisi, satu kartu
    utuh (Shopee: rating_card). Kartu bisa memuat ulasan asli + "Update Penilaian" bertanggal kedua: teksnya
    digabung ("... | Update: ..."), tanggalnya tanggal pertama. Kartu yang hanya terpotong di bawah daftar
    dilewati (dibaca utuh setelah digulir ke atas, lihat next_review_scroll); `partial=True` ikut
    mengembalikannya (tanpa syarat tanggal, `cut` terisi) untuk menyambung kartu yang lebih tinggi dari daftar.
    Nama pengulas dan balasan penjual TIDAK diambil (Blibli menulis nama di baris tanggal: "05 Des 2026 oleh
    a***b • 4 ulasan"; yang disimpan hanya tanggalnya). Tombol review_expand yang belum diketuk dicatat di `more`."""
    date_rx = _rx(ui["review_date"])
    var_rx = _rx(ui["review_variant"])
    rate_rx = _rx(ui["review_rating"])
    ignore = ui.get("review_ignore") or []
    update = ui.get("review_update") or []
    more_rx = _rx(ui["review_expand"]) if ui.get("review_expand") else None
    inline_rx = _rx(ui["review_expand_inline"]) if ui.get("review_expand_inline") else None
    # Shopee 3.87: nama pengguna huruf kecil ("pembelisetia") lolos dari looks_like_name, jadi dibuang lewat
    # resource-id (author_username); Blibli: baris tanggal + nama (tv_review_detail)
    ignore_ids = tuple(ui.get("review_ignore_ids") or ())

    def ignored_id(n: UiNode) -> bool:
        return bool(ignore_ids and n.resource_id and n.resource_id.endswith(ignore_ids))

    items: list[ReviewItem] = []
    for block, d, cut in review_blocks(root, ui):
        if not partial and (d is None or cut == "bottom"):
            continue
        variant = None
        more = None
        rating = block_rating(block, ui)
        parts: list[str] = []
        in_reply = False
        for n in block.texts():
            lab = n.label
            if more_rx is not None and more_rx.search(lab):
                more = n.bounds
                continue
            if ignored_id(n):
                continue
            m = inline_rx.search(lab) if inline_rx is not None else None
            if m:                           # "... baru sampai … Selengkapnya": tautannya di ujung teks
                more = expand_zone(n.bounds)
                lab = lab[:m.start()].rstrip()
            if _any(update, lab):
                in_reply = False            # ulasan tambahan dari pembeli yang sama: ikut dibaca
                parts.append("| Update:")
                continue
            if in_reply:
                continue
            if date_rx.search(lab) and len(lab) <= 40:
                continue
            if var_rx.match(lab):
                variant = variant_text(lab)
                continue
            if rate_rx.search(lab) and len(lab) <= 30:
                continue
            if re.match(r"(?i)^(respon|balasan|tanggapan) (penjual|seller|toko)", lab):
                in_reply = True             # balasan penjual & sesudahnya bukan isi ulasan (kecuali Update)
                continue
            if _any(ignore, lab) or looks_like_name(lab) or not re.search(r"[A-Za-z]", lab):
                continue
            parts.append(" ".join(lab.split()))     # baris baru di dalam ulasan jadi spasi
        if parts and parts[-1] == "| Update:":
            parts.pop()
        text = " ".join(parts).strip()
        if not text:
            continue
        date = None
        if d is not None:                   # hanya tanggalnya: teks sesudahnya (nama pengulas) dibuang
            m = date_rx.search(d.label)
            date = d.label[:m.end()].strip() if m else d.label
        items.append(ReviewItem(text=text, variant=variant, date=date, rating=rating or default_rating,
                                bounds=block.bounds, area=_scroll_area(block), cut=cut, parts=parts, more=more))
    items.sort(key=lambda r: r.bounds.top)
    return items


def merge_review_parts(head: ReviewItem, tail: ReviewItem) -> ReviewItem:
    """Sambung kartu yang lebih tinggi dari daftar: bagian atas (bintang, varian, awal teks) dari layar sebelumnya
    + bagian bawah (tanggal, Update) dari layar ini. Node teks yang terlihat di kedua layar melaporkan teks
    utuh yang sama, jadi tumpang-tindihnya tersaring persis."""
    parts = head.parts + [p for p in tail.parts if p not in head.parts]
    while parts and parts[-1] == "| Update:":
        parts.pop()
    return ReviewItem(text=" ".join(parts), variant=head.variant or tail.variant, date=head.date or tail.date,
                      rating=head.rating or tail.rating, bounds=tail.bounds, area=tail.area, cut=tail.cut,
                      parts=parts, more=tail.more or head.more)


def _scroll_area(node: UiNode) -> Optional[Bounds]:
    for anc in node.ancestors():
        if anc.scrollable:
            return anc.bounds
    return None


def _largest_scrollable(root: UiNode) -> Optional[Bounds]:
    best: Optional[Bounds] = None
    for n in root.walk():
        if n.scrollable and (best is None or n.bounds.width * n.bounds.height > best.width * best.height):
            best = n.bounds
    return best


def next_review_scroll(root: UiNode, items: list[ReviewItem], ui: dict[str, Any],
                       margin: int = 24) -> tuple[Optional[int], Optional[Bounds]]:
    """Jarak geser (px) supaya ulasan berikutnya tampil UTUH mulai dari atas daftar, plus batas daftarnya.

    Gulir biasa (~56% layar + meluncur) memotong bagian atas kartu berikutnya: ikon bintang, varian, dan
    awal teks hilang, padahal tanggalnya (jangkar parse_reviews) masih terlihat. Maka:
    blok ulasan pertama yang terpotong di bawah daftar dibawa ke atas; bila semua utuh, geser melewati blok
    terakhir. Blok = kartu `review_card_id` (Shopee rating_card, Blibli cl_parent), atau blok bertanggal di daftar
    tanpa id kartu (halaman web Tokopedia), lihat review_blocks.
    Jarak None = tidak ada patokan (kartu yang belum utuh sudah di atas daftar = lebih tinggi dari daftar, atau
    belum ada ulasan terbaca): pemanggil memakai jarak bawaan. Sisa `margin` px kartu sebelumnya tetap
    terlihat; teksnya sama persis sehingga tersaring oleh deduplikasi teks."""
    min_step = 3 * margin
    blocks = [b for b, _, _ in review_blocks(root, ui)]
    area = (_scroll_area(blocks[0]) if blocks else None) \
        or next((r.area for r in items if r.area is not None), None) or _largest_scrollable(root)
    if blocks and area is not None:
        for b in blocks:
            if b.bounds.bottom >= area.bottom - 2:              # terpotong di bawah: belum utuh
                d = b.bounds.top - area.top - margin
                return (d if d >= min_step else None), area
        d = blocks[-1].bounds.bottom - area.top - margin
        return (d if d >= min_step else None), area
    return None, area


def is_review_end(root: UiNode, ui: dict[str, Any]) -> bool:
    return any(_any(ui.get("review_end"), n.label) for n in root.texts())


# ====================================================================== varian & stok
@dataclass
class VariantChip:
    group: str
    label: str
    available: bool
    node: UiNode = field(repr=False, default=None)  # type: ignore[assignment]


def _in_tab(n: UiNode) -> bool:
    """Teks di dalam tab/tombol kecil (bilah tab Blibli "Ringkasan | Varian | Seller | Detail" yang menempel
    di atas saat digulir): bukan judul grup varian dan bukan batas bagiannya."""
    return any(a.clickable and a.bounds.height < 150 for a in n.ancestors())


def _is_thumb(n: UiNode) -> bool:
    """Chip varian berupa foto tanpa teks (Shopee): kotak kecil hampir persegi berisi gambar."""
    w, h = n.bounds.width, n.bounds.height
    has_img = "ImageView" in n.cls or any("ImageView" in d.cls for d in n.walk())
    return has_img and 40 <= w <= 260 and 40 <= h <= 260 and 0.6 <= w / max(h, 1) <= 1.7


def parse_variants(root: UiNode, ui: dict[str, Any]) -> list[VariantChip]:
    """Chip varian = node clickable bertulisan pendek di antara judul grup (Warna/Ukuran/...) dan batas
    berikutnya (judul grup lain, baris Stok/Jumlah, atau tombol). Chip nonaktif / bertulisan Habis = kosong.
    Chip berupa foto tanpa teks (Shopee) ikut dengan label "": namanya baru terbaca setelah dipilih
    (selected_variant); tulisan "Habis" di atas fotonya (Tokopedia) menandai varian kosong."""
    head_rx, stop_rx = _rx(ui["variant_header"]), _rx(ui["variant_stop"])
    out_rx = _rx(ui["variant_out"])
    texts = root.texts()
    headers = [n for n in texts if head_rx.search(n.label) and len(n.label) <= 40 and not n.clickable
               and not _in_tab(n)]
    stops = [n for n in texts if (stop_rx.search(n.label) or tp.is_price(n.label)) and not _in_tab(n)]
    from .session import is_forbidden_label
    buttons = [n for n in root.walk() if n.clickable and is_forbidden_label(" ".join(t.label for t in n.texts()))]
    chips: list[VariantChip] = []
    used: set[int] = set()
    for h in headers:
        top = h.bounds.bottom - 5
        lims = [n.bounds.top for n in headers + stops + buttons if n.bounds.top > h.bounds.top + 10]
        bottom = min(lims) if lims else root.bounds.bottom or 10_000
        group = re.sub(r"\s*[:(].*$", "", h.label).strip()
        cands: list[VariantChip] = []
        for n in root.walk():
            if not n.clickable or id(n) in used:
                continue
            if not (n.bounds.top >= top and n.bounds.bottom <= bottom + 5):
                continue
            labs = [t.label for t in n.texts()]
            names = [x for x in labs if not out_rx.fullmatch(x.strip())]
            if not names:
                if not _is_thumb(n) or any(id(a) in {id(c.node) for c in cands} for a in n.ancestors()):
                    continue
                cands.append(VariantChip(group=group, label="", available=n.enabled and not labs, node=n))
                continue
            lab = names[0]
            labs = [lab] + [x for x in labs if x is not lab]
            if len(lab) > 40 or tp.is_price(lab) or head_rx.search(lab) or is_forbidden_label(lab):
                continue
            if any(id(a) in {id(c.node) for c in cands} for a in n.ancestors()):
                continue
            extra = " ".join(labs[1:])
            available = n.enabled and not out_rx.search(extra) and not out_rx.search(n.content_desc or "")
            cands.append(VariantChip(group=group, label=lab, available=available, node=n))
        # Panel varian sering menumpuk di atas halaman produk: ambil hanya chip yang satu kontainer
        # (terdekat) dengan judul grup, supaya tombol halaman di belakang panel tidak ikut terbaca.
        for anc in h.ancestors():
            inside = {id(x) for x in anc.walk()}
            sub = [c for c in cands if id(c.node) in inside]
            if sub:
                cands = sub
                break
        for c in cands:
            used.add(id(c.node))
        chips.extend(cands)
    return chips


def selected_variant(root: UiNode, ui: dict[str, Any], group: Optional[str] = None) -> Optional[str]:
    """Varian yang sedang terpilih menurut judul grupnya: "Warna: Navy" (Shopee), atau judul "Warna:" + teks
    nilai di kanannya (Tokopedia, Blibli). None = belum ada yang terpilih / judulnya tidak terlihat."""
    head_rx = _rx(ui["variant_header"])
    texts = root.texts()
    for h in texts:
        if h.clickable or len(h.label) > 40 or not head_rx.search(h.label) or _in_tab(h):
            continue
        if group and re.sub(r"\s*[:(].*$", "", h.label).strip().lower() != group.lower():
            continue
        m = re.match(r"^[^:]+:\s*(\S.*)$", h.label)
        if m:
            return m.group(1).strip()
        right = [n for n in texts if n is not h and not n.clickable
                 and abs(n.bounds.top - h.bounds.top) <= 12 and 0 <= n.bounds.left - h.bounds.right < 60]
        return min(right, key=lambda n: n.bounds.left).label.strip() if right else None
    return None


@dataclass
class StockReading:
    stock: Optional[int] = None
    text: Optional[str] = None
    available: Optional[bool] = None


def parse_stock(root: UiNode, ui: dict[str, Any]) -> StockReading:
    """Status stok halaman/panel: habis (0), angka ("Sisa 5", "Stok: 23"), atau tersedia tanpa angka
    (Tokopedia "Stok tersedia"). Angka didahulukan daripada "tersedia"."""
    out_rx = _rx(ui["stock_out"])
    in_rx = _rx(ui["stock_in"]) if ui.get("stock_in") else None
    plain: Optional[StockReading] = None
    for n in root.texts():
        lab = n.label
        if n.clickable or any(a.clickable and a.bounds.height < 300 for a in n.ancestors()):
            continue   # teks di dalam chip varian (mis. label 'Habis' kecil) bukan status stok halaman
        if out_rx.search(lab):
            return StockReading(0, lab, False)
        for p in ui["stock_count"]:
            m = re.search(p, lab, re.I)
            if m:
                val = int(m.group(1).replace(".", ""))
                return StockReading(val, lab, val > 0)
        if plain is None and in_rx is not None and in_rx.search(lab):
            plain = StockReading(None, lab, True)
    return plain or StockReading()


# ====================================================================== promo
@dataclass
class Offer:
    kind: str                         # voucher | flash_sale | bundle | gift | free_shipping
    text: str
    value_pct: Optional[float] = None
    value_amount: Optional[int] = None
    min_spend: Optional[int] = None
    max_discount: Optional[int] = None
    ends_in_s: Optional[int] = None
    starts_at: Optional[str] = None   # "HH:MM" (jam lokal) untuk flash sale yang akan datang


def parse_amount(s: str) -> Optional[int]:
    m = re.match(r"\s*([\d.,]+)\s*(rb|k|jt)?", s or "", re.I)
    if not m:
        return None
    num, unit = m.group(1), (m.group(2) or "").lower()
    if unit in ("rb", "k"):
        return int(round(float(num.replace(".", "").replace(",", ".")) * 1000)) if "," in num else int(num.replace(".", "")) * 1000
    if unit == "jt":
        return int(round(float(num.replace(",", ".")) * 1_000_000))
    return int(num.replace(".", "").replace(",", ""))


_CONDITION = re.compile(r"^\s*(min|maks|s\.?d\.?|berlaku|kuota|syarat)", re.I)
_ACTION = re.compile(r"^(klaim|pakai|gunakan|simpan|ambil|ikuti|lihat|beli|\+?\s*keranjang|chat)\b", re.I)


def _offer_from_text(lab: str, ui: dict[str, Any]) -> Optional[Offer]:
    low = lab.lower()
    if _CONDITION.match(low):          # baris syarat ("Min. belanja…", "Maks. potongan…") bukan penawaran baru
        return None
    # Shopee "Pilih 3, diskon 3%" = paket diskon per produk (beli N barang dapat X%), bukan voucher toko
    b = re.search(ui["bundle_deal"], low, re.I) if ui.get("bundle_deal") else None
    if b:
        o = Offer("bundle", lab)
        o.value_pct = float(b.group("pct"))
        return o
    m = re.search(ui["voucher"], low, re.I)
    if m:
        val = m.group(2)
        o = Offer("voucher", lab)
        if "%" in val:
            o.value_pct = float(re.sub(r"[^\d]", "", val))
        else:
            o.value_amount = parse_amount(re.sub(r"^rp\s?", "", val, flags=re.I))
        mm = re.search(ui["voucher_min"], low, re.I)
        if mm:
            o.min_spend = parse_amount(mm.group(1))
        mx = re.search(ui["voucher_max"], low, re.I)
        if mx:
            o.max_discount = parse_amount(mx.group(1))
        if re.search(r"ongkir", low):
            o.kind = "free_shipping"
        return o
    if re.search(ui["flash_sale"], low, re.I):
        # penanda berupa ID ("shop_page_shop_tab_flash_sale_ongoing_session"): tulis sebagai teks yang terbaca
        text = lab if not re.fullmatch(r"[a-z0-9_.]+", low) else \
            ("Flash sale (sedang berlangsung)" if "ongoing" in low else "Flash sale")
        o = Offer("flash_sale", text)
        c = re.search(ui["countdown"], lab)
        if c:
            o.ends_in_s = int(c.group(1)) * 3600 + int(c.group(2)) * 60 + int(c.group(3))
        u = re.search(ui["flash_upcoming"], low, re.I)
        if u:
            o.starts_at = f"{int(u.group(3)):02d}:{u.group(4)}"
        return o
    if re.search(ui["bundle"], low, re.I) and len(lab) <= 80 and not tp.is_title_like(lab, 45):
        return Offer("bundle", lab)
    return None


def _small_block(n: UiNode, max_texts: int = 6) -> Optional[list[UiNode]]:
    """Teks dalam kontainer terkecil di atas `n` yang masih berupa satu kartu (≤ max_texts teks, tidak scrollable)."""
    best = None
    for anc in n.ancestors():
        if anc.scrollable:
            break
        ts = anc.texts()
        if len(ts) > max_texts:
            break
        best = ts
    return best if best and len(best) > 1 else None


def parse_offers(root: UiNode, ui: dict[str, Any], exclude: Optional[list] = None) -> list[Offer]:
    """Voucher toko, flash sale (+ hitung mundur), paket/bundling yang tampil sebagai banner/label.
    `exclude`: kotak kartu produk di layar yang sama; label promo per produk di dalamnya (Blibli "Diskon 8%")
    bukan penawaran toko."""
    offers: list[Offer] = []
    texts = root.texts()
    if exclude:
        def outside(n: UiNode) -> bool:
            x, y = n.bounds.center
            return not any(b.left <= x < b.right and b.top <= y < b.bottom for b in exclude)
        texts = [n for n in texts if outside(n)]
    used: set[int] = set()
    for i, n in enumerate(texts):
        if id(n) in used:
            continue
        lab = n.label
        o = _offer_from_text(lab, ui)
        if o is None:
            continue
        # Syarat voucher / hitung mundur ada di node tetangga: ambil dari blok kecil yang sama (kartu voucher);
        # bila tidak ada blok, pakai baris yang sejajar atau tepat di bawahnya.
        if o.kind in ("voucher", "free_shipping", "flash_sale"):
            block = _small_block(n)
            if block:
                neigh = [m for m in block if m is not n]
            else:
                neigh = []
                for m in texts[i + 1:i + 4]:
                    if m.bounds.top - n.bounds.bottom > 90 or _offer_from_text(m.label, ui):
                        break
                    neigh.append(m)
            if o.kind == "flash_sale" and o.ends_in_s is None:
                # hitung mundur di sebelah kanan, sebaris (Blibli: "Berakhir dalam" | "08 : 00 : 32")
                cy = n.bounds.center[1]
                neigh += [m for m in texts if m is not n and m not in neigh and m.bounds.left >= n.bounds.left
                          and abs(m.bounds.center[1] - cy) <= max(15, n.bounds.height)
                          and re.search(ui["countdown"], m.label)]
            for m in neigh:
                # ":" dan digit tunggal = potongan jam hitung mundur (Shopee/Blibli), bukan keterangan penawaran
                if id(m) in used or _ACTION.match(m.label.strip()) or len(m.label.strip()) < 3:
                    continue
                if block and _offer_from_text(m.label, ui):
                    continue
                used.add(id(m))
                low = m.label.lower()
                if o.min_spend is None:
                    mm = re.search(ui["voucher_min"], low, re.I)
                    if mm:
                        o.min_spend = parse_amount(mm.group(1))
                if o.max_discount is None:
                    mx = re.search(ui["voucher_max"], low, re.I)
                    if mx:
                        o.max_discount = parse_amount(mx.group(1))
                if o.ends_in_s is None:
                    c = re.search(ui["countdown"], m.label)
                    if c:
                        o.ends_in_s = int(c.group(1)) * 3600 + int(c.group(2)) * 60 + int(c.group(3))
                if o.starts_at is None:
                    u = re.search(ui["flash_upcoming"], low, re.I)
                    if u:
                        o.starts_at = f"{int(u.group(3)):02d}:{u.group(4)}"
                o.text += " · " + m.label
        offers.append(o)
    # buang duplikat persis (banner yang sama terbaca 2x saat scroll)
    uniq: dict[tuple, Offer] = {}
    for o in offers:
        uniq.setdefault((o.kind, o.text.lower()), o)
    return list(uniq.values())
