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
The direction is re-derived after every merge from the updated close
against the previous composite's value area -- it can flip sign, or become
0 if the close drifted back inside -- so inversion triples see the
composite's current state, not the one frozen at creation. Inversion folds
are exempt: there the state machine assigns the direction explicitly.

Inversion -- with composites ``prev2, prev1, now`` where ``now`` resumes
``prev2``'s direction and ``prev1`` was a true counter-move
(``prev1.direction == -now.direction``; a direction-0 composite -- a
neutral fold, or one whose close drifted back inside the previous value
area -- is a balance, not an inversion leg). The label depends on which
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

from .indicators import indicator_row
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


class CompositeBuilder:
    """Feed daily (or any-period) profiles in chronological order via ``add``.

    State after each ``add``:
    - ``composites``: the list of merged profiles (last one is active),
    - ``events``: one CompositeEvent per period processed,
    - ``indicators``: per-period DataFrame of the active composite's stats.
    """

    def __init__(self, config: MergeConfig | None = None) -> None:
        self.config = config or MergeConfig()
        self.composites: list[TPOProfile] = []
        self.events: list[CompositeEvent] = []
        self._rows: list[dict[str, object]] = []
        self._index: list[object] = []

    # ------------------------------------------------------------------
    def add(self, profile: TPOProfile, *, copy: bool = True) -> CompositeEvent:
        """Process the next period. With ``copy=True`` (default) the input
        profile is left untouched; the builder works on a copy."""
        period = profile.copy() if copy else profile
        period.direction = 0
        period.inversion = None

        if not self.composites:
            self.composites.append(period)
            event = self._record(period.name, "start")
        else:
            active = self.composites[-1]
            if self._should_merge(active, period):
                active.merge(period)
                self._refresh_direction()
                steps = [("merge", "")]
            else:
                va = active.value_area
                if period.close_level > va.high:
                    period.direction = 1
                elif period.close_level < va.low:
                    period.direction = -1
                self.composites.append(period)
                steps = [("new", "")]
            steps.extend(self._settle())
            detail = "; ".join(d for _, d in steps if d)
            event = self._record(period.name, steps[-1][0], detail)

        active = self.composites[-1]
        row = indicator_row(active)
        row["Composite"] = active.name
        row["Event"] = event.kind
        self._rows.append(row)
        self._index.append(period.name)
        return event

    # ------------------------------------------------------------------
    def _should_merge(self, composite: TPOProfile, period: TPOProfile) -> bool:
        va = composite.value_area
        if va.contains(period.poc_level) or va.contains(period.close_level):
            return True
        ratio = self.config.va_overlap_merge_ratio
        if ratio is not None:
            smaller = min(va.n_levels, period.value_area.n_levels)
            if va.overlap_levels(period.value_area) >= smaller * ratio:
                return True
        return (
            period.max_level <= composite.max_level
            and period.min_level >= composite.min_level
            and period.n_levels > composite.n_levels * self.config.inside_day_min_range_ratio
        )

    def _settle(self) -> list[tuple[str, str]]:
        """Cascade after a structural change: each merge or fold can make
        the last two composites mergeable or the last triple an inversion,
        so repeat both checks until the list is stable. Terminates because
        every step shrinks the composites list."""
        steps: list[tuple[str, str]] = []
        while True:
            if (
                self.config.recheck_previous_after_merge
                and len(self.composites) >= 2
                and self._should_merge(self.composites[-2], self.composites[-1])
            ):
                previous, active = self.composites[-2], self.composites[-1]
                previous.merge(active)
                self.composites.pop()
                self._refresh_direction()
                steps.append(
                    ("remerge_previous", f"composite {active.name} folded into {previous.name}")
                )
                continue
            label = self._inversion_label()
            if label is None:
                return steps
            steps.append((label, self._apply_inversion(label)))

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

    def _inversion_label(self) -> str | None:
        """Fresh label for the (prev2, prev1, now) triple, or None."""
        if len(self.composites) < 3:
            return None
        now, prev1, prev2 = self.composites[-1], self.composites[-2], self.composites[-3]
        direction = now.direction
        if direction == 0 or direction != prev2.direction or prev1.direction != -direction:
            return None
        va, ref = now.value_area, prev2.value_area
        above = max(0, va.high - max(va.low, ref.high + 1) + 1)
        below = max(0, min(va.high, ref.low - 1) - va.low + 1)
        beyond, behind = (above, below) if direction == 1 else (below, above)
        threshold = va.n_levels * self.config.inversion_min_va_fraction
        if beyond >= threshold:
            return "still_direction"
        if behind >= threshold:
            return "keep_inversion"
        return "neutral"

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
        # neutral: fold prev1 then now back into prev2, chronological order.
        prev2.merge(prev1)
        prev2.merge(now)
        prev2.direction = 0
        prev2.inversion = "neutral"
        del self.composites[-2:]
        return f"{prev1.name} and {now.name} folded into {prev2.name}"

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
