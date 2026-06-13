"""Core TPO profile.

A profile is a set of *sub-periods* (the "letters" of a Market Profile,
default 30 minutes each). Each sub-period contributes one TPO to every
integer price level it touched. Statistics follow the Sierra Chart
"Time Price Opportunity Charts" documentation:

- POC: level with the highest TPO count; ties resolved toward the midpoint
  of the profile range, then toward the higher level.
- Value Area: expand from the POC one level (or two, the classic CBOT
  variant) at a time toward the side with the larger TPO sum until the
  configured percentage (default 70%) of total TPOs is included. Ties
  expand upward by default (configurable).
- Initial Balance: range of the first N sub-periods (default 2).
- Rotation factor: per sub-period, +1/-1 for a higher/lower high than the
  previous sub-period, plus +1/-1 for a higher/lower low ("attempted
  direction" of the day).
- Singles, buying/selling tails, poor high/low from single-print runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from .grid import PriceGrid

DEFAULT_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


@dataclass(frozen=True)
class SubPeriod:
    """Price extent of one time sub-period (one letter of the profile)."""

    start: object  # sortable timestamp-like; only used for ordering/reporting
    lo: int  # lowest level touched, inclusive
    hi: int  # highest level touched, inclusive
    open_level: int | None = None
    close_level: int | None = None
    volume: float = 0.0
    letter: str = ""

    def __post_init__(self) -> None:
        if self.hi < self.lo:
            raise ValueError(f"sub-period hi < lo: {self}")


@dataclass(frozen=True)
class ValueArea:
    """Value area bounds in integer levels, inclusive."""

    low: int
    high: int
    tpo_count: int

    def contains(self, level: int) -> bool:
        return self.low <= level <= self.high

    @property
    def n_levels(self) -> int:
        return self.high - self.low + 1

    def overlap_levels(self, other: "ValueArea") -> int:
        """Number of integer levels shared with ``other`` (0 if disjoint)."""
        return max(0, min(self.high, other.high) - max(self.low, other.low) + 1)


class TPOProfile:
    """TPO profile over one or more sub-periods, on an integer PriceGrid.

    Parameters mirror Sierra Chart inputs:

    - ``va_pct``        -> "TPO Value Area %" (default 0.70)
    - ``va_two_levels`` -> "Count 2 Levels at a Time for Value Area"
    - ``ib_subperiods`` -> "Initial Balance Range" (number of sub-periods)
    - ``va_tie``        -> side that wins a tie while expanding the value
                           area: "up" (default) or "down".

    ``direction`` and ``inversion`` are bookkeeping fields used by the
    composite builder; they do not affect profile statistics.
    """

    def __init__(
        self,
        name: object,
        grid: PriceGrid,
        subperiods: Sequence[SubPeriod],
        *,
        va_pct: float = 0.70,
        va_two_levels: bool = False,
        va_tie: str = "up",
        ib_subperiods: int = 2,
        direction: int = 0,
    ) -> None:
        if not subperiods:
            raise ValueError("a profile needs at least one sub-period")
        if not 0.0 < va_pct <= 1.0:
            raise ValueError(f"va_pct must be in (0, 1], got {va_pct}")
        if va_tie not in ("up", "down"):
            raise ValueError(f'va_tie must be "up" or "down", got {va_tie!r}')

        self.name = name
        self.grid = grid
        self.subperiods: list[SubPeriod] = list(subperiods)
        self.va_pct = float(va_pct)
        self.va_two_levels = bool(va_two_levels)
        self.va_tie = va_tie
        self.ib_subperiods = int(ib_subperiods)
        self.direction = direction
        # Direction the composite *attempted* when it broke away from the
        # prior value (close above/below the previous value area). Frozen at
        # creation -- never refreshed by merges -- so it still identifies the
        # composite as a trend/counter leg even after merges drag ``direction``
        # elsewhere. Always +-1 for a composite born from a breakout, 0 for the
        # first composite and for one reset by a neutral fold.
        self.attempted_direction = 0
        self.inversion: str | None = None
        self.merged_names: list[object] = []
        # Per-level numeric data (e.g. bid/ask volume from order flow),
        # keyed by metric name then by integer level.
        self.level_data: dict[str, dict[int, float]] = {}
        self._recompute()

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    @classmethod
    def from_bars(
        cls,
        bars: pd.DataFrame,
        grid: PriceGrid,
        name: object = None,
        *,
        subperiod_minutes: int | None = None,
        letters: str = DEFAULT_LETTERS,
        **profile_kwargs,
    ) -> "TPOProfile":
        """Build a profile from OHLC bars.

        ``bars`` must have columns open/high/low/close (volume optional) and
        a DatetimeIndex. Each bar is one sub-period; pass
        ``subperiod_minutes`` to resample finer bars into letter periods
        first (Sierra Chart "TPO Letter/Block Time Period Length").
        """
        missing = {"open", "high", "low", "close"} - set(bars.columns)
        if missing:
            raise ValueError(f"bars are missing columns: {sorted(missing)}")
        bars = bars.sort_index().dropna(subset=["high", "low"])
        if subperiod_minutes is not None:
            agg = {"open": "first", "high": "max", "low": "min", "close": "last"}
            if "volume" in bars.columns:
                agg["volume"] = "sum"
            bars = (
                bars.resample(f"{int(subperiod_minutes)}min")
                .agg(agg)
                .dropna(subset=["high", "low"])
            )
        if bars.empty:
            raise ValueError("no usable bars to build the profile")

        has_volume = "volume" in bars.columns
        subs: list[SubPeriod] = []
        for i, (ts, row) in enumerate(bars.iterrows()):
            level_a = grid.to_level(float(row["low"]))
            level_b = grid.to_level(float(row["high"]))
            volume = float(row["volume"]) if has_volume and pd.notna(row["volume"]) else 0.0
            subs.append(
                SubPeriod(
                    start=ts,
                    lo=min(level_a, level_b),
                    hi=max(level_a, level_b),
                    open_level=grid.to_level(float(row["open"])),
                    close_level=grid.to_level(float(row["close"])),
                    volume=volume,
                    letter=letters[i % len(letters)],
                )
            )
        if name is None:
            first = bars.index[0]
            name = first.date() if hasattr(first, "date") else first
        return cls(name, grid, subs, **profile_kwargs)

    def copy(self) -> "TPOProfile":
        """Independent copy (SubPeriods are immutable and shared)."""
        clone = TPOProfile(
            self.name,
            self.grid,
            list(self.subperiods),
            va_pct=self.va_pct,
            va_two_levels=self.va_two_levels,
            va_tie=self.va_tie,
            ib_subperiods=self.ib_subperiods,
            direction=self.direction,
        )
        clone.attempted_direction = self.attempted_direction
        clone.inversion = self.inversion
        clone.merged_names = list(self.merged_names)
        clone.level_data = {key: dict(values) for key, values in self.level_data.items()}
        return clone

    # ------------------------------------------------------------------
    # derived statistics
    # ------------------------------------------------------------------
    def _recompute(self) -> None:
        lows = np.array([sp.lo for sp in self.subperiods], dtype=np.int64)
        highs = np.array([sp.hi for sp in self.subperiods], dtype=np.int64)
        self.min_level = int(lows.min())
        self.max_level = int(highs.max())
        n = self.max_level - self.min_level + 1

        # Interval stacking: O(levels + subperiods), exact integer counts.
        diff = np.zeros(n + 1, dtype=np.int64)
        np.add.at(diff, lows - self.min_level, 1)
        np.add.at(diff, highs - self.min_level + 1, -1)
        self.counts = np.cumsum(diff[:-1])

        self.total_tpos = int(self.counts.sum())
        self.volume = float(sum(sp.volume for sp in self.subperiods))
        self.poc_level = self._poc()
        self.poc_count = int(self.counts[self.poc_level - self.min_level])
        self.value_area = self._value_area()
        self.rotation_factor = self._rotation_factor()

    def _poc(self) -> int:
        candidates = np.flatnonzero(self.counts == self.counts.max())
        mid = (len(self.counts) - 1) / 2.0
        # Closest to the midpoint of the range; on a tie, the higher level.
        best = min(candidates, key=lambda i: (abs(i - mid), -i))
        return self.min_level + int(best)

    def _value_area(self) -> ValueArea:
        counts = self.counts
        n = len(counts)
        lo = hi = self.poc_level - self.min_level
        included = int(counts[lo])
        target = self.total_tpos * self.va_pct
        step = 2 if self.va_two_levels else 1

        while included < target and (lo > 0 or hi < n - 1):
            up = int(counts[hi + 1 : min(hi + 1 + step, n)].sum()) if hi < n - 1 else -1
            down = int(counts[max(lo - step, 0) : lo].sum()) if lo > 0 else -1
            go_up = up > down or (up == down and self.va_tie == "up")
            if go_up:
                new_hi = min(hi + step, n - 1)
                included += int(counts[hi + 1 : new_hi + 1].sum())
                hi = new_hi
            else:
                new_lo = max(lo - step, 0)
                included += int(counts[new_lo:lo].sum())
                lo = new_lo

        return ValueArea(self.min_level + lo, self.min_level + hi, included)

    def _rotation_factor(self) -> int:
        rf = 0
        for prev, cur in zip(self.subperiods, self.subperiods[1:]):
            rf += (cur.hi > prev.hi) - (cur.hi < prev.hi)
            rf += (cur.lo > prev.lo) - (cur.lo < prev.lo)
        return rf

    # ------------------------------------------------------------------
    # levels and prices
    # ------------------------------------------------------------------
    @property
    def n_levels(self) -> int:
        return self.max_level - self.min_level + 1

    @property
    def levels(self) -> np.ndarray:
        return np.arange(self.min_level, self.max_level + 1)

    @property
    def open_level(self) -> int:
        sp = self.subperiods[0]
        return sp.open_level if sp.open_level is not None else (sp.lo + sp.hi) // 2

    @property
    def close_level(self) -> int:
        sp = self.subperiods[-1]
        return sp.close_level if sp.close_level is not None else (sp.lo + sp.hi) // 2

    @property
    def open_price(self) -> float:
        return self.grid.to_price(self.open_level)

    @property
    def close_price(self) -> float:
        return self.grid.to_price(self.close_level)

    @property
    def high_price(self) -> float:
        return self.grid.to_price(self.max_level)

    @property
    def low_price(self) -> float:
        return self.grid.to_price(self.min_level)

    @property
    def poc_price(self) -> float:
        return self.grid.to_price(self.poc_level)

    @property
    def vah_price(self) -> float:
        return self.grid.to_price(self.value_area.high)

    @property
    def val_price(self) -> float:
        return self.grid.to_price(self.value_area.low)

    @property
    def mid_price(self) -> float:
        return round((self.low_price + self.high_price) / 2.0, self.grid.decimals + 1)

    # ------------------------------------------------------------------
    # Sierra Chart auxiliary statistics
    # ------------------------------------------------------------------
    @property
    def tpos_above_poc(self) -> int:
        return int(self.counts[self.poc_level - self.min_level + 1 :].sum())

    @property
    def tpos_below_poc(self) -> int:
        return int(self.counts[: self.poc_level - self.min_level].sum())

    def initial_balance(self) -> tuple[int, int]:
        """(low_level, high_level) of the first ``ib_subperiods`` sub-periods."""
        subs = self.subperiods[: max(1, self.ib_subperiods)]
        return min(sp.lo for sp in subs), max(sp.hi for sp in subs)

    def _single_runs(self) -> list[tuple[int, int]]:
        """Contiguous runs of count == 1 as (start_idx, end_idx), inclusive."""
        ones = self.counts == 1
        runs: list[tuple[int, int]] = []
        i = 0
        n = len(ones)
        while i < n:
            if ones[i]:
                j = i
                while j + 1 < n and ones[j + 1]:
                    j += 1
                runs.append((i, j))
                i = j + 1
            else:
                i += 1
        return runs

    def single_prints(self) -> list[tuple[int, int]]:
        """Interior single-print runs as (low_level, high_level).

        Runs touching the profile extremes are reported separately as
        buying/selling tails.
        """
        n = len(self.counts)
        return [
            (self.min_level + a, self.min_level + b)
            for a, b in self._single_runs()
            if a != 0 and b != n - 1
        ]

    def buying_tail(self) -> int:
        """Length (levels) of the single-print run at the profile low."""
        runs = self._single_runs()
        if runs and runs[0][0] == 0:
            return runs[0][1] - runs[0][0] + 1
        return 0

    def selling_tail(self) -> int:
        """Length (levels) of the single-print run at the profile high."""
        runs = self._single_runs()
        if runs and runs[-1][1] == len(self.counts) - 1:
            return runs[-1][1] - runs[-1][0] + 1
        return 0

    @property
    def poor_high(self) -> bool:
        return int(self.counts[-1]) >= 2

    @property
    def poor_low(self) -> bool:
        return int(self.counts[0]) >= 2

    # ------------------------------------------------------------------
    # merging and order-flow data
    # ------------------------------------------------------------------
    def merge(self, other: "TPOProfile") -> "TPOProfile":
        """Absorb ``other`` (chronologically later) into this profile.

        Counts add exactly because both profiles live on the same integer
        grid. The merged close is ``other``'s close (its sub-periods are
        appended after this profile's), the open stays this profile's open.
        """
        if other is self:
            raise ValueError("cannot merge a profile into itself")
        if other.grid != self.grid:
            raise ValueError(
                f"grids differ ({self.grid.tick} vs {other.grid.tick}); "
                "profiles must share the same tick to merge"
            )
        self.subperiods.extend(other.subperiods)
        self.merged_names.append(other.name)
        self.merged_names.extend(other.merged_names)
        for key, values in other.level_data.items():
            self.attach_level_data(key, values)
        self._recompute()
        return self

    def attach_level_data(self, key: str, values: Mapping[int, float]) -> None:
        """Accumulate per-level data (e.g. order-flow bid/ask volume, delta).

        ``values`` maps integer level -> value; repeated calls (and merges)
        sum per level.
        """
        store = self.level_data.setdefault(key, {})
        for level, value in values.items():
            store[level] = store.get(level, 0.0) + float(value)

    def level_values(self, key: str) -> np.ndarray:
        """Per-level data aligned with ``counts`` (zeros where absent)."""
        out = np.zeros(self.n_levels, dtype=float)
        for level, value in self.level_data.get(key, {}).items():
            if self.min_level <= level <= self.max_level:
                out[level - self.min_level] = value
        return out

    # ------------------------------------------------------------------
    def to_counts_series(self) -> pd.Series:
        """TPO count per price, descending price order (like the old export)."""
        prices = [self.grid.to_price(level) for level in self.levels]
        series = pd.Series(self.counts, index=prices, name=self.name)
        return series.sort_index(ascending=False)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"TPOProfile({self.name!r}, levels=[{self.low_price}..{self.high_price}], "
            f"poc={self.poc_price}, va=[{self.val_price}..{self.vah_price}], "
            f"tpos={self.total_tpos}, subperiods={len(self.subperiods)}, "
            f"direction={self.direction})"
        )
