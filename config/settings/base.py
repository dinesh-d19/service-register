"""Settings shared by every environment. Environment-specific files import * from here."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured(f"Environment variable {name} is required")
    return value


def env_bool(name, default=False):
    return env(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


SECRET_KEY = env("DJANGO_SECRET_KEY", required=True)
DEBUG = False
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.forms",
    "simple_history",
    "django_htmx",
    "axes",
    "core",
    "accounts",
    "masters",
    "service",
    "reports",
]

AUTH_USER_MODEL = "accounts.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Every page needs a signed-in user unless the view is marked @login_not_required.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    # An HTMX request answered by a redirect: a refresh (same page) or a full-page move.
    "core.middleware.HtmxRedirectMiddleware",
    # Signed-in pages are never shown from the browser's cache (Back shows current data).
    "core.middleware.FreshPagesMiddleware",
    # Records which user made each change in the simple-history audit tables.
    "simple_history.middleware.HistoryRequestMiddleware",
    # Must stay last (django-axes requirement).
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.navigation",
            ],
            "builtins": ["core.templatetags.ui"],
        },
    },
]

# ponytail: SQLite, one writer at a time (IMMEDIATE + WAL; readers never block). Fine for a
# handful of staff; move to Postgres if write concurrency ever matters.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": env("SQLITE_PATH", BASE_DIR / "db.sqlite3"),
        "OPTIONS": {
            # Every atomic() takes the write lock up front, so select_for_update() (a no-op on
            # SQLite) is not needed for gap-free numbers and the job-row checks.
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
        },
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Every form field renders through templates/components/field.html (Tailwind styling).
FORM_RENDERER = "core.forms.AppFormRenderer"
MESSAGE_TAGS = {40: "error"}

# --- Authentication -------------------------------------------------------
AUTHENTICATION_BACKENDS = [
    # Must be first so locked-out users are rejected before the password check.
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "login"

# Stay signed in until "Log out" (14 Oct 2026): a persistent cookie that survives closing the
# browser, renewed on every request, so it only lapses after a year without opening the app.
SESSION_COOKIE_AGE = int(env("SESSION_IDLE_HOURS", "8760")) * 3600
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = False

# Lock a username+IP pair for 30 minutes after 5 wrong passwords.
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 0.5  # hours
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = "registration/locked.html"

# --- Locale ---------------------------------------------------------------
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# --- Static & media -------------------------------------------------------
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = env("STATIC_ROOT", BASE_DIR / "staticfiles")
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {
        # These two log every PDF render step at INFO; keep only their warnings.
        "weasyprint": {"level": "WARNING"},
        "fontTools": {"level": "WARNING"},
    },
}

# Company details printed on the job sheet header. Blank lines are simply left out, so the
# sheet never shows made-up details — set these in .env.
COMPANY = {
    "name": env("FZ_COMPANY_NAME", "Acme"),
    "unit": env("FZ_COMPANY_UNIT", "Acme Service Workshop • Head Office"),
    "address": env("FZ_COMPANY_ADDRESS", ""),
    "phone": env("FZ_COMPANY_PHONE", ""),
    "email": env("FZ_COMPANY_EMAIL", ""),
    "website": env("FZ_COMPANY_WEBSITE", ""),
}

# --- Browser push notifications (Web Push, 15 Oct 2026) -------------------------------------
# A VAPID key pair identifies this server to the browsers' push services; make one with
# `python manage.py vapid_keys`. Empty = device alerts off (the in-app bell still works).
# Browsers only allow push on HTTPS (or localhost), so phones use FZ_PUBLIC_URL for it.
VAPID_PUBLIC_KEY = env("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = env("VAPID_PRIVATE_KEY", "")
FZ_PUBLIC_URL = env("FZ_PUBLIC_URL", "")
VAPID_SUBJECT = env("VAPID_SUBJECT", FZ_PUBLIC_URL or "https://localhost")
# Pushes go out after the step is saved, on a background thread, so nobody waits for them.
PUSH_IN_BACKGROUND = True
