"""Settings for the test suite."""

from .base import *  # noqa: F403
from .base import HUEY, env

DEBUG = False
SECRET_KEY = "test-key-only-used-by-the-automated-tests-0123456789-abcdef"  # noqa: S105
ALLOWED_HOSTS = ["*"]
DATABASES = {"default": env.db_url("TEST_DATABASE_URL", default="sqlite://:memory:")}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
HUEY = HUEY | {"immediate": True}
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
ASSISTANT_PROVIDER = "builtin"
FORECAST_MODEL = "blend"
FORECAST_PROCESSES = 1
