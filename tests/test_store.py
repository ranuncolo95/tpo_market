import pandas as pd
import pytest

from tpo_engine import Instrument, ParquetBarStore


def frame(start, periods, base=10.0):
    index = pd.date_range(start, periods=periods, freq="30min")
    return pd.DataFrame(
        {
            "open": base,
            "high": base + 0.5,
            "low": base - 0.5,
            "close": base + 0.1,
            "volume": 100.0,
        },
        index=index,
    )


@pytest.fixture
def store(tmp_path):
    return ParquetBarStore(tmp_path)


def test_missing_directory_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        ParquetBarStore(tmp_path / "non_esiste")


def test_write_read_roundtrip(store):
    bars = frame("2024-01-02 09:30", 13)
    store.write_bars("aat", bars)
    assert store.symbols == ["AAT"]
    out = store.read_bars("AAT")
    assert len(out) == 13
    assert list(out.columns) == ["open", "high", "low", "close", "volume"]
    assert out.index.is_monotonic_increasing


def test_read_with_range(store):
    store.write_bars("X", frame("2024-01-02 09:30", 13))
    out = store.read_bars("X", "2024-01-02 10:00", "2024-01-02 11:00")
    assert len(out) == 3


def test_update_bars_dedupes_and_appends(store):
    store.write_bars("X", frame("2024-01-02 09:30", 13, base=10.0))
    # 3 barre sovrapposte (con valori nuovi) + 13 nuove
    update = pd.concat(
        [frame("2024-01-02 14:30", 3, base=99.0), frame("2024-01-03 09:30", 13, base=11.0)]
    )
    added = store.update_bars("X", update)
    assert added == 13
    out = store.read_bars("X")
    assert len(out) == 26
    # sulle sovrapposizioni vince la versione nuova
    assert out.loc["2024-01-02 14:30", "open"] == 99.0


def test_last_timestamp(store):
    assert store.last_timestamp("X") is None
    store.write_bars("X", frame("2024-01-02 09:30", 13))
    assert store.last_timestamp("X") == pd.Timestamp("2024-01-02 15:30")


def test_update_from_source(store):
    class FakeSource:
        def __init__(self):
            self.calls = []

        def fetch_bars(self, instrument, start, end, interval_minutes=30):
            self.calls.append((instrument.symbol, start, end))
            return frame("2024-01-03 09:30", 13)

    store.write_bars("AAT", frame("2024-01-02 09:30", 13))
    source = FakeSource()
    added = store.update_from_source(source, Instrument("AAT"))
    assert added == 13
    # il download parte dall'ultimo giorno presente nello store
    assert source.calls[0][1] == "2024-01-02"


def test_fetch_bars_protocol_compatibility(store):
    store.write_bars("AAT", frame("2024-01-02 09:30", 13))
    out = store.fetch_bars(Instrument("AAT"), "2024-01-02", "2024-01-03")
    assert len(out) == 13
