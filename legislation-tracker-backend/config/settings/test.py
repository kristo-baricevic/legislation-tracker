"""Hermetic defaults for pytest; no local Redis or broker is required."""

from .dev import *  # noqa: F401, F403

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "legislation-tracker-tests",
    }
}
CACHES["congress_coordination"] = CACHES["default"]
CELERY_BROKER_URL = "memory://"
# Each reader's tests select its mode explicitly, independent of the running app.
LLM_CLAIM_READER_ENABLED = False
CELERY_RESULT_BACKEND = "cache+memory://"
