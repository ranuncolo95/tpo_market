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

from tpo_engine.indicators import value_area_metrics

from .serialize import _clean, profile_dict, zone_dict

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
def _daily_profiles(
    symbol: str,
    start: str | None,
    end: str | None,
    tick: float | None,
) -> tuple[PriceGrid, tuple[TPOProfile, ...]]:
    """Grid + profili giornalieri, cache condivisa tra analisi e debug.
    I profili cacheati non vengono mai mutati (builder.add copia)."""
    bars = store().read_bars(symbol, start, end)
    if bars.empty:
        raise ValueError(f"nessuna barra per {symbol!r} nell'intervallo richiesto")
    grid = PriceGrid(tick if tick else auto_tick(bars))
    profiles = tuple(
        TPOProfile.from_bars(day_bars, grid)
        for _, day_bars in bars.groupby(pd.Index(bars.index).date)
    )
    return grid, profiles


def _event_dict(event: Any) -> dict[str, str]:
    return {
        "period": str(event.period),
        "kind": event.kind,
        "composite": str(event.composite),
        "detail": event.detail,
    }


@lru_cache(maxsize=32)
def analyze(
    symbol: str,
    start: str | None,
    end: str | None,
    tick: float | None,
    recheck: bool,
) -> dict[str, Any]:
    grid, daily_profiles = _daily_profiles(symbol, start, end, tick)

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
        "tick": grid.tick,
        "decimals": grid.decimals,
        "daily": [profile_dict(p) for p in daily_profiles],
        "composites": [profile_dict(p) for p in builder.composites],
        "events": [_event_dict(e) for e in builder.events],
        "zones": [zone_dict(z, grid) for z in builder.zones],
        "dayIndicators": day_indicators,
    }


@lru_cache(maxsize=512)
def debug_step(
    symbol: str,
    start: str | None,
    end: str | None,
    tick: float | None,
    recheck: bool,
    step: int,
) -> dict[str, Any]:
    """Stato del debugger passo-passo: composites dopo i giorni [0..step]
    applicati, piu' il giorno successivo con la valutazione pendente (cosa
    fara' il builder quando si avanza). Stateless: ogni step ricostruisce il
    builder, i profili giornalieri vengono dalla cache."""
    grid, profiles = _daily_profiles(symbol, start, end, tick)
    step = max(0, min(step, len(profiles) - 1))

    builder = CompositeBuilder(MergeConfig(recheck_previous_after_merge=recheck))
    for profile in profiles[: step + 1]:
        builder.add(profile)
    applied = builder.events[-1]
    composites = [profile_dict(p) for p in builder.composites]
    # snapshot prima dell'add pendente, che muterebbe zone e composites
    zones = [zone_dict(z, grid) for z in builder.zones]

    pending_day = pending_event = pending_metrics = None
    if step + 1 < len(profiles):
        nxt = profiles[step + 1]
        # metriche di stato mercato del giorno pendente vs composite attivo
        reference = builder.composites[-1]
        pending_metrics = {k: _clean(v) for k, v in value_area_metrics(reference, nxt).items()}
        pending_event = _event_dict(builder.add(nxt))
        pending_day = profile_dict(nxt)

    return {
        "symbol": symbol.upper(),
        "tick": grid.tick,
        "decimals": grid.decimals,
        "step": step,
        "totalSteps": len(profiles),
        "periods": [str(p.name) for p in profiles],
        "composites": composites,
        "zones": zones,
        "appliedEvent": _event_dict(applied),
        "pendingDay": pending_day,
        "pendingEvent": pending_event,
        "pendingMetrics": pending_metrics,
    }
