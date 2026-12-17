from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.views.decorators.http import require_POST

from . import roles
from .features import FEATURE_GROUPS, FEATURES
from .forms import RoleForm, UserForm
from .models import Role, User
from .permissions import feature_required

# Where a person lands after signing in: the first of these their roles allow.
LANDING = [
    ("desk.inward", "service:desk"),
    ("workshop.diagnose", "service:workshop"),
    ("workshop.repair", "service:workshop"),
    ("store.view", "service:store_home"),  # Spare issue
    ("store.pack", "service:store_packing"),
    ("dispatch.book", "service:dispatch_new"),  # the Dispatch desk
    ("reports.view", "service:dashboard"),
    ("desk.view", "service:desk"),
    ("workshop.view", "service:workshop"),
    ("ops.view", "service:ops"),
    ("dispatch.view", "service:dispatch_list"),
]


class SignInView(LoginView):
    """Sign in, then go back to the page that asked for it — unless this person's roles don't
    open that page (20 Oct 2026): e.g. a technician signing in on a tab left on the desk by
    someone else used to land on "You don't have access". Then: their own home page."""

    redirect_authenticated_user = True

    def get_success_url(self):
        url = super().get_success_url()
        try:
            view = resolve(urlsplit(url).path).func
        except Resolver404:
            return url
        features = getattr(view, "required_features", None)
        if features and not roles.can(self.request.user, *features):
            return reverse("home")
        return url


@login_required
def home(request):
    """Send each person to the screen for their main work (by their roles' features)."""
    for feature, url in LANDING:
        if roles.can(request.user, feature):
            return redirect(url)
    messages.warning(request, "Your account has no role yet. Ask an administrator.")
    return render(request, "accounts/no_role.html")


@feature_required("masters.users")
def user_list(request):
    users = User.objects.prefetch_related("groups").order_by("-is_active", "first_name")
    role_list = Role.objects.select_related("group").annotate(members=Count("group__user"))
    return render(request, "accounts/user_list.html", {"users": users, "roles": role_list})


@feature_required("masters.users")
def user_edit(request, pk=None):
    user = get_object_or_404(User, pk=pk) if pk else None
    form = UserForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        if user == request.user and not form.cleaned_data["is_active"]:
            form.add_error("is_active", "You cannot deactivate your own account.")
        else:
            saved = form.save()
            messages.success(request, f"Saved {saved}.")
            return redirect("users:list")
    descriptions = {r.group_id: r for r in Role.objects.all()}
    return render(
        request,
        "accounts/user_form.html",
        {"form": form, "edited": user, "role_info": descriptions},
    )


# --- Roles & feature permissions -------------------------------------------------------------


@feature_required("masters.users")
def role_list(request):
    role_list = Role.objects.select_related("group").annotate(members=Count("group__user"))
    return render(
        request,
        "accounts/role_list.html",
        {"roles": role_list, "feature_count": len(FEATURES)},
    )


@feature_required("masters.users")
def role_edit(request, pk=None):
    """Make a role, or change one's features. Built-in roles keep their names; Admin always has
    every feature and can't be edited."""
    role = get_object_or_404(Role.objects.select_related("group"), pk=pk) if pk else None
    if role and role.group.name == roles.ADMIN:
        messages.info(request, "Admin always has every feature.")
        return redirect("users:roles")
    form = RoleForm(request.POST or None, role=role)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        messages.success(request, f"Saved role {saved.name}.")
        return redirect("users:roles")
    picked = set(form["features"].value() or [])
    groups = [
        (title, page, [(code, label, code in picked) for code, label in items])
        for title, page, items in FEATURE_GROUPS
    ]
    return render(
        request, "accounts/role_form.html", {"form": form, "role": role, "groups": groups}
    )


@feature_required("masters.users")
@require_POST
def role_delete(request, pk):
    """Remove a role made here, once nobody holds it. Built-in roles stay."""
    role = get_object_or_404(Role.objects.select_related("group"), pk=pk)
    if role.is_builtin:
        messages.error(request, "Built-in roles can't be deleted.")
    elif role.group.user_set.exists():
        messages.error(request, f"{role.name} is still given to someone — take it off them first.")
    else:
        name = role.name
        role.group.delete()  # the Role goes with its group
        messages.success(request, f"Deleted role {name}.")
    return redirect("users:roles")
