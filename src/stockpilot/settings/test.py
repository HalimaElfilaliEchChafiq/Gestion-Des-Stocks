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
# As in the Docker stack, where sessions come from the cache.
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"
# The same results with any .env file.
COMPANY_NAME = "Norda Supply"
CURRENCY = "MAD"
TIME_ZONE = "Africa/Casablanca"
API_RATE = "1200/m"
METRICS_TOKEN = "metrics-token-for-tests"  # noqa: S105
ASSISTANT_PROVIDER = "builtin"
FORECAST_MODEL = "blend"
FORECAST_PROCESSES = 1
