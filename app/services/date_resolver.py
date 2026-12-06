"""Turns relative day words ("اليوم", "امبارح", "بكرة"...) into absolute dates.

Used to keep answers correct across days: a question with a relative date is
answered fresh and never read from or written to the answer cache."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

WEEKDAYS_AR = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")

# Order matters: longer phrases first, so "قبل أمس" is matched as one unit.
_RELATIVE: tuple[tuple[str, int], ...] = (
    (r"قبل\s+(?:امس|أمس|امبارح|إمبارح)", -2),
    (r"(?:اول|أول)\s+(?:امس|أمس|امبارح|إمبارح)", -2),
    (r"الامس|الأمس|امس|أمس|امبارح|إمبارح|امبارحه|إمبارحه|امبارحة", -1),
    (r"اليوم|ليوم|النهارده|انهارده|النهاردة|انهاردة", 0),
    (r"بكرة|بكره|بكرا|بكرى|غدًا|غداً|غدا", 1),
)

# Attached prefixes common in Arabic: "لليوم" (لـ + اليوم), "وامبارح", "بالنهارده"...
PREFIX = r"لل|وال|بال|فال|ل|و|ب|ف"

# One pass over the text: a single combined pattern, so a replaced date is never rescanned.
_PATTERN = re.compile(
    "|".join(f"(?P<g{i}>(?<!\\w)(?:{PREFIX})?(?:{p})(?!\\w))" for i, (p, _) in enumerate(_RELATIVE))
)


@dataclass(frozen=True)
class ResolvedText:
    text: str
    has_relative: bool


def resolve_relative_dates(text: str, today: date) -> ResolvedText:
    """Replaces each relative day word with "word (YYYY-MM-DD)"."""
    found = False

    def _sub(m: re.Match[str]) -> str:
        nonlocal found
        found = True
        offset = _RELATIVE[int(m.lastgroup[1:])][1]
        target = today + timedelta(days=offset)
        return f"{m.group(0)} ({target:%Y-%m-%d})"

    out = _PATTERN.sub(_sub, text)
    return ResolvedText(text=out, has_relative=found)


def today_line(today: date) -> str:
    return f"تاريخ اليوم: {today:%Y-%m-%d} ({WEEKDAYS_AR[today.weekday()]})"
