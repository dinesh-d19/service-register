"""The self-learning spare parts catalogue.

Parts get into the Spare master two ways:
- the store adds them by hand (source "manual"), and
- a technician types a part the list doesn't have while diagnosing; `learn()` adds it when the
  diagnosis is saved (source "diagnosis", flagged `needs_review` for the store).

Every spare field searches the catalogue through `search()` (exposed as
/masters/spares/search/), so a part typed once is offered to everyone afterwards.

Matching is on `spare_name_key` (case, dashes, spacing and Unicode folded), so
"blade set-aero" and "Blade Set – Aero" find the same part. (Part numbers were dropped on
2026-10-12 — parts are known by name.)
"""

import math
import re

from django.apps import apps
from django.db import IntegrityError, transaction
from django.db.models import Count, Q

from .models import Spare, SpareCategory, SpareSource, spare_name_key

# Words that suggest a category, checked in this order (first hit wins), so an
# "LED driver" is a light part and a "BLDC controller board" a PCB, not a motor.
CATEGORY_WORDS = [
    (SpareCategory.LIGHT, ["led", "light", "lamp", "bulb", "panel light"]),
    (SpareCategory.REMOTE, ["remote"]),
    (SpareCategory.SENSOR, ["sensor", "receiver"]),
    (SpareCategory.PCB, ["pcb", "controller", "board", "card", "circuit", "module", "driver"]),
    (SpareCategory.CAPACITOR, ["capacitor", "condenser", "uf", "μf", "mfd"]),
    (SpareCategory.BEARING, ["bearing", "bush", "bushing"]),
    (SpareCategory.BLADE, ["blade", "blades", "wing"]),
    (SpareCategory.MOTOR, ["motor", "winding", "stator", "rotor", "armature", "coil"]),
    (
        SpareCategory.BODY,
        ["canopy", "body", "downrod", "down rod", "cover", "housing", "shroud", "trim"],
    ),
    (
        SpareCategory.HARDWARE,
        [
            "bolt", "screw", "nut", "washer", "pin", "clip", "kit", "rubber", "shackle",
            "terminal", "clamp", "bracket", "wire", "cable", "switch", "knob", "spring",
        ],
    ),
]  # fmt: skip


def guess_category(name):
    """Best-guess category for a typed part name (Other when nothing fits)."""
    key = spare_name_key(name)
    for category, words in CATEGORY_WORDS:
        for word in words:
            if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", key):
                return category
    return SpareCategory.OTHER


def find(text):
    """The part a typed name refers to (active or archived), or None."""
    text = " ".join((text or "").split())
    if not text:
        return None
    return Spare.objects.filter(name_key=spare_name_key(text)).order_by("-is_active", "id").first()


def learn(text, user, *, source=SpareSource.DIAGNOSIS, learned_from=""):
    """The part called `text`, adding it to the catalogue if it's new.

    New parts get a guessed category and `needs_review`, so the store
    sees them under "Auto-learned". An archived part is brought back rather than listed
    twice. Safe against two people adding the same new part at once (unique name_key).
    """
    name = " ".join((text or "").split())[:150]
    if not name:
        raise ValueError("A spare part needs a name.")
    spare = find(name)
    if spare is None:
        category = guess_category(name)
        spare = Spare(
            spare_name=name,
            category=category,
            source=source,
            learned_from=learned_from[:60],
            needs_review=True,
        )
        spare.stamp(user)
        try:
            with transaction.atomic():
                spare.save()
        except IntegrityError:  # someone added the same part a moment ago
            spare = find(name)
            if spare is None:
                raise
    if not spare.is_active:
        spare.is_active = True
        spare.needs_review = True  # the store had archived it; let them look again
        spare.stamp(user)
        spare.save()
    return spare


def usage_counts(spare_ids):
    """How many spares-receipt lines each part is on, {spare_id: n}."""
    Line = apps.get_model("service", "SpareReceiptLine")
    rows = Line.objects.filter(spare_id__in=spare_ids).values("spare_id").annotate(n=Count("id"))
    return {row["spare_id"]: row["n"] for row in rows}


def search(text="", product=None, limit=10):
    """Active parts matching `text`, best first, and whether `text` names an existing part.

    Ranking: exact name, then names starting with the text, then parts that fit
    `product` (a fan model; parts with no models ticked fit every model), then the most
    used. With no text, the parts that fit `product`, most used first.
    Returns (spares, exact) — each spare carries `.fits` and `.uses`.
    """
    key = spare_name_key(text)
    words = key.split()
    spares = Spare.objects.active().annotate(model_count=Count("compatible_models"))
    for word in words:
        spares = spares.filter(
            Q(name_key__icontains=word)
            | Q(category__icontains=word)
            | Q(rack_location__icontains=word)
        )
    spares = list(spares[:200])
    fits = set(product.spares.values_list("pk", flat=True)) if product else set()
    uses = usage_counts([s.pk for s in spares])

    def score(spare):
        points = 0
        if key and spare.name_key == key:
            points += 900
        elif key and spare.name_key.startswith(key):
            points += 300
        points += sum(
            40 for w in words if re.search(rf"(?<![a-z0-9]){re.escape(w)}", spare.name_key)
        )
        if spare.fits:
            points += 60
        return points + 10 * math.log1p(spare.uses)

    for spare in spares:
        spare.fits = spare.pk in fits or spare.model_count == 0
        spare.uses = uses.get(spare.pk, 0)
    if not words and product:
        spares = [s for s in spares if s.fits]
    spares.sort(key=lambda s: (-score(s), s.spare_name.lower()))
    return spares[:limit], bool(words) and find(text) is not None
