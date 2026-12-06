"""Shift rotation of the clinic staff.

Cycle (8 days), anchored on 20/10/2026 = day 0:
  days 0-1: day shift (08:00-20:00) for group 1, then 2 days of night shift
  days 2-3: day shift for group 2, ...
Each group works 2 day days, 2 night days and then rests 4 days.

Night shift starts at 20:00 on the given date and ends at 08:00 the next morning,
so a time before 08:00 belongs to the night shift that started on the previous date.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time

ANCHOR_DATE = date(2026, 10, 20)
CYCLE_DAYS = 8
GROUP_COUNT = 4
DAY_START = time(8, 0)
NIGHT_START = time(20, 0)

DAY = "نهار"
NIGHT = "ليل"


def _cycle_position(d: date) -> int:
    """0..7: position of the date inside the 8-day cycle (works for dates before the anchor)."""
    return (d - ANCHOR_DATE).days % CYCLE_DAYS


def day_group(d: date) -> int:
    """Group working the day shift on `d` (1..4)."""
    # Steps from the spec: integer-divide by 2, then add 1.
    return (_cycle_position(d) // 2) + 1


def night_group(d: date) -> int:
    """Group working the night shift that STARTS on `d` (1..4)."""
    # Steps from the spec: subtract 1, and turn 0 into 4.
    g = day_group(d) - 1
    return g if g != 0 else 4


@dataclass(frozen=True)
class DutyNow:
    shift: str        # DAY or NIGHT
    group: int        # 1..4
    shift_date: date  # the date the shift started on

    @property
    def shift_label(self) -> str:
        return "ورديه النهار" if self.shift == DAY else "ورديه الليل"


def on_duty(moment: datetime) -> DutyNow:
    """Which group is on duty at `moment` (naive local time)."""
    today = moment.date()
    t = moment.time()
    if DAY_START <= t < NIGHT_START:
        return DutyNow(DAY, day_group(today), today)
    if t >= NIGHT_START:
        return DutyNow(NIGHT, night_group(today), today)
    # 00:00-08:00: still the night shift that began yesterday at 20:00.
    yesterday = today.fromordinal(today.toordinal() - 1)
    return DutyNow(NIGHT, night_group(yesterday), yesterday)
