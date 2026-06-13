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


def test_zones_match_builder(response, reference):
    _, builder = reference
    assert len(response["zones"]) == len(builder.zones)
    for api_zone, zone in zip(response["zones"], builder.zones):
        assert api_zone["source"] == str(zone.source)
        assert api_zone["touchedBy"] == (
            str(zone.touched_by) if zone.touched_by is not None else None
        )


def test_day_indicators_match_builder(response, reference):
    _, builder = reference
    frame = builder.indicators
    assert len(response["dayIndicators"]) == len(frame)
    first_api, first_ref = response["dayIndicators"][0], frame.iloc[0]
    for key in ("P.O.C. Price", "V.A. High", "V.A. Low", "Rotation Factor", "Event"):
        assert first_api[key] == first_ref[key]


def test_debug_step_matches_incremental_builder(client, reference):
    daily, builder = reference
    step = min(5, len(daily) - 2)
    resp = client.get(
        "/api/analysis/debug",
        params={"symbol": SYMBOL, "start": START, "end": END, "tick": TICK, "step": step},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["step"] == step
    assert body["totalSteps"] == len(daily)
    assert body["periods"] == [str(p.name) for p in daily]

    partial = CompositeBuilder(MergeConfig())
    for p in daily[: step + 1]:
        partial.add(p)
    assert [c["name"] for c in body["composites"]] == [str(c.name) for c in partial.composites]
    assert len(body["zones"]) == len(partial.zones)
    assert body["appliedEvent"]["period"] == str(partial.events[-1].period)

    # La valutazione pendente coincide con l'evento del run completo:
    # il builder è deterministico e sequenziale.
    assert body["pendingDay"]["name"] == str(daily[step + 1].name)
    full_event = builder.events[step + 1]
    assert body["pendingEvent"]["kind"] == full_event.kind
    assert body["pendingEvent"]["detail"] == full_event.detail

    # metriche di stato mercato del giorno pendente
    assert body["pendingMetrics"] is not None
    for key in ("VA Overlap %", "Value Shift", "POC Shift"):
        assert key in body["pendingMetrics"]


def test_debug_step_clamps_and_ends(client, reference):
    daily, _ = reference
    resp = client.get(
        "/api/analysis/debug",
        params={"symbol": SYMBOL, "start": START, "end": END, "tick": TICK, "step": 10_000},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["step"] == len(daily) - 1
    assert body["pendingDay"] is None
    assert body["pendingEvent"] is None

    first = client.get(
        "/api/analysis/debug",
        params={"symbol": SYMBOL, "start": START, "end": END, "tick": TICK, "step": 0},
    ).json()
    assert len(first["composites"]) == 1
    assert first["appliedEvent"]["kind"] == "start"


def test_day_indicators_carry_market_state_metrics(response):
    rows = response["dayIndicators"]
    for key in ("VA Overlap %", "Value Shift", "POC Shift"):
        assert key in rows[0]
    # Primo giorno senza riferimento -> metriche nulle; almeno un giorno
    # successivo le ha valorizzate.
    assert rows[0]["VA Overlap %"] is None
    assert any(r["VA Overlap %"] is not None for r in rows[1:])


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
