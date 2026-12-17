"""Which buttons to show on a job page, for this user, at this status.

This only decides what to *offer*. The services/workflow re-check every rule when the button
is used, so a stale page can never push a job somewhere it shouldn't go.
"""

from dataclasses import dataclass

from django.urls import reverse

from accounts.roles import can

from .constants import HoldReason, Status, Warranty


@dataclass
class Action:
    label: str
    url: str
    icon: str = "chevron-right"
    style: str = "btn-secondary"
    modal: bool = True  # open in the HTMX modal; False = normal link
    post: bool = False  # one-click POST button (no form)
    new_tab: bool = False  # plain link opened in a new tab (PDFs)


def job_actions(job, user):
    """Returns (primary, secondary) lists of Action."""
    s = job.current_status
    pk = job.pk
    primary, secondary = [], []

    def url(name):
        return reverse(f"service:{name}", args=[pk])

    # Each button needs its own feature (accounts/features.py), so custom roles get exactly
    # the steps they were given. Shared workshop: anyone who may diagnose / repair, may on
    # every job.
    def may(*features):
        return can(user, *features)

    manage = may("desk.manage_jobs")

    # 15 Oct 2026: the store checks and packs repaired / replacement fans ...
    if s in (Status.REPAIR_COMPLETED, Status.REPLACEMENT_ISSUED) and may("store.pack"):
        primary.append(
            Action("Packed", url("packed"), "archive-box", "btn-primary", modal=False, post=True)
        )
    # ... then the desk reviews the packed fan and sends it to logistics.
    if s == Status.PACKED and manage:
        primary.append(
            Action(
                "Send to dispatch",
                url("send_to_dispatch"),
                "truck",
                "btn-primary",
                modal=False,
                post=True,
            )
        )
    # Unrepairable, replacement chosen: the desk approves it (or returns the fan as it is) ...
    if s == Status.REPLACEMENT_PENDING:
        if may("desk.approve_spares"):
            # A chargeable fan: the approval window takes the payment first (23 Oct 2026).
            paid_for = job.needs_payment
            primary.append(
                Action(
                    "Approve replacement",
                    url("replacement_payment" if paid_for else "approve_replacement"),
                    "check-circle",
                    "btn-primary",
                    modal=paid_for,
                    post=not paid_for,
                )
            )
        if manage:
            secondary.append(
                Action("Return as it is instead", url("return_unrepaired"), "arrow-uturn-left")
            )
        if may("workshop.diagnose"):
            secondary.append(Action("Change diagnosis", url("diagnose"), "arrow-path"))
    # ... then the store hands out a replacement fan.
    if s == Status.REPLACEMENT_REQUESTED:
        if may("store.issue"):
            primary.append(
                Action(
                    "Issue replacement",
                    reverse("service:replacement_issue", args=[pk]),
                    "cube",
                    "btn-primary",
                )
            )
            secondary.append(
                Action(
                    "Replacement not in stock",
                    reverse("service:replacement_shortage", args=[pk]),
                    "pause-circle",
                )
            )
        if manage:
            secondary.append(
                Action("Return as it is instead", url("return_unrepaired"), "arrow-uturn-left")
            )

    # Dispatch details (courier, docket / LR no.) belong to the logistics team alone.
    if may("dispatch.book") and s in (Status.READY_FOR_DISPATCH, Status.RETURNED_UNREPAIRED):
        primary.append(
            Action(
                "Dispatch",
                reverse("service:dispatch_new") + f"?jobs={pk}",
                "truck",
                "btn-primary",
                modal=False,
            )
        )

    if may("desk.approve_spares") and s in (Status.SPARES_REQUESTED, Status.PAYMENT_RECEIVED):
        primary.append(
            Action("Approve spares request", url("receipt"), "check-circle", "btn-primary")
        )
    if may("desk.estimates"):
        if s == Status.SPARES_REQUESTED and job.warranty_status == Warranty.CHARGEABLE:
            # Optional: price it for the customer before taking payment.
            secondary.append(Action("Send estimate first", url("estimate"), "document-text"))
        if s == Status.AWAITING_ESTIMATE_APPROVAL:
            primary.append(
                Action("Customer response", url("estimate_response"), "phone", "btn-primary")
            )
        if s == Status.AWAITING_PAYMENT:
            primary.append(Action("Record payment", url("payment"), "banknotes", "btn-primary"))
    if manage:
        if s == Status.BEYOND_REPAIR:
            primary.append(
                Action(
                    "Return unrepaired", url("return_unrepaired"), "arrow-uturn-left", "btn-primary"
                )
            )

    if may("workshop.diagnose"):
        if s in (
            Status.RECEIVED,
            Status.PENDING_INSPECTION,
            Status.UNDER_DIAGNOSIS,
            Status.DIAGNOSED,
        ):
            primary.append(
                Action("Diagnose fault", url("diagnose"), "wrench-screwdriver", "btn-primary")
            )
        if s == Status.UNDER_REPAIR:
            secondary.append(Action("Re-diagnose", url("diagnose"), "arrow-path"))
        if s == Status.SPARES_REQUESTED:
            secondary.append(Action("Change diagnosis / spares", url("diagnose"), "arrow-path"))
    if may("workshop.repair"):
        if s == Status.RECEIPT_APPROVED:
            receipt = job.active_receipt
            issue = receipt.latest_issue if receipt else None
            if issue and not issue.acknowledged_at:
                primary.append(
                    Action(
                        "I received the parts",
                        reverse("service:acknowledge", args=[issue.pk]),
                        "check-circle",
                        "btn-primary",
                        modal=False,
                        post=True,
                    )
                )
        if s == Status.UNDER_REPAIR:
            primary.insert(
                0,
                Action(
                    "Complete repair", url("complete"), "check-circle", "btn-primary", modal=False
                ),
            )

    if may("store.view") and s == Status.RECEIPT_APPROVED:
        receipt = job.active_receipt
        if receipt:
            primary.append(
                Action(
                    "Open at store",
                    reverse("service:store_receipt", args=[receipt.pk]),
                    "archive-box",
                    "btn-primary" if not primary else "btn-secondary",
                    modal=False,
                )
            )

    if s == Status.ON_HOLD and (
        manage or (may("store.issue") and job.hold_reason == HoldReason.SPARE)
    ):
        primary.append(Action("Release hold", url("release"), "play-circle", "btn-primary"))

    if job.is_open and may("desk.estimates"):
        if job.is_chargeable and s != Status.AWAITING_PAYMENT:
            secondary.append(Action("Record payment", url("payment"), "banknotes"))
    if manage and job.is_open:
        secondary.append(Action("Edit details", url("edit"), "pencil-square"))
        if s != Status.ON_HOLD:
            secondary.append(Action("Put on hold", url("hold"), "pause-circle"))
        secondary.append(Action("Cancel job", url("cancel"), "x-circle", "btn-danger-soft"))
    elif may("store.issue") and job.is_open and s == Status.RECEIPT_APPROVED:
        secondary.append(Action("Put on hold", url("hold"), "pause-circle"))

    secondary.append(
        Action(
            "Print job sheet",
            reverse("service:job_sheet", args=[pk]),
            "printer",
            modal=False,
            new_tab=True,
        )
    )
    # The spares receipt stays downloadable for everyone who can see the job, at every stage
    # from the request onwards (before and after approval).
    receipt = job.active_receipt
    if receipt and receipt.receipt_no:
        secondary.append(
            Action(
                "Download spares receipt",
                reverse("service:job_receipt_pdf", args=[pk]),
                "arrow-down-tray",
                modal=False,
                new_tab=True,
            )
        )

    return primary, secondary
