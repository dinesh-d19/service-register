"""Browser push notifications (Web Push with VAPID, 15 Oct 2026): the phone / computer shows the
notice even when the app isn't open. core/notify.py calls send_later() for every notification
it saves; each of the person's devices (PushSubscription) gets it through its browser's push
service. Needs VAPID keys in settings (`python manage.py vapid_keys`); without them it does
nothing and the in-app bell carries on as before.
"""

import json
import logging
import threading

from django.conf import settings
from django.db import close_old_connections, transaction
from django.templatetags.static import static
from django.utils import timezone

from .models import Notification, PushSubscription

log = logging.getLogger(__name__)


def enabled():
    return bool(settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY)


def generate_keys():
    """(public, private): base64url strings for VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY."""
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    raw_private = key.private_numbers().private_value.to_bytes(32, "big")
    raw_public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )

    def b64(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    return b64(raw_public), b64(raw_private)


def send_later(notification_ids):
    """After the current transaction commits (a step that fails sends nothing), push these
    notifications — on a background thread, so the person who clicked doesn't wait."""
    if not enabled() or not notification_ids:
        return
    ids = list(notification_ids)

    def run():
        if settings.PUSH_IN_BACKGROUND:
            threading.Thread(target=_send_in_thread, args=(ids,), daemon=True).start()
        else:
            send(ids)

    transaction.on_commit(run)


def _send_in_thread(ids):
    try:
        send(ids)
    except Exception:  # never let a push problem surface anywhere
        log.exception("push failed")
    finally:
        close_old_connections()


def send(notification_ids):
    notices = Notification.objects.filter(id__in=notification_ids)
    by_user = {n.recipient_id: n for n in notices}
    subscriptions = PushSubscription.objects.filter(user_id__in=by_user)
    for sub in subscriptions:
        notice = by_user[sub.user_id]
        deliver(
            sub,
            {
                "title": "Acme Service",
                "body": notice.message,
                "url": f"/notifications/{notice.id}/",  # opens the job and marks it read
                "icon": static("img/favicon-192.png"),
                "tag": f"fz-{notice.id}",
            },
        )


def send_test(sub):
    """ "Send a test" in the bell (20 Oct 2026): a pop-up to this one device, right away, so a
    person can check their phone. Returns "" when the push service took it, else why not."""
    return deliver(
        sub,
        {
            "title": "Acme Service",
            "body": "Test alert — pop-ups are working on this device.",
            "url": "/",
            "icon": static("img/favicon-192.png"),
            "tag": "fz-test",
        },
    )


def deliver(sub, payload):
    """Push one payload to one device. "" when the push service accepted it, else the reason
    (logged). A device the push service no longer knows (404 / 410) is forgotten."""
    from pywebpush import WebPushException, webpush

    try:
        webpush(
            subscription_info={
                "endpoint": sub.endpoint,
                "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
            },
            data=json.dumps(payload),
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={"sub": settings.VAPID_SUBJECT},
            ttl=24 * 3600,
            timeout=10,
        )
    except WebPushException as exc:
        status = getattr(exc.response, "status_code", None)
        if status in (404, 410):  # unsubscribed / expired: forget this device
            sub.delete()
            return "This device's alert subscription has expired — turn alerts on again."
        log.warning("push to %s failed: %s", sub.pk, exc)
        return f"The push service refused it ({status or 'no answer'})."
    except Exception as exc:  # network trouble etc.
        log.warning("push to %s failed: %s", sub.pk, exc)
        return "The push service couldn't be reached."
    PushSubscription.objects.filter(pk=sub.pk).update(last_sent_at=timezone.now())
    return ""
