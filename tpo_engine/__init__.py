"""TPO (Time Price Opportunity / Market Profile) engine.

Re-implementation of the original "TPO program" with:
- exact integer price levels (no float drift when merging profiles),
- Sierra Chart-compatible profile statistics (POC, Value Area, Initial
  Balance, rotation factor, singles, poor high/low),
- a corrected composite merge / inversion state machine,
- a data layer ready for an external order-flow API (stocks & futures).

Reference: Sierra Chart, "Time Price Opportunity Charts" documentation.
"""

from .grid import PriceGrid
from .profile import SubPeriod, TPOProfile, ValueArea
from .composite import CompositeBuilder, CompositeEvent, InversionZone, MergeConfig
from .indicators import indicator_row, indicators_frame
from .render import chart_frame, profile_column, profile_text
from .data import (
    AlphaVantageSource,
    AssetClass,
    BarSource,
    Instrument,
    MySQLBarSource,
    OrderFlowSource,
    ParquetBarStore,
    YFinanceSource,
    attach_footprint,
    auto_tick,
    standardize_bars,
)

__version__ = "1.1.0"

__all__ = [
    "PriceGrid",
    "SubPeriod",
    "TPOProfile",
    "ValueArea",
    "CompositeBuilder",
    "CompositeEvent",
    "InversionZone",
    "MergeConfig",
    "indicator_row",
    "indicators_frame",
    "chart_frame",
    "profile_column",
    "profile_text",
    "AlphaVantageSource",
    "AssetClass",
    "BarSource",
    "Instrument",
    "MySQLBarSource",
    "OrderFlowSource",
    "ParquetBarStore",
    "YFinanceSource",
    "attach_footprint",
    "auto_tick",
    "standardize_bars",
]
