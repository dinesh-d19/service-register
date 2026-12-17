"""Feature permissions. A role (built-in or made by an admin) is a set of these features; a
user can do something if any of their roles has the feature. Every permission check in the app
asks for a feature (`roles.can(user, "desk.inward")`), never for a role name.

The six built-in roles start with the features below — the same access they always had. An
admin can change them, and can make new roles, on Users › Roles (accounts/views.py). The Admin
role always has every feature and can't be edited.
"""

from . import roles

# (group, page, [(code, label), ...]) — the order of the checklist on the role form.
FEATURE_GROUPS = [
    (
        "Desk",
        "/desk",
        [
            ("desk.view", "View Desk"),
            ("desk.inward", "Create Inward Job"),
            ("desk.approve_spares", "Approve Spares"),
            ("desk.estimates", "Edit Estimates & record payments"),
            ("desk.manage_jobs", "Edit, hold, cancel & review packed jobs"),
        ],
    ),
    (
        "Ops Board",
        "/ops",
        [
            ("ops.view", "View Ops Board"),
            ("ops.update", "Update Stage Status (drag strips)"),
        ],
    ),
    (
        "Workshop",
        "/workshop",
        [
            ("workshop.view", "View Workshop Queue"),
            ("workshop.diagnose", "Perform Diagnosis"),
            ("workshop.request_spares", "Request Spares"),
            ("workshop.repair", "Complete Repairs"),
        ],
    ),
    (
        "Store",
        "/store",
        [
            ("store.view", "View Store Requests"),
            ("store.issue", "Issue Spares"),
            ("store.returns", "Return Spares"),
            ("store.pack", "Pack repaired fans (Check & Pack)"),
        ],
    ),
    (
        "Dispatches",
        "/dispatch",
        [
            ("dispatch.view", "View Dispatches"),
            ("dispatch.book", "Book Dispatch & Generate Labels"),
        ],
    ),
    (
        "Reports",
        "/dashboard",
        [
            ("reports.view", "View Analytics (Dashboard)"),
            ("reports.export", "Detailed Reports & Excel Export"),
        ],
    ),
    (
        "Setup & Masters",
        "/masters",
        [
            ("masters.models", "Manage Fan Models & Senders"),
            ("masters.spares", "Manage Spares"),
            ("masters.users", "Manage Users, Roles & Master Data"),
        ],
    ),
]

FEATURES = {code: label for _g, _p, items in FEATURE_GROUPS for code, label in items}
ALL = frozenset(FEATURES)

# What each built-in role can do out of the box (unchanged access, 14 Oct 2026).
BUILTIN = {
    roles.COORDINATOR: {
        "desk.view",
        "desk.inward",
        "desk.approve_spares",
        "desk.estimates",
        "desk.manage_jobs",
        "ops.view",
        "ops.update",
        "workshop.view",
        "dispatch.view",
        "reports.view",
        "masters.models",
    },
    roles.TECHNICIAN: {
        "ops.view",
        "ops.update",
        "workshop.view",
        "workshop.diagnose",
        "workshop.request_spares",
        "workshop.repair",
    },
    roles.STORE: {
        "desk.view",
        "ops.view",
        "ops.update",
        "store.view",
        "store.issue",
        "store.returns",
        "store.pack",
        "masters.spares",
    },
    roles.LOGISTICS: {"ops.view", "dispatch.view", "dispatch.book"},
    roles.MANAGER: {
        "desk.view",
        "ops.view",
        "workshop.view",
        "dispatch.view",
        "reports.view",
        "reports.export",
    },
    roles.ADMIN: set(ALL),
}
