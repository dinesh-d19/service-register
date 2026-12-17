"""Regenerate static/img/logo.svg (used in PDFs) from templates/components/logo.html.

    python manage.py render_static_logo

Run it after changing the logo template. The still copy swaps every gradient for a solid colour:
WeasyPrint (PDFs) draws gradient strokes thin and jagged, and loses gradient *fills* on the
transformed (scaled / rotated) blades — the fan came out as a few specks (13 Oct 2026).
"""

import re

from django.conf import settings
from django.core.management.base import BaseCommand
from django.template.loader import render_to_string


class Command(BaseCommand):
    help = "Write static/img/logo.svg from the animated logo template."

    def handle(self, *args, **options):
        svg = render_to_string("components/logo.html", {"uid": "s", "cls": "x"})
        svg = svg.replace(' class="fz-logo x"', "")
        svg = svg.replace('stroke="url(#fz-s-teal)"', 'stroke="#00a884"')
        # Blades and hub: the gradients run #1e293b→#020617; solid #0f172a looks the same.
        svg = re.sub(r'fill="url\(#fz-s-(blade|cap)\)"', 'fill="#0f172a"', svg)
        path = settings.BASE_DIR / "static/img/logo.svg"
        path.write_text(svg.strip() + "\n")
        self.stdout.write(self.style.SUCCESS(f"Wrote {path}"))
