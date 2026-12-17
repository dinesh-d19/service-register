from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("export/", views.custom_export, name="export"),  # before <slug> on purpose
    path("<slug:slug>/", views.report, name="report"),
]
