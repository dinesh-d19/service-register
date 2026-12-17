"""Feature permissions, page by page. For every feature, a custom role granting only that
feature opens exactly the pages that need it and gets a clean 403 everywhere else; signed-out
visitors are sent to the login page; the Admin role opens everything."""

import pytest
from django.contrib.auth.models import Group
from django.test import Client

from accounts import roles
from accounts.features import FEATURES
from accounts.models import Role, User

# page: the features that open it (any one of them)
PAGES = {
    "/desk/": {"desk.view"},
    "/inward/new/": {"desk.inward"},
    "/ops/": {"ops.view"},
    "/workshop/": {"workshop.view"},
    "/store/spares/": {"store.view"},
    "/store/packing/": {"store.pack"},
    "/dispatch/": {"dispatch.view"},
    "/dispatch/new/": {"dispatch.book"},
    "/dashboard/": {"reports.view"},
    "/reports/export/": {"reports.export"},
    "/reports/pending/": {"reports.export"},
    "/reports/technicians/": {"reports.export"},
    "/users/": {"masters.users"},
    "/users/new/": {"masters.users"},
    "/users/roles/": {"masters.users"},
    "/users/roles/new/": {"masters.users"},
    "/masters/": {"masters.users"},
    "/masters/job-numbering/": {"masters.users"},
    "/masters/couriers/": {"masters.users"},
    "/masters/products/": {"masters.models"},
    "/masters/senders/": {"masters.models"},
    "/masters/spares/": {"masters.spares"},
}
OPEN_TO_ALL = ["/help/", "/account/password/", "/notifications/"]


def _user_with(*features):
    group = Group.objects.create(name="Only " + "+".join(features))
    Role.objects.create(group=group, features=list(features))
    user = User.objects.create_user(username=group.name.replace(" ", "_")[:30], password="pw")
    user.groups.add(group)
    client = Client()
    client.force_login(user)
    return client


@pytest.mark.django_db
@pytest.mark.parametrize("feature", sorted(FEATURES))
def test_a_one_feature_role_opens_exactly_its_pages(feature):
    client = _user_with(feature)
    wrong = []
    for url, needs in PAGES.items():
        expected = 200 if feature in needs else 403
        status = client.get(url).status_code
        if status != expected:
            wrong.append((url, expected, status))
    for url in OPEN_TO_ALL:
        if client.get(url).status_code != 200:
            wrong.append((url, 200, "not 200"))
    assert not wrong, f"{feature}: (page, expected, got) {wrong}"


@pytest.mark.django_db
def test_forbidden_pages_show_the_not_allowed_page():
    response = _user_with("ops.view").get("/store/spares/")
    assert response.status_code == 403
    assert "have access to this page" in response.content.decode()


@pytest.mark.django_db
def test_signed_out_visitors_go_to_login(client):
    for url in [*PAGES, *OPEN_TO_ALL, "/", "/jobs/1/", "/receipts/1.pdf"]:
        response = client.get(url)
        assert response.status_code == 302, url
        assert response["Location"].startswith("/login/"), url


@pytest.mark.django_db
def test_admin_role_opens_every_page(admin_user):
    client = Client()
    client.force_login(admin_user)
    assert roles.can(admin_user, *FEATURES)
    for url in [*PAGES, *OPEN_TO_ALL]:
        assert client.get(url).status_code == 200, url


@pytest.mark.django_db
def test_no_role_opens_nothing_but_help():
    user = User.objects.create_user(username="nobody", password="pw")
    client = Client()
    client.force_login(user)
    for url in PAGES:
        assert client.get(url).status_code == 403, url
    assert client.get("/help/").status_code == 200


# --- signing in ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_passwords_are_stored_hashed_and_wrong_ones_refused(client, monkeypatch):
    from django.conf import global_settings
    from django.contrib.auth.hashers import identify_hasher

    monkeypatch.setenv("SQLITE_PATH", "/unused.sqlite3")  # prod requires it
    from config.settings import base, prod

    # The real settings keep Django's default, PBKDF2 (only tests swap in a fast hasher).
    assert not hasattr(base, "PASSWORD_HASHERS") and not hasattr(prod, "PASSWORD_HASHERS")
    assert global_settings.PASSWORD_HASHERS[0].endswith("PBKDF2PasswordHasher")
    user = User.objects.create_user(username="ravi2", password="Correct-horse-9")
    assert identify_hasher(user.password) and "Correct-horse-9" not in user.password
    r = client.post("/login/", {"username": "ravi2", "password": "wrong"})
    assert r.status_code == 200 and "_auth_user_id" not in client.session
    client.post("/login/", {"username": "ravi2", "password": "Correct-horse-9"})
    assert client.session["_auth_user_id"] == str(user.pk)


@pytest.mark.django_db
def test_deactivated_users_cannot_sign_in_and_lose_their_session(client):
    user = User.objects.create_user(username="leaver", password="Correct-horse-9")
    client.post("/login/", {"username": "leaver", "password": "Correct-horse-9"})
    assert client.get("/help/").status_code == 200
    user.is_active = False
    user.save()
    assert client.get("/help/").status_code == 302  # signed out on the next request
    r = client.post("/login/", {"username": "leaver", "password": "Correct-horse-9"})
    assert r.status_code == 200  # the form again, not a redirect into the app
    assert client.get("/help/").status_code == 302


@pytest.mark.django_db
def test_five_wrong_passwords_lock_the_username(client, settings):
    settings.AXES_ENABLED = True  # off for the rest of the suite
    User.objects.create_user(username="target", password="Correct-horse-9")
    for _ in range(5):
        client.post("/login/", {"username": "target", "password": "guess"})
    r = client.post("/login/", {"username": "target", "password": "Correct-horse-9"})
    assert r.status_code == 429 and "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_signing_in_skips_a_page_the_role_cant_open(client):
    """20 Oct 2026: a tab left on the desk by someone else, then a technician signs in: they go
    to their own home page, not "You don't have access". Pages they can open are kept."""
    user = User.objects.create_user(username="tech9", password="Correct-horse-9")
    user.groups.add(Group.objects.get(name=roles.TECHNICIAN))
    r = client.post("/login/?next=/desk/", {"username": "tech9", "password": "Correct-horse-9"})
    assert r["Location"] == "/"
    assert client.get("/")["Location"] == "/workshop/"
    client.logout()
    r = client.post(
        "/login/?next=/workshop/?stage=parts", {"username": "tech9", "password": "Correct-horse-9"}
    )
    assert r["Location"] == "/workshop/?stage=parts"
