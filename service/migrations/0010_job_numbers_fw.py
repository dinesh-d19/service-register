"""Renumber every job FZ/SRV/26-27/00023 -> FW00023 (the running number is kept), and give
each inward the job number of its first fan (FZ/IN/26-27/0009 -> FW00023). Old numbers in
history rows, status remarks and "learned from" notes are rewritten too, so no old-format
number is left anywhere. The job counter becomes one continuous counter ("all"); the
inward counter goes (inwards no longer have their own)."""

import re

from django.db import migrations

PREFIX, DIGITS = "FW", 5


def renumber(apps, schema_editor):
    JobUnit = apps.get_model("service", "JobUnit")
    Inward = apps.get_model("service", "Inward")
    StatusHistory = apps.get_model("service", "StatusHistory")
    NumberSequence = apps.get_model("core", "NumberSequence")

    # --- jobs: keep the running number; a clash (two counters' 00001) goes to the end -------
    jobs = list(JobUnit.objects.order_by("id").values_list("id", "job_no"))
    used, new_no, clashes = set(), {}, []
    for pk, old in jobs:
        match = re.search(r"(\d+)$", old)
        value = int(match.group(1)) if match else None
        if old.startswith(PREFIX) and old[len(PREFIX) :].isdigit():
            value = int(old[len(PREFIX) :])
        if value and value not in used:
            used.add(value)
            new_no[pk] = (old, value)
        else:
            clashes.append((pk, old))
    top = max(used, default=0)
    for pk, old in clashes:
        top += 1
        used.add(top)
        new_no[pk] = (old, top)
    job_map = {}
    for pk, (old, value) in new_no.items():
        new = f"{PREFIX}{value:0{DIGITS}d}"
        job_map[old] = new
        if old != new:
            # temporary unique value first, so swaps can't hit the unique constraint
            JobUnit.objects.filter(pk=pk).update(job_no=f"~{pk}")
    for pk, (old, value) in new_no.items():
        JobUnit.objects.filter(pk=pk).update(job_no=f"{PREFIX}{value:0{DIGITS}d}")

    # --- inwards: the first fan's job number ------------------------------------------------
    inward_new, inward_map = {}, {}
    for pk, old in Inward.objects.order_by("id").values_list("id", "inward_no"):
        first = (
            JobUnit.objects.filter(inward_id=pk).order_by("id").values_list("job_no", flat=True)
        ).first()
        if not first:  # an inward with no fans: a number of its own past every job
            top += 1
            first = f"{PREFIX}{top:0{DIGITS}d}"
        inward_new[pk], inward_map[old] = first, first
        Inward.objects.filter(pk=pk).update(inward_no=f"~{pk}")
    for pk, new in inward_new.items():
        Inward.objects.filter(pk=pk).update(inward_no=new)

    # --- history and text that quote the old numbers ---------------------------------------
    for model, field, mapping in (
        ("HistoricalJobUnit", "job_no", job_map),
        ("HistoricalInward", "inward_no", inward_map),
    ):
        try:
            Hist = apps.get_model("service", model)
        except LookupError:
            continue
        for old, new in mapping.items():
            if old != new:
                Hist.objects.filter(**{field: old}).update(**{field: new})

    replace = {**job_map, **inward_map}
    pattern = (
        re.compile("|".join(re.escape(o) for o in sorted(replace, key=len, reverse=True)))
        if replace
        else None
    )

    def rewrite(model, field):
        if pattern is None:
            return
        for pk, text in model.objects.exclude(**{field: ""}).values_list("pk", field):
            new = pattern.sub(lambda m: replace[m.group(0)], text or "")
            if new != text:
                model.objects.filter(pk=pk).update(**{field: new})

    rewrite(StatusHistory, "remarks")
    for app, model in (("masters", "Spare"), ("masters", "HistoricalSpare")):
        try:
            rewrite(apps.get_model(app, model), "learned_from")
        except LookupError:
            pass

    # --- counters: one continuous job counter; no inward counter ---------------------------
    NumberSequence.objects.filter(kind__in=["job", "inward"]).delete()
    NumberSequence.objects.create(kind="job", financial_year="all", last_value=top)


class Migration(migrations.Migration):
    dependencies = [
        ("service", "0009_remove_fault_categories"),
        ("core", "0003_job_numbers_fw"),
        ("masters", "0005_remove_fault_categories"),
    ]

    operations = [migrations.RunPython(renumber, migrations.RunPython.noop)]
