"""API FastAPI per la visualizzazione TPO.

Avvio (dalla radice del repo, venv attivo):
    uvicorn webapp.backend.main:app --reload

In sviluppo il frontend gira su Vite (npm run dev, proxy /api -> :8000);
se esiste webapp/frontend/dist (npm run build) viene servito direttamente.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import analysis

app = FastAPI(title="TPO viewer", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/api/symbols")
def symbols() -> list[str]:
    return analysis.store().symbols


@app.get("/api/symbols/{symbol}/range")
def symbol_range(symbol: str) -> dict[str, str]:
    try:
        return analysis.symbol_range(symbol)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/analysis")
def analyze(
    symbol: str,
    start: str | None = None,
    end: str | None = None,
    tick: float | None = Query(default=None, gt=0),
    recheck: bool = False,
) -> dict:
    try:
        return analysis.analyze(symbol.upper(), start, end, tick, recheck)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/analysis/debug")
def analyze_debug(
    symbol: str,
    start: str | None = None,
    end: str | None = None,
    tick: float | None = Query(default=None, gt=0),
    recheck: bool = False,
    step: int = Query(default=0, ge=0),
) -> dict:
    try:
        return analysis.debug_step(symbol.upper(), start, end, tick, recheck, step)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


_dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if _dist.is_dir():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
