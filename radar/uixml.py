"""Parser untuk hasil `uiautomator dump` (XML hierarki layar Android)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Iterator, Optional

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


@dataclass
class Bounds:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    @property
    def center(self) -> tuple[int, int]:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)

    def as_str(self) -> str:
        return f"[{self.left},{self.top}][{self.right},{self.bottom}]"

    @classmethod
    def parse(cls, s: str) -> "Bounds":
        m = _BOUNDS_RE.match(s or "")
        if not m:
            return cls(0, 0, 0, 0)
        return cls(*(int(g) for g in m.groups()))


@dataclass
class UiNode:
    cls: str = ""
    text: str = ""
    content_desc: str = ""
    resource_id: str = ""
    package: str = ""
    clickable: bool = False
    selected: bool = False
    scrollable: bool = False
    enabled: bool = True
    bounds: Bounds = field(default_factory=lambda: Bounds(0, 0, 0, 0))
    children: list["UiNode"] = field(default_factory=list)
    parent: Optional["UiNode"] = field(default=None, repr=False)

    @property
    def label(self) -> str:
        """Teks yang terlihat: `text`, atau `content-desc` bila text kosong."""
        t = (self.text or "").strip()
        if t:
            return t
        return (self.content_desc or "").strip()

    def walk(self) -> Iterator["UiNode"]:
        yield self
        for c in self.children:
            yield from c.walk()

    def texts(self) -> list["UiNode"]:
        """Node bertext dalam subtree, urut atas-ke-bawah lalu kiri-ke-kanan."""
        out = [n for n in self.walk() if n.label]
        out.sort(key=lambda n: (n.bounds.top, n.bounds.left))
        return out

    def ancestors(self) -> Iterator["UiNode"]:
        p = self.parent
        while p is not None:
            yield p
            p = p.parent


class UiDumpError(ValueError):
    pass


def _to_node(el: ET.Element, parent: Optional[UiNode]) -> UiNode:
    a = el.attrib
    n = UiNode(
        cls=a.get("class", ""),
        text=a.get("text", ""),
        content_desc=a.get("content-desc", ""),
        resource_id=a.get("resource-id", ""),
        package=a.get("package", ""),
        clickable=a.get("clickable") == "true",
        selected=a.get("selected") == "true",
        scrollable=a.get("scrollable") == "true",
        enabled=a.get("enabled", "true") != "false",
        bounds=Bounds.parse(a.get("bounds", "")),
        parent=parent,
    )
    for child in el:
        if child.tag == "node":
            n.children.append(_to_node(child, n))
    return n


def parse_dump(xml_text: str) -> UiNode:
    """Ubah XML uiautomator menjadi pohon UiNode. Akar sintetis ber-class 'hierarchy'."""
    if not xml_text or "<hierarchy" not in xml_text:
        raise UiDumpError("Dump kosong atau bukan XML uiautomator")
    # uiautomator kadang mencetak teks status sebelum/sesudah XML
    start = xml_text.index("<?xml") if "<?xml" in xml_text else xml_text.index("<hierarchy")
    end = xml_text.rindex("</hierarchy>") + len("</hierarchy>")
    try:
        root_el = ET.fromstring(xml_text[start:end])
    except ET.ParseError as e:
        raise UiDumpError(f"XML rusak: {e}") from e
    root = UiNode(cls="hierarchy")
    for child in root_el:
        if child.tag == "node":
            root.children.append(_to_node(child, root))
    if root.children:
        root.bounds = root.children[0].bounds
    return root


def all_labels(root: UiNode) -> list[str]:
    return [n.label for n in root.texts()]


def packages(root: UiNode) -> set[str]:
    return {n.package for n in root.walk() if n.package}


def find_by_text(root: UiNode, pattern: str, flags: int = re.IGNORECASE) -> list[UiNode]:
    rx = re.compile(pattern, flags)
    return [n for n in root.texts() if rx.search(n.label)]


def find_clickable_by_text(root: UiNode, pattern: str) -> Optional[UiNode]:
    """Cari node yang teksnya cocok, lalu naik ke leluhur clickable terdekat (atau node itu sendiri)."""
    for n in find_by_text(root, pattern):
        if n.clickable:
            return n
        for anc in n.ancestors():
            if anc.clickable and anc.bounds.height < 400:
                return anc
        return n
    return None


def to_xml(root: UiNode) -> str:
    """Pohon UiNode -> XML bergaya uiautomator yang bisa dibaca lagi parse_dump() (mis. setelah teks OCR disisipkan,
    supaya `radar parse-xml` bisa diulang tanpa HP dan tanpa OCR)."""
    from xml.sax.saxutils import quoteattr
    out = ["<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>", '<hierarchy rotation="0">']

    def emit(n: UiNode, idx: int, depth: int) -> None:
        attrs = (f'index="{idx}" text={quoteattr(n.text)} resource-id={quoteattr(n.resource_id)} '
                 f'class={quoteattr(n.cls)} package={quoteattr(n.package)} content-desc={quoteattr(n.content_desc)} '
                 f'clickable="{str(n.clickable).lower()}" enabled="{str(n.enabled).lower()}" '
                 f'scrollable="{str(n.scrollable).lower()}" selected="{str(n.selected).lower()}" '
                 f'bounds="{n.bounds.as_str()}"')
        pad = "  " * depth
        if not n.children:
            out.append(f"{pad}<node {attrs} />")
            return
        out.append(f"{pad}<node {attrs}>")
        for i, c in enumerate(n.children):
            emit(c, i, depth + 1)
        out.append(f"{pad}</node>")

    for i, c in enumerate(root.children if root.cls == "hierarchy" else [root]):
        emit(c, i, 1)
    out.append("</hierarchy>")
    return "\n".join(out)
