from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from accounts.views import SignInView, home
from core.views import favicon
from service.views.desk import search

urlpatterns = [
    path("", home, name="home"),
    path("login/", SignInView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path(
        "account/password/",
        auth_views.PasswordChangeView.as_view(success_url="/"),
        name="password_change",
    ),
    path("search/", search, name="search"),
    path("users/", include("accounts.urls")),
    path("masters/", include("masters.urls")),
    path("reports/", include("reports.urls")),
    path("", include("service.urls")),
    path("", include("core.urls")),
    path("admin/", admin.site.urls),
    # Browsers ask for /favicon.ico on their own (PDF tabs, bookmarks): the technician icon.
    path("favicon.ico", favicon),
]

if settings.DEBUG and "debug_toolbar" in settings.INSTALLED_APPS:
    urlpatterns += [path("__debug__/", include("debug_toolbar.urls"))]
