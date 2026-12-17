import re
from decimal import Decimal

from django import forms
from django.utils import timezone

from core.forms import CHECK, INPUT, ComboSelect, StyledForm, StyledModelForm
from masters.models import Courier, Product, SenderType, Spare

from .constants import (
    HoldReason,
    LineBilling,
    Outcome,
    PaymentMode,
    Priority,
    ReplacementItem,
    Warranty,
)
from .models import Dispatch, Inward, JobUnit
from .stages import PIPELINE, STAGE_CHOICES

# --- Inward ---------------------------------------------------------------------------


def condition_field():
    """Physical condition: Good / Not good (JobUnit.condition_good). A Not good fan needs the
    defects written in physical_condition — see clean_condition()."""
    return forms.TypedChoiceField(
        label="Physical condition",
        choices=[("True", "Good"), ("False", "Not good")],
        coerce=lambda v: v == "True",
        initial="True",
        # The select always posts a value; a missing one counts as the default, Good.
        required=False,
        empty_value=True,
    )


def clean_condition(form, data):
    good = data.get("condition_good")
    note = (data.get("physical_condition") or "").strip()
    if good is False and not note:
        form.add_error("physical_condition", "Describe the physical condition / defects.")
    if good:
        data["physical_condition"] = ""  # nothing to note on a fan in good condition
    return data


def setup_condition(form):
    form.fields["physical_condition"].label = "Defects / notes"
    form.fields["physical_condition"].widget.attrs["placeholder"] = (
        "Describe physical condition / defects… e.g. Scratches on canopy, bent rod"
    )
    instance = getattr(form, "instance", None)
    if instance is not None and instance.pk and instance.condition_good is None:
        # Recorded before the Good / Not good choice: free text counts as a note.
        form.initial["condition_good"] = "False" if instance.physical_condition else "True"


class InwardForm(StyledModelForm):
    class Meta:
        model = Inward
        # Sender name first (with name look-up), then the mobile number (15 Oct 2026).
        fields = [
            "sender_name",
            "sender_mobile",
            "sender_type",
            "sender_city",
            "received_date",
            "courier",
            "docket_lr_no",
            "no_of_boxes",
            "remarks",
        ]
        labels = {
            "sender_mobile": "Mobile number",
            "sender_type": "Sender type",
            "sender_name": "Sender name",
            "sender_city": "City",
            "docket_lr_no": "Docket / LR number",
            "no_of_boxes": "No. of boxes",
        }
        widgets = {
            "received_date": forms.DateInput(),
            "courier": ComboSelect(attrs={"placeholder": "Courier / hand delivery"}),
            "remarks": forms.TextInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["courier"].queryset = Courier.objects.active()
        self.fields["sender_city"].required = True
        self.fields["docket_lr_no"].widget.attrs["placeholder"] = "Enter docket or LR number"
        self.fields["remarks"].widget.attrs["placeholder"] = "Add any additional remarks…"
        self.fields["sender_mobile"].widget.attrs.update(
            {
                "inputmode": "numeric",
                "autocomplete": "off",
                "placeholder": "10-digit mobile number",
            }
        )

    def clean_sender_mobile(self):
        mobile = "".join(ch for ch in self.cleaned_data["sender_mobile"] if ch.isdigit())
        if len(mobile) < 10:
            raise forms.ValidationError("Enter a 10-digit mobile number.")
        return mobile[-10:]


class JobRowForm(StyledModelForm):
    """One physical fan in the inward box."""

    condition_good = condition_field()

    class Meta:
        model = JobUnit
        fields = [
            "product",
            "warranty_status",
            "accessories_received",
            "reported_issue",
            "condition_good",
            "physical_condition",
            "purchase_invoice_ref",
            "purchase_date",
            "priority",
        ]
        labels = {
            "product": "Fan model",
            "warranty_status": "Warranty",
            "purchase_date": "Purchase / invoice date",
            "purchase_invoice_ref": "Invoice no.",
            "accessories_received": "Accessories received",
        }
        widgets = {
            "product": ComboSelect(attrs={"placeholder": "Type the model…", "data_focus": True}),
            "warranty_status": forms.Select(),
            "reported_issue": forms.TextInput(
                attrs={"placeholder": "Optional — blank means awaiting technician diagnosis"}
            ),
            "purchase_date": forms.DateInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.active()
        self.fields["product"].widget.hint = lambda p: p.sweep_size
        self.fields["warranty_status"].choices = [("", "Choose…")] + list(Warranty.choices)
        # Required at inward: the job card is proof of what came in with the fan.
        self.fields["accessories_received"].required = True
        setup_condition(self)
        self.fields["accessories_received"].widget.attrs["placeholder"] = (
            "Blades, canopy, remote… (write 'None' if nothing)"
        )

    def clean_purchase_date(self):
        purchase_date = self.cleaned_data.get("purchase_date")
        if purchase_date and purchase_date > timezone.localdate():
            raise forms.ValidationError("Purchase date can't be in the future.")
        return purchase_date

    def clean(self):
        # Invoice no. and purchase date are kept for chargeable fans too (15 Oct 2026).
        return clean_condition(self, super().clean())


class BaseJobRowFormSet(forms.BaseFormSet):
    def clean(self):
        super().clean()
        if not any(
            f.cleaned_data and not f.cleaned_data.get("DELETE") for f in self.forms
        ) and not any(f.errors for f in self.forms):
            raise forms.ValidationError("Add at least one fan.")


JobRowFormSet = forms.formset_factory(
    JobRowForm, formset=BaseJobRowFormSet, extra=0, can_delete=True, min_num=1
)


# --- Job list filters -----------------------------------------------------------------

AGEING_CHOICES = [
    ("", "Any age"),
    ("0-3", "0–3 days"),
    ("4-7", "4–7 days"),
    ("8-15", "8–15 days"),
    ("16-30", "16–30 days"),
    ("31-", "Over 30 days"),
]


PAGE_SIZES = (10, 25, 50)  # desk table rows per page; the first is the default


class JobFilterForm(StyledForm):
    q = forms.CharField(required=False, label="Search")
    # Set by the desk's stage cards (hidden field); no dropdown of its own.
    stage = forms.ChoiceField(required=False, choices=[("", "Any stage")] + STAGE_CHOICES)
    # Dashboard pipeline rows link here with ?step=<key>.
    step = forms.ChoiceField(
        required=False, choices=[("", "")] + [(k, v[0]) for k, v in PIPELINE.items()]
    )
    status = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Open jobs"),
            ("all", "All jobs"),
            ("completed", "Completed jobs"),  # repair finished, at any later stage
            ("dispatched", "Dispatched jobs"),  # left on a dispatch, closed or not
        ],
    )
    warranty = forms.ChoiceField(required=False, choices=[("", "Any warranty")] + Warranty.choices)
    sender_type = forms.ChoiceField(
        required=False, choices=[("", "Any sender")] + SenderType.choices
    )
    date_from = forms.DateField(required=False, widget=forms.DateInput(), label="Received from")
    date_to = forms.DateField(required=False, widget=forms.DateInput(), label="Received to")
    ageing = forms.ChoiceField(required=False, choices=AGEING_CHOICES)
    priority = forms.ChoiceField(required=False, choices=[("", "Any priority")] + Priority.choices)
    # Column the table is sorted by, e.g. "model" or "-age" (see queries.sort_jobs).
    sort = forms.CharField(required=False, max_length=20)
    # Rows per page in the desk table.
    per = forms.TypedChoiceField(
        required=False, coerce=int, choices=[(n, n) for n in PAGE_SIZES], empty_value=None
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["q"].widget.attrs["placeholder"] = "Job no., inward no., mobile, name, model"


# --- Desk actions -----------------------------------------------------------------------


class InwardEditForm(InwardForm):
    """The inward's sender and logistics details in "Edit job details" (16 Oct 2026). They are
    shared by every fan that came in on the inward."""

    class Meta(InwardForm.Meta):
        labels = {
            **InwardForm.Meta.labels,
            "sender_city": "City / location",
            "remarks": "Inward remarks",
        }
        widgets = {**InwardForm.Meta.widgets, "remarks": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # A courier since retired from the master still shows on the inward it brought.
        if self.instance.courier_id:
            self.fields["courier"].queryset = (
                Courier.objects.filter(pk=self.instance.courier_id) | Courier.objects.active()
            )


class JobEditForm(StyledModelForm):
    condition_good = condition_field()

    class Meta:
        model = JobUnit
        fields = [
            "product",
            "sweep_size",
            "warranty_status",
            "purchase_date",
            "purchase_invoice_ref",
            "priority",
            "reported_issue",
            "accessories_received",
            "condition_good",
            "physical_condition",
        ]
        labels = {
            "product": "Product / fan model",
            "sweep_size": "Sweep size",
            "warranty_status": "Warranty",
            "purchase_invoice_ref": "Purchase invoice ref.",
            "accessories_received": "Accessories received",
        }
        widgets = {
            "product": ComboSelect(attrs={"placeholder": "Type the model…"}),
            "warranty_status": forms.Select(),
            "purchase_date": forms.DateInput(),
            "accessories_received": forms.TextInput(),
            "reported_issue": forms.Textarea(attrs={"rows": 2}),
            "physical_condition": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].widget.hint = lambda p: p.sweep_size
        setup_condition(self)

    def clean_purchase_date(self):
        purchase_date = self.cleaned_data.get("purchase_date")
        if purchase_date and purchase_date > timezone.localdate():
            raise forms.ValidationError("Purchase date can't be in the future.")
        return purchase_date

    def clean(self):
        return clean_condition(self, super().clean())


class JobDetailsForm:
    """ "Edit job details": the inward's details (sender, logistics) and this fan's, checked
    and saved together. Quacks like a form for modal_action."""

    def __init__(self, data=None, *, job):
        self.inward = InwardEditForm(data, instance=job.inward, prefix="inward")
        self.job = JobEditForm(data, instance=job)

    @property
    def parts(self):
        return [self.inward, self.job]

    def is_valid(self):
        return all([f.is_valid() for f in self.parts])  # a list: check both, show every error

    @property
    def cleaned_data(self):
        return {"inward": self.inward.cleaned_data, "job": self.job.cleaned_data}

    def add_error(self, field, error):
        self.job.add_error(field, error)

    def changes(self):
        """(inward changes, job changes): only the fields that were actually edited."""
        return (
            {f: self.inward.cleaned_data[f] for f in self.inward.changed_data},
            {f: self.job.cleaned_data[f] for f in self.job.changed_data},
        )


class HoldForm(StyledForm):
    reason = forms.ChoiceField(choices=HoldReason.choices)
    remarks = forms.CharField(required=False, max_length=200, label="Details")


class RemarksForm(StyledForm):
    remarks = forms.CharField(required=False, max_length=200)


class ReplacementForm(StyledForm):
    """Store: the replacement fan handed out for an unrepairable one. For a part replacement
    (16 Oct 2026) there is no fan model to pick: the store hands out the part named."""

    product = forms.ModelChoiceField(
        queryset=Product.objects.none(),
        label="Replacement fan model",
        widget=ComboSelect(attrs={"placeholder": "Type the model…"}),
    )
    remarks = forms.CharField(
        required=False,
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "Optional — e.g. serial no. of the new fan"}),
    )

    def __init__(self, *args, part=False, **kwargs):
        super().__init__(*args, **kwargs)
        if part:
            del self.fields["product"]
            self.fields["remarks"].widget.attrs["placeholder"] = "Optional — e.g. batch or rack"
        else:
            self.fields["product"].queryset = Product.objects.active()


class CancelForm(StyledForm):
    reason = forms.CharField(
        max_length=200, help_text="Stays visible on the job. Nothing is deleted."
    )


# Money inputs: a 0.00 placeholder instead of a 0 value, and select-all on focus so typing
# replaces a suggested amount rather than appending to it.
AMOUNT_ATTRS = {
    "placeholder": "0.00",
    "step": "0.01",
    "inputmode": "decimal",
    "onfocus": "this.select()",
}


def _amount(label):
    """Optional money field: starts empty (0.00 placeholder), selects on focus, and a field
    left blank — or cleared while typing — counts as ₹0 instead of an error."""
    return forms.DecimalField(
        min_value=0,
        decimal_places=2,
        required=False,
        label=label,
        widget=forms.NumberInput(AMOUNT_ATTRS),
    )


class EstimateForm(StyledForm):
    spares_amount = _amount("Spares (₹)")
    labour_amount = _amount("Labour (₹)")
    tax_amount = _amount("Tax (₹)")
    shared_on = forms.DateField(initial=timezone.localdate, widget=forms.DateInput())
    remarks = forms.CharField(required=False, max_length=200)

    def clean(self):
        data = super().clean()
        for name in ("spares_amount", "labour_amount", "tax_amount"):
            if data.get(name) is None and name not in self.errors:
                data[name] = Decimal("0.00")
        return data


class EstimateResponseForm(StyledForm):
    response = forms.ChoiceField(
        choices=[("approved", "Customer approved"), ("declined", "Customer declined")],
        widget=forms.RadioSelect,
    )
    responded_on = forms.DateField(initial=timezone.localdate, widget=forms.DateInput())
    remarks = forms.CharField(required=False, max_length=200)


class PaymentForm(StyledForm):
    amount = forms.DecimalField(
        min_value=Decimal("0.01"),
        decimal_places=2,
        label="Amount (₹)",
        widget=forms.NumberInput(AMOUNT_ATTRS),
    )
    mode = forms.ChoiceField(choices=PaymentMode.choices)
    reference_no = forms.CharField(required=False, max_length=60, label="Reference / UTR no.")
    received_on = forms.DateField(initial=timezone.localdate, widget=forms.DateInput())


class ReplacementApprovalForm(PaymentForm):
    """Approving a replacement on a chargeable fan (23 Oct 2026): the customer's payment for it
    first. Already paid → nothing to fill in, just the approval."""

    def __init__(self, *args, paid=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.paid = paid
        if paid:
            for name in list(self.fields):
                del self.fields[name]
        else:
            self.fields["reference_no"].label = "Transaction / UTR ref. no."

    def payment(self):
        return None if self.paid else dict(self.cleaned_data)


class SparesApprovalForm(StyledForm):
    """Desk approval of a spares request. Per requested line: the qty to approve, whether it is
    Covered (FOC) or Chargeable, and the price per unit for chargeable lines. Only chargeable
    lines are paid for; the job's billing follows from the lines (services.billing_for_lines),
    asking for a reason (and who approved free parts on a chargeable fan) when it needs one.
    Payment fields appear when nothing has been paid yet."""

    QTY = (
        "w-12 border-0 bg-transparent px-0 py-1 text-center text-sm font-semibold"
        " tabular-nums text-slate-900 focus:outline-none focus:ring-0"
        " [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none"
    )
    RATE = (
        "w-24 rounded-lg border border-slate-200 bg-white py-1 pl-6 pr-2 text-right text-sm"
        " tabular-nums focus:border-slate-400 focus:outline-none focus:ring-0"
    )
    PAYMENT_FIELDS = ("amount", "mode", "reference_no", "received_on")

    remarks = forms.CharField(required=False, max_length=200)

    def __init__(self, *args, lines=(), job=None, collect_payment=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.lines = list(lines)
        self.job = job
        self.collect_payment = collect_payment
        default = LineBilling.CHARGEABLE if job.is_chargeable else LineBilling.FOC
        for line in self.lines:
            approved = line.qty_approved
            self.fields[f"line_{line.pk}"] = forms.DecimalField(
                min_value=0,
                max_value=line.qty_required,
                decimal_places=2,
                # Whole numbers show as "1", not "1.00".
                initial=approved.to_integral() if approved == approved.to_integral() else approved,
                label=line.spare.spare_name,
                widget=forms.NumberInput(
                    attrs={"class": self.QTY, "step": "1", "min": "0", "inputmode": "numeric"}
                ),
            )
            self.fields[f"bill_{line.pk}"] = forms.ChoiceField(
                required=False,  # not posted → the default below
                choices=LineBilling.choices,
                # A request being approved has no billing yet: chargeable fan → every part
                # starts Chargeable, in-warranty fan → Covered (FOC).
                initial=default,
                widget=forms.RadioSelect,
            )
            self.fields[f"rate_{line.pk}"] = forms.DecimalField(
                required=False,
                min_value=Decimal("0.01"),
                decimal_places=2,
                initial=line.unit_rate or line.spare.standard_rate,
                widget=forms.NumberInput(
                    attrs={
                        "class": self.RATE,
                        "step": "0.01",
                        "inputmode": "decimal",
                        "placeholder": "0.00",
                        "onfocus": "this.select()",
                    }
                ),  # fmt: skip
            )
        self.fields["billing_reason"] = forms.CharField(
            required=False, max_length=255, label="Reason", widget=forms.Textarea(attrs={"rows": 2})
        )
        self.fields["waived_by"] = forms.CharField(
            required=False,
            max_length=80,
            label="Approved by",
            widget=forms.TextInput(attrs={"placeholder": "e.g. Operations manager – Sadu"}),
        )
        if collect_payment:
            self.fields["amount"] = forms.DecimalField(
                required=False,
                min_value=Decimal("0.01"),
                decimal_places=2,
                label="Amount received (₹)",
                widget=forms.NumberInput(AMOUNT_ATTRS),
            )
            self.fields["mode"] = forms.ChoiceField(
                required=False,
                choices=[("", "Choose…")] + PaymentMode.choices,
                label="Payment method",
            )
            self.fields["reference_no"] = forms.CharField(
                required=False,
                max_length=60,
                label="Transaction / UTR ref. no.",
                widget=forms.TextInput(
                    attrs={"placeholder": "Optional (e.g. UTR no., card slip, or cash receipt no.)"}
                ),
            )
            self.fields["received_on"] = forms.DateField(
                required=False,
                label="Received date",
                initial=timezone.localdate,
                widget=forms.DateInput(attrs={"type": "date"}),
            )
        # StyledFormMixin ran before these fields existed.
        extra = ("billing_reason", "waived_by", *(self.PAYMENT_FIELDS if collect_payment else ()))
        for name in extra:
            self.fields[name].widget.attrs.setdefault("class", INPUT)

    def clean(self):
        from .services import billing_for_lines

        data = super().clean()
        total = Decimal("0.00")
        charged_any = covered_any = False
        default = LineBilling.CHARGEABLE if self.job.is_chargeable else LineBilling.FOC
        for line in self.lines:
            qty = data.get(f"line_{line.pk}")
            bill = data[f"bill_{line.pk}"] = data.get(f"bill_{line.pk}") or default
            rate = data.get(f"rate_{line.pk}")
            if f"rate_{line.pk}" not in self.data:  # not posted → the pre-filled rate
                rate = data[f"rate_{line.pk}"] = line.unit_rate or line.spare.standard_rate
            if qty is None:
                continue
            if bill == LineBilling.CHARGEABLE:
                if qty > 0 and not rate and f"rate_{line.pk}" not in self.errors:
                    self.add_error(f"rate_{line.pk}", "Enter the price.")
                total += (rate or 0) * qty
                charged_any = charged_any or qty > 0
            else:
                covered_any = covered_any or qty > 0
        self.total = total.quantize(Decimal("0.01"))
        self.billing, needs_reason, needs_approver = billing_for_lines(
            self.job, charged_any, covered_any
        )
        self.needs_approver = needs_approver
        if needs_reason and len(data.get("billing_reason", "").strip()) < 5:
            self.add_error(
                "billing_reason",
                "Give the waiver remarks (e.g. Approved by Management / FOC goodwill waiver)."
                if needs_approver
                else "Say why (which parts are charged / covered).",
            )
        if needs_approver and not data.get("waived_by", "").strip():
            self.add_error("waived_by", "Enter who approved covering parts free.")
        if self.collect_payment and self.total > 0:
            missing = {
                "amount": "Enter the amount received.",
                "mode": "Choose the payment method.",
                "received_on": "Enter the date received.",
            }
            for name, message in missing.items():
                if not data.get(name) and name not in self.errors:
                    self.add_error(name, message)
        return data

    def approved_qty(self):
        return {line.pk: self.cleaned_data[f"line_{line.pk}"] for line in self.lines}

    def line_billing(self):
        return {
            line.pk: (
                self.cleaned_data[f"bill_{line.pk}"],
                self.cleaned_data.get(f"rate_{line.pk}"),
            )
            for line in self.lines
        }

    def line_fields(self):
        return [
            (line, self[f"line_{line.pk}"], self[f"bill_{line.pk}"], self[f"rate_{line.pk}"])
            for line in self.lines
        ]

    def payment_fields(self):
        return [self[n] for n in self.PAYMENT_FIELDS]

    def payment(self):
        if not (self.collect_payment and self.total > 0):
            return None
        return {k: self.cleaned_data[k] for k in self.PAYMENT_FIELDS}

    def billing_kwargs(self):
        return {
            "billing_reason": self.cleaned_data.get("billing_reason", ""),
            "waived_by": self.cleaned_data.get("waived_by", ""),
        }


# --- Technician ----------------------------------------------------------------------------


WHOLE_FAN = re.compile(r"^(?:the\s+)?(?:full|entire|whole|complete)\s+(?:fan|unit|set)\b", re.I)


def names_the_whole_fan(name):
    """ "Full fan", "Entire fan unit", "Whole fan"… — the entire fan, not a spare part."""
    return bool(WHOLE_FAN.match(name.strip()))


class DiagnosisForm(StyledForm):
    """Steps 3–5 in one form: the fault in words, spares yes/no, and either the spares list
    or the no-spares shortcut straight to Repair Completed.

    The spares combobox posts parallel lists `spare_id` / `spare_qty` / `spare_name` (see
    diagnose_form.html). `spare_id` is "new" for a part typed in that isn't on the list yet;
    masters.catalog.learn adds it to the catalogue when the diagnosis is saved.
    """

    # Required again (23 Oct 2026, later): optional for a few hours, then the desk wanted it.
    fault_description = forms.CharField(
        error_messages={"required": "Describe the diagnosed fault."},
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Describe the diagnosed fault in detail..."}
        ),
        label="Diagnosed fault",
    )
    outcome = forms.ChoiceField(choices=Outcome.choices, widget=forms.RadioSelect)
    finish = forms.ChoiceField(
        choices=[("now", "Repair done now"), ("later", "Start repair, finish later")],
        required=False,
        initial="now",
        widget=forms.RadioSelect,
    )
    work_done = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "What did you repair or adjust?"}),
        label="Work done",
    )
    # Replacement required: the parts picked (in the spares picker), or none = the entire fan.
    replacement_remarks = forms.CharField(required=False, max_length=200, label="Remarks")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.spare_lines = []

    def posted_lines(self):
        """(spare_id, qty, name) triples exactly as posted, for re-showing the list after an
        error."""
        if not self.is_bound:
            return []
        ids, qtys = self.data.getlist("spare_id"), self.data.getlist("spare_qty")
        names = self.data.getlist("spare_name") or [""] * len(ids)
        return list(zip(ids, qtys, names, strict=False))

    def clean(self):
        data = super().clean()
        outcome = data.get("outcome")
        if outcome == Outcome.REPAIRABLE_NO_SPARES and data.get("finish", "now") != "later":
            if not data.get("work_done", "").strip():
                self.add_error("work_done", "Describe the repair, or choose 'finish later'.")
        replace_parts = outcome == Outcome.REPLACEMENT
        if outcome == Outcome.REPAIRABLE_SPARES or replace_parts:
            # The spares list, or (16 Oct 2026) the parts a replacement is for.
            lines = self.posted_lines()
            spares = Spare.objects.active().in_bulk([sid for sid, *_ in lines if sid.isdigit()])
            for sid, qty, name in lines:
                try:
                    qty = Decimal(qty)
                except (ArithmeticError, ValueError):
                    qty = Decimal(0)
                if qty <= 0:
                    continue
                name = " ".join(name.split())
                if replace_parts and names_the_whole_fan(name):
                    continue  # "Full fan" typed in: the entire fan, not a part
                if sid == "new" and name:
                    # A typed-in part: saved to the spare parts list with the diagnosis.
                    self.spare_lines.append((name[:150], qty, ""))
                elif sid.isdigit() and int(sid) in spares:
                    self.spare_lines.append((spares[int(sid)], qty, ""))
            if replace_parts:
                # Parts picked → a part replacement; none → the entire fan (17 Oct 2026).
                data["replacement_type"] = (
                    ReplacementItem.PART if self.spare_lines else ReplacementItem.FULL_FAN
                )
            elif not self.spare_lines:
                raise forms.ValidationError("Add at least one spare part.")
        return data


class CompleteRepairForm(StyledForm):
    work_done = forms.CharField(
        required=False,  # optional since 2026-10-12
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "What did you repair or replace?"}),
        label="Work done",
    )
    tested = forms.BooleanField(label="Fan tested and running fine")

    def __init__(self, *args, lines=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.lines = list(lines)
        for line in self.lines:
            self.fields[f"return_{line.pk}"] = forms.DecimalField(
                min_value=0,
                max_value=line.qty_issued,
                decimal_places=2,
                required=False,  # blank = nothing returned
                widget=forms.NumberInput(
                    attrs={
                        "class": INPUT + " w-20 text-center",
                        "inputmode": "decimal",
                        "placeholder": "0",
                        "onfocus": "this.select()",
                    }
                ),
            )

    def returned_qty(self):
        return {
            line.pk: self.cleaned_data.get(f"return_{line.pk}") or Decimal("0")
            for line in self.lines
        }

    def line_fields(self):
        return [(line, self[f"return_{line.pk}"]) for line in self.lines]


# --- Store ----------------------------------------------------------------------------------


class ShortageForm(StyledForm):
    remarks = forms.CharField(required=False, max_length=150, label="Note (e.g. PO raised)")

    def __init__(self, *args, lines=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.lines = list(lines)
        for line in self.lines:
            self.fields[f"short_{line.pk}"] = forms.BooleanField(
                required=False,
                label=line.spare.spare_name,
                widget=forms.CheckboxInput({"class": CHECK}),
            )

    def short_line_ids(self):
        return [line.pk for line in self.lines if self.cleaned_data.get(f"short_{line.pk}")]

    def line_fields(self):
        return [(line, self[f"short_{line.pk}"]) for line in self.lines]


# --- Dispatch ------------------------------------------------------------------------------


class DispatchForm(StyledModelForm):
    class Meta:
        model = Dispatch
        # 16 Oct 2026: dispatched to / contact mobile / address / freight removed.
        fields = ["dispatch_date", "courier", "docket_lr_no", "invoice_ref", "remarks"]
        labels = {
            "courier": "Courier name",
            "docket_lr_no": "Docket / LR no.",
            "invoice_ref": "Invoice ref.",
        }
        widgets = {
            "dispatch_date": forms.DateInput(),
            "courier": ComboSelect(),
            "remarks": forms.TextInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["courier"].queryset = Courier.objects.active()
