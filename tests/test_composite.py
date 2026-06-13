import pytest

from tpo_engine import CompositeBuilder, MergeConfig, PriceGrid, SubPeriod, TPOProfile

GRID = PriceGrid(1.0)


def peaked(name, center, close=None):
    """Symmetric profile: range [c-5, c+5], POC c, value area [c-2, c+2].

    counts: c -> 4, c+-1 -> 3, c+-2 -> 2, c+-3..5 -> 1 (total 20, VA = 14).
    """
    spans = [
        (center - 5, center + 5),
        (center - 2, center + 2),
        (center - 1, center + 1),
        (center, center),
    ]
    subs = [SubPeriod(start=i, lo=lo, hi=hi) for i, (lo, hi) in enumerate(spans[:-1])]
    subs.append(
        SubPeriod(
            start=3,
            lo=center,
            hi=center,
            close_level=close if close is not None else center,
        )
    )
    return TPOProfile(name, GRID, subs)


def test_peaked_reference_values():
    p = peaked("p", 100)
    assert p.poc_level == 100
    assert (p.value_area.low, p.value_area.high) == (98, 102)
    assert (p.min_level, p.max_level) == (95, 105)


def run(days, config=None):
    builder = CompositeBuilder(config)
    for day in days:
        builder.add(day)
    return builder


def kinds(builder):
    return [e.kind for e in builder.events]


def test_merge_when_poc_in_value_area():
    builder = run([peaked("d1", 100), peaked("d2", 101)])
    assert kinds(builder) == ["start", "merge"]
    assert len(builder.composites) == 1
    assert builder.composites[0].merged_names == ["d2"]


def test_merge_when_close_in_value_area():
    # POC 108 is outside d1's VA [98, 102], but the close 100 is inside.
    builder = run([peaked("d1", 100), peaked("d2", 108, close=100)])
    assert kinds(builder) == ["start", "merge"]


def test_merge_inside_day():
    # POC 96 and close 96 outside VA [98, 102], but range 96..104 sits inside
    # 95..105 and covers 9 levels > 0.7 * 11.
    inside = TPOProfile(
        "d2",
        GRID,
        [
            SubPeriod(start=0, lo=96, hi=104),
            SubPeriod(start=1, lo=96, hi=98),
            SubPeriod(start=2, lo=96, hi=97),
            SubPeriod(start=3, lo=96, hi=96, close_level=96),
        ],
    )
    builder = run([peaked("d1", 100), inside])
    assert kinds(builder) == ["start", "merge"]


def test_inside_day_too_small_starts_new_composite():
    small = TPOProfile(
        "d2",
        GRID,
        [SubPeriod(start=0, lo=96, hi=98), SubPeriod(start=1, lo=97, hi=97, close_level=97)],
    )
    builder = run([peaked("d1", 100), small])
    assert kinds(builder) == ["start", "new"]
    assert builder.composites[-1].direction == -1  # close 97 < VAL 98


def test_new_composite_direction_up():
    builder = run([peaked("d1", 100), peaked("d2", 120)])
    assert kinds(builder) == ["start", "new"]
    assert len(builder.composites) == 2
    assert builder.composites[-1].direction == 1


def test_still_direction():
    builder = run(
        [peaked("d1", 100), peaked("d2", 120), peaked("d3", 80), peaked("d4", 140)]
    )
    # d4 resumes d2's +1 against d3's -1 with VA fully above d2's VA.
    assert kinds(builder) == ["start", "new", "new", "still_direction"]
    assert len(builder.composites) == 3
    pullback_holder = builder.composites[1]
    assert pullback_holder.name == "d2"
    assert "d3" in pullback_holder.merged_names
    assert pullback_holder.inversion == "still_direction"
    assert builder.composites[-1].name == "d4"
    assert builder.composites[-1].direction == 1


def test_keep_inversion():
    builder = run(
        [peaked("d1", 100), peaked("d2", 140), peaked("d3", 60), peaked("d4", 70)]
    )
    # d4 bounces (+1) but stays entirely below d2's VA: the inversion holds.
    assert kinds(builder) == ["start", "new", "new", "keep_inversion"]
    assert len(builder.composites) == 3
    active = builder.composites[-1]
    assert active.name == "d3"
    assert "d4" in active.merged_names
    assert active.direction == -1
    assert active.inversion == "keep_inversion"


def test_neutral_inversion_merges_everything_in_order():
    builder = run(
        [peaked("d1", 100), peaked("d2", 140), peaked("d3", 60), peaked("d4", 139)]
    )
    assert kinds(builder) == ["start", "new", "new", "neutral"]
    assert len(builder.composites) == 2
    active = builder.composites[-1]
    assert active.name == "d2"
    assert set(active.merged_names) == {"d3", "d4"}
    assert active.direction == 0
    assert active.inversion == "neutral"
    # Regression: the old code merged period_now before period_prev1, so the
    # composite close ended up being prev1's close instead of the latest one.
    assert active.close_level == 139


def test_no_stale_inversion_label():
    # After a keep_inversion, the next period moving with the active
    # composite's own direction must NOT re-trigger an inversion. The old
    # check_inversion returned the stale label stored on period_prev1.
    builder = run(
        [
            peaked("d1", 100),
            peaked("d2", 140),
            peaked("d3", 60),
            peaked("d4", 70),  # keep_inversion, folded into d3
            peaked("d5", 40),  # same direction as active composite -> plain new
        ]
    )
    assert kinds(builder) == ["start", "new", "new", "keep_inversion", "new"]
    assert len(builder.composites) == 4
    assert builder.composites[-1].name == "d5"


def test_recheck_previous_after_merge():
    days = [peaked("d1", 100), peaked("d2", 104), peaked("d3", 102)]
    # Without the flag: d3 merges into d2 (POC 102 in d2's VA [102, 106]).
    plain = run([d.copy() for d in days])
    assert kinds(plain) == ["start", "new", "merge"]
    assert len(plain.composites) == 2
    # With the flag: after the merge, the d2+d3 composite closes at 102,
    # inside d1's VA [98, 102] -> folded back into d1.
    rechecked = run(days, MergeConfig(recheck_previous_after_merge=True))
    assert kinds(rechecked) == ["start", "new", "remerge_previous"]
    assert len(rechecked.composites) == 1
    assert set(rechecked.composites[0].merged_names) == {"d2", "d3"}


def test_indicators_frame_tracks_active_composite():
    builder = run([peaked("d1", 100), peaked("d2", 101), peaked("d3", 130)])
    frame = builder.indicators
    assert list(frame.index) == ["d1", "d2", "d3"]
    assert frame.loc["d2", "Event"] == "merge"
    assert frame.loc["d2", "Composite"] == "d1"
    assert frame.loc["d3", "Event"] == "new"
    assert frame.loc["d3", "Composite"] == "d3"
    # Continuity with the old export's column names.
    for column in ["V.A. High", "V.A. Low", "Value Area Count", "P.O.C. Count"]:
        assert column in frame.columns


def wide(name, center, close=None):
    """Wide profile: range [c-10, c+10], POC c, value area [c-4, c+5]."""
    subs = [
        SubPeriod(start=0, lo=center - 10, hi=center + 10),
        SubPeriod(start=1, lo=center - 4, hi=center + 4),
        SubPeriod(
            start=2,
            lo=center - 4,
            hi=center + 4,
            close_level=close if close is not None else center,
        ),
    ]
    return TPOProfile(name, GRID, subs)


def test_wide_reference_values():
    p = wide("p", 103)
    assert p.poc_level == 103
    assert (p.value_area.low, p.value_area.high) == (99, 108)


def test_merge_engulfing_value_area_overlap():
    # POC 103 and close 103 sit outside d1's VA [98, 102] and the range
    # 93..113 is not an inside day, but the VAs share [99, 102]: 4 of the
    # smaller VA's 5 levels (0.8 >= 0.6) -> merge.
    builder = run([peaked("d1", 100), wide("d2", 103)])
    assert kinds(builder) == ["start", "merge"]


def test_va_overlap_merge_can_be_disabled():
    builder = run(
        [peaked("d1", 100), wide("d2", 103)],
        MergeConfig(va_overlap_merge_ratio=None),
    )
    assert kinds(builder) == ["start", "new"]


def test_still_direction_with_partial_overlap():
    # d4's VA [122, 126] overlaps d2's [118, 122] by one level, but 4 of its
    # 5 levels (0.8) are beyond it: still a continuation, not a neutral
    # collapse like the old all-or-nothing comparison produced.
    builder = run(
        [peaked("d1", 100), peaked("d2", 120), peaked("d3", 80), peaked("d4", 124)]
    )
    assert kinds(builder) == ["start", "new", "new", "still_direction"]


def test_keep_inversion_with_partial_overlap():
    # d4 bounces to VA [134, 138], touching d2's [138, 142] by one level;
    # 4 of 5 levels stay below it: the inversion holds.
    builder = run(
        [peaked("d1", 100), peaked("d2", 140), peaked("d3", 60), peaked("d4", 136)]
    )
    assert kinds(builder) == ["start", "new", "new", "keep_inversion"]


def test_inversion_fraction_one_restores_all_or_nothing():
    builder = run(
        [peaked("d1", 100), peaked("d2", 120), peaked("d3", 80), peaked("d4", 124)],
        MergeConfig(inversion_min_va_fraction=1.0),
    )
    assert kinds(builder) == ["start", "new", "new", "neutral"]


def test_direction_refreshed_after_merge():
    # d2 starts +1 (close 110 above d1's VA [98, 102]), then absorbs d3
    # whose close drags the composite back below it: direction flips to -1.
    builder = run([peaked("d1", 100), peaked("d2", 110), peaked("d3", 108, close=95)])
    assert kinds(builder) == ["start", "new", "merge"]
    assert builder.composites[-1].direction == -1


def test_direction_neutral_when_close_drifts_into_previous_va():
    builder = run([peaked("d1", 100), peaked("d2", 110), peaked("d3", 108, close=100)])
    assert kinds(builder) == ["start", "new", "merge"]
    assert builder.composites[-1].direction == 0


def test_refreshed_direction_prevents_spurious_inversion():
    # d3 starts -1, then absorbs d4 whose close 155 ends above d2's VA
    # [148, 152]: the composite is re-derived as +1. d5 then moves in the
    # same direction as the active composite, so no inversion fires. With
    # the frozen -1 the old logic would have labelled d5 still_direction
    # and folded d3+d4 into d2.
    builder = run(
        [
            peaked("d1", 100),
            peaked("d2", 150),
            peaked("d3", 120),
            peaked("d4", 120, close=155),
            peaked("d5", 180),
        ]
    )
    assert kinds(builder) == ["start", "new", "new", "merge", "new"]
    assert len(builder.composites) == 4
    assert builder.composites[2].direction == 1


def test_neutral_composite_is_not_an_inversion_leg():
    # d3 starts -1, then absorbs d4 whose close 150 lands inside d2's VA
    # [148, 152]: its direction is re-derived as 0 (a balance). d5 resumes
    # d2's +1, but a balance is not a counter-move, so no inversion fires;
    # the old `!= prev1.direction` trigger would have folded d3+d4 into d2
    # as a still_direction pullback.
    builder = run(
        [
            peaked("d1", 100),
            peaked("d2", 150),
            peaked("d3", 120),
            peaked("d4", 120, close=150),
            peaked("d5", 180),
        ]
    )
    assert kinds(builder) == ["start", "new", "new", "merge", "new"]
    assert len(builder.composites) == 4
    assert builder.composites[2].direction == 0


def test_inversion_resolves_after_merge_flips_direction():
    # a3 starts +1 (close 155 above a2's VA [148, 152]); absorbing a4 drags
    # its close to 120, below it: direction is re-derived as -1, which
    # resumes a1's -1 against a2. The settle pass evaluates the triple right
    # away: a3+a4's VA [128, 132] sits entirely on a2's side of a1's VA
    # [98, 102], so the inversion holds and a3+a4 folds into a2. Before the
    # cascade this could only happen when a *new* composite was appended.
    builder = run(
        [
            peaked("a0", 200),
            peaked("a1", 100),
            peaked("a2", 150),
            peaked("a3", 130, close=155),
            peaked("a4", 130, close=120),
        ]
    )
    assert kinds(builder) == ["start", "new", "new", "new", "keep_inversion"]
    assert len(builder.composites) == 3
    active = builder.composites[-1]
    assert active.name == "a2"
    assert {"a3", "a4"} <= set(active.merged_names)


def test_cascade_merge_after_still_direction():
    # d4 confirms d2's up-move (still_direction), folding the pullback d3
    # into d2. The enlarged d2+d3 value area now contains d4's POC, so with
    # the recheck flag the cascade folds d4 in as well.
    builder = run(
        [peaked("d1", 100), peaked("d2", 150), peaked("d3", 120), peaked("d4", 155)],
        MergeConfig(recheck_previous_after_merge=True),
    )
    assert kinds(builder) == ["start", "new", "new", "remerge_previous"]
    assert len(builder.composites) == 2
    active = builder.composites[-1]
    assert active.name == "d2"
    assert {"d3", "d4"} <= set(active.merged_names)
    assert "pullback" in builder.events[-1].detail


def test_inside_day_can_touch_extremes():
    # Same range as the composite (95..105), POC and close at the top edge,
    # outside d1's VA [98, 102]; with the overlap rule disabled only the
    # inside-day rule applies, and equal extremes now count as inside.
    touching = TPOProfile(
        "d2",
        GRID,
        [
            SubPeriod(start=0, lo=95, hi=105),
            SubPeriod(start=1, lo=103, hi=105),
            SubPeriod(start=2, lo=104, hi=105),
            SubPeriod(start=3, lo=105, hi=105, close_level=105),
        ],
    )
    builder = run(
        [peaked("d1", 100), touching],
        MergeConfig(va_overlap_merge_ratio=None),
    )
    assert kinds(builder) == ["start", "merge"]


def test_neutral_records_rejected_zone():
    # d3 is the failed down attempt of the neutral case: the prices it
    # explored below its own VA [58, 62] (down to its low 55) were rejected
    # -> zone [55, 57] projected forward, created when d4 resolves the triple.
    builder = run(
        [peaked("d1", 100), peaked("d2", 140), peaked("d3", 60), peaked("d4", 139)]
    )
    assert kinds(builder)[-1] == "neutral"
    assert len(builder.zones) == 1
    zone = builder.zones[0]
    assert zone.source == "d3"
    assert zone.direction == -1
    assert (zone.low_level, zone.high_level) == (55, 57)
    assert zone.created_by == "d4"
    assert zone.touched_by is None
    assert "rejected zone" in builder.events[-1].detail


def test_rejected_zone_touched_by_later_period():
    builder = run(
        [peaked("d1", 100), peaked("d2", 140), peaked("d3", 60), peaked("d4", 139)]
    )
    builder.add(peaked("d5", 120))  # range 115..125: does not reach [55, 57]
    assert builder.zones[0].touched_by is None
    builder.add(peaked("d6", 57))  # range 52..62 trades into the zone
    assert builder.zones[0].touched_by == "d6"
    assert len(builder.zones) == 1


def test_failed_up_attempt_zone_above_vah():
    # Mirror case: d3 attempts up (close above d2's VA), d4 returns to d2's
    # value -> zone strictly above d3's VAH [up to its high].
    builder = run(
        [peaked("d1", 100), peaked("d2", 60), peaked("d3", 140), peaked("d4", 61)]
    )
    assert kinds(builder)[-1] == "neutral"
    assert len(builder.zones) == 1
    zone = builder.zones[0]
    assert zone.direction == 1
    assert (zone.low_level, zone.high_level) == (143, 145)  # above VA [138, 142]


def test_inputs_are_not_mutated_by_default():
    d1, d2 = peaked("d1", 100), peaked("d2", 101)
    run([d1, d2])
    assert d1.merged_names == []
    assert len(d1.subperiods) == 4
    assert d2.direction == 0
