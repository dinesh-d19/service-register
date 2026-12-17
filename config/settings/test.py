import tempfile
from pathlib import Path

from .base import *  # noqa: F403
from .base import DATABASES

# A real file, not Django's shared-cache in-memory default: its locking differs (SQLITE_LOCKED,
# busy timeout ignored), so the concurrency tests would not match production.
DATABASES["default"]["TEST"] = {"NAME": str(Path(tempfile.gettempdir()) / "fzservice-test.sqlite3")}

DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost"]
# Fast hashing keeps the test suite quick; never use outside tests.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
AXES_ENABLED = False
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
PUSH_IN_BACKGROUND = False  # tests check what was sent, straight away
