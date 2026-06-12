"""API web: coerenza del JSON con la pipeline diretta (stessi CSV legacy)."""

import pandas as pd
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from tpo_engine import (
    CompositeBuilder,
    MergeConfig,
    ParquetBarStore,
    PriceGrid,
    TPOProfile,
    chart_frame,
)
from webapp.backend.analysis import BARS_DB
from webapp.backend.main import app

pytestmark = pytest.mark.skipif(
    not (BARS_DB / "AAT.parquet").exists(), reason="bars_db/AAT.parquet assente"
)

SYMBOL, START, END, TICK = "AAT", "2023-01-01", "2023-02-01", 0.05


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def response(client):
    resp = client.get(
        "/api/analysis",
        params={"symbol": SYMBOL, "start": START, "end": END, "tick": TICK},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture(scope="module")
def reference():
    bars = ParquetBarStore(BARS_DB).read_bars(SYMBOL, START, END)
    grid = PriceGrid(TICK)
    daily = [
        TPOProfile.from_bars(day_bars, grid)
        for _, day_bars in bars.groupby(pd.Index(bars.index).date)
    ]
    builder = CompositeBuilder(MergeConfig())
    for p in daily:
        builder.add(p)
    return daily, builder


def test_symbols(client):
    symbols = client.get("/api/symbols").json()
    assert SYMBOL in symbols


def test_symbol_range(client):
    rng = client.get(f"/api/symbols/{SYMBOL}/range").json()
    assert rng["first"] <= "2023-01-03" <= rng["last"]


def test_daily_letters_match_chart_frame(response, reference):
    daily, _ = reference
    frame = chart_frame(daily, style="letters")
    assert [p["name"] for p in response["daily"]] == [str(c) for c in frame.columns]
    for profile in response["daily"]:
        column = frame[pd.to_datetime(profile["name"]).date()].dropna()
        api_letters = {lvl["price"]: lvl["letters"] for lvl in profile["levels"]}
        assert api_letters == {float(price): text for price, text in column.items()}


def test_composites_match_builder(response, reference):
    _, builder = reference
    assert [c["name"] for c in response["composites"]] == [
        str(c.name) for c in builder.composites
    ]
    last_api = response["composites"][-1]
    last = builder.composites[-1]
    assert last_api["pocPrice"] == last.poc_price
    assert last_api["vahPrice"] == last.vah_price
    assert last_api["valPrice"] == last.val_price


def test_day_indicators_match_builder(response, reference):
    _, builder = reference
    frame = builder.indicators
    assert len(response["dayIndicators"]) == len(frame)
    first_api, first_ref = response["dayIndicators"][0], frame.iloc[0]
    for key in ("P.O.C. Price", "V.A. High", "V.A. Low", "Rotation Factor", "Event"):
        assert first_api[key] == first_ref[key]


def test_auto_tick_and_errors(client):
    resp = client.get("/api/analysis", params={"symbol": SYMBOL, "start": START, "end": END})
    assert resp.status_code == 200
    assert resp.json()["tick"] > 0

    assert client.get("/api/analysis", params={"symbol": "NOPE_XYZ"}).status_code == 404
    resp = client.get(
        "/api/analysis",
        params={"symbol": SYMBOL, "start": "2099-01-01", "end": "2099-02-01"},
    )
    assert resp.status_code == 422
