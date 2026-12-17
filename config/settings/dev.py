from .base import *  # noqa: F403
from .base import INSTALLED_APPS, MIDDLEWARE, env_bool

DEBUG = True
# Phones on the office LAN hit the dev server by IP, so accept any host in dev only.
ALLOWED_HOSTS = ["*"]

# Opt-in: set DJANGO_DEBUG_TOOLBAR=true in .env to see the SQL panel (spotting N+1 queries).
if env_bool("DJANGO_DEBUG_TOOLBAR", False):
    INSTALLED_APPS += ["debug_toolbar"]
    MIDDLEWARE.insert(0, "debug_toolbar.middleware.DebugToolbarMiddleware")
    DEBUG_TOOLBAR_CONFIG = {
        # Skip HTMX partials. Checks the header directly: runs before HtmxMiddleware.
        "SHOW_TOOLBAR_CALLBACK": lambda request: "HTTP_HX_REQUEST" not in request.META,
        "SHOW_COLLAPSED": True,
    }
