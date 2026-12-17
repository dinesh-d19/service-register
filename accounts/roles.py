"""Roles. Each is a Django auth Group with a feature set (accounts.models.Role); a user may hold
several. The six built-in role names are below; admins can add more on Users › Roles. Permission
checks use `can(user, feature)` — never a role name (user_roles() is only for showing them)."""

from django.db.models import Q

COORDINATOR = "Service coordinator"
TECHNICIAN = "Repair technician"
STORE = "Store manager"
MANAGER = "Manager"
LOGISTICS = "Logistics"
ADMIN = "Admin"

ALL_ROLES = [COORDINATOR, TECHNICIAN, STORE, LOGISTICS, MANAGER, ADMIN]

ROLE_DESCRIPTIONS = {
    COORDINATOR: "Inward, spares approval, estimates & payments, review packed fans",
    TECHNICIAN: "Diagnosis, spares list, receive parts, complete repair",
    STORE: "Issue parts and replacements, pack repaired fans, shortages, returns, spares",
    LOGISTICS: "Dispatch: courier, docket / LR no.",
    MANAGER: "Read-only: all jobs, dashboard, reports",
    ADMIN: "Everything, plus users and master data",
}


def user_roles(user) -> set[str]:
    """Names of the user's roles (groups with a feature set)."""
    if not user or not user.is_authenticated:
        return set()
    if not hasattr(user, "_role_cache"):
        user._role_cache = set(user.groups.values_list("name", flat=True))
        if user.is_superuser:
            user._role_cache.add(ADMIN)
    return user._role_cache


def user_features(user) -> frozenset:
    """Every feature the user's roles grant (accounts/features.py). Admin = all of them."""
    from .features import ALL

    if not user or not user.is_authenticated:
        return frozenset()
    if not hasattr(user, "_feature_cache"):
        if ADMIN in user_roles(user):
            user._feature_cache = ALL
        else:
            granted = set()
            for _name, features in _role_features(user):
                granted.update(features or ())
            user._feature_cache = frozenset(granted & ALL)
    return user._feature_cache


def _role_features(user):
    """(role name, features) for each of the user's roles — one query, cached on the user."""
    if not hasattr(user, "_role_features_cache"):
        from .models import Role

        user._role_features_cache = list(
            Role.objects.filter(group__user=user).values_list("group__name", "features")
        )
    return user._role_features_cache


def can(user, *features) -> bool:
    """True if the user may use any of `features` — the one permission check in the app."""
    return bool(user_features(user).intersection(features))


def can_view_all_jobs(user) -> bool:
    """Job pages and lists are open to anyone who can see the desk, store, dispatches or
    analytics (the workshop sees its own queue)."""
    return can(user, "desk.view", "store.view", "dispatch.view", "reports.view")


def is_storekeeper(user) -> bool:
    """The store's own people (26 Oct 2026): store work, and no job management, approvals,
    reports or user admin. Their menu is just Spare issue and Packing, and the desk sends
    them back there."""
    return can(user, "store.view", "store.pack") and not can(
        user, "desk.manage_jobs", "desk.approve_spares", "reports.view", "masters.users"
    )


def coordinates_jobs(user) -> bool:
    """Owns a coordinator queue (service/queue.py, 16 Oct 2026): holds desk.manage_jobs through
    an operational role. The Admin role alone doesn't count (admins see every queue)."""
    if not user or not user.is_authenticated:
        return False
    return any(
        name != ADMIN and "desk.manage_jobs" in (features or ())
        for name, features in _role_features(user)
    )


def granting(feature, field="role__features"):
    """Q for rows whose role grants `feature`. ponytail: SQLite has no JSON-array contains, so
    this matches the quoted name in the stored JSON text; exact, as feature names hold no quotes."""
    return Q(**{f"{field}__icontains": f'"{feature}"'})
