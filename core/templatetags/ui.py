"""Small presentation helpers used across templates."""

import datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from service.constants import HOLD_TONE, STATUS_SHORT, STATUS_TONE, Status

register = template.Library()

ICON_DIR = Path(__file__).resolve().parent.parent / "templates" / "icons"

# Full class strings (not built dynamically) so Tailwind can find them in this file.
TONES = {
    "slate": "bg-slate-100 text-slate-700",
    "blue": "bg-blue-50 text-blue-700",
    "sky": "bg-sky-50 text-sky-700",
    "amber": "bg-amber-50 text-amber-800",
    "yellow": "bg-yellow-100 text-yellow-800",
    "pink": "bg-pink-100 text-pink-700",
    "teal": "bg-teal-50 text-teal-700",
    "violet": "bg-brand-100 text-brand-700",
    "indigo": "bg-indigo-50 text-indigo-700",
    "emerald": "bg-emerald-50 text-emerald-700",
    "zinc": "bg-zinc-100 text-zinc-600",
    "rose": "bg-rose-50 text-rose-700",
    "orange": "bg-orange-50 text-orange-700",
}
DOTS = {
    "slate": "bg-slate-400",
    "blue": "bg-blue-500",
    "sky": "bg-sky-500",
    "amber": "bg-amber-500",
    "yellow": "bg-yellow-500",
    "pink": "bg-pink-500",
    "teal": "bg-teal-500",
    "violet": "bg-brand-500",
    "indigo": "bg-indigo-500",
    "emerald": "bg-emerald-500",
    "zinc": "bg-zinc-400",
    "rose": "bg-rose-500",
    "orange": "bg-orange-500",
}


@lru_cache(maxsize=128)
def _icon_svg(name):
    return (ICON_DIR / f"{name}.svg").read_text()


@register.simple_tag
def asset(path):
    """The static URL plus ?v=<file modified time>, so browsers fetch a CSS/JS file again as
    soon as it changes instead of using a stale cached copy (dev serves it unversioned)."""
    from django.conf import settings
    from django.templatetags.static import static

    try:
        version = int((settings.BASE_DIR / "static" / path).stat().st_mtime)
    except OSError:
        return static(path)
    return f"{static(path)}?v={version}"


@register.simple_tag
def icon(name, cls="size-5"):
    svg = _icon_svg(name).replace("<svg ", f'<svg class="{cls} shrink-0" ', 1)
    return mark_safe(svg)


def _badge(tone, label, title=""):
    return format_html(
        '<span class="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 '
        'text-xs font-semibold {}" title="{}">'
        '<span class="size-1.5 rounded-full {}"></span>{}</span>',
        TONES[tone],
        title or label,
        DOTS[tone],
        label,
    )


@register.simple_tag
def job_status(job):
    """Badge for a job's current status; on-hold jobs are coloured by their hold reason."""
    if job.current_status == Status.ON_HOLD and job.hold_reason:
        label = {"payment_pending": "Payment hold", "spare_unavailable": "Stock hold"}.get(
            job.hold_reason, "On hold"
        )
        return _badge(
            HOLD_TONE.get(job.hold_reason, "rose"), label, title=job.get_hold_reason_display()
        )
    full = job.get_current_status_display()
    if job.current_status == Status.CLOSED:  # dispatched and done: a quiet green tick
        return format_html(
            '<span class="inline-flex items-center gap-1 whitespace-nowrap rounded-full '
            "bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-700 ring-1 "
            'ring-emerald-200" title="{}">✓ Closed</span>',
            "Dispatched and closed",
        )
    short = STATUS_SHORT.get(job.current_status, full)
    return _badge(STATUS_TONE.get(job.current_status, "slate"), short, title=full)


# billing_badge: (css, label) by the job's billing, falling back to its warranty status.
BILLING_CHIPS = {
    "waived": ("bg-slate-100 text-slate-700 ring-1 ring-slate-200", "Chargeable – waived off"),
    "partial": (
        "bg-amber-50 text-amber-800 ring-1 ring-amber-200",
        "In warranty (partial chargeable)",
    ),
    "chargeable": ("bg-pink-50 text-pink-700", "Chargeable"),
    "in_warranty": ("bg-emerald-50 text-emerald-700", "In warranty"),
}


@register.simple_tag
def billing_badge(job, short=False):
    """Chip for how a fan is billed: In warranty / Chargeable, or — once the desk decided at
    spares approval — In warranty (partial chargeable) / Chargeable – waived off.
    short=True drops the plain "In warranty" chip (cards that only flag charges)."""
    key = job.billing if job.billing in ("waived", "partial") else job.warranty_status
    if short and key == "in_warranty":
        return ""
    css, label = BILLING_CHIPS[key]
    title = f"{label}: {job.billing_reason}" if job.billing_reason else label
    return format_html('<span class="chip {}" title="{}">{}</span>', css, title, label)


@register.simple_tag
def line_billing(line, job):
    """How one spares line is billed: "Covered (FOC)" or "Chargeable (₹450.00)". On a chargeable
    fan a free part is a waiver, never "FOC": "Chargeable — waived (₹0.00)". Lines approved
    before line-item billing have none, so the job's billing stands in for them."""
    if line.billing == "foc":
        return f"Chargeable — waived ({inr(0)})" if job.is_chargeable else "Covered (FOC)"
    if line.billing == "chargeable":
        return f"Chargeable ({inr(line.charge)})"
    if job.billing == "waived":
        return "Waived off"
    if job.billing == "partial":
        return "Partial"
    return "Chargeable" if job.is_chargeable else "In warranty"


@register.simple_tag
def tone_badge(tone, label):
    return format_html(
        '<span class="inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 '
        'text-xs font-semibold {}">{}</span>',
        TONES.get(tone, TONES["slate"]),
        label,
    )


@register.filter
def inr(value):
    """12345678.5 -> '1,23,45,678.50' (Indian digit grouping)."""
    if value in (None, ""):
        return "—"
    amount = Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if amount < 0 else ""
    whole, fraction = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups) + "," + tail
    return f"{sign}₹{whole}.{fraction}"


@register.filter
def qty(value):
    """Decimal quantities without trailing zeros: 2.00 -> 2, 1.50 -> 1.5."""
    if value in (None, ""):
        return "—"
    value = Decimal(value)
    return f"{value.normalize():f}" if value != value.to_integral() else f"{int(value)}"


@register.filter
def days(value):
    if value is None:
        return "—"
    return "today" if value == 0 else f"{value}d"


@register.filter
def age_tone(value):
    """Colour for an age in days: fresh, getting old, overdue."""
    if value is None:
        return "text-slate-500"
    if value > 10:
        return "text-rose-600 font-semibold"
    if value > 5:
        return "text-amber-600 font-medium"
    return "text-slate-600"


@register.simple_tag(takes_context=True)
def nav_active(context, prefix):
    path = context["request"].path
    if prefix == "/":
        return path == "/"
    return path.startswith(prefix)


@register.filter
def ago(value):
    """Short relative time for cards: 'just now', '25m ago', '5h ago', '3d ago'."""
    if not value:
        return ""
    from django.utils import timezone

    seconds = (timezone.now() - value).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


# Progress colours: early steps sky (#38BDF8), mid steps amber (#F59E0B), done emerald (#10B981).
# Pill text uses the darker shade of each hue so it stays readable on white.
# Fill colour: blue while the job moves, amber while it is held, emerald once done.
PROGRESS_FILLS = {
    "active": "bg-gradient-to-r from-blue-500 to-indigo-600",
    "held": "bg-amber-500",
    "done": "bg-emerald-500",
}


# Percentage centred above a thin rounded track.
PROGRESS_HTML = (
    '<div class="inline-flex w-24 flex-col items-center" role="img"'
    ' aria-label="{pct}% — step {step} of 7, {name}{held}" title="Step {step} of 7 · {name}{held}">'
    '<span class="mb-0.5 text-[10px] font-semibold leading-none tracking-tight tabular-nums'
    ' text-slate-500">{pct}%</span>'
    '<div class="relative h-1.5 w-full overflow-hidden rounded-full bg-slate-100">'
    '<div class="h-full rounded-full transition-all duration-300 ease-in-out {fill}"'
    ' style="width:{pct}%"></div></div></div>'
)


@register.simple_tag
def progress_bar(job):
    """Thin progress track with its percentage centred above (job table and job cards)."""
    from service.constants import PROGRESS_STEPS

    step = job.progress_step
    if step is None:
        return mark_safe('<span class="text-xs text-slate-400" title="Cancelled">—</span>')
    pct, name = PROGRESS_STEPS[step]
    held = job.current_status == "on_hold"
    fill = PROGRESS_FILLS["done" if pct == 100 else "held" if held else "active"]
    return format_html(
        PROGRESS_HTML,
        pct=pct,
        step=step,
        name=name,
        held=" (on hold)" if held else "",
        fill=fill,
    )


@register.filter
def pad_icon(bound_field):
    """Render a form field's widget with left padding for an icon drawn inside it."""
    attrs = dict(bound_field.field.widget.attrs)
    attrs["class"] = f"{attrs.get('class', '')} pl-10".strip()
    return bound_field.as_widget(attrs=attrs)


@register.simple_tag
def date_time(day, moment=None):
    """ "22 Sep 2026, 14:30". `day` may be a datetime (shown with its own time) or a date; for a
    date, `moment` (when the record was entered) supplies the time — only if it is the same
    day, so a back-dated entry never shows a misleading time."""
    from django.utils import timezone
    from django.utils.dateformat import format as date_format

    if not day:
        return ""
    if isinstance(day, datetime.datetime):
        return date_format(timezone.localtime(day), "d M Y, H:i")
    if moment and timezone.localtime(moment).date() == day:
        return date_format(timezone.localtime(moment), "d M Y, H:i")
    return date_format(day, "d M Y")


# Timeline marks by status colour family: the dot, the title colour and an icon.
TIMELINE_MARKS = {
    "emerald": ("bg-emerald-500", "text-emerald-700", "check-circle"),
    "amber": ("bg-amber-500", "text-amber-700", "wrench"),
    "violet": ("bg-brand-500", "text-brand-700", "cube"),
    "pink": ("bg-pink-500", "text-pink-700", "credit-card"),
    "blue": ("bg-blue-500", "text-blue-700", "inbox-arrow-down"),
    "rose": ("bg-rose-500", "text-rose-700", "pause-circle"),
    "orange": ("bg-orange-500", "text-orange-700", "exclamation-triangle"),
    "zinc": ("bg-slate-400", "text-slate-600", "check"),
}


@register.simple_tag
def timeline_mark(status):
    """{dot, text, icon} for one timeline entry, from the status's colour family."""
    dot, text, icon_name = TIMELINE_MARKS.get(
        STATUS_TONE.get(status, "zinc"), TIMELINE_MARKS["zinc"]
    )
    return {"dot": dot, "text": text, "icon": icon_name}


@register.filter
def get_item(mapping, key):
    """{{ dict|get_item:key }} — a dictionary lookup by a variable key."""
    return mapping.get(key) if mapping else None


URGENT_BADGE = (
    '<span class="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-rose-600 '
    'px-2 py-0.5 text-[10px] font-extrabold uppercase tracking-wide text-white shadow-sm" '
    'title="Urgent">'
    "🚨 Urgent</span>"
)


@register.simple_tag
def urgent_badge(job):
    """The red "🚨 URGENT" pill on an urgent job, wherever it is listed; nothing otherwise."""
    return mark_safe(URGENT_BADGE) if getattr(job, "priority", "") == "urgent" else ""


# --- Coordinator queues (16 Oct 2026, service/queue.py) ---------------------------------


@register.simple_tag(takes_context=True)
def coverage_tag(context, job, compact=False):
    """The amber "ON LEAVE COVERAGE · Ravi" tag on a teammate's job shown under Cover
    Absentee Duty; nothing otherwise."""
    queue = context.get("queue")
    owner = queue.covering(job) if queue else None
    if owner is None:
        return ""
    name = owner.first_name or owner.username
    label = f"ON LEAVE · {name}" if compact else f"ON LEAVE COVERAGE · {name}"
    return format_html(
        '<span class="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-amber-400 '
        'px-2 py-0.5 text-[10px] font-extrabold uppercase tracking-wide text-amber-950" '
        'title="{} is away: you are covering this job">{}</span>',
        name,
        label.upper(),
    )


@register.simple_tag
def channel_badge(job):
    """🔵 Franchise / Dealer or 🟢 Customer / Showroom / Site."""
    from masters.models import Channel

    channel = job.channel
    if channel == Channel.FRANCHISE_DEALER:
        tone, dot = "bg-blue-50 text-blue-800 ring-blue-200", "🔵"
    else:
        tone, dot = "bg-emerald-50 text-emerald-800 ring-emerald-200", "🟢"
    return format_html(
        '<span class="inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 '
        'text-[11px] font-semibold ring-1 ring-inset {}">{} {}</span>',
        tone,
        dot,
        Channel(channel).label,
    )


@register.simple_tag
def replacement_badge(job):
    """🟣 REPLACEMENT REQUEST: Capacitor 1 (or: Entire fan unit), 16 Oct 2026."""
    return format_html(
        '<span class="inline-flex max-w-full items-center gap-1 rounded-full bg-violet-100 px-2.5 '
        'py-0.5 text-[11px] font-bold uppercase tracking-wide text-violet-800">'
        '<span class="truncate">🟣 Replacement request: {}</span></span>',
        job.replacement_item,
    )
