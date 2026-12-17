from django import forms

from core.forms import CHECK, INPUT, StyledModelForm

from .models import Courier, Product, Sender, Spare, spare_name_key


class ProductForm(StyledModelForm):
    class Meta:
        model = Product
        fields = ["name", "category", "sweep_size", "is_active"]


class CourierForm(StyledModelForm):
    class Meta:
        model = Courier
        fields = ["name", "is_active"]


class SenderForm(StyledModelForm):
    class Meta:
        model = Sender
        fields = ["name", "sender_type", "mobile", "city", "address", "is_active"]


class SpareForm(StyledModelForm):
    """Add or check a spare part. Saving it here marks an auto-learned part as reviewed."""

    class Meta:
        model = Spare
        fields = [
            "spare_name",
            "category",
            "rack_location",
            "standard_rate",
            "uom",
            "compatible_models",
            "is_active",
        ]
        widgets = {"compatible_models": forms.CheckboxSelectMultiple(attrs={"class": CHECK})}
        labels = {
            "spare_name": "Name",
            "standard_rate": "Standard rate (₹)",
            "rack_location": "Rack",
            "is_active": "Active (untick to archive — hidden from pickers, history kept)",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["compatible_models"].queryset = Product.objects.active()
        self.fields[
            "compatible_models"
        ].help_text = (
            "Pickers show these parts first for these models. None ticked = fits every model."
        )
        self.fields["rack_location"].widget.attrs["placeholder"] = "e.g. R2-4"

    def clean_spare_name(self):
        name = " ".join(self.cleaned_data["spare_name"].split())
        twin = Spare.objects.filter(name_key=spare_name_key(name)).exclude(pk=self.instance.pk)
        if twin.exists():
            other = twin.first()
            raise forms.ValidationError(
                f"Already listed as {other.spare_name}{'' if other.is_active else ' (archived)'}."
            )
        return name

    def save(self, commit=True):
        spare = super().save(commit=False)
        spare.needs_review = False  # a person has now checked it
        if commit:
            spare.save()
            self.save_m2m()
        return spare


class JobNumberingForm(forms.Form):
    """Master data › Job numbering: the prefix, the digit padding and (optionally) the next
    running number — FW + 5 digits = FW00001. One continuous counter. See core/numbering.py."""

    prefix = forms.RegexField(
        regex=r"^[A-Za-z]{1,6}$",
        max_length=6,
        label="Prefix",
        help_text="Letters only, e.g. FW.",
        error_messages={"invalid": "Use letters only (A–Z), up to 6 — e.g. FW."},
    )
    digits = forms.TypedChoiceField(
        coerce=int,
        choices=[(n, f"{n} digits — {'1'.zfill(n)}") for n in (3, 4, 5, 6)],
        label="Number padding",
    )
    next_value = forms.IntegerField(
        min_value=1,
        required=False,
        label="Next running number",
        help_text="Leave blank to carry on. Numbers already used are skipped automatically.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", INPUT)
        self.fields["prefix"].widget.attrs.update({"placeholder": "FW"})
        self.fields["next_value"].widget.attrs.update(
            {"placeholder": "e.g. 1 or 1000", "inputmode": "numeric"}
        )

    def clean_prefix(self):
        return self.cleaned_data["prefix"].strip().upper()
