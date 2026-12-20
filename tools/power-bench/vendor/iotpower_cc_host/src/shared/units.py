"""Small formatting / unit helpers shared by every layer (stdlib only)."""

from __future__ import annotations

SI_PREFIXES = (
    (1e3, "k"),
    (1.0, ""),
    (1e-3, "m"),
    (1e-6, "µ"),
    (1e-9, "n"),
)


def eng(value: float, unit: str, digits: int = 3) -> str:
    """Format ``value`` with an engineering prefix, e.g. ``eng(0.0012, 'A') -> '1.200 mA'``."""
    if value == 0:
        return f"0 {unit}"
    magnitude = abs(value)
    for scale, prefix in SI_PREFIXES:
        if magnitude >= scale:
            return f"{value / scale:.{digits}f} {prefix}{unit}"
    return f"{value / 1e-12:.{digits}f} p{unit}"


def mwh_from_watt_seconds(watt_seconds: float) -> float:
    """Convert W·s (joules) to mWh."""
    return watt_seconds / 3.6
