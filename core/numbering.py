"""Gapless document numbers.

Job numbers are a plain prefix and a continuous running number — FW00001, FW00002, … — that
never restarts (Master data › Job numbering, core.models.NumberingSetting: prefix + digits).
An inward takes the job number of its first fan, so it reads the same way (FW00007). The other
documents keep the fixed, financial-year-prefixed FORMATS below (e.g. FZ/SR/26-27/0012).

The counter row is locked with SELECT ... FOR UPDATE and incremented inside the caller's
transaction. Two users saving at once queue on the lock instead of getting the same number,
and if the caller's transaction rolls back the increment rolls back too — so no gaps.
"""

import datetime

from django.db import connection, transaction
from django.utils import timezone

from .models import NumberingSetting, NumberSequence

JOB_COUNTER = "all"  # the job counter's key in NumberSequence: one counter, never restarts

# kind: (prefix, digits) — the documents that are not configurable
FORMATS = {
    "receipt": ("FZ/SR", 4),
    "issue": ("FZ/SI", 4),
    "dispatch": ("FZ/DSP", 4),
}


def financial_year(on_date: datetime.date) -> str:
    """Indian financial year label: 1 Apr 2026 – 31 Mar 2027 is '26-27'."""
    start = on_date.year if on_date.month >= 4 else on_date.year - 1
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


def setting(kind="job"):
    """The kind's numbering setting (made with the defaults, FW + 5 digits, the first time)."""
    return NumberingSetting.objects.get_or_create(kind=kind)[0]


def format_number(conf, value: int) -> str:
    """FW + 1 -> FW00001."""
    return f"{conf.prefix}{value:0{conf.digits}d}"


def _key(kind: str, on_date: datetime.date) -> str:
    return JOB_COUNTER if kind == "job" else financial_year(on_date)


def peek_next(kind="job", on_date: datetime.date | None = None) -> int:
    """The number the next document will get (without taking it)."""
    key = _key(kind, on_date or timezone.localdate())
    seq = NumberSequence.objects.filter(kind=kind, financial_year=key)
    return (seq.values_list("last_value", flat=True).first() or 0) + 1


def set_next(kind: str, value: int, on_date: datetime.date | None = None) -> None:
    """Make `value` the next number of the kind's counter."""
    key = _key(kind, on_date or timezone.localdate())
    NumberSequence.objects.update_or_create(
        kind=kind, financial_year=key, defaults={"last_value": value - 1}
    )


def next_number(kind: str, on_date: datetime.date | None = None, taken=None) -> str:
    """The next number for `kind`. `taken(number)` (optional) says a number is already used —
    it is skipped, so lowering the counter or changing the prefix never makes a duplicate."""
    if not connection.in_atomic_block:
        raise RuntimeError("next_number() must be called inside transaction.atomic()")
    on_date = on_date or timezone.localdate()
    conf = setting(kind) if kind == "job" else None
    key = _key(kind, on_date)

    with transaction.atomic():
        # INSERT ... ON CONFLICT DO NOTHING: safe when two requests start a new counter together.
        NumberSequence.objects.bulk_create(
            [NumberSequence(kind=kind, financial_year=key, last_value=0)], ignore_conflicts=True
        )
        seq = NumberSequence.objects.select_for_update().get(kind=kind, financial_year=key)
        while True:
            seq.last_value += 1
            if conf:
                number = format_number(conf, seq.last_value)
            else:
                prefix, digits = FORMATS[kind]
                number = f"{prefix}/{key}/{seq.last_value:0{digits}d}"
            if not (taken and taken(number)):
                break
        seq.save(update_fields=["last_value"])
    return number
