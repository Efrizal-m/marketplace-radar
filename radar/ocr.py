"""OCR untuk aplikasi yang tidak mengekspos teks ke aksesibilitas.

Tokopedia 45.x menggambar judul, harga, angka terjual, tab, dan tombol urutan langsung di kanvas: pohon UI hasil
dump hanya berisi kotak kosong (kartu, gambar, tombol keranjang). Modul ini membaca teks dari screenshot dengan
Tesseract, lalu menyisipkan tiap baris sebagai node teks ke kotak terdalam yang memuatnya. Navigasi (cari
"Terbaru"), pengaman (CAPTCHA/login) dan ekstraksi kartu lalu bekerja seperti biasa, tanpa kode khusus.

Langkahnya:
1. kotak gambar (foto produk, ikon) ditutup putih dulu: teks di dalam foto ("PORTABLE & RINGAN") bukan data;
2. Tesseract (`--psm 11`, teks tersebar) -> kata + kotak + kepercayaan; baris berkepercayaan rendah dibuang;
3. kata dalam satu baris dipecah bila celahnya lebar (tab "Untukmu  Terlaris  Terbaru" jadi node terpisah);
4. perbaikan teks per marketplace (mis. "Rp8.000z" -> "Rp8.000": ikon kecil di sebelah harga terbaca "z");
5. baris yang bersambung (judul 2 baris) digabung, kecuali baris harga / terjual / rating / lencana;
6. tiap baris jadi node `TextView` (resource-id `radar:ocr`) di kotak terdalam yang memuat titik tengahnya.

Tesseract dipanggil sebagai program (paket Debian `tesseract-ocr` + `tesseract-ocr-ind`), satu thread
(`OMP_THREAD_LIMIT=1`) agar tidak memakan semua CPU di VPS bersama. Hanya butuh Pillow selain pustaka standar.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from statistics import median
from typing import Any, Callable, Iterable, Optional, Protocol

from .uixml import Bounds, UiNode

OCR_RESOURCE_ID = "radar:ocr"
_PRICEISH = re.compile(r"^\s*rp\.?\s?\d", re.I)


@dataclass
class OcrLine:
    text: str
    bounds: Bounds
    conf: float = 100.0


class OcrEngine(Protocol):
    def available(self) -> bool: ...
    def read(self, png: bytes, masks: Iterable[Bounds] = ()) -> list[OcrLine]: ...


class OcrError(RuntimeError):
    pass


# ---------------------------------------------------------------- Tesseract
def parse_tsv(tsv: str, scale: float = 1.0, min_conf: float = 0.0, gap_factor: float = 1.6,
              keep: Optional[re.Pattern] = None, keep_min_conf: float = 30.0) -> list[OcrLine]:
    """Keluaran `tesseract ... tsv` -> baris. Kata (level 5) dikelompokkan per block/par/line, lalu dipecah di
    celah horizontal > gap_factor x tinggi kata (Tesseract kadang menyatukan kata yang berjauhan). Baris di bawah
    min_conf dibuang, kecuali cocok dengan `keep` (mis. baris harga) dan >= keep_min_conf."""
    groups: dict[tuple[str, str, str], list[tuple[int, int, int, int, float, str]]] = {}
    for row in tsv.splitlines()[1:]:
        r = row.split("\t")
        if len(r) != 12 or r[0] != "5":
            continue
        text, conf = r[11].strip(), float(r[10])
        if not text or conf < 0:
            continue
        left, top, w, h = (int(r[6]), int(r[7]), int(r[8]), int(r[9]))
        groups.setdefault((r[2], r[3], r[4]), []).append((left, top, left + w, top + h, conf, text))
    lines: list[OcrLine] = []
    for words in groups.values():
        words.sort(key=lambda w: w[0])
        h_med = median(w[3] - w[1] for w in words)
        chunk = [words[0]]
        for w in words[1:]:
            if w[0] - chunk[-1][2] > gap_factor * max(h_med, 8):
                lines.append(_line(chunk, scale))
                chunk = []
            chunk.append(w)
        lines.append(_line(chunk, scale))
    lines = [ln for ln in lines if ln.conf >= min_conf
             or (keep is not None and ln.conf >= keep_min_conf and keep.search(ln.text))]
    lines.sort(key=lambda ln: (ln.bounds.top, ln.bounds.left))
    return lines


def _line(words, scale: float) -> OcrLine:
    b = Bounds(round(min(w[0] for w in words) / scale), round(min(w[1] for w in words) / scale),
               round(max(w[2] for w in words) / scale), round(max(w[3] for w in words) / scale))
    return OcrLine(" ".join(w[5] for w in words), b, sum(w[4] for w in words) / len(words))


@dataclass
class TesseractOcr:
    lang: str = "ind+eng"
    psm: int = 11                 # teks tersebar: tiap tab/tombol/baris kartu terbaca terpisah
    min_conf: float = 60.0        # baris rata-rata di bawah ini dibuang (sisa gambar, baris terpotong di tepi layar)
    scale: float = 1.0            # perbesar gambar sebelum OCR (teks kecil di grid pencarian)
    threshold: Optional[int] = None   # piksel lebih gelap dari ini jadi hitam, sisanya putih (teks abu-abu tipis)
    # baris yang cocok pola ini disimpan walau kepercayaannya < min_conf (>= keep_min_conf): harga Tokopedia di
    # hasil pencarian berkepercayaan 47–58 karena ikon kecil di antara harga dan harga coret
    keep_low_conf: Optional[str] = None
    keep_min_conf: float = 30.0
    binary: str = "tesseract"
    timeout_s: float = 60.0
    threads: int = 1

    @classmethod
    def from_options(cls, opts: dict[str, Any]) -> "TesseractOcr":
        keys = ("lang", "psm", "min_conf", "scale", "threshold", "keep_low_conf", "keep_min_conf", "binary",
                "timeout_s", "threads")
        return cls(**{k: opts[k] for k in keys if k in opts})

    def available(self) -> bool:
        return shutil.which(self.binary) is not None

    def version(self) -> Optional[str]:
        try:
            out = subprocess.run([self.binary, "--version"], capture_output=True, text=True, timeout=10)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return None
        first = (out.stdout or out.stderr).splitlines()
        return first[0].strip() if first else None

    def read(self, png: bytes, masks: Iterable[Bounds] = ()) -> list[OcrLine]:
        try:
            from PIL import Image, ImageDraw
        except ImportError as e:  # pragma: no cover - Pillow ada di requirements.txt
            raise OcrError("OCR butuh Pillow (pip install -r requirements.txt)") from e
        try:
            img = Image.open(io.BytesIO(png)).convert("L")
        except Exception as e:
            raise OcrError(f"screenshot tidak bisa dibuka: {e}") from e
        draw = ImageDraw.Draw(img)
        for b in masks:
            draw.rectangle([b.left, b.top, b.right, b.bottom], fill=255)
        if self.threshold is not None:
            t = int(self.threshold)
            img = img.point(lambda v: 0 if v < t else 255)
        if self.scale != 1.0:
            img = img.resize((round(img.width * self.scale), round(img.height * self.scale)), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        env = dict(os.environ, OMP_THREAD_LIMIT=str(self.threads))
        try:
            p = subprocess.run([self.binary, "stdin", "stdout", "-l", self.lang, "--psm", str(self.psm), "tsv"],
                               input=buf.getvalue(), capture_output=True, timeout=self.timeout_s, env=env)
        except FileNotFoundError as e:
            raise OcrError(f"{self.binary} tidak ditemukan: pasang tesseract-ocr dan tesseract-ocr-ind") from e
        except subprocess.TimeoutExpired as e:
            raise OcrError(f"tesseract lebih dari {self.timeout_s:.0f} detik") from e
        if p.returncode != 0:
            raise OcrError(f"tesseract gagal ({p.returncode}): {p.stderr.decode(errors='replace').strip()[:200]}")
        keep = re.compile(self.keep_low_conf) if self.keep_low_conf else None
        return parse_tsv(p.stdout.decode("utf-8", errors="replace"), self.scale, self.min_conf,
                         keep=keep, keep_min_conf=self.keep_min_conf)


# ---------------------------------------------------------------- pohon UI
OCR_MODES = ("off", "auto", "always")


@dataclass
class OcrOptions:
    """Bagian [marketplaces.<nama>.ocr] di config / `ocr=` di plugin."""
    # "auto" = OCR hanya bila dump nyaris tanpa teks: < min_text_nodes node bertext DAN < min_text_ratio dari semua
    # node. Tokopedia 45.x: halaman toko 0 dari ~100 node, hasil pencarian 3 dari ~120 (kotak cari + 2 tab); layar
    # kecil yang sah (mis. 2 teks dari 10 node) tidak terpicu. "always" = selalu; "off" = tidak pernah.
    mode: str = "off"
    min_text_nodes: int = 10
    min_text_ratio: float = 0.05
    mask_desc: str = r"image|gambar|foto"          # content-desc kotak gambar yang ditutup sebelum OCR
    mask_classes: tuple[str, ...] = ("ImageView",)
    # kotak gambar yang lebih luas dari bagian layar ini = latar belakang (Tokopedia: ImageView selayar penuh di
    # hasil pencarian), tidak ditutup; foto produk hanya ~4–6% layar
    mask_max_fraction: float = 0.35
    fixups: tuple[tuple[str, str], ...] = ()       # (regex, ganti) per baris, sebelum baris digabung
    engine: dict[str, Any] = field(default_factory=dict)

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    def needed(self, root: UiNode) -> bool:
        if self.mode == "always":
            return True
        if self.mode == "auto":
            nodes = list(root.walk())
            texts = sum(1 for n in nodes if (n.text or "").strip())
            return texts < self.min_text_nodes and texts < self.min_text_ratio * len(nodes)
        return False

    @classmethod
    def from_dict(cls, d: Optional[dict[str, Any]]) -> "OcrOptions":
        d = dict(d or {})
        mode, enabled = d.pop("mode", None), d.pop("enabled", None)
        if mode is None:
            mode = "always" if enabled is True else ("off" if not enabled else str(enabled))
        mode = str(mode).lower()
        if mode not in OCR_MODES:
            raise ValueError(f"ocr.mode harus salah satu dari {', '.join(OCR_MODES)}, bukan {mode!r}")
        o = cls(mode=mode, min_text_nodes=int(d.pop("min_text_nodes", 10)),
                min_text_ratio=float(d.pop("min_text_ratio", 0.05)))
        if "mask_desc" in d:
            o.mask_desc = d.pop("mask_desc")
        if "mask_classes" in d:
            o.mask_classes = tuple(d.pop("mask_classes"))
        if "mask_max_fraction" in d:
            o.mask_max_fraction = float(d.pop("mask_max_fraction"))
        if "fixups" in d:
            o.fixups = tuple((str(a), str(b)) for a, b in d.pop("fixups"))
        o.engine = d                               # sisanya: lang, psm, min_conf, scale, ...
        return o


def image_masks(root: UiNode, opts: OcrOptions) -> list[Bounds]:
    rx = re.compile(opts.mask_desc, re.I) if opts.mask_desc else None
    screen = max((n.bounds.width * n.bounds.height for n in root.walk()), default=0)
    out = []
    for n in root.walk():
        if n is root or n.bounds.width <= 0 or n.bounds.height <= 0:
            continue
        if screen and n.bounds.width * n.bounds.height > opts.mask_max_fraction * screen:
            continue                              # latar belakang, bukan foto produk
        if (rx and n.content_desc and rx.search(n.content_desc)) or \
                any(n.cls.endswith(c) for c in opts.mask_classes):
            out.append(n.bounds)
    return out


def deepest_containing(root: UiNode, x: int, y: int) -> UiNode:
    """Node terdalam yang memuat titik (x, y); bila setara, yang tergambar belakangan (di atas)."""
    best, best_depth = root, 0
    stack = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        for c in node.children:
            b = c.bounds
            if b.left <= x < b.right and b.top <= y < b.bottom:
                if depth + 1 >= best_depth:
                    best, best_depth = c, depth + 1
                stack.append((c, depth + 1))
    return best


def merge_paragraphs(lines: list[OcrLine], is_breaker: Callable[[str], bool]) -> list[OcrLine]:
    """Gabungkan baris yang bersambung tepat di bawahnya (judul 2 baris), selama keduanya bukan baris
    'pemutus' (harga, terjual, rating, lencana). Baris yang bersebelahan (tab, tombol urutan) tidak digabung."""
    out: list[OcrLine] = []
    last: Optional[OcrLine] = None           # baris terakhir yang masuk ke paragraf out[-1]
    for ln in sorted(lines, key=lambda x: (x.bounds.top, x.bounds.left)):
        if out and last is not None and _continues(last, ln, is_breaker):
            p = out[-1]
            out[-1] = OcrLine(f"{p.text} {ln.text}",
                              Bounds(min(p.bounds.left, ln.bounds.left), p.bounds.top,
                                     max(p.bounds.right, ln.bounds.right), max(p.bounds.bottom, ln.bounds.bottom)),
                              min(p.conf, ln.conf))
        else:
            out.append(ln)
        last = ln
    return out


def _continues(prev: OcrLine, ln: OcrLine, is_breaker: Callable[[str], bool]) -> bool:
    if is_breaker(prev.text) or is_breaker(ln.text):
        return False
    a, b = prev.bounds, ln.bounds
    h = min(a.height, b.height) or 1
    gap = b.top - a.bottom
    overlap = min(a.right, b.right) - max(a.left, b.left)
    return -4 <= gap <= 1.2 * h and overlap > 0 and 0.6 <= a.height / (b.height or 1) <= 1.67


def apply_fixups(text: str, fixups: Iterable[tuple[str, str]]) -> str:
    for pat, repl in fixups:
        text = re.sub(pat, repl, text)
    return text.strip()


def augment(root: UiNode, lines: list[OcrLine], is_breaker: Callable[[str], bool]) -> int:
    """Sisipkan baris OCR sebagai node teks di kotak terdalam yang memuat titik tengahnya. Kembalikan jumlah node.
    Baris yang jatuh di node yang sudah punya teks (mis. kotak cari, tab) dilewati agar teksnya tidak dobel."""
    has_text = [n.bounds for n in root.walk() if (n.text or "").strip()]
    hosts: dict[int, tuple[UiNode, list[OcrLine]]] = {}
    for ln in lines:
        x, y = ln.bounds.center
        if any(b.left <= x < b.right and b.top <= y < b.bottom for b in has_text):
            continue
        host = deepest_containing(root, x, y)
        hosts.setdefault(id(host), (host, []))[1].append(ln)
    added = 0
    for host, lns in hosts.values():
        for para in merge_paragraphs(lns, is_breaker):
            host.children.append(UiNode(cls="android.widget.TextView", text=para.text,
                                        resource_id=OCR_RESOURCE_ID, package=host.package, bounds=para.bounds,
                                        parent=host))
            added += 1
    return added


def apply_ocr(root: UiNode, png: bytes, engine: OcrEngine, opts: OcrOptions,
              is_breaker: Callable[[str], bool]) -> int:
    """Baca screenshot dan sisipkan teksnya ke `root` (di tempat). Kembalikan jumlah node teks yang ditambahkan."""
    lines = engine.read(png, image_masks(root, opts))
    for ln in lines:
        ln.text = apply_fixups(ln.text, opts.fixups)
    return augment(root, [ln for ln in lines if ln.text], is_breaker)


def default_breaker(ignore_patterns: Iterable[str]) -> Callable[[str], bool]:
    """Baris yang tidak boleh digabung dengan baris lain: harga, terjual, rating, diskon, lencana."""
    from . import textparse as tp
    ignore = [re.compile(p, re.I) for p in ignore_patterns]

    def is_breaker(text: str) -> bool:
        return (tp.is_noise_text(text) or bool(_PRICEISH.match(text)) or tp.parse_sold(text) is not None
                or any(rx.search(text) for rx in ignore))
    return is_breaker
