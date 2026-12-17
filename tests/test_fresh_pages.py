"""19 Oct 2026: Back to the desk never shows a stale copy — signed-in pages are no-store, HTMX
keeps no history snapshots, and the desk refreshes itself when the tab comes back."""


def test_signed_in_pages_are_never_cached(login, coordinator, new_job):
    c = login(coordinator)
    for url in ("/desk/", "/desk/?stage=spares_pending", f"/jobs/{new_job().pk}/"):
        r = c.get(url)
        assert "no-store" in r["Cache-Control"] and "HX-Request" in r["Vary"], url
    fragment = c.get("/desk/", HTTP_HX_REQUEST="true", HTTP_HX_TARGET="job-results")
    assert "no-store" in fragment["Cache-Control"]


def test_pdfs_and_signed_out_pages_keep_their_own_headers(client, login, coordinator, new_job):
    # The login page keeps Django's own headers (it is never cached anyway).
    assert "HX-Request" not in client.get("/login/").get("Vary", "")
    job = new_job()
    pdf = login(coordinator).get(f"/jobs/{job.pk}/card.pdf")
    assert pdf["Content-Type"] == "application/pdf"
    assert "no-store" not in pdf.get("Cache-Control", "")


def test_no_history_snapshots_and_the_desk_refreshes_on_return(login, coordinator):
    page = login(coordinator).get("/desk/").content.decode()
    assert """content='{"historyCacheSize": 0, "refreshOnHistoryMiss": true}'""" in page
    assert '<div id="desk-live" x-data="deskRefresh()" @visibilitychange.document' in page
    # Everything that changes is inside it: the counts line, the pills, the table.
    live = page.split('id="desk-live"', 1)[1]
    assert "fans in the workshop" in live and 'id="job-results"' in live
