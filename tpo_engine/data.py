"""Data layer: instruments, bar sources, and the order-flow interface.

Design goal: the TPO engine never talks to a vendor API directly. It
consumes standardized DataFrames produced by a ``BarSource`` (and, in the
future, an ``OrderFlowSource``), so adding a new provider for stocks or
futures means implementing one small class, not touching the engine.

Standard bars frame: DatetimeIndex (ascending), float columns
``open, high, low, close, volume``.

Standard order-flow frames (future API, interface defined now):
- ``fetch_order_flow``: per-bar ``bid_volume, ask_volume, delta,
  trade_count`` aligned with the bars index;
- ``fetch_footprint``: long frame ``time, price, bid_volume, ask_volume``
  (one row per price level per bar). ``attach_footprint`` maps it onto a
  TPOProfile's integer levels, ready for delta-per-level indicators.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol, runtime_checkable

import pandas as pd
import requests

from .grid import PriceGrid
from .profile import TPOProfile

logger = logging.getLogger(__name__)

STANDARD_COLUMNS = ["open", "high", "low", "close", "volume"]

# Alpha Vantage intraday JSON keys -> standard names.
ALPHA_VANTAGE_RENAME = {
    "1. open": "open",
    "2. high": "high",
    "3. low": "low",
    "4. close": "close",
    "5. volume": "volume",
}


class AssetClass(str, Enum):
    STOCK = "stock"
    FUTURE = "future"


@dataclass(frozen=True)
class Instrument:
    """Everything the engine must know about a tradable symbol.

    For futures, ``tick_size`` and ``point_value`` come from the contract
    spec (e.g. ES: tick 0.25, point value 50); ``session_start/end`` can be
    None to skip session filtering (nearly 24h products).
    """

    symbol: str
    asset_class: AssetClass = AssetClass.STOCK
    tick_size: float = 0.01
    point_value: float = 1.0
    currency: str = "USD"
    session_start: str | None = "09:30"
    session_end: str | None = "16:00"
    timezone: str = "America/New_York"

    def grid(self) -> PriceGrid:
        return PriceGrid(self.tick_size)


@runtime_checkable
class BarSource(Protocol):
    """Historical OHLCV bars provider."""

    def fetch_bars(
        self,
        instrument: Instrument,
        start: str,
        end: str,
        interval_minutes: int = 30,
    ) -> pd.DataFrame: ...


@runtime_checkable
class OrderFlowSource(Protocol):
    """Order-flow provider for stocks and futures (to be implemented).

    Candidate vendors: Databento (stocks + futures, trades/MBO),
    Polygon.io (stock trades/quotes), dxFeed, Rithmic/CQG (futures).
    Implementations must classify trades as buyer/seller initiated
    (aggressor side) to produce bid/ask volumes and delta.
    """

    def fetch_order_flow(
        self,
        instrument: Instrument,
        start: str,
        end: str,
        interval_minutes: int = 30,
    ) -> pd.DataFrame:
        """Per-bar frame: bid_volume, ask_volume, delta, trade_count."""
        ...

    def fetch_footprint(
        self,
        instrument: Instrument,
        start: str,
        end: str,
        interval_minutes: int = 30,
    ) -> pd.DataFrame:
        """Long frame: time, price, bid_volume, ask_volume (per level)."""
        ...


def standardize_bars(frame: pd.DataFrame) -> pd.DataFrame:
    """Normalize a raw bars frame (e.g. Alpha Vantage CSV) to the standard
    layout: renamed lowercase columns, float dtypes, ascending DatetimeIndex."""
    frame = frame.rename(columns=ALPHA_VANTAGE_RENAME)
    frame.columns = [str(c).strip().lower() for c in frame.columns]
    missing = {"open", "high", "low", "close"} - set(frame.columns)
    if missing:
        raise ValueError(f"bars are missing columns: {sorted(missing)}")
    keep = [c for c in STANDARD_COLUMNS if c in frame.columns]
    frame = frame[keep].astype(float)
    frame.index = pd.to_datetime(frame.index)
    frame.index.name = "date"
    return frame.sort_index()


def auto_tick(bars: pd.DataFrame, min_ticks: int = 5) -> float:
    """Euristica del vecchio programma (range giornaliero minimo / min_ticks),
    con le guardie che mancavano: giorni a range nullo ignorati, tick > 0."""
    daily_range = bars.groupby(pd.Index(bars.index).date).apply(
        lambda day: float(day["high"].max() - day["low"].min())
    )
    daily_range = daily_range[daily_range > 0]
    if daily_range.empty:
        raise ValueError("tutti i giorni hanno range nullo: specifica il tick")
    tick = round(daily_range.min() / min_ticks, 4)
    if tick <= 0:
        raise ValueError("tick automatico nullo (range minimi troppo piccoli): specifica il tick")
    return tick


def attach_footprint(profile: TPOProfile, footprint: pd.DataFrame) -> TPOProfile:
    """Aggregate a footprint frame onto the profile's integer levels.

    Adds level_data keys ``bid_volume``, ``ask_volume`` and ``delta``
    (ask - bid). Usable today with any per-price volume data; the future
    OrderFlowSource implementations will feed this directly.
    """
    required = {"price", "bid_volume", "ask_volume"}
    missing = required - set(footprint.columns)
    if missing:
        raise ValueError(f"footprint frame is missing columns: {sorted(missing)}")
    grid = profile.grid
    levels = footprint["price"].map(grid.to_level)
    grouped = footprint.groupby(levels)[["bid_volume", "ask_volume"]].sum()
    bid = {int(lvl): float(v) for lvl, v in grouped["bid_volume"].items()}
    ask = {int(lvl): float(v) for lvl, v in grouped["ask_volume"].items()}
    profile.attach_level_data("bid_volume", bid)
    profile.attach_level_data("ask_volume", ask)
    profile.attach_level_data("delta", {lvl: ask.get(lvl, 0.0) - bid.get(lvl, 0.0) for lvl in set(bid) | set(ask)})
    return profile


class ParquetBarStore:
    """Archivio locale di barre: un file Parquet per simbolo.

    E' il formato di lavoro del progetto (creato da
    ``scripts/export_to_parquet.py`` a partire dal dump MySQL
    ``stock_data_db``): lettura in millisecondi, nessun server richiesto.

    Fa anche da punto di aggiornamento: ``update_bars`` fonde nuove barre
    (da qualunque ``BarSource``) deduplicando sul timestamp, quindi il
    provider dei dati si puo' cambiare senza toccare il resto del codice.
    """

    def __init__(self, directory: str | os.PathLike) -> None:
        self.directory = Path(directory)
        if not self.directory.is_dir():
            raise FileNotFoundError(
                f"cartella store inesistente: {self.directory} "
                "(crearla o eseguire scripts/export_to_parquet.py)"
            )

    def _path(self, symbol: str) -> Path:
        return self.directory / f"{symbol.upper()}.parquet"

    @property
    def symbols(self) -> list[str]:
        return sorted(p.stem for p in self.directory.glob("*.parquet"))

    def read_bars(
        self, symbol: str, start: str | None = None, end: str | None = None
    ) -> pd.DataFrame:
        path = self._path(symbol)
        if not path.exists():
            raise FileNotFoundError(f"nessun dato per {symbol!r} in {self.directory}")
        bars = pd.read_parquet(path)
        if start is not None or end is not None:
            bars = bars.loc[start:end]
        return bars

    def write_bars(self, symbol: str, bars: pd.DataFrame) -> None:
        standardize_bars(bars).to_parquet(self._path(symbol))

    def update_bars(self, symbol: str, new_bars: pd.DataFrame) -> int:
        """Fonde nuove barre con quelle esistenti (dedup sul timestamp,
        vincono le nuove). Ritorna il numero di righe aggiunte."""
        new_bars = standardize_bars(new_bars)
        path = self._path(symbol)
        if path.exists():
            old = pd.read_parquet(path)
            combined = pd.concat([old, new_bars])
            combined = combined[~combined.index.duplicated(keep="last")].sort_index()
            added = len(combined) - len(old)
        else:
            combined, added = new_bars, len(new_bars)
        combined.to_parquet(path)
        return added

    def last_timestamp(self, symbol: str) -> pd.Timestamp | None:
        path = self._path(symbol)
        if not path.exists():
            return None
        index = pd.read_parquet(path, columns=[]).index
        return index.max() if len(index) else None

    def update_from_source(
        self,
        source: BarSource,
        instrument: Instrument,
        interval_minutes: int = 30,
        start: str | None = None,
        end: str | None = None,
    ) -> int:
        """Scarica da ``source`` solo il periodo mancante e lo accoda."""
        if start is None:
            last = self.last_timestamp(instrument.symbol)
            start = str(last.date()) if last is not None else "2013-01-01"
        if end is None:
            end = str(pd.Timestamp.now().date())
        fetched = source.fetch_bars(instrument, start, end, interval_minutes)
        if fetched.empty:
            return 0
        return self.update_bars(instrument.symbol, fetched)

    # alias compatibile col protocollo BarSource (interval ignorato: lo
    # store contiene le barre cosi' come sono state salvate)
    def fetch_bars(
        self,
        instrument: Instrument,
        start: str,
        end: str,
        interval_minutes: int = 30,
    ) -> pd.DataFrame:
        return self.read_bars(instrument.symbol, start, end)


class MySQLBarSource:
    """BarSource che legge dal database MySQL ripristinato dai .ibd
    (container ``tpo-mysql``, vedi scripts/restore_mysql_db.sh).

    Richiede ``pymysql``. Una tabella per simbolo, colonne
    date/open/high/low/close/volume.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 3307,
        user: str = "root",
        password: str = "tpo",
        database: str = "stock_data_db",
    ) -> None:
        self._params = dict(host=host, port=port, user=user, password=password, database=database)

    def _connect(self):
        try:
            import pymysql
        except ModuleNotFoundError as exc:  # pragma: no cover
            raise ModuleNotFoundError(
                "MySQLBarSource richiede pymysql: pip install pymysql"
            ) from exc
        return pymysql.connect(**self._params)

    def symbols(self) -> list[str]:
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("SHOW TABLES")
            return sorted(row[0].upper() for row in cursor.fetchall())

    def fetch_bars(
        self,
        instrument: Instrument,
        start: str,
        end: str,
        interval_minutes: int = 30,
    ) -> pd.DataFrame:
        table = instrument.symbol.lower()
        query = (
            f"SELECT `date`,`open`,`high`,`low`,`close`,`volume` FROM `{table}` "
            "WHERE `date` >= %s AND `date` < %s + INTERVAL 1 DAY ORDER BY `date`"
        )
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute(query, (start, end))
            rows = cursor.fetchall()
        frame = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
        return standardize_bars(frame.set_index("date"))


class YFinanceSource:
    """BarSource gratuito basato su Yahoo Finance (libreria ``yfinance``).

    Adatto alla **manutenzione** dello store: Yahoo limita gli intervalli
    intraday (30m) agli ultimi ~60 giorni, quindi non puo' fare il backfill
    di buchi piu' vecchi — per quello serve un provider a pagamento
    (vedi README, sezione "Aggiornamento dati"). Non ufficiale: soggetto a
    rate-limiting e cambi di formato senza preavviso.
    """

    MAX_LOOKBACK_DAYS = 59

    def __init__(self, pause_seconds: float = 1.0) -> None:
        self.pause_seconds = pause_seconds

    def fetch_bars(
        self,
        instrument: Instrument,
        start: str,
        end: str,
        interval_minutes: int = 30,
    ) -> pd.DataFrame:
        try:
            import yfinance as yf
        except ModuleNotFoundError as exc:  # pragma: no cover
            raise ModuleNotFoundError(
                "YFinanceSource richiede yfinance: pip install yfinance"
            ) from exc

        earliest = pd.Timestamp.now().normalize() - pd.Timedelta(days=self.MAX_LOOKBACK_DAYS)
        requested_start = pd.Timestamp(start)
        clamped_start = max(requested_start, earliest)
        if requested_start < earliest:
            logger.warning(
                "%s: Yahoo fornisce 30m solo dal %s; resta un buco %s -> %s "
                "(backfill con provider a pagamento)",
                instrument.symbol, earliest.date(), requested_start.date(), earliest.date(),
            )
        frame = yf.download(
            instrument.symbol,
            start=clamped_start.date(),
            end=(pd.Timestamp(end) + pd.Timedelta(days=1)).date(),  # end esclusivo
            interval=f"{interval_minutes}m",
            auto_adjust=False,
            progress=False,
        )
        time.sleep(self.pause_seconds)
        if frame is None or frame.empty:
            return pd.DataFrame(columns=STANDARD_COLUMNS)
        if isinstance(frame.columns, pd.MultiIndex):
            frame.columns = frame.columns.droplevel(1)
        if frame.index.tz is not None:
            frame.index = frame.index.tz_convert(instrument.timezone).tz_localize(None)
        bars = standardize_bars(frame)
        if instrument.session_start and instrument.session_end:
            # barre etichettate sull'inizio: l'ultima parte alle 15:30
            bars = bars.between_time(instrument.session_start, "15:59")
        return bars


class AlphaVantageSource:
    """BarSource backed by the Alpha Vantage TIME_SERIES_INTRADAY endpoint.

    Fixes vs the original downloaders: uses ``response.json()`` (the old
    ``api_downloader.py`` indexed the Response object directly and could
    return an unbound variable), reads the API key from the environment
    instead of hardcoding it, retries on rate limiting, and caches each
    fully-elapsed month on disk so re-runs do not re-download history.
    """

    BASE_URL = "https://www.alphavantage.co/query"

    def __init__(
        self,
        api_key: str | None = None,
        cache_dir: str | os.PathLike | None = None,
        request_pause: float = 1.0,
        max_retries: int = 3,
        rate_limit_pause: float = 60.0,
    ) -> None:
        self.api_key = api_key or os.environ.get("ALPHAVANTAGE_API_KEY")
        if not self.api_key:
            raise ValueError(
                "missing Alpha Vantage API key: pass api_key= or set ALPHAVANTAGE_API_KEY"
            )
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.request_pause = request_pause
        self.max_retries = max_retries
        self.rate_limit_pause = rate_limit_pause
        self._session = requests.Session()

    # ------------------------------------------------------------------
    def fetch_bars(
        self,
        instrument: Instrument,
        start: str,
        end: str,
        interval_minutes: int = 30,
    ) -> pd.DataFrame:
        months = pd.period_range(start=start, end=end, freq="M")
        frames = [
            frame
            for month in months
            if (frame := self._fetch_month(instrument.symbol, str(month), interval_minutes))
            is not None
        ]
        if not frames:
            return pd.DataFrame(columns=STANDARD_COLUMNS)
        bars = standardize_bars(pd.concat(frames))
        bars = bars.loc[str(start) : str(end)]
        if instrument.session_start and instrument.session_end:
            bars = bars.between_time(instrument.session_start, instrument.session_end)
        return bars[~bars.index.duplicated(keep="first")]

    # ------------------------------------------------------------------
    def _cache_path(self, symbol: str, month: str, interval_minutes: int) -> Path | None:
        if not self.cache_dir:
            return None
        return self.cache_dir / f"{symbol}_{interval_minutes}min_{month}.csv"

    def _fetch_month(
        self, symbol: str, month: str, interval_minutes: int
    ) -> pd.DataFrame | None:
        cache = self._cache_path(symbol, month, interval_minutes)
        if cache and cache.exists():
            return pd.read_csv(cache, index_col="date")

        params = {
            "function": "TIME_SERIES_INTRADAY",
            "symbol": symbol,
            "interval": f"{interval_minutes}min",
            "month": month,
            "outputsize": "full",
            "adjusted": "false",
            "extended_hours": "false",
            "apikey": self.api_key,
        }
        series_key = f"Time Series ({interval_minutes}min)"
        for attempt in range(1, self.max_retries + 1):
            response = self._session.get(self.BASE_URL, params=params, timeout=30)
            response.raise_for_status()
            payload = response.json()
            if "Error Message" in payload:
                raise ValueError(f"Alpha Vantage error for {symbol} {month}: {payload['Error Message']}")
            if series_key in payload:
                frame = pd.DataFrame(payload[series_key]).T
                frame.index.name = "date"
                time.sleep(self.request_pause)
                is_past_month = pd.Period(month, freq="M") < pd.Timestamp.now().to_period("M")
                if cache and is_past_month:
                    frame.to_csv(cache)
                return frame
            # "Note" / "Information": rate limited or no data for the month.
            note = payload.get("Note") or payload.get("Information") or str(payload)
            if attempt < self.max_retries:
                logger.warning(
                    "%s %s: no data yet (%.80s); retry %d/%d in %.0fs",
                    symbol, month, note, attempt, self.max_retries, self.rate_limit_pause,
                )
                time.sleep(self.rate_limit_pause)
        logger.warning("%s %s: giving up after %d attempts", symbol, month, self.max_retries)
        return None
