"""Esempio end-to-end: dal CSV (o da dati demo) ai profili compositi TPO.

Uso:
    python examples/run_analysis.py --demo
    python examples/run_analysis.py --store bars_db --symbol AAT --tick 0.05
    python examples/run_analysis.py --csv path/AAPL_DataFrame.csv --tick 0.05
    python examples/run_analysis.py --csv ... --recheck --two-levels --out risultati

Sorgenti dati: --store legge dal database Parquet locale (creato da
scripts/export_to_parquet.py); --csv accetta anche il formato del vecchio
programma (colonne "1. open", "2. high", ... e indice "date").
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd

from tpo_engine import (
    CompositeBuilder,
    MergeConfig,
    ParquetBarStore,
    PriceGrid,
    TPOProfile,
    chart_frame,
    indicators_frame,
    profile_text,
    standardize_bars,
)


def auto_tick(bars: pd.DataFrame, min_ticks: int = 5) -> float:
    """Euristica del vecchio programma (range giornaliero minimo / min_ticks),
    con le guardie che mancavano: giorni a range nullo ignorati, tick > 0."""
    daily_range = bars.groupby(pd.Index(bars.index).date).apply(
        lambda day: float(day["high"].max() - day["low"].min())
    )
    daily_range = daily_range[daily_range > 0]
    if daily_range.empty:
        raise SystemExit("Tutti i giorni hanno range nullo: specifica --tick.")
    tick = round(daily_range.min() / min_ticks, 4)
    if tick <= 0:
        raise SystemExit("Tick automatico nullo (range minimi troppo piccoli): specifica --tick.")
    return tick


def demo_bars(seed: int = 7) -> pd.DataFrame:
    """Barre 30min sintetiche a regimi: fasi laterali (giorni che si fondono),
    breakout (nuovi compositi) e controtrend (inversioni)."""
    rng = np.random.default_rng(seed)
    regimes = [  # (giorni, drift totale per giorno)
        (6, 0.0), (4, 0.8), (3, 0.0), (5, -0.8), (2, 0.5),
        (4, -0.6), (6, 0.0), (4, 0.8), (6, 0.0),
    ]
    price = 25.0
    frames = []
    day = pd.Timestamp("2024-01-01")
    for days, drift in regimes:
        for _ in range(days):
            day = day + pd.offsets.BDay(1)
            times = pd.date_range(day + pd.Timedelta(hours=9, minutes=30), periods=13, freq="30min")
            rows = []
            for ts in times:
                path = price + np.cumsum(rng.normal(drift / 13 / 6, 0.05, 6))
                high, low = max(price, path.max()), min(price, path.min())
                rows.append((ts, price, high, low, path[-1], int(rng.integers(1_000, 20_000))))
                price = float(path[-1])
            frames.append(
                pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"]).set_index("date")
            )
    return pd.concat(frames)


def main() -> None:
    parser = argparse.ArgumentParser(description="Analisi TPO con merge e inversioni")
    parser.add_argument("--csv", help="CSV di barre intraday (formato vecchio programma o standard)")
    parser.add_argument("--store", help="cartella Parquet (es. bars_db) da cui leggere")
    parser.add_argument("--symbol", help="simbolo da leggere dallo store")
    parser.add_argument("--start", help="data iniziale (YYYY-MM-DD), solo con --store")
    parser.add_argument("--end", help="data finale (YYYY-MM-DD), solo con --store")
    parser.add_argument("--demo", action="store_true", help="usa dati sintetici dimostrativi")
    parser.add_argument("--tick", type=float, help="tick di prezzo (default: euristica automatica)")
    parser.add_argument("--min-ticks", type=int, default=5, help="livelli minimi per il tick automatico")
    parser.add_argument("--va", type=float, default=0.70, help="percentuale value area (default 0.70)")
    parser.add_argument("--two-levels", action="store_true", help="VA a due livelli per volta (CBOT classico)")
    parser.add_argument("--tie", choices=["up", "down"], default="up", help="lato vincente a parita' di TPO")
    parser.add_argument("--ib", type=int, default=2, help="sub-periodi dell'Initial Balance")
    parser.add_argument("--subperiod-minutes", type=int, help="ricampiona le barre a N minuti per lettera")
    parser.add_argument("--recheck", action="store_true", help="ricontrolla il merge col composito precedente (docx)")
    parser.add_argument("--style", choices=["letters", "blocks", "counts"], default="letters")
    parser.add_argument("--out", default="output", help="cartella di output")
    args = parser.parse_args()

    if args.demo:
        bars, name = demo_bars(), "DEMO"
    elif args.store:
        if not args.symbol:
            parser.error("--store richiede --symbol")
        store = ParquetBarStore(args.store)
        bars = store.read_bars(args.symbol, args.start, args.end)
        name = args.symbol.upper()
    elif args.csv:
        csv_path = Path(args.csv)
        bars = standardize_bars(pd.read_csv(csv_path, index_col="date"))
        name = csv_path.stem.split("_")[0]
    else:
        parser.error("specifica --csv, --store oppure --demo")

    if args.tick:
        tick = args.tick
    elif args.demo:
        tick = 0.05  # tick fisso e leggibile per i dati sintetici
    else:
        tick = auto_tick(bars, args.min_ticks)
    grid = PriceGrid(tick)
    print(f"{name}: {len(bars)} barre, tick {tick}")

    profile_kwargs = dict(
        va_pct=args.va, va_two_levels=args.two_levels, va_tie=args.tie, ib_subperiods=args.ib
    )
    daily_profiles = [
        TPOProfile.from_bars(day_bars, grid, subperiod_minutes=args.subperiod_minutes, **profile_kwargs)
        for _, day_bars in bars.groupby(pd.Index(bars.index).date)
    ]

    builder = CompositeBuilder(MergeConfig(recheck_previous_after_merge=args.recheck))
    for profile in daily_profiles:
        builder.add(profile)

    out_dir = Path(args.out) / name
    out_dir.mkdir(parents=True, exist_ok=True)
    builder.indicators.to_csv(out_dir / "indicatori.csv")
    chart_frame(builder.composites, style=args.style).to_csv(out_dir / "grafico_merge.csv")
    chart_frame(daily_profiles, style=args.style).to_csv(out_dir / "grafico_giornaliero.csv")
    try:
        builder.indicators.to_excel(out_dir / "indicatori.xlsx")
        chart_frame(builder.composites, style=args.style).to_excel(out_dir / "grafico_merge.xlsx")
    except ModuleNotFoundError:
        print("openpyxl non installato: export solo CSV")

    interesting = [e for e in builder.events if e.kind not in ("merge", "start")]
    print(f"\n{len(daily_profiles)} giorni -> {len(builder.composites)} compositi; eventi non-merge:")
    for event in interesting:
        detail = f"  ({event.detail})" if event.detail else ""
        print(f"  {event.period}  {event.kind:<18} attivo: {event.composite}{detail}")

    print("\nComposito attivo:")
    print(profile_text(builder.composites[-1]))
    print(f"\nOutput scritti in {out_dir}/")


if __name__ == "__main__":
    main()
