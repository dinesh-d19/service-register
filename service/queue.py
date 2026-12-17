"""Coordinator queues (16 Oct 2026).

Each job belongs to the coordinator who entered its inward (JobUnit.assigned_coordinator;
NULL = shared). A coordinator — anyone holding desk.manage_jobs through an operational role,
see accounts.roles.coordinates_jobs — picks one of two views with the switch in the top bar:

- My Queue (the default): every job page and list shows only their own jobs and shared ones.
  A teammate's jobs are hidden everywhere: desk, ops board, workshop, store, dispatch.
- All: every job, so they can cover for an absent teammate. The teammate's jobs are tagged
  ON LEAVE COVERAGE and can be moved over with "Take Over Job" (services.take_over_job).

Everyone else (technicians, store, logistics, managers, admins) has no queue of their own and
always sees every job. The choice is kept in the session (a new sign-in starts on My Queue).
The channel filter tabs were removed the same day: the channel shows as a badge instead.
"""

from django.db.models import Q

from accounts.roles import coordinates_jobs

ALL_KEY = "queue_all"


class Queue:
    def __init__(self, request):
        self.user = request.user
        self.owner = coordinates_jobs(self.user)
        self.all = self.owner and bool(request.session.get(ALL_KEY))

    @property
    def locked(self):
        """My Queue: a teammate's jobs are out of sight."""
        return self.owner and not self.all

    def lock(self, queryset, path=""):
        """Only what this user may see: on My Queue, their own and shared jobs. `path` reaches
        the job from another model, e.g. "job_unit__"."""
        if not self.locked:
            return queryset
        field = f"{path}assigned_coordinator"
        return queryset.filter(Q(**{field: self.user}) | Q(**{f"{field}__isnull": True}))

    def covering(self, job):
        """The absent teammate whose job this is, when this user is on All."""
        owner_id = job.assigned_coordinator_id
        if self.all and owner_id and owner_id != self.user.pk:
            return job.assigned_coordinator
        return None


def queue_for(request):
    """The request's Queue, made once (views and the layout share it)."""
    if not hasattr(request, "_queue"):
        request._queue = Queue(request)
    return request._queue
