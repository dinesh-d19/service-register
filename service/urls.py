from django.urls import path
from django.views.generic import RedirectView

from .views import actions, dashboard, desk, dispatch, documents, ops, store, tech

app_name = "service"

urlpatterns = [
    path("dashboard/", dashboard.dashboard, name="dashboard"),
    path("ops/", ops.board, name="ops"),
    # Desk
    path("desk/", desk.desk, name="desk"),
    path("inward/new/", desk.inward_new, name="inward_new"),
    path("inward/<int:pk>/", desk.inward_detail, name="inward_detail"),
    path("inward/<int:pk>/cards.pdf", documents.inward_cards, name="inward_cards"),
    path("lookup/sender/", desk.sender_lookup, name="sender_lookup"),
    path("lookup/sender-names/", desk.sender_names, name="sender_names"),
    # The old Jobs page; the desk shows the same table. Kept as a redirect for bookmarks.
    path("jobs/", RedirectView.as_view(pattern_name="service:desk", query_string=True)),
    path("jobs/export.xlsx", desk.job_export, name="job_export"),
    path("jobs/<int:pk>/", desk.job_detail, name="job_detail"),
    path("jobs/<int:pk>/card.pdf", documents.job_card, name="job_card"),
    path("jobs/<int:pk>/spares-receipt.pdf", documents.job_receipt_pdf, name="job_receipt_pdf"),
    path("jobs/<int:pk>/print/", documents.job_sheet, name="job_sheet"),
    # Job actions (modals)
    path("jobs/<int:pk>/edit/", actions.edit, name="edit"),
    path("jobs/<int:pk>/hold/", actions.hold, name="hold"),
    path("jobs/<int:pk>/release/", actions.release, name="release"),
    path("jobs/<int:pk>/cancel/", actions.cancel, name="cancel"),
    path("jobs/<int:pk>/estimate/", actions.estimate, name="estimate"),
    path("jobs/<int:pk>/estimate/response/", actions.estimate_response, name="estimate_response"),
    path("jobs/<int:pk>/payment/", actions.payment, name="payment"),
    path("jobs/<int:pk>/receipt/", actions.receipt, name="receipt"),
    path(
        "jobs/<int:pk>/approve-replacement/payment/",
        actions.replacement_payment,
        name="replacement_payment",
    ),
    path("jobs/<int:pk>/return-unrepaired/", actions.return_unrepaired, name="return_unrepaired"),
    # Technician
    path("workshop/", tech.workshop, name="workshop"),
    path("tech/", RedirectView.as_view(url="/workshop/")),  # old address
    path("jobs/<int:pk>/diagnose/", tech.diagnose, name="diagnose"),
    path("jobs/<int:pk>/complete/", tech.complete, name="complete"),
    path("jobs/<int:pk>/packed/", tech.packed, name="packed"),
    path("jobs/<int:pk>/send-to-dispatch/", desk.send_to_dispatch, name="send_to_dispatch"),
    path(
        "jobs/<int:pk>/approve-replacement/",
        desk.approve_replacement,
        name="approve_replacement",
    ),
    path("jobs/<int:pk>/take-over/", desk.take_over, name="take_over"),
    path("queue/", desk.queue_switch, name="queue_switch"),
    path("issues/<int:issue_pk>/acknowledge/", tech.acknowledge, name="acknowledge"),
    # Store
    path("store/", store.store_root, name="store_root"),
    path("store/spares/", store.store_home, name="store_home"),
    path("store/packing/", store.packing, name="store_packing"),
    path("store/packing/daily-summary.pdf", store.packing_manifest, name="packing_manifest"),
    path("store/spares/workshop-handover.pdf", store.workshop_handover, name="workshop_handover"),
    path(
        "store/replacements/handover.pdf",
        store.replacement_handover,
        name="replacement_handover",
    ),
    path("store/replacements/<int:pk>/issue/", store.replacement_issue, name="replacement_issue"),
    path(
        "store/replacements/<int:pk>/out-of-stock/",
        store.replacement_shortage,
        name="replacement_shortage",
    ),
    path("store/receipts/<int:pk>/", store.store_receipt, name="store_receipt"),
    path("store/receipts/<int:pk>/issue/", store.issue, name="issue"),
    path("store/receipts/<int:pk>/shortage/", store.shortage, name="shortage"),
    path("store/receipts/<int:pk>/returns/", store.confirm_returns, name="confirm_returns"),
    path("receipts/<int:pk>.pdf", documents.receipt_pdf, name="receipt_pdf"),
    # Dispatch
    path("dispatch/", dispatch.dispatch_list, name="dispatch_list"),
    path("dispatch/new/", dispatch.dispatch_new, name="dispatch_new"),
    path("dispatch/<int:pk>/", dispatch.dispatch_detail, name="dispatch_detail"),
    path("dispatch/<int:pk>/cancel/", dispatch.dispatch_cancel, name="dispatch_cancel"),
]
