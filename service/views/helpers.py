from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django_htmx.http import HttpResponseClientRedirect, HttpResponseClientRefresh

from core.middleware import same_page

from ..models import JobUnit
from ..workflow import WorkflowError


def get_job(request, pk):
    """A job the user is allowed to see (anyone with a role sees every job), else 404."""
    return get_object_or_404(JobUnit.objects.visible_to(request.user).with_list_related(), pk=pk)


def back_to(request, fallback):
    """Redirect after a one-click POST: to the page it came from (the form's hidden `next`)
    when that is on this site, else `fallback` (a path or URL name)."""
    back = request.POST.get("next")
    if back and url_has_allowed_host_and_scheme(back, {request.get_host()}):
        return redirect(back)
    return redirect(fallback)


def go(request, url):
    """Redirect that also works for HTMX requests (full page navigation). Back to the page the
    browser is on: a refresh, which adds no history entry (23 Oct 2026)."""
    if request.htmx:
        if same_page(url, request.htmx.current_url):
            return HttpResponseClientRefresh()
        return HttpResponseClientRedirect(url)
    return redirect(url)


def modal_action(request, *, form, perform, success_message, success_url, title, **context):
    """Run a form-driven job action in the HTMX modal.

    perform(cleaned_data) calls a service. WorkflowError messages are shown on the form.
    """
    if request.method == "POST" and form.is_valid():
        try:
            perform(form.cleaned_data)
        except WorkflowError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, success_message)
            return go(request, success_url)
    template = "components/modal.html" if request.htmx else "components/modal_page.html"
    return render(request, template, {"form": form, "title": title, **context})
