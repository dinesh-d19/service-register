"""View-layer permission checks. The workflow module repeats the checks at the model layer."""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .roles import can


def feature_required(*features):
    """Allow the view only for users whose roles grant one of `features` (Admin: all)."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(request, *args, **kwargs):
            if not can(request.user, *features):
                raise PermissionDenied("Your role does not allow this page.")
            return view(request, *args, **kwargs)

        wrapped.required_features = features  # read by the sign-in page (accounts.views)
        return wrapped

    return decorator
