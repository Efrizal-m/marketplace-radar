"""Registry plugin marketplace. Tambah marketplace baru: buat modul dengan fungsi `plugin()` lalu daftarkan di sini."""
from __future__ import annotations

from typing import Any, Callable, Optional

from . import blibli, shopee, tokopedia
from .base import MarketplacePlugin, NavigationError, NavStep, Store

REGISTRY: dict[str, Callable[[], MarketplacePlugin]] = {
    "shopee": shopee.plugin,
    "tokopedia": tokopedia.plugin,
    "blibli": blibli.plugin,
}


def get_plugin(name: str, overrides: Optional[dict[str, Any]] = None) -> MarketplacePlugin:
    try:
        factory = REGISTRY[name.lower()]
    except KeyError:
        raise ValueError(f"Marketplace '{name}' belum didukung. Pilihan: {', '.join(REGISTRY)}") from None
    return factory().with_overrides(overrides)


__all__ = ["MarketplacePlugin", "NavigationError", "NavStep", "Store", "get_plugin", "REGISTRY"]
