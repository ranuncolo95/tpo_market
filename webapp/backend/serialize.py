"""TPOProfile -> dict JSON-serializzabili per l'API web."""

from __future__ import annotations

import math
from typing import Any

from tpo_engine import InversionZone, TPOProfile
from tpo_engine.grid import PriceGrid
from tpo_engine.render import profile_column
from tpo_engine.indicators import indicator_row


def _clean(value: Any) -> Any:
    """Valori numpy/pandas -> tipi JSON nativi (NaN -> None)."""
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    return str(value)


def zone_dict(zone: InversionZone, grid: PriceGrid) -> dict[str, Any]:
    """Zona rifiutata da un tentativo direzionale fallito, in prezzi."""
    return {
        "createdBy": str(zone.created_by),
        "source": str(zone.source),
        "direction": zone.direction,
        "lowPrice": grid.to_price(zone.low_level),
        "highPrice": grid.to_price(zone.high_level),
        "touchedBy": str(zone.touched_by) if zone.touched_by is not None else None,
    }


def profile_dict(profile: TPOProfile) -> dict[str, Any]:
    """Un profilo (giornaliero o composito) come dict per il frontend."""
    grid = profile.grid
    ib_low, ib_high = profile.initial_balance()
    letters = profile_column(profile, style="letters")  # prezzo -> lettere, decrescente
    counts = profile.to_counts_series()
    return {
        "name": str(profile.name),
        "levels": [
            {"price": float(price), "letters": text, "count": int(counts.loc[price])}
            for price, text in letters.items()
        ],
        "pocPrice": profile.poc_price,
        "vahPrice": profile.vah_price,
        "valPrice": profile.val_price,
        "ibHigh": grid.to_price(ib_high),
        "ibLow": grid.to_price(ib_low),
        "openPrice": profile.open_price,
        "closePrice": profile.close_price,
        "highPrice": profile.high_price,
        "lowPrice": profile.low_price,
        "direction": profile.direction,
        "attemptedDirection": profile.attempted_direction,
        "inversion": profile.inversion,
        "mergedNames": [str(n) for n in profile.merged_names],
        "indicators": {key: _clean(val) for key, val in indicator_row(profile).items()},
    }
