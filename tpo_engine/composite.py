"""Composite profile builder: merge rules + inversion state machine.

Re-implements (and fixes) the original merge/inversion logic:

Merge rule -- a new period is merged into the active composite when its POC
or close falls inside the composite's value area, or when it is an inside
period with at least ``inside_day_min_range_ratio`` of the composite's range
(all comparisons on integer levels, so membership is exact).

Direction -- a period that does not merge starts a new composite with
direction +1 (close above the previous value area) or -1 (close below).

Inversion -- with composites ``prev2, prev1, now`` where ``now`` resumes
``prev2``'s direction against ``prev1``:

- ``still_direction``: ``now``'s value area is entirely beyond ``prev2``'s
  (the move continued); ``prev1`` was only a pullback and is folded into
  ``prev2``. ``now`` stays the active composite.
- ``keep_inversion``: ``now``'s value area is entirely on ``prev1``'s side
  of ``prev2`` (the inversion holds); ``now`` was only a bounce and is
  folded into ``prev1``, which stays active with its direction.
- ``neutral``: anything in between; ``prev1`` and ``now`` are folded back
  into ``prev2`` (in chronological order, so the merged close is ``now``'s
  close) and the composite direction resets to 0.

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
    # After merging a period, re-check the merge condition between the
    # updated composite and the previous one ("Miglioramenti" docx item).
    recheck_previous_after_merge: bool = False


@dataclass(frozen=True)
class CompositeEvent:
    """What happened when one period was processed."""

    period: object  # name of the period that was added
    kind: str  # start | merge | remerge_previous | new | still_direction | keep_inversion | neutral
    composite: object  # name of the active composite after the step
    detail: str = ""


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
                kind = "merge"
                detail = ""
                if (
                    self.config.recheck_previous_after_merge
                    and len(self.composites) >= 2
                    and self._should_merge(self.composites[-2], active)
                ):
                    previous = self.composites[-2]
                    previous.merge(active)
                    self.composites.pop()
                    kind = "remerge_previous"
                    detail = f"composite {active.name} folded into {previous.name}"
                event = self._record(period.name, kind, detail)
            else:
                va = active.value_area
                if period.close_level > va.high:
                    period.direction = 1
                elif period.close_level < va.low:
                    period.direction = -1
                self.composites.append(period)
                label = self._inversion_label()
                if label is None:
                    event = self._record(period.name, "new")
                else:
                    detail = self._apply_inversion(label)
                    event = self._record(period.name, label, detail)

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
        poc_or_close_in_va = va.contains(period.poc_level) or va.contains(period.close_level)
        inside_day = (
            period.max_level < composite.max_level
            and period.min_level > composite.min_level
            and period.n_levels > composite.n_levels * self.config.inside_day_min_range_ratio
        )
        return poc_or_close_in_va or inside_day

    def _inversion_label(self) -> str | None:
        """Fresh label for the (prev2, prev1, now) triple, or None."""
        if len(self.composites) < 3:
            return None
        now, prev1, prev2 = self.composites[-1], self.composites[-2], self.composites[-3]
        direction = now.direction
        if direction == 0 or direction != prev2.direction or direction == prev1.direction:
            return None
        if direction == 1:
            still = now.value_area.low > prev2.value_area.high
            keep = now.value_area.high < prev2.value_area.low
        else:
            still = now.value_area.high < prev2.value_area.low
            keep = now.value_area.low > prev2.value_area.high
        if still:
            return "still_direction"
        if keep:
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
