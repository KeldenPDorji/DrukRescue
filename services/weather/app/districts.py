"""Coordinates (lat, lng) of all 20 dzongkhag headquarters.

Source: Open-Meteo geocoding API (GeoNames), rounded to 4 decimals (about 11 m).
"""

from __future__ import annotations

DISTRICTS: dict[str, tuple[float, float]] = {
    "bumthang": (27.5492, 90.7525),  # Jakar
    "chhukha": (27.0989, 89.5360),  # Tsimasham
    "dagana": (27.0753, 89.8769),
    "gasa": (27.9037, 89.7269),
    "haa": (27.3875, 89.2807),
    "lhuentse": (27.6679, 91.1839),
    "mongar": (27.2747, 91.2396),
    "paro": (27.4305, 89.4133),
    "pemagatshel": (27.0380, 91.4031),
    "punakha": (27.5914, 89.8774),
    "samdrup jongkhar": (26.8007, 91.5052),
    "samtse": (26.8990, 89.0995),
    "sarpang": (26.8640, 90.2675),
    "thimphu": (27.4661, 89.6419),
    "trashi yangtse": (27.6116, 91.4980),
    "trashigang": (27.3331, 91.5542),
    "trongsa": (27.5026, 90.5072),
    "tsirang": (27.0219, 90.1229),
    "wangdue phodrang": (27.4862, 89.8992),
    "zhemgang": (27.2169, 90.6579),
}


def normalise(name: str) -> str:
    """'Wangdue-Phodrang', 'wangdue_phodrang' and 'Wangdue  Phodrang' are all the same district."""
    return " ".join(name.lower().replace("-", " ").replace("_", " ").split())
