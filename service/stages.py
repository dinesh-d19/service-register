"""Named work queues ("stages") used by the desk dashboard tiles and the job-list filter."""

from django.db.models import Q

from .constants import Status

# key: (label, filter, tone, what the desk should do next)
STAGES = {
    # The shared workshop pool: nobody is assigned; any technician picks jobs up.
    "in_workshop": (
        "In workshop",
        Q(
            current_status__in=[
                Status.RECEIVED,
                Status.PENDING_INSPECTION,
                Status.UNDER_DIAGNOSIS,
                Status.DIAGNOSED,
            ]
        ),
        "blue",
        "Fans in workshop awaiting or under diagnosis",
    ),
    # Technician's spares request waiting for the desk (chargeable: payment confirmed here too).
    "spares_pending": (
        "Spares pending approval",
        Q(current_status__in=[Status.SPARES_REQUESTED, Status.PAYMENT_RECEIVED]),
        "violet",
        "Review & confirm payment if chargeable",
    ),
    # Unrepairable, the technician asked for a replacement: the desk approves it first.
    "replacement_pending": (
        "Replacement to approve",
        Q(current_status=Status.REPLACEMENT_PENDING),
        "violet",
        "Approve the replacement, or return the fan as it is",
    ),
    # One desk card for both customer waits; the two stages below stay as list filters.
    "estimate_payment": (
        "Estimate & Payment",
        Q(current_status__in=[Status.AWAITING_ESTIMATE_APPROVAL, Status.AWAITING_PAYMENT]),
        "amber",
        "Get the customer's answer, then the payment",
    ),
    "awaiting_customer": (
        "Estimate with customer",
        Q(current_status=Status.AWAITING_ESTIMATE_APPROVAL),
        "amber",
        "Record the customer's answer",
    ),
    "awaiting_payment": (
        "Awaiting payment",
        Q(current_status=Status.AWAITING_PAYMENT),
        "amber",
        "Record the payment",
    ),
    "at_store": (
        "At store",
        Q(current_status__in=[Status.RECEIPT_APPROVED, Status.REPLACEMENT_REQUESTED]),
        "violet",
        "Store to issue approved parts or a replacement",
    ),
    "in_repair": (
        "In repair",
        Q(current_status__in=[Status.SPARES_ISSUED, Status.UNDER_REPAIR]),
        "indigo",
        "Spares issued, active repair in progress",
    ),
    # 15 Oct 2026: repaired / replacement fans are checked and packed by the STORE ...
    "to_pack": (
        "Packing at store",
        Q(current_status__in=[Status.REPAIR_COMPLETED, Status.REPLACEMENT_ISSUED]),
        "emerald",
        "Store checks and packs the fan",
    ),
    # ... then come back to the desk for review before dispatch.
    "desk_review": (
        "Packed – review",
        Q(current_status=Status.PACKED),
        "emerald",
        "Review the packed fan, send it to dispatch",
    ),
    "beyond_repair": (
        "Unrepairable",
        Q(current_status=Status.BEYOND_REPAIR),
        "orange",
        "Inform customer, return unrepaired",
    ),
    "ready_to_dispatch": (
        "Ready to dispatch",
        Q(current_status__in=[Status.READY_FOR_DISPATCH, Status.RETURNED_UNREPAIRED]),
        "emerald",
        "Packed — with logistics to dispatch",
    ),
    "on_hold": (
        "On hold",
        Q(current_status=Status.ON_HOLD),
        "rose",
        "Clear the block",
    ),
    "dispatched": (
        "Dispatched, not closed",
        Q(current_status=Status.DISPATCHED),
        "zinc",
        "Close once delivered",
    ),
}

STAGE_CHOICES = [(key, value[0]) for key, value in STAGES.items()]

# Thin line icon for each Desk card (core/templates/icons/<name>.svg).
DESK_ICONS = {
    "in_workshop": "wrench-screwdriver",
    "spares_pending": "clock",
    "replacement_pending": "cube",
    "estimate_payment": "credit-card",
    "awaiting_payment": "credit-card",
    "at_store": "building-storefront",
    "in_repair": "wrench",
    "to_pack": "archive-box",
    "desk_review": "check-circle",
    "beyond_repair": "exclamation-triangle",
    "ready_to_dispatch": "package-check",
    "on_hold": "pause-circle",
}

# The cards on the Desk page, in this order ("dispatched" stays a list filter only).
# Each desk card's icon in its stage colour (20 Oct 2026, Workshop teal): a soft tint, the
# icon in the deep shade, and a short bar of the colour above the count.
TONE_TILE = {
    "blue": ("bg-sky-50 text-sky-700 ring-sky-100", "bg-sky-400"),
    "violet": ("bg-violet-50 text-violet-700 ring-violet-100", "bg-violet-400"),
    "indigo": ("bg-indigo-50 text-indigo-700 ring-indigo-100", "bg-indigo-400"),
    "amber": ("bg-amber-50 text-amber-700 ring-amber-100", "bg-amber-400"),
    "emerald": ("bg-teal-50 text-teal-700 ring-teal-100", "bg-teal-500"),
    "orange": ("bg-orange-50 text-orange-700 ring-orange-100", "bg-orange-400"),
    "rose": ("bg-rose-50 text-rose-700 ring-rose-100", "bg-rose-400"),
    "zinc": ("bg-slate-50 text-slate-600 ring-slate-100", "bg-slate-300"),
}

DESK_TILES = [
    "in_workshop",
    "spares_pending",
    "replacement_pending",
    "estimate_payment",
    "at_store",
    "in_repair",
    "to_pack",
    "desk_review",
    "beyond_repair",
    "ready_to_dispatch",
    "on_hold",
]


# The workflow as a pipeline, for the dashboard. key: (label, statuses, tone).
PIPELINE = {
    "inward": ("In workshop queue", [Status.RECEIVED, Status.PENDING_INSPECTION], "blue"),
    "diagnosis": ("Diagnosis", [Status.UNDER_DIAGNOSIS, Status.DIAGNOSED], "amber"),
    "receipt": ("Spares requested", [Status.SPARES_REQUESTED, Status.PAYMENT_RECEIVED], "violet"),
    "replace_approve": ("Replacement approval", [Status.REPLACEMENT_PENDING], "violet"),
    "payment": (
        "Estimate & payment",
        [Status.AWAITING_ESTIMATE_APPROVAL, Status.AWAITING_PAYMENT],
        "pink",
    ),
    "store": ("At store", [Status.RECEIPT_APPROVED, Status.REPLACEMENT_REQUESTED], "violet"),
    "repair": ("Repair", [Status.SPARES_ISSUED, Status.UNDER_REPAIR], "amber"),
    "pack": ("Packing (store)", [Status.REPAIR_COMPLETED, Status.REPLACEMENT_ISSUED], "emerald"),
    "review": ("Desk review", [Status.PACKED], "emerald"),
    "ready": (
        "Ready to dispatch",
        [Status.READY_FOR_DISPATCH, Status.RETURNED_UNREPAIRED],
        "emerald",
    ),
    "unrepairable": ("Unrepairable", [Status.BEYOND_REPAIR], "orange"),
    "hold": ("On hold", [Status.ON_HOLD], "rose"),
}
