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


def _seg(a: int, b: int) -> int:
    """Number of integer levels in the inclusive range ``[a, b]`` (0 if empty)."""
    return max(0, b - a + 1)


def initiative_metrics(reference: TPOProfile, period: TPOProfile) -> dict[str, object]:
    """Initiative vs responsive volume of ``period`` against the reference
    value area (the previous active composite).

    Each 30-minute sub-period spreads its volume evenly over the tick levels it
    touched. A level is then classified by its position vs the reference value
    area and the sub-period's *own* close:

    - **above ``VAH_ref``**: buying that held (level ``<= close``) is
      *initiative buying*; the part rejected back down (level ``> close``) is
      *responsive selling*. Buying above value = intent; selling = reaction.
    - **below ``VAL_ref``**: mirror image -- selling that held (``>= close``) is
      *initiative selling*, the bounce (``< close``) is *responsive buying*.
    - **inside the value area**: *balance volume* -- trade accepted inside
      established value (no initiative, no response).

    Returns the four volume buckets plus three summaries:

    - ``"Net Initiative"`` = initiative buy - initiative sell (signed flow).
    - ``"Conviction"`` = (init buy - resp sell) - (init sell - resp buy):
      confirmed initiative discounted by the opposite rejection.
    - ``"Balance Volume %"`` = balance volume as a share of the day's volume.
    """
    vah = reference.value_area.high
    val = reference.value_area.low

    init_buy = resp_sell = init_sell = resp_buy = balance = total = 0.0
    for sub in period.subperiods:
        if sub.close_level is None:
            continue
        lo, hi, close = sub.lo, sub.hi, sub.close_level
        per_level = sub.volume / (hi - lo + 1)

        # above the reference value (levels strictly above VAH)
        a_lo = max(lo, vah + 1)
        if a_lo <= hi:
            init_buy += per_level * _seg(a_lo, min(hi, close))
            resp_sell += per_level * _seg(max(a_lo, close + 1), hi)
        # below the reference value (levels strictly below VAL)
        b_hi = min(hi, val - 1)
        if lo <= b_hi:
            init_sell += per_level * _seg(max(lo, close), b_hi)
            resp_buy += per_level * _seg(lo, min(b_hi, close - 1))
        # inside the reference value area
        balance += per_level * _seg(max(lo, val), min(hi, vah))
        total += sub.volume

    net = init_buy - init_sell
    conviction = (init_buy - resp_sell) - (init_sell - resp_buy)
    return {
        "Initiative Buy": round(init_buy, 1),
        "Responsive Sell": round(resp_sell, 1),
        "Initiative Sell": round(init_sell, 1),
        "Responsive Buy": round(resp_buy, 1),
        "Net Initiative": round(net, 1),
        "Conviction": round(conviction, 1),
        "Balance Volume %": round(100.0 * balance / total, 1) if total else 0.0,
    }


def indicators_frame(profiles: Iterable[TPOProfile]) -> pd.DataFrame:
    """One indicator row per profile, indexed by profile name."""
    profiles = list(profiles)
    frame = pd.DataFrame([indicator_row(p) for p in profiles])
    frame.index = pd.Index([p.name for p in profiles], name="Period")
    return frame
