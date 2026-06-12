# TPO Engine

Motore Python per l'analisi **TPO / Market Profile** dei mercati azionari.
Costruisce i profili Time Price Opportunity, li fonde in compositi "logici"
secondo lo sviluppo del valore e classifica i tentativi di inversione del
trend. L'aritmetica gira su livelli interi di tick, quindi i profili si
sommano in modo esatto senza drift in virgola mobile.

Conforme alla documentazione [Sierra Chart — Time Price Opportunity Charts](https://www.sierrachart.com/index.php?page=doc/StudiesReference/TimePriceOpportunityCharts.html).

```
2023-10-03  range [17.9 .. 18.85]  POC 18.25 (6)  VA [17.95 .. 18.35] (36/49)  RF -7  dir -1
--------------------------------------------------------------------------------------------
       18.85   A      IBH open
       18.75   AB
       18.65   B
       18.55   B
       18.45   B
       18.35 | BCD    VAH IBL
       18.25 | CDEFGH POC
       18.15 | EFI
       18.05 | EIJKLM close
       17.95 | JKM    VAL
       17.90   M
```
(barre 30min compresse per leggibilità; output completo a passi di tick)

## Caratteristiche

- **Profilo TPO completo**: POC, Value Area (1 o 2 livelli per volta),
  Initial Balance, rotation factor, single prints, buying/selling tail,
  poor high/low, conteggi TPO sopra/sotto il POC.
- **Compositi e inversioni**: fusione dei periodi che accettano lo stesso
  valore e macchina a stati che distingue continuazione, inversione e
  movimento neutro del trend.
- **Prezzi su griglia intera**: niente errori di arrotondamento quando si
  fondono profili costruiti separatamente.
- **Layer dati disaccoppiato**: store locale Parquet + sorgenti
  intercambiabili dietro un'unica interfaccia; aggiungere un provider non
  tocca il motore.
- **Pronto per l'order flow**: interfacce per dati bid/ask e footprint per
  livello di prezzo, agganciabili ai profili (stock e futures).
- **Testato**: 61 test con valori di riferimento calcolati a mano.

## Installazione

```bash
git clone <repo-url>
cd tpo-engine
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q          # 61 passed
```

Requisiti: Python ≥ 3.10, numpy, pandas, pyarrow. `openpyxl` per l'export
Excel, `yfinance`/`pymysql` per i provider dati (opzionali).

## Quickstart

```python
import pandas as pd
from tpo_engine import (CompositeBuilder, MergeConfig, ParquetBarStore,
                        PriceGrid, TPOProfile, profile_text)

store = ParquetBarStore("bars_db")
bars = store.read_bars("AAT", "2023-01-01")
grid = PriceGrid(0.05)                       # tick di prezzo dello strumento

# un profilo TPO per giorno (una "lettera" per barra)
daily = [TPOProfile.from_bars(day, grid)
         for _, day in bars.groupby(pd.Index(bars.index).date)]

# fusione in compositi + classificazione delle inversioni
builder = CompositeBuilder(MergeConfig(recheck_previous_after_merge=True))
for profile in daily:
    builder.add(profile)

builder.indicators            # DataFrame: un rigo per giorno (POC, VA, IB, ...)
builder.composites            # profili compositi, l'ultimo è quello attivo
builder.events                # start / merge / new / still_direction / ...
print(profile_text(builder.composites[-1]))
```

## Esecuzione da riga di comando

```bash
# dallo store locale
python examples/run_analysis.py --store bars_db --symbol AAT \
    --start 2023-01-01 --tick 0.05 --recheck

# demo sintetica (nessun dato richiesto, mostra tutti i tipi di evento)
python examples/run_analysis.py --demo --recheck

# da CSV (colonne open/high/low/close/volume, indice datetime)
python examples/run_analysis.py --csv dati.csv --tick 0.05
```

| Opzione | Significato | Default |
|---|---|---|
| `--store DIR --symbol SYM` | legge dallo store Parquet | — |
| `--start / --end` | finestra temporale (YYYY-MM-DD) | tutto lo storico |
| `--tick` | tick di prezzo (passo del profilo) | euristica sul range minimo |
| `--va` | percentuale della value area | 0.70 |
| `--two-levels` | value area a 2 livelli per volta | 1 livello |
| `--tie up\|down` | lato vincente a parità di TPO | up |
| `--ib N` | sub-periodi dell'Initial Balance | 2 |
| `--subperiod-minutes N` | ricampiona le barre a N minuti per lettera | 1 barra = 1 lettera |
| `--recheck` | ricontrollo del merge col composito precedente | off |
| `--style letters\|blocks\|counts` | stile dei grafici esportati | letters |
| `--out DIR` | cartella di output | `output/` |

Output in `output/<SIMBOLO>/`: `indicatori.csv`/`.xlsx` (un rigo per giorno
con lo stato del composito attivo), `grafico_merge.csv`/`.xlsx` (profili
compositi affiancati), `grafico_giornaliero.csv` (profili non fusi). A
terminale: log degli eventi non-merge e profilo attivo con i marker
POC / VAH / VAL / IBH / IBL / open / close.

> Suggerimento: con i dati reali usa un `--tick` esplicito e stabile per
> strumento. È ciò che rende le analisi riproducibili al crescere dello
> storico.

## Web app

Visualizzazione interattiva degli stessi risultati: backend FastAPI che
esegue l'analisi on-demand (nessun file intermedio) e frontend
Vite + React + TypeScript con due grafici TPO impilati — sopra i **compositi
(merge)**, sotto il **giornaliero** con gli indicatori di ogni giorno in
righe allineate sotto la rispettiva colonna. Tooltip con tutti gli
indicatori al passaggio del mouse; marker POC / Value Area / IB /
open / close su ogni profilo.

```bash
# backend (dalla radice del repo, venv attivo)
uvicorn webapp.backend.main:app --reload --port 8765   # http://127.0.0.1:8765

# frontend in sviluppo (proxy /api -> :8765, override con VITE_API_TARGET)
cd webapp/frontend && npm install && npm run dev       # http://localhost:5173

# oppure build statico servito direttamente dal backend
cd webapp/frontend && npm run build                    # poi solo uvicorn, su :8765
```

Endpoint: `GET /api/symbols`, `GET /api/symbols/{sym}/range`,
`GET /api/analysis?symbol&start&end&tick&recheck` (tick assente = euristica
automatica). Lo store si cambia con la variabile d'ambiente `TPO_BARS_DB`
(default `bars_db/`).

## Dati

### Store locale

Lo store è una cartella con un file Parquet per simbolo
(`AAT.parquet`, ...), colonne `open, high, low, close, volume` e indice
datetime.

```python
from tpo_engine import ParquetBarStore
store = ParquetBarStore("bars_db")
store.symbols                                  # ['AAT', 'ACAD', ...]
bars = store.read_bars("AAT", "2023-01-01", "2023-10-03")
store.last_timestamp("AAT")                    # ultimo dato disponibile
```

### Aggiornamento

Lo store si popola e si aggiorna da qualunque sorgente che implementi il
protocollo `BarSource`. `update_bars` deduplica sul timestamp (a parità vince
la barra nuova), quindi cambiare provider non altera i dati esistenti.

```bash
# aggiornamento periodico (Yahoo Finance, gratuito)
python scripts/update_bars.py --store bars_db --all
python scripts/update_bars.py --store bars_db --symbols AAT ACAD
```

```python
from tpo_engine import Instrument, ParquetBarStore, YFinanceSource
store = ParquetBarStore("bars_db")
store.update_from_source(YFinanceSource(), Instrument("AAT"))
```

### Provider disponibili

| Provider | Classe | Note |
|---|---|---|
| Yahoo Finance | `YFinanceSource` | gratuito; barre intraday limitate agli ultimi ~60 giorni (adatto alla manutenzione periodica) |
| Alpha Vantage | `AlphaVantageSource` | API key da env `ALPHAVANTAGE_API_KEY`, cache mensile su disco |
| MySQL | `MySQLBarSource` | una tabella per simbolo (`pymysql`) |

Aggiungere un provider = una classe con il metodo
`fetch_bars(instrument, start, end, interval_minutes) -> DataFrame`. Per uno
storico intraday pluriennale i servizi a pagamento di riferimento sono
Polygon.io / Massive, EODHD e Databento (quest'ultimo copre anche i futures
ed è il candidato per l'order flow).

## Concetti

### Profilo TPO

Tutta l'aritmetica usa **livelli interi di tick** (`PriceGrid`): merge
esatti, nessun drift float.

- **POC** — livello col massimo numero di TPO; a parità vince il più vicino
  al centro del range, poi il più alto.
- **Value Area** — espansione dal POC verso il lato con più TPO fino alla
  percentuale scelta (default 70%); 1 o 2 livelli per volta, tie
  configurabile.
- **Initial Balance** — range dei primi N sub-periodi.
- **Rotation factor** — ±1 sull'high e sul low di ogni sub-periodo rispetto
  al precedente (la "direzione tentata" della sessione).
- **Single prints / tail / poor high-low** — dalle sequenze a TPO singolo.

| Input Sierra Chart | Parametro |
|---|---|
| Letter/Block Price Increment in Ticks | `PriceGrid(tick)` |
| TPO Letter/Block Time Period Length | `from_bars(..., subperiod_minutes=30)` |
| TPO Value Area % | `va_pct=0.70` |
| Count 2 Levels at a Time for Value Area | `va_two_levels=True` |
| Initial Balance Range | `ib_subperiods=2` |

### Compositi: merge e inversioni

Un nuovo periodo viene **fuso** nel composito attivo se il suo POC o il close
cadono nella value area del composito, oppure se è un inside day con range ≥
70% di quello del composito. Altrimenti apre un nuovo composito con direzione
+1 / −1 (close sopra / sotto la value area).

Con tre compositi `prev2, prev1, now`, quando `now` riprende la direzione di
`prev2` contro `prev1`:

| Evento | Condizione (direzione +1) | Azione |
|---|---|---|
| `still_direction` | value area di `now` tutta sopra quella di `prev2` | `prev1` era un pullback → fuso in `prev2`; `now` resta attivo |
| `keep_inversion` | value area di `now` tutta sotto quella di `prev2` | `now` era un rimbalzo → fuso in `prev1` |
| `neutral` | casi intermedi | tutto rientra in `prev2`, direzione azzerata |

Con `recheck_previous_after_merge=True`, dopo ogni merge si verifica se il
composito aggiornato è rientrato nella value area del composito precedente:
in tal caso i due vengono fusi (evento `remerge_previous`).

### Indicatori

`builder.indicators` produce un rigo per periodo riferito al composito
attivo: `Open, High, Low, Close, Volume, P.O.C. Price, P.O.C. Count,
V.A. High, V.A. Low, Value Area Count, TPO Count, TPO Above POC,
TPO Below POC, Rotation Factor, IB High, IB Low, Single Prints, Buying Tail,
Selling Tail, Poor High, Poor Low, Direction, Sub-Periods, Composite, Event`.

## Order flow

Le interfacce sono già definite in `tpo_engine/data.py` e il motore non andrà
modificato per usarle:

- `OrderFlowSource.fetch_order_flow()` → per barra: `bid_volume, ask_volume,
  delta, trade_count`;
- `OrderFlowSource.fetch_footprint()` → per livello di prezzo: `time, price,
  bid_volume, ask_volume`;
- `attach_footprint(profile, df)` aggrega il footprint sui livelli interi del
  profilo (`level_data`: bid / ask / delta) e sopravvive ai merge;
- `Instrument` modella anche i futures (tick size, point value, sessione).

Da qui si derivano indicatori order-flow: volume POC vs TPO POC, delta sul
POC, conferma dei poor high/low con il delta.

## Struttura del progetto

```
tpo_engine/
  grid.py          PriceGrid — prezzi <-> livelli interi di tick
  profile.py       TPOProfile — profilo, POC, value area, IB, rotation factor, merge
  composite.py     CompositeBuilder — merge + macchina a stati delle inversioni
  indicators.py    estrazione degli indicatori per periodo
  render.py        rendering a lettere / blocchi (testo, DataFrame, Excel/CSV)
  data.py          PriceGrid store, BarSource/OrderFlowSource, provider dati
webapp/
  backend/         API FastAPI (analysis, serialize, main)
  frontend/        Vite + React + TS — grafici TPO su canvas
examples/
  run_analysis.py  analisi completa da riga di comando
scripts/
  update_bars.py   aggiornamento periodico dello store
tests/             suite con valori di riferimento calcolati a mano
bars_db/           store Parquet
```

## Test

```bash
python -m pytest -q
```

## Licenza

Distribuito sotto licenza MIT — aggiungere un file `LICENSE`.
