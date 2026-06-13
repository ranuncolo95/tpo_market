"""Indicator extraction from TPO profiles.

Column names "V.A. High", "V.A. Low", "Value Area Count" and "P.O.C. Count"
are kept identical to the original program's exports for continuity.
"""

from __future__ import annotations

from typing import Iterable

import pandas as pd

from .profile import TPOProfile


def indicator_row(profile: TPOProfile) -> dict[str, object]:
    """Flat dict of all profile statistics for one period."""
    ib_low, ib_high = profile.initial_balance()
    grid = profile.grid
    return {
        "Open": profile.open_price,
        "High": profile.high_price,
        "Low": profile.low_price,
        "Close": profile.close_price,
        "Volume": profile.volume,
        "P.O.C. Price": profile.poc_price,
        "P.O.C. Count": profile.poc_count,
        "V.A. High": profile.vah_price,
        "V.A. Low": profile.val_price,
        "Value Area Count": profile.value_area.tpo_count,
        "TPO Count": profile.total_tpos,
        "TPO Above POC": profile.tpos_above_poc,
        "TPO Below POC": profile.tpos_below_poc,
        "Rotation Factor": profile.rotation_factor,
        "IB High": grid.to_price(ib_high),
        "IB Low": grid.to_price(ib_low),
        "Single Prints": len(profile.single_prints()),
        "Buying Tail": profile.buying_tail(),
        "Selling Tail": profile.selling_tail(),
        "Poor High": profile.poor_high,
        "Poor Low": profile.poor_low,
        "Direction": profile.direction,
        "Sub-Periods": len(profile.subperiods),
    }


def value_area_metrics(reference: TPOProfile, period: TPOProfile) -> dict[str, object]:
    """Market-state metrics of ``period``'s value area against the reference
    (the previous active composite). Continuous measures, no labels:

    - ``"VA Overlap %"``: share of the current value area that overlaps the
      reference -- 100 = fully inside the established value (acceptance /
      balance), 0 = entirely outside it (breakout / expansion).
    - ``"Value Shift"``: migration of the value-area midpoint, in price
      (signed; > 0 = value moved up, < 0 = down).
    - ``"POC Shift"``: migration of the point of control, in price (signed).
    """
    ref_va, cur_va = reference.value_area, period.value_area
    overlap = ref_va.overlap_levels(cur_va)
    ref_mid = (reference.val_price + reference.vah_price) / 2.0
    cur_mid = (period.val_price + period.vah_price) / 2.0
    dec = period.grid.decimals
    return {
        "VA Overlap %": round(100.0 * overlap / cur_va.n_levels, 1),
        "Value Shift": round(cur_mid - ref_mid, dec),
        "POC Shift": round(period.poc_price - reference.poc_price, dec),
    }


def indicators_frame(profiles: Iterable[TPOProfile]) -> pd.DataFrame:
    """One indicator row per profile, indexed by profile name."""
    profiles = list(profiles)
    frame = pd.DataFrame([indicator_row(p) for p in profiles])
    frame.index = pd.Index([p.name for p in profiles], name="Period")
    return frame
