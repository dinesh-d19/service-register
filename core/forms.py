from django import forms
from django.forms.renderers import TemplatesSetting

# Light grey fill, soft ring, rounded — matches the .field class in assets/tailwind.css.
INPUT = (
    "block w-full rounded-xl border-0 bg-slate-50 px-3.5 py-2.5 text-sm text-slate-900 "
    "ring-1 ring-inset ring-slate-200 placeholder:text-slate-400 focus:bg-white focus:ring-2 "
    "focus:ring-inset focus:ring-brand-400 disabled:text-slate-500"
)
CHECK = "size-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"


class AppFormRenderer(TemplatesSetting):
    form_template_name = "components/form.html"
    field_template_name = "components/field.html"


class StyledFormMixin:
    """Adds the app's Tailwind classes to every widget so templates can just use {{ form }}."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", CHECK)
            elif isinstance(widget, (forms.CheckboxSelectMultiple, forms.RadioSelect)):
                continue
            else:
                widget.attrs.setdefault("class", INPUT)
            # Django's Textarea defaults to rows=10; keep any height a form set explicitly.
            if isinstance(widget, forms.Textarea) and str(widget.attrs.get("rows")) == "10":
                widget.attrs["rows"] = 2
            if isinstance(widget, forms.DateInput):
                widget.input_type = "date"
                widget.format = "%Y-%m-%d"


class StyledForm(StyledFormMixin, forms.Form):
    pass


class StyledModelForm(StyledFormMixin, forms.ModelForm):
    pass


class ComboSelect(forms.Select):
    """Type-ahead dropdown. Renders a real <select> plus a search box (see static/js/app.js)."""

    template_name = "components/widgets/combo.html"

    def __init__(self, attrs=None, choices=(), hint=None):
        super().__init__(attrs, choices)
        self.hint = hint  # callable(obj) -> small grey text after the label

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        instance = getattr(value, "instance", None)
        if instance is not None and self.hint:
            option["attrs"]["data-hint"] = self.hint(instance)
        return option
