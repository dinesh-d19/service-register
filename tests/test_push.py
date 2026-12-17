"""Browser push notifications (15 Oct 2026): devices subscribe from the bell; every in-app
notification is also pushed to the recipient's devices after the step is saved."""

import json
from unittest import mock

import pytest
from django.core.management import call_command

from core import push
from core.models import Notification, PushSubscription
from service import services

from .conftest import inward_data, job_row

SUB = {
    "endpoint": "https://fcm.googleapis.com/fcm/send/abc123",
    "keys": {"p256dh": "BPk3-public-key", "auth": "auth-secret"},
}


@pytest.fixture
def keys(settings):
    public, private = push.generate_keys()
    settings.VAPID_PUBLIC_KEY, settings.VAPID_PRIVATE_KEY = public, private
    settings.VAPID_SUBJECT = "https://fz-service.example.ts.net"
    return public


def test_vapid_keys_command(capsys):
    call_command("vapid_keys")
    out = capsys.readouterr().out
    public = out.split("VAPID_PUBLIC_KEY=")[1].split()[0]
    private = out.split("VAPID_PRIVATE_KEY=")[1].split()[0]
    assert len(public) == 87 and len(private) == 43  # 65-byte point, 32-byte key, base64url


def test_subscribe_and_unsubscribe(login, technician, coordinator):
    c = login(technician)
    post = lambda url, body: c.post(url, json.dumps(body), content_type="application/json")  # noqa: E731
    assert post("/notifications/push/subscribe/", SUB).json() == {"ok": True}
    sub = PushSubscription.objects.get()
    assert sub.user == technician and sub.p256dh == "BPk3-public-key"
    assert post("/notifications/push/subscribe/", {"endpoint": "x"}).status_code == 400
    assert (
        post("/notifications/push/subscribe/", {**SUB, "endpoint": "http://evil"}).status_code
        == 400
    )
    # The same device signing in as someone else moves to them (no duplicate).
    c = login(coordinator)
    c.post("/notifications/push/subscribe/", json.dumps(SUB), content_type="application/json")
    assert PushSubscription.objects.get().user == coordinator
    c.post(
        "/notifications/push/unsubscribe/",
        json.dumps({"endpoint": SUB["endpoint"]}),
        content_type="application/json",
    )
    assert not PushSubscription.objects.exists()


def test_service_worker_and_manifest_are_public(client):
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and sw["Content-Type"] == "application/javascript"
    assert "showNotification" in sw.content.decode() and "notificationclick" in sw.content.decode()
    m = client.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.json()["display"] == "standalone"


def test_notifications_are_pushed_to_the_recipients_devices(
    keys, coordinator, technician, store, product, django_capture_on_commit_callbacks
):
    PushSubscription.objects.create(user=technician, **SUB_ROW(SUB))
    PushSubscription.objects.create(user=store, **SUB_ROW(SUB, "https://push.example/store"))
    with (
        mock.patch("pywebpush.webpush") as webpush,
        django_capture_on_commit_callbacks(execute=True),
    ):
        services.create_inward(coordinator, inward_data(), [job_row(product)])
    # Only the technician's device (new inward goes to the workshop).
    assert webpush.call_count == 1
    kwargs = webpush.call_args.kwargs
    assert kwargs["subscription_info"]["endpoint"] == SUB["endpoint"]
    payload = json.loads(kwargs["data"])
    notice = Notification.objects.get(recipient=technician)
    assert payload["body"] == notice.message and payload["url"] == f"/notifications/{notice.id}/"
    assert kwargs["vapid_claims"] == {"sub": "https://fz-service.example.ts.net"}
    assert PushSubscription.objects.get(user=technician).last_sent_at is not None


def test_gone_devices_are_forgotten(
    keys, coordinator, technician, product, django_capture_on_commit_callbacks
):
    from pywebpush import WebPushException

    PushSubscription.objects.create(user=technician, **SUB_ROW(SUB))
    gone = WebPushException("gone", response=mock.Mock(status_code=410))
    with (
        mock.patch("pywebpush.webpush", side_effect=gone),
        django_capture_on_commit_callbacks(execute=True),
    ):
        services.create_inward(coordinator, inward_data(), [job_row(product)])
    assert not PushSubscription.objects.exists()


def test_no_keys_no_push(
    settings, coordinator, technician, product, django_capture_on_commit_callbacks
):
    settings.VAPID_PUBLIC_KEY = settings.VAPID_PRIVATE_KEY = ""
    PushSubscription.objects.create(user=technician, **SUB_ROW(SUB))
    with (
        mock.patch("pywebpush.webpush") as webpush,
        django_capture_on_commit_callbacks(execute=True),
    ):
        services.create_inward(coordinator, inward_data(), [job_row(product)])
    assert webpush.call_count == 0 and Notification.objects.filter(recipient=technician).exists()


def test_bell_offers_device_alerts_only_with_keys(settings, keys, login, technician):
    page = login(technician).get("/help/").content.decode()
    assert f"pushSwitch('{keys}'" in page and "Turn on" in page
    assert '<link rel="manifest" href="/manifest.webmanifest">' in page
    settings.VAPID_PRIVATE_KEY = ""
    assert "pushSwitch(" not in login(technician).get("/help/").content.decode()


def SUB_ROW(sub, endpoint=None):  # noqa: N802
    return {
        "endpoint": endpoint or sub["endpoint"],
        "p256dh": sub["keys"]["p256dh"],
        "auth": sub["keys"]["auth"],
    }


def test_urls_load_before_collectstatic(settings):
    """Production runs `migrate` (which loads the URLs) before collectstatic writes the static
    manifest; nothing may look up a static URL while the URLs load."""
    import importlib

    import config.urls

    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
    }
    from django.contrib.staticfiles.storage import staticfiles_storage

    staticfiles_storage._wrapped = None  # pick up the manifest storage (no manifest yet)
    try:
        importlib.reload(config.urls)  # raised "Missing staticfiles manifest entry" before
    finally:
        staticfiles_storage._wrapped = None
        importlib.reload(config.urls)


def test_send_a_test_to_this_device(keys, login, technician, coordinator):
    """20 Oct 2026: the bell's "Send a test" pushes a pop-up to the asking device at once and
    says whether the push service took it."""
    PushSubscription.objects.create(user=technician, **SUB_ROW(SUB))
    c = login(technician)
    page = c.get("/help/").content.decode()
    assert "Send a test</button>" in page and "'/notifications/push/test/'" in page
    body = json.dumps({"endpoint": SUB["endpoint"]})
    with mock.patch("pywebpush.webpush") as webpush:
        r = c.post("/notifications/push/test/", body, content_type="application/json").json()
    assert r == {"ok": True, "error": ""}
    payload = json.loads(webpush.call_args.kwargs["data"])
    assert payload["body"] == "Test alert — pop-ups are working on this device."
    assert PushSubscription.objects.get().last_sent_at is not None
    assert not Notification.objects.exists()  # nothing added to the bell
    # A refusal is reported back; another person's device can't be tested.
    from pywebpush import WebPushException

    refused = WebPushException("no", response=mock.Mock(status_code=403))
    with mock.patch("pywebpush.webpush", side_effect=refused):
        r = c.post("/notifications/push/test/", body, content_type="application/json").json()
    assert r == {"ok": False, "error": "The push service refused it (403)."}
    other = login(coordinator).post(
        "/notifications/push/test/", body, content_type="application/json"
    )
    assert other.json()["ok"] is False
