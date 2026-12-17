"""Master data screens. One generic list + edit view, configured per master in MASTERS."""

from dataclasses import dataclass

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.roles import can

from . import catalog, forms
from .importers import import_fan_models
from .models import Courier, Product, Sender, Spare, SpareCategory, SpareSource


@dataclass
class Master:
    title: str
    singular: str
    model: type
    form: type
    columns: list  # (label, attribute)
    search: list  # fields for the search box
    features: tuple  # any of these (accounts/features.py) may open it
    description: str
    deletable: bool = False  # offer Delete (only for rows nothing uses — see delete_if_unused)
    importable: bool = False  # offer "Import from Excel"


MASTERS = {
    "products": Master(
        "Fan models",
        "fan model",
        Product,
        forms.ProductForm,
        [
            ("Model", "name"),
            ("Category", "category"),
            ("Sweep", "sweep_size"),
        ],
        ["name", "category"],
        ("masters.models",),
        "Fan models offered in the inward form. Add, edit, delete, or import a list from Excel.",
        deletable=True,
        importable=True,
    ),
    "couriers": Master(
        "Couriers",
        "courier",
        Courier,
        forms.CourierForm,
        [("Name", "name")],
        ["name"],
        ("masters.users",),
        "Used on inward and dispatch.",
    ),
    "senders": Master(
        "Senders",
        "sender",
        Sender,
        forms.SenderForm,
        [
            ("Name", "name"),
            ("Type", "get_sender_type_display"),
            ("Mobile", "mobile"),
            ("City", "city"),
        ],
        ["name", "mobile", "city"],
        ("masters.models",),
        "Customers, dealers, franchises, showrooms and sites. Added automatically from inward"
        " entries.",
    ),
    "spares": Master(
        "Spare parts",
        "spare part",
        Spare,
        forms.SpareForm,
        [
            ("Name", "spare_name"),
            ("Category", "get_category_display"),
            ("Rack", "rack_location"),
            ("Rate", "standard_rate"),
        ],
        ["spare_name"],
        ("masters.spares",),
        "Parts the store adds, plus parts technicians type in while diagnosing (auto-learned)."
        " Stock is not tracked here.",
    ),
}


def _master(request, kind):
    master = MASTERS.get(kind)
    if master is None:
        raise Http404
    if not can(request.user, *master.features):
        raise PermissionDenied
    return master


@login_required
def job_numbering(request):
    """Master data › Job numbering: the prefix, padding and next number (FW00001)."""
    from core import numbering

    if not can(request.user, "masters.users"):
        raise PermissionDenied
    conf = numbering.setting("job")
    form = forms.JobNumberingForm(
        request.POST or None, initial={"prefix": conf.prefix, "digits": conf.digits}
    )
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        conf.prefix, conf.digits = data["prefix"], data["digits"]
        conf.save()
        if data.get("next_value"):
            numbering.set_next("job", data["next_value"])
        messages.success(
            request,
            "Job numbering saved — the next job will be "
            f"{numbering.format_number(conf, numbering.peek_next('job'))}.",
        )
        return redirect("masters:job_numbering")
    return render(
        request,
        "masters/job_numbering.html",
        {
            "form": form,
            "conf": conf,
            "upcoming": numbering.peek_next("job"),
            "current": numbering.format_number(conf, numbering.peek_next("job")),
        },
    )


def index(request):
    if not can(request.user, "masters.users"):
        raise PermissionDenied
    cards = [
        (kind, m, m.model.objects.filter(is_active=True).count()) for kind, m in MASTERS.items()
    ]
    return render(request, "masters/index.html", {"cards": cards})


def master_list(request, kind):
    master = _master(request, kind)
    if kind == "spares":
        return _spare_list(request, master)
    items = master.model.objects.all()
    q = request.GET.get("q", "").strip()
    if q:
        cond = Q()
        for field in master.search:
            cond |= Q(**{f"{field}__icontains": q})
        items = items.filter(cond)
    show = request.GET.get("show", "active")
    if show == "active":
        items = items.filter(is_active=True)
    elif show == "inactive":
        items = items.filter(is_active=False)
    page = Paginator(items, 50).get_page(request.GET.get("page"))
    rows = [(obj, [_value(obj, attr) for _label, attr in master.columns]) for obj in page]
    template = "masters/partials/rows.html" if request.htmx else "masters/list.html"
    return render(
        request,
        template,
        {"master": master, "kind": kind, "rows": rows, "page_obj": page, "q": q, "show": show},
    )


# Status filter on the spare parts list: key -> (label, filter).
SPARE_FILTERS = {
    "active": ("Active", Q(is_active=True)),
    "auto": ("Auto-learned", Q(is_active=True) & ~Q(source=SpareSource.MANUAL)),
    "review": ("Needs review", Q(is_active=True, needs_review=True)),
    "archived": ("Archived", Q(is_active=False)),
    "all": ("All", Q()),
}


def _spare_list(request, master):
    """Spare parts catalogue: search name / category / rack, filter by status."""
    show = request.GET.get("show", "active")
    if show not in SPARE_FILTERS:
        show = "active"
    q = request.GET.get("q", "").strip()
    spares = Spare.objects.filter(SPARE_FILTERS[show][1])
    for word in q.split():
        # Category by its label too, so "bearing" or "controller" finds those parts.
        labels = [value for value, label in SpareCategory.choices if word.lower() in label.lower()]
        spares = spares.filter(
            Q(spare_name__icontains=word)
            | Q(category__in=labels)
            | Q(rack_location__icontains=word)
        )
    page = Paginator(spares.order_by("spare_name"), 50).get_page(request.GET.get("page"))
    uses = catalog.usage_counts([s.pk for s in page.object_list])
    for spare in page.object_list:
        spare.uses = uses.get(spare.pk, 0)
    counts = Spare.objects.aggregate(
        review=Count("pk", filter=SPARE_FILTERS["review"][1]),
        auto=Count("pk", filter=SPARE_FILTERS["auto"][1]),
    )
    context = {
        "master": master,
        "kind": "spares",
        "page_obj": page,
        "spares": page.object_list,
        "q": q,
        "show": show,
        "filters": [(key, label) for key, (label, _f) in SPARE_FILTERS.items()],
        "counts": counts,
    }
    template = "masters/partials/spare_rows.html" if request.htmx else "masters/spares.html"
    return render(request, template, context)


@login_required
def spare_search(request):
    """JSON type-ahead over the spare parts catalogue, for every spare field in the app.

    ?q=<typed text>&product=<fan model id>. `exact` tells the picker whether the text
    already names a part (so it shouldn't offer "+ Add … as new spare part").
    """
    product = Product.objects.filter(pk=request.GET.get("product") or None).first()
    spares, exact = catalog.search(request.GET.get("q", ""), product=product, limit=10)
    return JsonResponse(
        {
            "exact": exact,
            "results": [
                {
                    "id": s.pk,
                    "name": s.spare_name,
                    "category": s.get_category_display(),
                    "rack": s.rack_location,
                    "fits": s.fits,
                    "learned": s.source != SpareSource.MANUAL,
                    # The standard rate (₹), shown when picking a replacement part.
                    "rate": str(s.standard_rate) if s.standard_rate is not None else "",
                }
                for s in spares
            ],
        }
    )


def master_edit(request, kind, pk=None):
    master = _master(request, kind)
    obj = get_object_or_404(master.model, pk=pk) if pk else None
    form = master.form(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.stamp(request.user)
        item.save()
        form.save_m2m()
        messages.success(request, f"Saved {item}.")
        return redirect("masters:list", kind)
    return render(
        request, "masters/form.html", {"master": master, "kind": kind, "form": form, "obj": obj}
    )


@require_POST
def master_delete(request, kind, pk):
    master = _master(request, kind)
    if not master.deletable:
        raise Http404
    obj = get_object_or_404(master.model, pk=pk)
    name = str(obj)
    used = obj.delete_if_unused()
    if used:
        messages.error(
            request,
            f"{name} is used on {used} job(s), so it can't be deleted. "
            "Edit it and untick 'Is active' to hide it from the inward form instead.",
        )
        return redirect("masters:edit", kind, pk)
    messages.success(request, f"Deleted {name}.")
    return redirect("masters:list", kind)


@require_POST
def master_import(request, kind):
    master = _master(request, kind)
    if not master.importable:
        raise Http404
    upload = request.FILES.get("file")
    if not upload or not upload.name.lower().endswith(".xlsx"):
        messages.error(request, "Choose an Excel (.xlsx) file.")
        return redirect("masters:list", kind)
    try:
        added, skipped = import_fan_models(upload, request.user)
    except Exception:  # unreadable/corrupt workbook — tell the user, don't 500
        messages.error(request, "Couldn't read that file. Save it as .xlsx and try again.")
        return redirect("masters:list", kind)
    messages.success(
        request,
        f"Imported {len(added)} new fan model{'s' if len(added) != 1 else ''}"
        f"{f'; {skipped} already existed' if skipped else ''}.",
    )
    return redirect("masters:list", kind)


def _value(obj, attr):
    value = getattr(obj, attr)
    return value() if callable(value) else value
