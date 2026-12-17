"""Readable calendar durations, e.g. purchase date -> '3 years 0 months 24 days'.

static/js/app.js has the same rules in calendarAge() for the live display on the inward form.
"""

import calendar


def calendar_age(start, end):
    """Whole years, months and days from `start` to `end` (dates), or None if end < start.

    Units are shown from the largest non-zero one down, keeping zeros after it:
    '18 days', '6 months 5 days', '3 years 0 months 24 days'. Same day: '0 days'.
    """
    if not start or not end or end < start:
        return None
    # Count whole months first (a month later on a shorter month clamps to its last day, as
    # 31 Jan + 1 month = 28/29 Feb), then the days left over.
    months_total = (end.year - start.year) * 12 + end.month - start.month
    if _add_months(start, months_total) > end:
        months_total -= 1
    days = (end - _add_months(start, months_total)).days
    years, months = divmod(months_total, 12)

    def unit(n, word):
        return f"{n} {word}{'' if n == 1 else 's'}"

    if years:
        return f"{unit(years, 'year')} {unit(months, 'month')} {unit(days, 'day')}"
    if months:
        return f"{unit(months, 'month')} {unit(days, 'day')}"
    return unit(days, "day")


def _add_months(day, months):
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return day.replace(
        year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1])
    )
