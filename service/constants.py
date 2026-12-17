from django.db import models


class Status(models.TextChoices):
    RECEIVED = "received", "Received"
    PENDING_INSPECTION = "pending_inspection", "In workshop – awaiting diagnosis"
    UNDER_DIAGNOSIS = "under_diagnosis", "Under diagnosis"
    DIAGNOSED = "diagnosed", "Diagnosed – spares listed"
    AWAITING_ESTIMATE_APPROVAL = "awaiting_estimate_approval", "Awaiting estimate approval"
    AWAITING_PAYMENT = "awaiting_payment", "Awaiting payment"
    PAYMENT_RECEIVED = "payment_received", "Payment received"
    SPARES_REQUESTED = "spares_requested", "Spares requested – pending desk approval"
    RECEIPT_APPROVED = "receipt_approved", "Spares approved – at store"
    SPARES_ISSUED = "spares_issued", "Spares issued"
    UNDER_REPAIR = "under_repair", "Under repair"
    REPAIR_COMPLETED = "repair_completed", "Repair completed"
    # Unrepairable, replacement chosen (15 Oct 2026): the store issues a replacement fan,
    # which then goes to packing like a repaired one.
    REPLACEMENT_PENDING = "replacement_pending", "Replacement – awaiting desk approval"
    REPLACEMENT_REQUESTED = "replacement_requested", "Replacement requested – at store"
    REPLACEMENT_ISSUED = "replacement_issued", "Replacement issued – to pack"
    # Packed by the store; the desk reviews it and sends it on to dispatch (15 Oct 2026).
    PACKED = "packed", "Packed – desk review"
    READY_FOR_DISPATCH = "ready_for_dispatch", "Ready for dispatch"
    DISPATCHED = "dispatched", "Dispatched"
    CLOSED = "closed", "Closed"
    ON_HOLD = "on_hold", "On hold"
    BEYOND_REPAIR = "beyond_repair", "Beyond economic repair"
    RETURNED_UNREPAIRED = "returned_unrepaired", "Return unrepaired"
    CANCELLED = "cancelled", "Cancelled"


# Shown when the desk leaves "reported issue" blank at inward; the technician diagnoses at Step 3.
AWAITING_DIAGNOSIS_TEXT = "Awaiting Technician Diagnosis"

# Finished jobs. Everything else counts as pending/open.
FINAL_STATUSES = {Status.DISPATCHED, Status.CLOSED, Status.CANCELLED}
OPEN_STATUSES = [s for s in Status if s not in FINAL_STATUSES]

# Colour family per status, used by the badge template:
#   blue = inward/entry, amber = workshop, violet = spares receipt/store,
#   pink = payment, mint (emerald) = ready/dispatched, orange = can't repair.
# On-hold badges take their colour from the hold reason (see HOLD_TONE).
STATUS_TONE = {
    Status.RECEIVED: "blue",
    Status.PENDING_INSPECTION: "blue",
    Status.UNDER_DIAGNOSIS: "amber",
    Status.DIAGNOSED: "amber",
    Status.AWAITING_ESTIMATE_APPROVAL: "pink",
    Status.AWAITING_PAYMENT: "pink",
    Status.PAYMENT_RECEIVED: "violet",
    Status.SPARES_REQUESTED: "violet",
    Status.RECEIPT_APPROVED: "violet",
    Status.SPARES_ISSUED: "amber",
    Status.UNDER_REPAIR: "amber",
    Status.REPAIR_COMPLETED: "emerald",
    Status.REPLACEMENT_PENDING: "violet",
    Status.REPLACEMENT_REQUESTED: "violet",
    Status.REPLACEMENT_ISSUED: "emerald",
    Status.PACKED: "emerald",
    Status.READY_FOR_DISPATCH: "emerald",
    Status.DISPATCHED: "emerald",
    Status.CLOSED: "emerald",  # dispatched and done
    Status.ON_HOLD: "rose",
    Status.BEYOND_REPAIR: "orange",
    Status.RETURNED_UNREPAIRED: "orange",
    Status.CANCELLED: "zinc",
}

# Short badge labels for lists and cards (the full label shows on hover and on the job page).
STATUS_SHORT = {
    Status.PENDING_INSPECTION: "In workshop",
    Status.DIAGNOSED: "Diagnosed",
    Status.AWAITING_ESTIMATE_APPROVAL: "Estimate sent",
    Status.SPARES_REQUESTED: "Spares requested",
    Status.RECEIPT_APPROVED: "Spares approved",
    Status.READY_FOR_DISPATCH: "Ready to dispatch",
    Status.BEYOND_REPAIR: "Beyond repair",
    Status.REPLACEMENT_PENDING: "Replacement to approve",
    Status.REPLACEMENT_REQUESTED: "Replacement at store",
    Status.REPLACEMENT_ISSUED: "Replacement – to pack",
    Status.PACKED: "Packed – desk review",
}

# Progress through the 7-step workflow, shown on the job list.
# (step, percent, step name). Shortcuts jump ahead: "no spares" lands straight on step 5
# (in repair), "no fault found" / "returned unrepaired" on step 6. On-hold jobs keep the
# progress of the step they were held at (see JobUnit.progress).
PROGRESS_STEPS = {
    1: (14, "Inward & warranty"),
    2: (28, "Fault diagnosed"),
    3: (43, "Spares listed"),
    4: (57, "Receipt approved"),
    5: (71, "Spares issued / in repair"),
    6: (85, "Repair completed"),
    7: (100, "Dispatched & closed"),
}
STATUS_STEP = {
    Status.RECEIVED: 1,
    Status.PENDING_INSPECTION: 1,
    Status.UNDER_DIAGNOSIS: 1,
    Status.DIAGNOSED: 2,
    Status.BEYOND_REPAIR: 2,
    Status.SPARES_REQUESTED: 3,
    Status.AWAITING_ESTIMATE_APPROVAL: 3,
    Status.AWAITING_PAYMENT: 3,
    Status.PAYMENT_RECEIVED: 3,
    Status.RECEIPT_APPROVED: 4,
    Status.SPARES_ISSUED: 5,
    Status.UNDER_REPAIR: 5,
    Status.REPAIR_COMPLETED: 6,
    Status.REPLACEMENT_PENDING: 3,
    Status.REPLACEMENT_REQUESTED: 4,
    Status.REPLACEMENT_ISSUED: 6,
    Status.PACKED: 6,
    Status.READY_FOR_DISPATCH: 6,
    Status.RETURNED_UNREPAIRED: 6,
    Status.DISPATCHED: 7,
    Status.CLOSED: 7,
}

# Payment holds are pink, stock (spare) holds yellow, anything else rose.
HOLD_TONE = {
    "payment_pending": "pink",
    "spare_unavailable": "yellow",
}


class Warranty(models.TextChoices):
    IN_WARRANTY = "in_warranty", "In warranty"
    CHARGEABLE = "chargeable", "Chargeable"


class LineBilling(models.TextChoices):
    """Coverage of one spare on a receipt, set by the desk at approval (blank on receipts
    approved before line-item billing — the job's billing applies to those)."""

    FOC = "foc", "Covered (FOC)"
    CHARGEABLE = "chargeable", "Chargeable"


class Billing(models.TextChoices):
    """How the desk billed a fan's spares at approval (blank = the warranty status decides).

    PARTIAL: an in-warranty fan with a part or service the warranty doesn't cover (e.g.
    physical damage) — charged, with a reason. WAIVED: chargeable, but a manager authorised
    no charge — reason and manager recorded, no payment needed."""

    FULL = "full", "Fully chargeable"
    PARTIAL = "partial", "In warranty (partial chargeable)"
    WAIVED = "waived", "Chargeable – waived off"


class ReplacementItem(models.TextChoices):
    """What a replacement request is for (16 Oct 2026): one part or accessory (a capacitor, a
    remote...) or the whole fan."""

    PART = "part", "Replace specific part / accessory"
    FULL_FAN = "full_fan", "Replace entire fan unit"


class Priority(models.TextChoices):
    NORMAL = "normal", "Normal"
    URGENT = "urgent", "Urgent"


class Outcome(models.TextChoices):
    REPAIRABLE_NO_SPARES = "no_spares", "Repairable – no spares needed"
    REPAIRABLE_SPARES = "spares_needed", "Repairable – spares needed"
    BEYOND_REPAIR = "beyond_repair", "Beyond economic repair"
    # Unrepairable, and the customer gets a replacement fan from the store (15 Oct 2026).
    REPLACEMENT = "replacement", "Unrepairable – replacement"
    NO_FAULT = "no_fault", "No fault found"


class HoldReason(models.TextChoices):
    PAYMENT = "payment_pending", "Payment not received"
    SPARE = "spare_unavailable", "Spare not available – awaiting procurement"
    CUSTOMER = "customer_query", "Waiting for customer"
    OTHER = "other", "Other"


class ReceiptKind(models.TextChoices):
    """A spares receipt is a technician's spares list, or (16 Oct 2026) the one part a
    replacement request is for — approved with the replacement, issued by the store with it."""

    SPARES = "spares", "Spares request"
    REPLACEMENT = "replacement", "Replacement request"


class ReceiptStatus(models.TextChoices):
    DRAFT = "draft", "Draft (technician's list)"
    RAISED = "raised", "Requested – pending approval"
    APPROVED = "approved", "Approved"
    ISSUED = "issued", "Issued"
    CANCELLED = "cancelled", "Cancelled"


class EstimateResponse(models.TextChoices):
    PENDING = "pending", "Waiting for customer"
    APPROVED = "approved", "Approved"
    DECLINED = "declined", "Declined"


class PaymentMode(models.TextChoices):
    UPI = "upi", "UPI"
    CASH = "cash", "Cash"
    BANK = "bank", "Bank transfer"
    CARD = "card", "Card"
    CHEQUE = "cheque", "Cheque"
