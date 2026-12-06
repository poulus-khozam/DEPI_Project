"""Contact lists for the bot (reception staff per duty group, plus general contacts).

Uploaded as a CSV with the columns:  group,name,phone  and optionally  category
  - group blank  -> a general contact, always shown (e.g. the clinic landline)
  - group 1..4   -> a member of that duty group (shown only while that group is on duty)
  - category     -> reception when omitted. A file replaces only the categories it contains.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass
from datetime import datetime

from datetime import date

from app.parsing.encoding import decode_bytes
from app.services.date_resolver import resolve_relative_dates
from app.services.duty_rotation import GROUP_COUNT, day_group, night_group, on_duty

DEFAULT_CATEGORY = "reception"
CATEGORY_LABELS = {DEFAULT_CATEGORY: "موظفو الاستقبال"}
REQUIRED_COLUMNS = frozenset({"name", "phone"})
# Questions about these topics get the contact lists as context (reception, ambulance, emergency).
_RECEPTION = re.compile(r"استقبال|ا?س+ا?عاف|طوارئ|طوارى")  # ambulance also with typos (اسسعاف)
_TASHKEEL = re.compile(r"[\u064B-\u0652\u0640]")


@dataclass(frozen=True)
class ContactsUpload:
    valid: int
    skipped: int
    categories: tuple[str, ...]


def context_key(context: str) -> str:
    """Identifies a live context for the answer cache: the same shift, group and contact
    list give the same key, so workers asking in the same shift share one cached answer.
    The clock line changes every minute and is left out."""
    stable = "\n".join(l for l in context.splitlines() if not l.startswith("الوقت الآن"))
    return hashlib.sha1(stable.encode("utf-8")).hexdigest()


def mentions_reception(text: str) -> bool:
    text = _TASHKEEL.sub("", text).replace("إ", "ا").replace("أ", "ا").replace("آ", "ا").replace("ة", "ه")
    return bool(_RECEPTION.search(text))


_YMD = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_DMY = re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})(?:[-/.](\d{4}))?(?!\d)")


def target_date(question: str, today: date) -> date | None:
    """The date the question asks about (\"غدا\", \"2026-10-24\", \"24/10\"...), or None for \"now\"."""
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", question)  # unicode dashes
    text = resolve_relative_dates(text, today).text  # appends (YYYY-MM-DD) to relative words
    try:
        if m := _YMD.search(text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _DMY.search(text):
            year = int(m[3]) if m[3] else today.year
            return date(year, int(m[2]), int(m[1]))
    except ValueError:
        return None
    return None


def _read_rows(data: bytes) -> tuple[set[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(decode_bytes(data), newline=""))
    reader.fieldnames = [(f or "").strip().lower() for f in (reader.fieldnames or [])]
    rows = [{k: (v or "").strip() for k, v in row.items() if k} for row in reader]
    return set(reader.fieldnames), rows


class ReceptionService:
    def __init__(self, repo, tz) -> None:
        self._repo = repo
        self._tz = tz

    @staticmethod
    def is_contacts_file(data: bytes) -> bool:
        """A contacts file has name and phone columns and a group or category column."""
        try:
            fields, _ = _read_rows(data)
        except Exception:
            return False
        return REQUIRED_COLUMNS.issubset(fields) and bool({"group", "category"} & fields)

    def replace_from_csv(self, data: bytes) -> ContactsUpload:
        fields, rows = _read_rows(data)
        if not REQUIRED_COLUMNS.issubset(fields):
            raise ValueError("الملف يجب أن يحتوي الأعمدة: group,name,phone")
        valid: list[tuple[str, int | None, str, str]] = []
        skipped = 0
        for row in rows:
            if not any(row.values()):
                continue
            category = (row.get("category") or DEFAULT_CATEGORY).lower()
            digits = re.sub(r"\D", "", row.get("group", ""))
            name, phone = row.get("name", ""), re.sub(r"\s", "", row.get("phone", ""))
            if not name or not phone:
                skipped += 1
                continue
            if digits:
                if not 1 <= int(digits) <= GROUP_COUNT:
                    skipped += 1
                    continue
                grp: int | None = int(digits)
            else:
                grp = None
            valid.append((category, grp, name, phone))
        categories = {c for c, *_ in valid}
        if valid:  # an empty or broken file must not wipe the current lists
            self._repo.replace_categories(categories, valid)
        return ContactsUpload(len(valid), skipped, tuple(sorted(categories)))

    def context_text(self, now: datetime | None = None, question: str = "") -> str:
        """Facts given to the model with every reception question.

        Uses the date asked about in the question when there is one, otherwise the current time."""
        now = now or datetime.now(self._tz)
        asked = target_date(question, now.date()) if question else None
        if asked is None:
            duty = on_duty(now)
            day_g, night_g = (duty.group, None) if duty.shift == "نهار" else (None, duty.group)
            lines = [
                f"الوقت الآن: {now:%H:%M} يوم {now:%Y-%m-%d}.",
                f"الوردية الحالية: {duty.shift_label} — المجموعة {duty.group}.",
            ]
            groups = {duty.group}
        else:
            day_g, night_g = day_group(asked), night_group(asked)
            lines = [
                f"التاريخ المطلوب: {asked:%Y-%m-%d}.",
                f"ورديه النهار يوم {asked:%Y-%m-%d}: المجموعة {day_g}.",
                f"ورديه الليل يوم {asked:%Y-%m-%d}: المجموعة {night_g}.",
            ]
            groups = {day_g, night_g}
        lines.append(
            "لأي سؤال عن الاستقبال أو سيارة الإسعاف اعتمد على الوردية والأرقام المذكورة هنا، "
            "وتجاهل أي أسماء أخرى من المصادر لأنها قد تكون قديمة."
        )
        lines.append("طلب سيارة الإسعاف يكون من خلال موظفي الاستقبال، ولا يوجد رقم إسعاف منفصل.")

        by_category: dict[str, list[tuple[int | None, str, str]]] = {}
        for category, grp, name, phone in self._repo.all():
            by_category.setdefault(category, []).append((grp, name, phone))
        for category, rows in by_category.items():
            label = CATEGORY_LABELS.get(category, category)
            for g in sorted(groups):
                shift_names = []
                if g == day_g:
                    shift_names.append("ورديه النهار")
                if g == night_g:
                    shift_names.append("ورديه الليل")
                members = [(n, p) for grp, n, p in rows if grp == g]
                shown = " و".join(shift_names)
                if members:
                    lines.append(f"{label} في {shown} (المجموعة {g}):")
                    lines += [f"- {n}: {p}" for n, p in members]
                elif any(grp is not None for grp, _, _ in rows):
                    lines.append(f"لا يوجد {label} مسجلون للمجموعة {g} في {shown}.")
            general = [(n, p) for grp, n, p in rows if grp is None]
            if general:
                lines.append(f"{label} (أرقام عامة):")
                lines += [f"- {n}: {p}" for n, p in general]
        return "\n".join(lines)
