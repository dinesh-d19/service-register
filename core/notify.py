"""In-app notifications (the bell, 15 Oct 2026): a short message to the people whose role does
the next step of a job.

Who gets one is decided by a feature (accounts/features.py), held through an *operational*
role: the Admin role alone doesn't count — admins hold every feature, and their feed would
fill with everyone's work. An admin who is also, say, in the Technician role does get the
technicians' notices. The person who caused the event is left out.
"""

from django.contrib.auth.models import Group

from accounts import roles
from accounts.models import User

from . import push
from .models import Notification


def recipients(feature, actor=None):
    groups = Group.objects.exclude(name=roles.ADMIN).filter(roles.granting(feature))
    users = User.objects.filter(is_active=True, groups__in=groups).distinct()
    if actor is not None:
        users = users.exclude(pk=actor.pk)
    return users


def notify(feature, message, url="", actor=None, only=None):
    """Send `message` to everyone who holds `feature` (see above). Saved in the caller's
    transaction, so a step that fails sends nothing.

    only: the one person it is for — e.g. the job's coordinator (16 Oct 2026). If they can't
    get it (left, lost the role, or caused it themselves) it goes to everyone as usual,
    unless they caused it."""
    users = recipients(feature, actor)
    if only is not None:
        if actor is not None and only.pk == actor.pk:
            return
        theirs = users.filter(pk=only.pk)
        if theirs.exists():
            users = theirs
    created = Notification.objects.bulk_create(
        [Notification(recipient=user, message=message[:255], url=url) for user in users]
    )
    # And as a browser notification on each of their devices that turned it on.
    push.send_later([n.id for n in created])


def person(user):
    return (user.get_full_name() or user.username) if user else "—"
