from django import forms
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password

from core.forms import CHECK, INPUT, StyledModelForm

from . import roles
from .features import FEATURES
from .models import Role, User


class RoleChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, group):
        return group.name


def _role_groups():
    """Every role — built-in first, then the ones admins made (groups with a feature set)."""
    return Group.objects.filter(role__isnull=False).order_by("-role__is_builtin", "name")


class UserForm(StyledModelForm):
    roles = RoleChoiceField(
        queryset=Group.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        help_text="A person can hold more than one role; they get every feature of each.",
    )
    password = forms.CharField(
        widget=forms.PasswordInput(render_value=False),
        required=False,
        help_text="Required for a new user. Leave blank to keep the current password.",
    )

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "mobile", "is_active"]
        help_texts = {
            "username": "Used to sign in. Lowercase, no spaces.",
            "is_active": "Untick to block sign-in. Users are never deleted.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["first_name"].required = True
        self.fields["roles"].queryset = _role_groups()
        self.fields["roles"].widget.attrs["class"] = CHECK
        if self.instance.pk:
            self.fields["roles"].initial = self.instance.groups.filter(role__isnull=False)
        else:
            self.fields["password"].required = True

    def clean_password(self):
        password = self.cleaned_data.get("password")
        if password:
            validate_password(password, self.instance)
        return password

    def save(self, commit=True):
        user = super().save(commit=False)
        if self.cleaned_data.get("password"):
            user.set_password(self.cleaned_data["password"])
        user.is_staff = any(g.name == roles.ADMIN for g in self.cleaned_data["roles"])
        user.save()
        keep = user.groups.filter(role__isnull=True)  # groups that aren't roles stay
        user.groups.set(list(keep) + list(self.cleaned_data["roles"]))
        return user


class RoleForm(forms.Form):
    """A role: its name, a line on what it is for, and the features it grants."""

    name = forms.CharField(max_length=80, label="Role name")
    description = forms.CharField(
        max_length=200,
        required=False,
        label="What this role is for",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Senior bench technician"}),
    )
    features = forms.MultipleChoiceField(
        choices=list(FEATURES.items()), widget=forms.CheckboxSelectMultiple, required=False
    )

    def __init__(self, *args, role=None, **kwargs):
        self.role = role
        initial = kwargs.setdefault("initial", {})
        if role:
            initial.update(
                name=role.name, description=role.description, features=list(role.features)
            )
        super().__init__(*args, **kwargs)
        self.fields["name"].widget.attrs.update(
            {"class": INPUT, "placeholder": "e.g. Lead Technician, Store Assistant"}
        )
        self.fields["description"].widget.attrs["class"] = INPUT
        if role and role.is_builtin:  # built-in names are used in code and in the demo data
            self.fields["name"].disabled = True

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        clash = Group.objects.filter(name__iexact=name)
        if self.role:
            clash = clash.exclude(pk=self.role.group_id)
        if clash.exists():
            raise forms.ValidationError("There is already a role with this name.")
        return name

    def clean_features(self):
        features = self.cleaned_data["features"]
        if not features:
            raise forms.ValidationError("Tick at least one feature.")
        return sorted(features)

    def save(self):
        data = self.cleaned_data
        if self.role:
            role = self.role
            if not role.is_builtin and role.group.name != data["name"]:
                role.group.name = data["name"]
                role.group.save()
        else:
            role = Role(group=Group.objects.create(name=data["name"]))
        role.description = data["description"]
        role.features = data["features"]
        role.save()
        return role
