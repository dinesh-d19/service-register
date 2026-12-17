from django.urls import path

from . import views

urlpatterns = [
    path("health/", views.health, name="health"),
    path("help/", views.help_page, name="help"),
    path("notifications/", views.notifications_poll, name="notifications_poll"),
    path("notifications/<int:pk>/", views.notification_open, name="notification_open"),
    path("notifications/push/subscribe/", views.push_subscribe, name="push_subscribe"),
    path("notifications/push/unsubscribe/", views.push_unsubscribe, name="push_unsubscribe"),
    path("notifications/push/test/", views.push_test, name="push_test"),
    path("sw.js", views.service_worker, name="service_worker"),
    path("manifest.webmanifest", views.web_manifest, name="web_manifest"),
    path("notifications/read-all/", views.notifications_read_all, name="notifications_read_all"),
]
