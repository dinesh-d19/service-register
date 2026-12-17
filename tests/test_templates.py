"""Guard against template mistakes that print stray text on pages and PDFs."""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_no_multiline_hash_comments():
    """Django's {# #} only works on one line; a multi-line one is printed as text."""
    offenders = []
    for path in ROOT.rglob("*.html"):
        if "staticfiles" in path.parts:
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            for opening in re.finditer(r"\{#", line):
                if "#}" not in line[opening.end() :]:
                    offenders.append(f"{path.relative_to(ROOT)}:{number}")
    assert offenders == [], "Use {% comment %} for multi-line comments: " + ", ".join(offenders)


def test_css_and_js_links_carry_a_version(client, django_user_model):
    """Dev serves static files unversioned; ?v=<modified time> stops browsers using stale CSS."""
    import re

    html = client.get("/login/").content.decode()
    assert re.search(r'href="/static/css/app\.css\?v=\d+"', html)
    assert re.search(r'src="/static/js/app\.js\?v=\d+"', html)
