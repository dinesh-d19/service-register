from .base import *  # noqa: F403
from .base import DATABASES, env, env_bool

DEBUG = False
# No default in prod: a missing path must fail loudly, not start on a new empty database.
DATABASES = {"default": {**DATABASES["default"], "NAME": env("SQLITE_PATH", required=True)}}

# nginx sits in front of gunicorn and passes the real client IP / scheme.
USE_X_FORWARDED_HOST = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
AXES_IPWARE_PROXY_COUNT = 1
AXES_IPWARE_META_PRECEDENCE_ORDER = ["HTTP_X_FORWARDED_FOR", "REMOTE_ADDR"]

# Office LAN runs plain HTTP; set DJANGO_HTTPS=true once the app moves behind TLS (cloud).
HTTPS = env_bool("DJANGO_HTTPS", False)
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS
SECURE_SSL_REDIRECT = HTTPS
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30 if HTTPS else 0
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_HTTPONLY = True

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
}

ADMINS = [("Admin", email) for email in [env("DJANGO_ADMIN_EMAIL", "")] if email]
