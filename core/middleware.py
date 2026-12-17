from urllib.parse import urlsplit

from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django_htmx.http import HttpResponseClientRedirect, HttpResponseClientRefresh


class FreshPagesMiddleware:
    """Signed-in pages are never served from a browser cache (19 Oct 2026).

    Going Back to the desk (or any work list) used to show the copy the browser kept, with
    jobs that had just been dealt with still on it and old counts in the badges. Marked
    no-store, the browser asks the server again, so the list is always current. Only HTML
    pages: PDFs, Excel exports and static files keep their own caching.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        html = response.get("Content-Type", "").startswith("text/html")
        user = getattr(request, "user", None)
        if (
            html
            and user is not None
            and user.is_authenticated
            and not response.has_header("Cache-Control")
        ):
            add_never_cache_headers(response)
            # An HTMX fragment and the full page share a URL: keep them apart in any cache.
            patch_vary_headers(response, ["HX-Request"])
        return response


def same_page(url, current):
    """True when `url` is the page the browser is on (path and query; the #tab is ignored)."""
    if not current:
        return False
    a, b = urlsplit(url), urlsplit(current)
    return (a.path, a.query) == (b.path, b.query) and (not a.netloc or a.netloc == b.netloc)


class HtmxRedirectMiddleware:
    """A redirect answering an HTMX request becomes a full-page move the browser can see
    (23 Oct 2026). Back to the page it came from = a plain refresh, so no extra history entry
    (the job page needed two Back clicks after an action); elsewhere = HX-Redirect."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        htmx = getattr(request, "htmx", None)
        if htmx and response.status_code in (301, 302, 303) and response.has_header("Location"):
            location = response["Location"]
            if same_page(location, htmx.current_url):
                return HttpResponseClientRefresh()
            return HttpResponseClientRedirect(location)
        return response
