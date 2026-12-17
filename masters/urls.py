from django.urls import path

from . import views

app_name = "masters"

urlpatterns = [
    path("", views.index, name="index"),
    path("spares/search/", views.spare_search, name="spare_search"),
    path("job-numbering/", views.job_numbering, name="job_numbering"),  # before <kind>
    path("<slug:kind>/", views.master_list, name="list"),
    path("<slug:kind>/new/", views.master_edit, name="new"),
    path("<slug:kind>/<int:pk>/", views.master_edit, name="edit"),
    path("<slug:kind>/<int:pk>/delete/", views.master_delete, name="delete"),
    path("<slug:kind>/import/", views.master_import, name="import"),
]
