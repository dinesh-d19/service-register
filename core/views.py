import json

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import push
from .models import Notification, PushSubscription


@login_not_required
def health(request):
    """Used by the Docker healthcheck: confirms the app is up and can reach the database."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return JsonResponse({"status": "ok"})


# (who, step, how) — the fan's journey, kept short and plain (updated 15 Oct 2026).
HELP_STEPS = [
    ("Desk", "Receive the fan", "New Inward Job → enter the customer mobile and fan details."),
    (
        "Technician",
        "Check the fan",
        "Workshop → Diagnose fault. Pick any parts needed; if none, tap Repair done.",
    ),
    ("Desk", "Approve the spares", "Approve the request (take payment first if chargeable)."),
    ("Store", "Give the parts", "Spare issue → Issue parts. Not in stock? Tap Out of stock."),
    ("Technician", "Repair", "Collect the parts, fix the fan, then tap Repair done."),
    ("Store", "Pack", "Packing → check the fan, pack it with its accessories, tap Packed."),
    ("Desk", "Review", "Check the packed fan, then tap Send to dispatch."),
    ("Logistics", "Dispatch", "Dispatch desk → book the courier. The job closes by itself."),
]
# Can't be repaired: the technician picks one of these in the Diagnose window.
HELP_UNREPAIRABLE = [
    ("Return as it is", "The desk tells the customer and sends the fan back unrepaired."),
    (
        "Replacement",
        "The desk approves it, the store issues a replacement fan and packs it, the desk "
        "reviews, logistics dispatches.",
    ),
]


def help_page(request):
    """Short how-to (linked from the sidebar 'Need help?' widget)."""
    return render(request, "help.html", {"steps": HELP_STEPS, "unrepairable": HELP_UNREPAIRABLE})


# --- Notifications (the bell) ---------------------------------------------------------------


def _notice_json(n):
    return {"id": n.id, "message": n.message, "url": f"/notifications/{n.id}/", "unread": True}


def notifications_poll(request):
    """JSON for the bell, polled every ~20 s while the page is open: the unread count and any
    notifications newer than `after` (shown as toasts and added to the list)."""
    mine = Notification.objects.filter(recipient=request.user)
    try:
        after = int(request.GET.get("after", 0))
    except ValueError:
        after = 0
    new = list(mine.filter(id__gt=after, read_at__isnull=True).order_by("id")[:10])
    return JsonResponse(
        {
            "unread": mine.filter(read_at__isnull=True).count(),
            "new": [_notice_json(n) for n in new],
        }
    )


def notification_open(request, pk):
    """Open one notification: mark it read and go where it points."""
    notice = get_object_or_404(Notification, pk=pk, recipient=request.user)
    if notice.read_at is None:
        notice.read_at = timezone.now()
        notice.save(update_fields=["read_at"])
    url = notice.url if url_has_allowed_host_and_scheme(notice.url, {request.get_host()}) else ""
    return redirect(url or "/")


@require_POST
def notifications_read_all(request):
    Notification.objects.filter(recipient=request.user, read_at__isnull=True).update(
        read_at=timezone.now()
    )
    back = request.POST.get("next", "")
    return redirect(back if url_has_allowed_host_and_scheme(back, {request.get_host()}) else "/")


# --- Browser push (device notifications) ----------------------------------------------------


@require_POST
def push_subscribe(request):
    """Save this browser's push subscription for the signed-in person (JSON from
    PushSubscription.toJSON() in the browser). The same device signing in as someone else
    moves to that person."""
    try:
        data = json.loads(request.body)
        endpoint, keys = data["endpoint"], data["keys"]
        p256dh, auth = keys["p256dh"], keys["auth"]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False, "error": "Not a push subscription."}, status=400)
    if not str(endpoint).startswith("https://"):
        return JsonResponse({"ok": False, "error": "Not a push subscription."}, status=400)
    PushSubscription.objects.update_or_create(
        endpoint=endpoint,
        defaults={
            "user": request.user,
            "p256dh": p256dh,
            "auth": auth,
            "user_agent": request.headers.get("User-Agent", "")[:200],
        },
    )
    return JsonResponse({"ok": True})


@require_POST
def push_test(request):
    """The bell's "Send a test": a pop-up to the device that asked (its endpoint, JSON)."""
    try:
        endpoint = json.loads(request.body)["endpoint"]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False, "error": "Not a push subscription."}, status=400)
    sub = PushSubscription.objects.filter(endpoint=endpoint, user=request.user).first()
    if sub is None or not push.enabled():
        return JsonResponse({"ok": False, "error": "Alerts aren't on for this device."})
    error = push.send_test(sub)
    return JsonResponse({"ok": not error, "error": error})


@require_POST
def push_unsubscribe(request):
    try:
        endpoint = json.loads(request.body)["endpoint"]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"ok": False}, status=400)
    PushSubscription.objects.filter(endpoint=endpoint, user=request.user).delete()
    return JsonResponse({"ok": True})


@login_not_required
def service_worker(request):
    """The push service worker, served from the site root so its scope is the whole site."""
    body = (settings.BASE_DIR / "static" / "js" / "sw.js").read_text()
    response = HttpResponse(body, content_type="application/javascript")
    response["Cache-Control"] = "no-cache"
    return response


@login_not_required
def web_manifest(request):
    """Lets phones add the app to the home screen (needed for push on iPhone)."""
    return JsonResponse(
        {
            "name": "Acme Service",
            "short_name": "Acme",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#f5f4ef",
            "theme_color": "#f5f4ef",
            "icons": [
                {"src": static("img/favicon-192.png"), "sizes": "192x192", "type": "image/png"},
                {"src": static("img/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            ],
        },
        content_type="application/manifest+json",
    )


@login_not_required
def favicon(request):
    """/favicon.ico -> the technician icon. The static URL is looked up per request, never at
    import: in production the URLs load (for `migrate`) before collectstatic has written the
    manifest, and an import-time lookup crashed the app on start (15 Oct 2026)."""
    return redirect(static("img/favicon.ico"), permanent=True)
