"""Aggiorna lo store Parquet con le barre piu' recenti.

Sorgente di default: Yahoo Finance (gratuita, finestra 30m = ultimi ~60
giorni: adatta alla manutenzione periodica, non al backfill di buchi piu'
vecchi). Quando si sceglie un provider a pagamento basta implementare un
BarSource e passarlo qui — lo store non cambia.

Uso:
    python scripts/update_bars.py --store bars_db --symbols AAT ACAD
    python scripts/update_bars.py --store bars_db --all --pause 1.5
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd

from tpo_engine import Instrument, ParquetBarStore, YFinanceSource


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", default="bars_db")
    parser.add_argument("--symbols", nargs="*", default=[])
    parser.add_argument("--all", action="store_true", help="aggiorna tutti i simboli dello store")
    parser.add_argument("--pause", type=float, default=1.0, help="pausa tra simboli (rate limit)")
    args = parser.parse_args()

    store = ParquetBarStore(args.store)
    symbols = store.symbols if args.all else [s.upper() for s in args.symbols]
    if not symbols:
        parser.error("specifica --symbols ... oppure --all")

    source = YFinanceSource(pause_seconds=args.pause)
    today = str(pd.Timestamp.now().date())
    total_added, failures = 0, []
    for i, symbol in enumerate(symbols, 1):
        last = store.last_timestamp(symbol)
        try:
            added = store.update_from_source(source, Instrument(symbol), end=today)
        except Exception as exc:
            failures.append(symbol)
            print(f"[{i}/{len(symbols)}] {symbol}: ERRORE {exc}")
            time.sleep(args.pause * 5)
            continue
        total_added += added
        gap = ""
        if last is not None and (pd.Timestamp.now() - last).days > YFinanceSource.MAX_LOOKBACK_DAYS:
            gap = f"  (resta un buco dopo {last.date()}: serve backfill)"
        print(f"[{i}/{len(symbols)}] {symbol}: +{added} barre{gap}")

    print(f"\nTotale: +{total_added} barre su {len(symbols)} simboli; {len(failures)} errori")
    if failures:
        print("Falliti:", " ".join(failures))


if __name__ == "__main__":
    main()
