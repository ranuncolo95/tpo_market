import numpy as np
import pandas as pd
import pytest

from tpo_engine import PriceGrid, SubPeriod, TPOProfile

GRID = PriceGrid(1.0)


def make_profile(name, spans, **kwargs):
    subs = [SubPeriod(start=i, lo=lo, hi=hi) for i, (lo, hi) in enumerate(spans)]
    return TPOProfile(name, GRID, subs, **kwargs)


# Reference session (tick = 1):
#   A: 10-14, B: 12-16, C: 11-13, D: 9-12
# counts per level 9..16 -> [1, 2, 3, 4, 3, 2, 1, 1], total 17
SESSION = [(10, 14), (12, 16), (11, 13), (9, 12)]


@pytest.fixture
def session():
    return make_profile("day", SESSION)


def test_counts(session):
    assert session.min_level == 9
    assert session.max_level == 16
    assert list(session.counts) == [1, 2, 3, 4, 3, 2, 1, 1]
    assert session.total_tpos == 17


def test_poc(session):
    assert session.poc_level == 12
    assert session.poc_count == 4


def test_value_area_one_level_tie_up(session):
    # target 11.9: start 4 (12); tie 13/11 -> up (7); 11 (10); tie 14/10 -> up (12)
    assert (session.value_area.low, session.value_area.high) == (11, 14)
    assert session.value_area.tpo_count == 12


def test_value_area_tie_down():
    profile = make_profile("day", SESSION, va_tie="down")
    # tie 13/11 -> down (7); 13 (10); tie 14/10 -> down (12)
    assert (profile.value_area.low, profile.value_area.high) == (10, 13)
    assert profile.value_area.tpo_count == 12


def test_value_area_two_levels_at_a_time():
    profile = make_profile("day", SESSION, va_two_levels=True)
    # pairs: up (13,14)=5 vs down (11,10)=5 -> up (9); up (15,16)=2 vs down 5 -> down (14)
    assert (profile.value_area.low, profile.value_area.high) == (10, 14)
    assert profile.value_area.tpo_count == 14


def test_value_area_full_percentage_covers_everything():
    profile = make_profile("day", SESSION, va_pct=1.0)
    assert (profile.value_area.low, profile.value_area.high) == (9, 16)
    assert profile.value_area.tpo_count == 17


def test_poc_tie_breaks_toward_mid_then_up():
    # counts 10..14 = [2, 2, 1, 2, 2]; mid = 12; 11 and 13 equidistant -> 13
    profile = make_profile("tie", [(10, 11), (13, 14), (10, 14)])
    assert profile.poc_level == 13


def test_rotation_factor(session):
    # B vs A: +2, C vs B: -2, D vs C: -2
    assert session.rotation_factor == -2


def test_initial_balance(session):
    assert session.initial_balance() == (10, 16)


def test_tails_and_singles(session):
    assert session.buying_tail() == 1  # level 9
    assert session.selling_tail() == 2  # levels 15, 16
    assert session.single_prints() == []  # no interior singles
    assert not session.poor_high
    assert not session.poor_low


def test_interior_single_prints_and_poor_high():
    # A: 10-11, B: 11-15, C: 14-15  -> counts 10..15 = [1, 2, 1, 1, 2, 2]
    profile = make_profile("p", [(10, 11), (11, 15), (14, 15)])
    assert profile.single_prints() == [(12, 13)]
    assert profile.buying_tail() == 1
    assert profile.selling_tail() == 0
    assert profile.poor_high  # count 2 at the high
    assert not profile.poor_low


def test_tpos_above_below_poc(session):
    assert session.tpos_above_poc == 7  # 3+2+1+1
    assert session.tpos_below_poc == 6  # 1+2+3


def test_merge_equals_profile_of_union():
    p1 = make_profile("d1", [(10, 14), (12, 16)])
    p2 = make_profile("d2", [(11, 13), (9, 12)])
    merged = p1.merge(p2)
    union = make_profile("union", SESSION)
    assert merged.min_level == union.min_level
    assert merged.max_level == union.max_level
    assert list(merged.counts) == list(union.counts)
    assert merged.poc_level == union.poc_level
    assert merged.value_area == union.value_area
    assert merged.merged_names == ["d2"]


def test_merge_close_is_later_profiles_close():
    p1 = make_profile("d1", [(10, 14)])
    subs = [SubPeriod(start=0, lo=12, hi=16, close_level=15)]
    p2 = TPOProfile("d2", GRID, subs)
    p1.merge(p2)
    assert p1.close_level == 15
    assert p1.open_level == 12  # falls back to first sub-period midpoint


def test_merge_rejects_different_grids():
    p1 = make_profile("d1", [(10, 14)])
    p2 = TPOProfile("d2", PriceGrid(0.5), [SubPeriod(start=0, lo=20, hi=28)])
    with pytest.raises(ValueError):
        p1.merge(p2)


def test_copy_is_independent(session):
    clone = session.copy()
    clone.merge(make_profile("other", [(20, 25)]))
    assert session.max_level == 16
    assert clone.max_level == 25
    assert session.merged_names == []


def test_degenerate_single_level_profile():
    profile = make_profile("flat", [(10, 10)])
    assert list(profile.counts) == [1]
    assert profile.poc_level == 10
    assert profile.value_area.low == profile.value_area.high == 10
    assert profile.rotation_factor == 0


def test_level_data_attach_and_merge():
    p1 = make_profile("d1", [(10, 12)])
    p1.attach_level_data("delta", {10: 5.0, 11: -3.0})
    p2 = make_profile("d2", [(11, 13)])
    p2.attach_level_data("delta", {11: 1.0, 13: 2.0})
    p1.merge(p2)
    np.testing.assert_allclose(p1.level_values("delta"), [5.0, -2.0, 0.0, 2.0])


# ---------------------------------------------------------------------------
# from_bars
# ---------------------------------------------------------------------------

def bars_frame():
    index = pd.to_datetime(["2024-01-02 09:30", "2024-01-02 10:00"])
    return pd.DataFrame(
        {
            "open": [10.0, 10.5],
            "high": [11.0, 10.5],
            "low": [9.5, 10.5],
            "close": [10.5, 10.5],
            "volume": [100, 50],
        },
        index=index,
    )


def test_from_bars_includes_bar_high_and_flat_bars():
    grid = PriceGrid(0.5)
    profile = TPOProfile.from_bars(bars_frame(), grid)
    # bar1 covers levels 19..22, the flat bar2 adds one TPO at level 21.
    assert list(profile.counts) == [1, 1, 2, 1]
    assert profile.high_price == 11.0  # the old np.arange version dropped the high
    assert profile.low_price == 9.5
    assert profile.volume == 150
    assert profile.name == pd.Timestamp("2024-01-02").date()
    assert [sp.letter for sp in profile.subperiods] == ["A", "B"]


def test_from_bars_resamples_subperiods():
    index = pd.date_range("2024-01-02 09:30", periods=4, freq="15min")
    bars = pd.DataFrame(
        {
            "open": [10.0, 10.2, 10.4, 10.6],
            "high": [10.2, 10.4, 10.6, 10.8],
            "low": [9.8, 10.0, 10.2, 10.4],
            "close": [10.2, 10.4, 10.6, 10.8],
        },
        index=index,
    )
    profile = TPOProfile.from_bars(bars, PriceGrid(0.1), subperiod_minutes=30)
    assert len(profile.subperiods) == 2
    assert profile.subperiods[0].lo == PriceGrid(0.1).to_level(9.8)
    assert profile.subperiods[0].hi == PriceGrid(0.1).to_level(10.4)


def test_from_bars_requires_columns():
    with pytest.raises(ValueError):
        TPOProfile.from_bars(pd.DataFrame({"open": [1.0]}), GRID)
