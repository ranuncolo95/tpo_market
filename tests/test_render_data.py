import pandas as pd
import pytest

from tpo_engine import (
    AlphaVantageSource,
    AssetClass,
    Instrument,
    PriceGrid,
    SubPeriod,
    TPOProfile,
    attach_footprint,
    chart_frame,
    profile_column,
    profile_text,
    standardize_bars,
)

GRID = PriceGrid(1.0)
SESSION = [(10, 14), (12, 16), (11, 13), (9, 12)]


def make_session(name="day"):
    subs = [SubPeriod(start=i, lo=lo, hi=hi) for i, (lo, hi) in enumerate(SESSION)]
    return TPOProfile(name, GRID, subs)


def test_profile_column_letters():
    column = profile_column(make_session(), style="letters")
    assert column.loc[12.0] == "ABCD"
    assert column.loc[16.0] == "B"
    assert column.index.is_monotonic_decreasing


def test_profile_column_blocks_matches_old_export_style():
    column = profile_column(make_session(), style="blocks")
    assert column.loc[12.0] == "xxxx"
    assert column.loc[9.0] == "x"


def test_chart_frame_side_by_side():
    frame = chart_frame([make_session("d1"), make_session("d2")], style="counts")
    assert list(frame.columns) == ["d1", "d2"]
    assert frame.loc[12.0, "d1"] == 4


def test_profile_text_has_markers():
    text = profile_text(make_session())
    assert "POC" in text
    assert "VAH" in text
    assert "IBL" in text


def test_standardize_bars_renames_alpha_vantage_columns():
    raw = pd.DataFrame(
        {
            "1. open": ["10.0"],
            "2. high": ["11.0"],
            "3. low": ["9.5"],
            "4. close": ["10.5"],
            "5. volume": ["100"],
        },
        index=["2024-01-02 09:30:00"],
    )
    bars = standardize_bars(raw)
    assert list(bars.columns) == ["open", "high", "low", "close", "volume"]
    assert bars.index[0] == pd.Timestamp("2024-01-02 09:30:00")
    assert bars["high"].iloc[0] == 11.0


def test_attach_footprint_maps_prices_to_levels():
    profile = make_session()
    footprint = pd.DataFrame(
        {
            "time": pd.to_datetime(["2024-01-02 09:30"] * 3),
            "price": [12.0, 12.4, 13.0],  # 12.4 falls in level 12's bucket
            "bid_volume": [10.0, 5.0, 1.0],
            "ask_volume": [4.0, 2.0, 9.0],
        }
    )
    attach_footprint(profile, footprint)
    delta = profile.level_values("delta")
    level_12 = 12 - profile.min_level
    level_13 = 13 - profile.min_level
    assert delta[level_12] == (4.0 + 2.0) - (10.0 + 5.0)
    assert delta[level_13] == 9.0 - 1.0


def test_instrument_grid_and_defaults():
    es = Instrument("ES", AssetClass.FUTURE, tick_size=0.25, point_value=50.0)
    assert es.grid().to_level(4500.25) == 18001
    stock = Instrument("AAPL")
    assert stock.session_start == "09:30"


def test_alpha_vantage_requires_api_key(monkeypatch):
    monkeypatch.delenv("ALPHAVANTAGE_API_KEY", raising=False)
    with pytest.raises(ValueError):
        AlphaVantageSource()
