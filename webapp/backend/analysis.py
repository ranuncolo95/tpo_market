"""Pipeline di analisi per l'API: store Parquet -> profili giornalieri ->
compositi. Stessa sequenza di examples/run_analysis.py, ma in memoria e
con cache (i Parquet sono statici)."""

from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from tpo_engine import (
    CompositeBuilder,
    MergeConfig,
    ParquetBarStore,
    PriceGrid,
    TPOProfile,
    auto_tick,
)

from .serialize import _clean, profile_dict

_REPO_ROOT = Path(__file__).resolve().parents[2]
BARS_DB = Path(os.environ.get("TPO_BARS_DB", _REPO_ROOT / "bars_db"))


def store() -> ParquetBarStore:
    return ParquetBarStore(BARS_DB)


def symbol_range(symbol: str) -> dict[str, str]:
    bars = store().read_bars(symbol)
    if bars.empty:
        raise ValueError(f"nessuna barra per {symbol!r}")
    return {
        "first": str(pd.Timestamp(bars.index[0]).date()),
        "last": str(pd.Timestamp(bars.index[-1]).date()),
    }


@lru_cache(maxsize=32)
def analyze(
    symbol: str,
    start: str | None,
    end: str | None,
    tick: float | None,
    recheck: bool,
) -> dict[str, Any]:
    bars = store().read_bars(symbol, start, end)
    if bars.empty:
        raise ValueError(f"nessuna barra per {symbol!r} nell'intervallo richiesto")

    resolved_tick = tick if tick else auto_tick(bars)
    grid = PriceGrid(resolved_tick)

    daily_profiles = [
        TPOProfile.from_bars(day_bars, grid)
        for _, day_bars in bars.groupby(pd.Index(bars.index).date)
    ]

    builder = CompositeBuilder(MergeConfig(recheck_previous_after_merge=recheck))
    for profile in daily_profiles:
        builder.add(profile)

    indicators = builder.indicators
    day_indicators = [
        {"Period": str(period), **{key: _clean(val) for key, val in row.items()}}
        for period, row in indicators.iterrows()
    ]
    return {
        "symbol": symbol.upper(),
        "tick": resolved_tick,
        "decimals": grid.decimals,
        "daily": [profile_dict(p) for p in daily_profiles],
        "composites": [profile_dict(p) for p in builder.composites],
        "events": [
            {
                "period": str(e.period),
                "kind": e.kind,
                "composite": str(e.composite),
                "detail": e.detail,
            }
            for e in builder.events
        ],
        "dayIndicators": day_indicators,
    }
