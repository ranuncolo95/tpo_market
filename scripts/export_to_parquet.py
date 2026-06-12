"""Esporta le tabelle del MySQL ripristinato (container tpo-mysql) in file
Parquet per ticker, leggibili da tpo_engine.ParquetBarStore senza server.

Uso:
    python scripts/export_to_parquet.py [--out bars_db] [--force]
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
import pymysql

COLUMNS = ["date", "open", "high", "low", "close", "volume"]


def export(out_dir: Path, force: bool) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    connection = pymysql.connect(
        host="127.0.0.1", port=3307, user="root", password="tpo", database="stock_data_db"
    )
    with connection:
        with connection.cursor() as cursor:
            cursor.execute("SHOW TABLES")
            tables = sorted(row[0] for row in cursor.fetchall())
        print(f"{len(tables)} tabelle da esportare in {out_dir}/")
        done = skipped = 0
        for table in tables:
            target = out_dir / f"{table.upper()}.parquet"
            if target.exists() and not force:
                skipped += 1
                continue
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SELECT `date`,`open`,`high`,`low`,`close`,`volume` "
                    f"FROM `{table}` ORDER BY `date`"
                )
                frame = pd.DataFrame(cursor.fetchall(), columns=COLUMNS)
            frame["date"] = pd.to_datetime(frame["date"])
            frame = frame.dropna(subset=["date"]).set_index("date").sort_index()
            frame = frame[~frame.index.duplicated(keep="last")].astype(float)
            frame.to_parquet(target)
            done += 1
            if done % 50 == 0:
                print(f"...{done} esportate")
        print(f"COMPLETATO: {done} esportate, {skipped} gia' presenti")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="bars_db")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    export(Path(args.out), args.force)
