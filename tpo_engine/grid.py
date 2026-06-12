"""Integer price grid.

Every price is mapped to an integer *level* (the index of its tick bucket).
All profile math (counts, POC, value area, merging) runs on integer levels,
so two profiles built independently always align exactly: 10.0666 and
10.0667 with tick 0.0333 land on the same level instead of producing two
near-duplicate float index labels.

Bucket semantics: level L covers prices in [L*tick, (L+1)*tick), which is
how Sierra Chart groups prices with "Letter/Block Price Increment in Ticks".
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Relative slack for float noise: 23.15 / 0.05 = 462.99999... must floor to 463.
_EPS = 1e-7


@dataclass(frozen=True)
class PriceGrid:
    """Maps float prices to integer tick levels and back."""

    tick: float

    def __post_init__(self) -> None:
        if not (self.tick > 0.0) or not math.isfinite(self.tick):
            raise ValueError(f"tick must be a positive finite number, got {self.tick!r}")

    @property
    def decimals(self) -> int:
        """Number of decimals used to round prices for display/export."""
        text = f"{self.tick:.10f}".rstrip("0")
        return len(text.split(".")[1]) if "." in text else 0

    def to_level(self, price: float) -> int:
        """Tick bucket containing `price` (floor, with float-noise slack)."""
        if not math.isfinite(price):
            raise ValueError(f"price must be finite, got {price!r}")
        return int(math.floor(price / self.tick + _EPS))

    def to_price(self, level: int) -> float:
        """Lower bound price of bucket `level`, rounded to grid decimals."""
        return round(level * self.tick, self.decimals)
