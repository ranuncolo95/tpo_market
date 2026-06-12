"""Text / DataFrame rendering of TPO profiles.

Replaces the original ``tpo_graph`` (cell-by-cell "x" strings) with a
vectorizable letters/blocks renderer that keeps sub-period information.
"""

from __future__ import annotations

from typing import Iterable

import pandas as pd

from .profile import DEFAULT_LETTERS, TPOProfile


def _letter(profile: TPOProfile, position: int) -> str:
    sub = profile.subperiods[position]
    return sub.letter or DEFAULT_LETTERS[position % len(DEFAULT_LETTERS)]


def _letter_rows(profile: TPOProfile) -> list[str]:
    """Letters string per level, index 0 = min_level."""
    rows = [""] * profile.n_levels
    for j, sub in enumerate(profile.subperiods):
        letter = _letter(profile, j)
        for level in range(sub.lo, sub.hi + 1):
            rows[level - profile.min_level] += letter
    return rows


def profile_column(profile: TPOProfile, style: str = "letters") -> pd.Series:
    """One profile as a Series indexed by price, descending.

    styles: "letters" (TPO letters), "blocks" ("x" * count, like the old
    program's export), "counts" (integers).
    """
    if style == "letters":
        values: list[object] = _letter_rows(profile)
    elif style == "blocks":
        values = ["x" * int(c) for c in profile.counts]
    elif style == "counts":
        values = [int(c) for c in profile.counts]
    else:
        raise ValueError(f'unknown style {style!r}; use "letters", "blocks" or "counts"')
    prices = [profile.grid.to_price(level) for level in profile.levels]
    return pd.Series(values, index=prices, name=profile.name).sort_index(ascending=False)


def chart_frame(profiles: Iterable[TPOProfile], style: str = "letters") -> pd.DataFrame:
    """All profiles side by side, price index descending (old tpo_graph layout)."""
    columns = [profile_column(p, style) for p in profiles]
    frame = pd.concat(columns, axis=1)
    return frame.sort_index(ascending=False)


def profile_text(profile: TPOProfile, *, max_letters: int = 60) -> str:
    """Readable text rendering with POC / VA / IB / open / close markers."""
    grid = profile.grid
    ib_low, ib_high = profile.initial_balance()
    header = (
        f"{profile.name}  range [{profile.low_price} .. {profile.high_price}]  "
        f"POC {profile.poc_price} ({profile.poc_count})  "
        f"VA [{profile.val_price} .. {profile.vah_price}] "
        f"({profile.value_area.tpo_count}/{profile.total_tpos})  "
        f"RF {profile.rotation_factor:+d}  dir {profile.direction:+d}"
    )
    rows = _letter_rows(profile)
    width = min(max(len(r) for r in rows), max_letters)
    lines = [header, "-" * len(header)]
    for offset in range(profile.n_levels - 1, -1, -1):
        level = profile.min_level + offset
        letters = rows[offset]
        if len(letters) > max_letters:
            letters = letters[: max_letters - 1] + "+"
        tags = []
        if level == profile.poc_level:
            tags.append("POC")
        if level == profile.value_area.high:
            tags.append("VAH")
        if level == profile.value_area.low:
            tags.append("VAL")
        if level == ib_high:
            tags.append("IBH")
        if level == ib_low:
            tags.append("IBL")
        if level == profile.open_level:
            tags.append("open")
        if level == profile.close_level:
            tags.append("close")
        in_va = profile.value_area.contains(level)
        lines.append(
            f"{grid.to_price(level):>12.{grid.decimals}f} "
            f"{'|' if in_va else ' '} {letters:<{width}} {' '.join(tags)}".rstrip()
        )
    return "\n".join(lines)
