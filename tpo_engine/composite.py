"""Composite profile builder: merge rules + inversion state machine.

Re-implements (and fixes) the original merge/inversion logic:

Merge rule -- a new period is merged into the active composite when its POC
or close falls inside the composite's value area, when the two value areas
share at least ``va_overlap_merge_ratio`` of the smaller one (this makes the
rule symmetric: an outside period whose value area engulfs the composite's
merges even though its own POC and close sit outside), or when it is an
inside period with at least ``inside_day_min_range_ratio`` of the
composite's range (all comparisons on integer levels, so membership is
exact).

Direction -- a period that does not merge starts a new composite with
direction +1 (close above the previous value area) or -1 (close below).
Two directions are tracked from here on:

- ``direction`` is re-derived after every merge from the updated close
  against the previous composite's value area (it can flip sign, or become
  0 if the close drifted back inside). It is the composite's *current*
  state, used for display.
- ``attempted_direction`` is the breakout direction, frozen at creation. It
  is what makes a composite a trend/counter leg of an inversion, and is
  never touched by merges -- so a composite that attempted downward is
  still recognised as a pullback between two up-composites even after later
  merges pulled its close back up (which would have zeroed ``direction``).

Inversion legs are identified by ``attempted_direction``; the still/keep/
neutral classification still measures the *current* value areas. Inversion
folds set both fields explicitly (neutral resets the survivor to 0: a
folded balance is no longer a clean directional attempt).

Inversion -- with composites ``prev2, prev1, now`` where ``now`` resumes
``prev2``'s attempted direction and ``prev1`` was a true counter-move
(``prev1.attempted_direction == -now.attempted_direction``; an
attempted-direction-0 composite -- the survivor of a neutral fold -- is a
balance, not an inversion leg). The label depends on which
fraction of ``now``'s value area lies beyond/behind ``prev2``'s
(``inversion_min_va_fraction``, so a single overlapping level no longer
forces the neutral collapse; 1.0 reproduces the old all-or-nothing test):

- ``still_direction``: at least that fraction of ``now``'s value area is
  beyond ``prev2``'s in the move's direction (the move continued);
  ``prev1`` was only a pullback and is folded into ``prev2``. ``now``
  stays the active composite.
- ``keep_inversion``: at least that fraction is on ``prev1``'s side of
  ``prev2`` (the inversion holds); ``now`` was only a bounce and is
  folded into ``prev1``, which stays active with its direction.
- ``neutral``: anything in between; ``prev1`` and ``now`` are folded back
  into ``prev2`` (in chronological order, so the merged close is ``now``'s
  close) and the composite direction resets to 0.

Rejected zones -- a neutral fold means ``prev1`` was a *failed directional
attempt* (the trigger requires it to be the counter-leg). Its rejected tail
-- ``VAH..high`` for a failed up attempt, ``low..VAL`` for a failed down one
-- is recorded as an ``InversionZone`` and projected forward until a later
period trades into it (price discovery of those levels). When the value
area itself reaches the extreme (``VAH == high`` / ``VAL == low``: a
p/b-shape with no tail) the band anchors at the POC instead (``POC..high``
/ ``low..POC``) rather than collapsing to a single level. Open zones are
matched against every subsequent period, whatever its merge outcome; the
period that resolves the inversion does not count as a touch.

Settling -- every merge or fold changes the active composite's value area
and direction, which can in turn make the last two composites mergeable
(gated by ``recheck_previous_after_merge``) or the last triple an
inversion, so both checks are repeated until the list is stable. In
particular an inversion can now resolve on a plain merge whose close flips
the composite's direction. Each ``add`` still records exactly one event:
its kind is the final step of the cascade, ``detail`` lists the
intermediate ones.

Fixes vs the original implementation:
- the inversion label is recomputed from scratch on every period (the old
  ``check_inversion`` returned a stale label left on ``period_prev1`` by a
  previous iteration, firing merges spuriously);
- the neutral case merges in chronological order (the old code merged
  ``period_now`` before ``period_prev1``, leaving the wrong close) and no
  longer rebinds a local variable instead of setting the attribute;
- prev1/prev2 are taken from the composites list by position instead of
  being aliased object references updated by hand;
- the optional ``recheck_previous_after_merge`` implements the planned
  improvement from "Miglioramenti logica programma.docx": after a merge,
  if the updated composite's POC or close re-entered the *previous*
  composite's value area, the two composites are merged as well.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .indicators import indicator_row, initiative_metrics, value_area_metrics
from .profile import TPOProfile


@dataclass
class MergeConfig:
    """Tunable thresholds of the composite builder."""

    # Minimum fraction of the composite's level range an inside period must
    # cover to be merged (the original ``range_check`` 0.7).
    inside_day_min_range_ratio: float = 0.7
    # Merge when the two value areas share at least this fraction of the
    # smaller one. Symmetric counterpart of the POC/close rule: it catches
    # outside periods that engulf the composite's value area. None disables.
    va_overlap_merge_ratio: float | None = 0.6
    # Fraction of ``now``'s value area that must lie beyond prev2's
    # (still_direction) or behind it (keep_inversion) to resolve an
    # inversion; anything in between is neutral. 1.0 requires the whole
    # value area, i.e. the old behaviour.
    inversion_min_va_fraction: float = 0.8
    # Re-check the merge condition between the last two composites whenever
    # the active one changed -- multi-pass, also after inversion folds
    # (generalizes the "Miglioramenti" docx item).
    recheck_previous_after_merge: bool = False


@dataclass(frozen=True)
class CompositeEvent:
    """What happened when one period was processed."""

    period: object  # name of the period that was added
    # start | merge | remerge_previous | new | still_direction |
    # keep_inversion | neutral -- the final step of the settling cascade.
    kind: str
    composite: object  # name of the active composite after the step
    detail: str = ""  # intermediate cascade steps, "; "-separated


@dataclass
class InversionZone:
    """Prices rejected by a failed directional attempt (neutral fold).

    The attempt's tail beyond its own value area (VAH..high for an up
    attempt, low..VAL for a down one; anchored at the POC instead when the
    value area reaches the extreme), projected forward until a later period
    trades into it."""

    created_by: object  # period whose processing resolved the inversion
    source: object  # name of the failed-attempt composite (prev1)
    direction: int  # +1: failed up attempt (zone above its VAH), -1: below VAL
    low_level: int  # zone bounds in integer levels, inclusive
    high_level: int
    touched_by: object | None = None  # first period that traded into the zone


class CompositeBuilder:
    """Feed daily (or any-period) profiles in chronological order via ``add``.

    State after each ``add``:
    - ``composites``: the list of merged profiles (last one is active),
    - ``events``: one CompositeEvent per period processed,
    - ``zones``: rejected zones from failed attempts (open or touched),
    - ``indicators``: per-period DataFrame of the active composite's stats.
    """

    def __init__(self, config: MergeConfig | None = None) -> None:
        self.config = config or MergeConfig()
        self.composites: list[TPOProfile] = []
        self.events: list[CompositeEvent] = []
        self.zones: list[InversionZone] = []
        self._rows: list[dict[str, object]] = []
        self._index: list[object] = []

    # ------------------------------------------------------------------
    def add(self, profile: TPOProfile, *, copy: bool = True) -> CompositeEvent:
        """Process the next period. With ``copy=True`` (default) the input
        profile is left untouched; the builder works on a copy."""
        period = profile.copy() if copy else profile
        period.direction = 0
        period.attempted_direction = 0
        period.inversion = None

        # Reference value area = the active composite *before* this period is
        # processed (the established value this period is measured against).
        reference = self.composites[-1] if self.composites else None

        # Open zones are reached by periods *after* their creation: checking
        # here, before processing, keeps the period that resolves the
        # inversion from touching the zone it just created.
        for zone in self.zones:
            if (
                zone.touched_by is None
                and period.max_level >= zone.low_level
                and period.min_level <= zone.high_level
            ):
                zone.touched_by = period.name

        if not self.composites:
            self.composites.append(period)
            event = self._record(period.name, "start")
        else:
            active = self.composites[-1]
            reason = self._merge_reason(active, period)
            if reason is not None:
                active.merge(period)
                self._refresh_direction()
                steps = [("merge", reason)]
            else:
                va = active.value_area
                why = ""
                if period.close_level > va.high:
                    period.direction = 1
                    why = f"close {period.close_price} above VAH {active.vah_price} -> direction +1"
                elif period.close_level < va.low:
                    period.direction = -1
                    why = f"close {period.close_price} below VAL {active.val_price} -> direction -1"
                period.attempted_direction = period.direction
                self.composites.append(period)
                steps = [("new", why)]
            steps.extend(self._settle())
            detail = "; ".join(d for _, d in steps if d)
            event = self._record(period.name, steps[-1][0], detail)

        active = self.composites[-1]
        row = indicator_row(active)
        row["Composite"] = active.name
        row["Event"] = event.kind
        # This period's value area vs the reference composite (market state).
        if reference is not None:
            row.update(value_area_metrics(reference, period))
            row.update(initiative_metrics(reference, period))
        self._rows.append(row)
        self._index.append(period.name)
        return event

    # ------------------------------------------------------------------
    def _should_merge(self, composite: TPOProfile, period: TPOProfile) -> bool:
        return self._merge_reason(composite, period) is not None

    def _merge_reason(self, composite: TPOProfile, period: TPOProfile) -> str | None:
        """The merge rule that fired, with the numbers behind it (None if the
        period does not merge into ``composite``). Used as event detail so
        the debug view can show *why* a decision was taken."""
        va = composite.value_area
        bounds = f"VA [{composite.val_price}, {composite.vah_price}]"
        if va.contains(period.poc_level):
            return f"POC {period.poc_price} inside {bounds}"
        if va.contains(period.close_level):
            return f"close {period.close_price} inside {bounds}"
        ratio = self.config.va_overlap_merge_ratio
        if ratio is not None:
            smaller = min(va.n_levels, period.value_area.n_levels)
            overlap = va.overlap_levels(period.value_area)
            if overlap >= smaller * ratio:
                return (
                    f"value areas share {overlap}/{smaller} levels "
                    f"({overlap / smaller:.2f} >= {ratio:.2f})"
                )
        if (
            period.max_level <= composite.max_level
            and period.min_level >= composite.min_level
            and period.n_levels > composite.n_levels * self.config.inside_day_min_range_ratio
        ):
            return (
                f"inside period covering {period.n_levels}/{composite.n_levels} levels "
                f"(> {self.config.inside_day_min_range_ratio:.2f})"
            )
        return None

    def _settle(self) -> list[tuple[str, str]]:
        """Cascade after a structural change: each merge or fold can make
        the last two composites mergeable or the last triple an inversion,
        so repeat both checks until the list is stable. Terminates because
        every step shrinks the composites list."""
        steps: list[tuple[str, str]] = []
        while True:
            reason = None
            if self.config.recheck_previous_after_merge and len(self.composites) >= 2:
                reason = self._merge_reason(self.composites[-2], self.composites[-1])
            if reason is not None:
                previous, active = self.composites[-2], self.composites[-1]
                previous.merge(active)
                self.composites.pop()
                self._refresh_direction()
                steps.append(
                    (
                        "remerge_previous",
                        f"composite {active.name} folded into {previous.name}: {reason}",
                    )
                )
                continue
            labelled = self._inversion_label()
            if labelled is None:
                return steps
            label, why = labelled
            steps.append((label, f"{why}; {self._apply_inversion(label)}"))

    def _refresh_direction(self) -> None:
        """Re-derive the active composite's direction after it absorbed a
        period: the merged close can drift across (or back inside) the
        previous composite's value area."""
        active = self.composites[-1]
        if len(self.composites) < 2:
            active.direction = 0
            return
        va = self.composites[-2].value_area
        if active.close_level > va.high:
            active.direction = 1
        elif active.close_level < va.low:
            active.direction = -1
        else:
            active.direction = 0

    def _inversion_label(self) -> tuple[str, str] | None:
        """Fresh (label, reason) for the (prev2, prev1, now) triple, or None."""
        if len(self.composites) < 3:
            return None
        now, prev1, prev2 = self.composites[-1], self.composites[-2], self.composites[-3]
        # Legs are identified by what each composite *attempted*, not by where
        # merges later left it: now resumes prev2's breakout direction, prev1
        # was the opposite (counter) leg.
        direction = now.attempted_direction
        if (
            direction == 0
            or direction != prev2.attempted_direction
            or prev1.attempted_direction != -direction
        ):
            return None
        va, ref = now.value_area, prev2.value_area
        above = max(0, va.high - max(va.low, ref.high + 1) + 1)
        below = max(0, min(va.high, ref.low - 1) - va.low + 1)
        beyond, behind = (above, below) if direction == 1 else (below, above)
        threshold = va.n_levels * self.config.inversion_min_va_fraction
        reason = (
            f"VA vs prev2 {prev2.name} [{prev2.val_price}, {prev2.vah_price}]: "
            f"{beyond}/{va.n_levels} beyond, {behind}/{va.n_levels} behind "
            f"(threshold {self.config.inversion_min_va_fraction:.2f})"
        )
        if beyond >= threshold:
            return "still_direction", reason
        if behind >= threshold:
            return "keep_inversion", reason
        return "neutral", reason

    def _apply_inversion(self, label: str) -> str:
        now, prev1, prev2 = self.composites[-1], self.composites[-2], self.composites[-3]
        if label == "still_direction":
            # prev1 was only a pullback: fold it into prev2; `now` carries on.
            prev2.merge(prev1)
            prev2.inversion = "still_direction"
            del self.composites[-2]
            return f"pullback {prev1.name} folded into {prev2.name}"
        if label == "keep_inversion":
            # `now` was only a bounce: fold it into prev1, which stays active.
            prev1.merge(now)
            prev1.inversion = "keep_inversion"
            del self.composites[-1]
            return f"bounce {now.name} folded into {prev1.name}"
        # neutral: prev1 was a failed directional attempt. Record the prices
        # it explored beyond its own value area as a rejected zone, then fold
        # prev1 and now back into prev2 in chronological order.
        # The rejected tail of the failed attempt: from its value-area edge to
        # the extreme it reached -- VAH..high for a failed up attempt, low..VAL
        # for a failed down one. When the value area itself reaches the extreme
        # (VAH == high / VAL == low: a p/b-shape with no tail) the edge would
        # give a one-level band, so anchor instead at the POC (POC..high /
        # low..POC).
        va = prev1.value_area
        if prev1.attempted_direction == 1:
            low = prev1.poc_level if va.high == prev1.max_level else va.high
            zone = InversionZone(
                created_by=now.name,
                source=prev1.name,
                direction=1,
                low_level=low,
                high_level=prev1.max_level,
            )
        else:
            high = prev1.poc_level if va.low == prev1.min_level else va.low
            zone = InversionZone(
                created_by=now.name,
                source=prev1.name,
                direction=-1,
                low_level=prev1.min_level,
                high_level=high,
            )
        grid = prev1.grid
        prev2.merge(prev1)
        prev2.merge(now)
        prev2.direction = 0
        prev2.attempted_direction = 0
        prev2.inversion = "neutral"
        del self.composites[-2:]
        detail = f"{prev1.name} and {now.name} folded into {prev2.name}"
        if zone is not None:
            self.zones.append(zone)
            detail += (
                f"; rejected zone [{grid.to_price(zone.low_level)}, "
                f"{grid.to_price(zone.high_level)}] projected forward"
            )
        return detail

    def _record(self, period: object, kind: str, detail: str = "") -> CompositeEvent:
        event = CompositeEvent(period, kind, self.composites[-1].name, detail)
        self.events.append(event)
        return event

    # ------------------------------------------------------------------
    @property
    def indicators(self) -> pd.DataFrame:
        """Per-period stats of the active composite (like the old df_indicatori)."""
        frame = pd.DataFrame(self._rows)
        frame.index = pd.Index(self._index, name="Period")
        return frame
