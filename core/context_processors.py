from django.conf import settings
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.utils.functional import SimpleLazyObject

from accounts.roles import can, is_storekeeper


def navigation(request):
    """Sidebar items (with work badges), account links and the bell's 'needs attention' list.

    The counts come from one aggregate query, run lazily — only on full pages that render the
    layout, never for HTMX fragments.
    """
    user = request.user
    if not user.is_authenticated:
        return {}
    from service.queue import queue_for

    queue = queue_for(request)
    counts = SimpleLazyObject(lambda: _work_counts(user, queue))

    def may(*features):
        return can(user, *features)

    # The store's own people (26 Oct 2026): just Spare issue and Packing in their menu — no
    # Desk, Ops board or Spare parts (the pages still open from links, e.g. a card's job).
    storekeeper = is_storekeeper(user)
    # (label, url, icon, badge key, badge tooltip) — each item shows for the feature behind it.
    items = []
    if may("reports.view"):
        items.append(("Dashboard", "/dashboard/", "squares-2x2", None, ""))
    if may("desk.view") and not storekeeper:
        # The desk is also the all-jobs list, so managers and the store see it too.
        items.append(("Desk", "/desk/", "inbox-arrow-down", "desk_todo", "Waiting for the desk"))
    # Workshop-only roles (technicians) can open /ops/ too, but their menu stays the Workshop.
    if (
        may("ops.view")
        and may("desk.view", "store.view", "dispatch.view", "reports.view")
        and not storekeeper
    ):
        items.append(("Ops board", "/ops/", "queue-list", None, ""))
    if may("workshop.view"):
        badge = (
            ("t_todo", "Jobs waiting for you")
            if may("workshop.diagnose", "workshop.repair")
            else (None, "")
        )
        items.append(("Workshop", "/workshop/", "wrench-screwdriver", *badge))
    # The store has two pages (15 Oct 2026): Spare issue and Packing.
    if may("store.view"):
        items.append(("Spare issue", "/store/spares/", "archive-box", "s_issue", "Spares to issue"))
    if may("store.pack"):
        items.append(("Packing", "/store/packing/", "package-check", "s_pack", "Fans to pack"))
    if may("dispatch.book"):
        items.append(
            ("Dispatch desk", "/dispatch/new/", "truck", "ready_to_dispatch", "Packed & ready")
        )
    if may("dispatch.view"):
        # The list of dispatches (read-only unless the role can book dispatches).
        items.append(("Dispatches", "/dispatch/", "queue-list", None, ""))

    def nav_items():
        return [
            {
                "label": label,
                "url": url,
                "icon": icon,
                "badge": counts.get(key, 0) if key else 0,
                "badge_title": title,
            }
            for label, url, icon, key, title in items
        ]

    setup_links = []
    if may("masters.models"):
        setup_links.append(("Fan models", "/masters/products/", "tag"))
    if may("masters.spares") and not storekeeper:
        setup_links.append(("Spare parts", "/masters/spares/", "cube"))
    if may("masters.users"):
        setup_links += [("Master data", "/masters/", "cog-6-tooth"), ("Users", "/users/", "users")]

    return {
        "nav_items": SimpleLazyObject(nav_items),
        "setup_links": setup_links,
        "can_inward": may("desk.inward"),
        "attention": SimpleLazyObject(lambda: _attention(user, counts)),
        "notices": SimpleLazyObject(lambda: _notices(user)),
        # Browser push (core/push.py): the bell's "Turn on notifications on this device".
        "push_key": settings.VAPID_PUBLIC_KEY if settings.VAPID_PRIVATE_KEY else "",
        "public_url": settings.FZ_PUBLIC_URL,
        # Coordinator queues (service/queue.py): the top bar's My Queue Only / Cover switch.
        "queue": queue,
    }


def _notices(user):
    """The bell: unread count and the latest notifications (core/notify.py)."""
    from .models import Notification

    # One query: the latest eight, each carrying this person's unread total.
    unread = (
        Notification.objects.filter(recipient=user, read_at__isnull=True)
        .values("recipient")
        .annotate(n=Count("id"))
        .values("n")
    )
    latest = list(
        Notification.objects.filter(recipient=user).annotate(unread_total=Subquery(unread))[:8]
    )
    return {
        "unread": (latest[0].unread_total or 0) if latest else 0,
        "items": latest,
        "last_id": max((n.id for n in latest), default=0),
    }


def _work_counts(user, queue):
    """Counts of work waiting on this user's roles, in one query — within what their queue
    shows (a coordinator in My Queue Only doesn't count a teammate's jobs)."""
    from service.constants import HoldReason, Status
    from service.models import JobUnit, SpareIssue
    from service.stages import STAGES

    q = {}
    if can(user, "desk.approve_spares"):
        q["spares_pending"] = Count("pk", filter=STAGES["spares_pending"][1])
        q["replacement_pending"] = Count("pk", filter=STAGES["replacement_pending"][1])
    if can(user, "desk.estimates"):
        q["awaiting_payment"] = Count("pk", filter=STAGES["awaiting_payment"][1])
    if can(user, "desk.manage_jobs"):
        # desk_review: fans the store has packed, waiting for the desk to send them on.
        q["desk_review"] = Count("pk", filter=STAGES["desk_review"][1])
    if can(user, "dispatch.book"):
        q["ready_to_dispatch"] = Count("pk", filter=STAGES["ready_to_dispatch"][1])
    if can(user, "workshop.diagnose", "workshop.repair"):
        # Shared workshop: everyone who works it sees the whole pool.
        diag = Q(
            current_status__in=[
                Status.RECEIVED,
                Status.PENDING_INSPECTION,
                Status.UNDER_DIAGNOSIS,
            ]
        )
        parts = Q(current_status=Status.RECEIPT_APPROVED)
        repair = Q(current_status=Status.UNDER_REPAIR)
        q["t_diag"] = Count("pk", filter=diag)
        q["t_parts"] = Count("pk", filter=parts)
        q["t_repair"] = Count("pk", filter=repair)
        q["t_todo"] = Count("pk", filter=diag | parts | repair)
    if can(user, "store.issue"):
        q["s_hold"] = Count(
            "pk", filter=Q(current_status=Status.ON_HOLD, hold_reason=HoldReason.SPARE)
        )
    if can(user, "store.pack"):
        q["s_pack"] = Count("pk", filter=STAGES["to_pack"][1])
    jobs = queue.lock(JobUnit.objects.all())
    counts = jobs.aggregate(**q) if q else {}
    if can(user, "store.issue"):
        # Matches the store's "To issue" tab: replacements to hand out, and approved parts not
        # yet handed out (those already issued wait under Issued for the technician).
        handed_out = SpareIssue.objects.filter(
            receipt__job_unit=OuterRef("pk"), acknowledged_at__isnull=True
        )
        counts["s_issue"] = (
            jobs.filter(current_status__in=[Status.RECEIPT_APPROVED, Status.REPLACEMENT_REQUESTED])
            .exclude(Exists(handed_out))
            .count()
        )
    # The Desk menu badge: spares to approve + packed fans to review (whichever this role does).
    counts["desk_todo"] = (
        counts.get("spares_pending", 0)
        + counts.get("replacement_pending", 0)
        + counts.get("desk_review", 0)
    )
    return counts


ATTENTION = [
    ("Spares pending approval", "spares_pending", "/desk/?stage=spares_pending"),
    ("Replacements to approve", "replacement_pending", "/desk/?stage=replacement_pending"),
    ("Waiting for payment", "awaiting_payment", "/desk/?stage=awaiting_payment"),
    ("Packed — review & send to dispatch", "desk_review", "/desk/?stage=desk_review"),
    ("Packed & ready to dispatch", "ready_to_dispatch", "/dispatch/new/"),
    ("To diagnose", "t_diag", "/workshop/#diagnose"),
    ("Parts to collect", "t_parts", "/workshop/#parts"),
    ("In repair", "t_repair", "/workshop/#repair"),
    ("Spares / replacements to issue", "s_issue", "/store/spares/"),
    ("Stock holds", "s_hold", "/store/spares/?tab=hold"),
    ("Fans to pack", "s_pack", "/store/packing/"),
]


def _attention(user, counts):
    rows = [(label, counts[key], url) for label, key, url in ATTENTION if counts.get(key)]
    return {"items": rows, "total": sum(n for _l, n, _u in rows)}
