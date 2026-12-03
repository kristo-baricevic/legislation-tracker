"""
Django base settings for legislation-tracker-backend.
All env-based configuration uses django-environ; defaults are for local dev.
"""

from datetime import timedelta
from pathlib import Path

import environ

from apps.ingestion.queues import DIRECT_TASK_QUEUES

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DEBUG=(bool, True),
    DATABASE_URL=(str, f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
    REDIS_URL=(str, "redis://localhost:6379/0"),
    CELERY_BROKER_URL=(str, ""),  # default: use REDIS_URL
)

# Read .env from backend root (same dir as manage.py)
env_file = BASE_DIR / ".env"
if env_file.exists():
    environ.Env.read_env(env_file)

INSECURE_DEFAULT_SECRET_KEY = "change-me-in-production-use-env-at-least-32-bytes"
SECRET_KEY = env("DJANGO_SECRET_KEY", default=INSECURE_DEFAULT_SECRET_KEY)

DEBUG = env("DEBUG")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
FEC_API_KEY = env("FEC_API_KEY", default="")
SIMILARITY_WORK_CONCURRENCY = max(1, env.int("SIMILARITY_WORK_CONCURRENCY", default=1))
RESEARCH_WORK_CONCURRENCY = max(1, env.int("RESEARCH_WORK_CONCURRENCY", default=1))

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    # Third-party
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    # Local apps
    "apps.congress",
    "apps.legislation",
    "apps.changelog",
    "apps.ingestion",
    "apps.accounts",
    "apps.research",
    "apps.campaign_finance",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Database
DATABASES = {"default": env.db()}

# Cache / Redis (used by Celery broker and optional API cache)
REDIS_URL = env("REDIS_URL")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    }
}

CACHES["congress_coordination"] = {
    **CACHES["default"],
    "OPTIONS": {"socket_connect_timeout": 1, "socket_timeout": 1},
}

# Celery
CELERY_BROKER_URL = env("CELERY_BROKER_URL") or REDIS_URL
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"

INGESTION_STAGE_IN_FLIGHT = max(1, env.int("INGESTION_STAGE_IN_FLIGHT", default=2))
CELERY_TASK_ROUTES = {
    **{task: {"queue": queue} for task, queue in DIRECT_TASK_QUEUES.items()},
    "apps.legislation.tasks.schedule_similarity_for_bill": {"queue": "similarity"},
    "apps.legislation.tasks.recompute_similarity_batch": {"queue": "similarity"},
    "apps.legislation.tasks.dispatch_bill_enhancement_attempts": {
        "queue": "enhancements"
    },
    "apps.legislation.tasks.run_bill_enhancement_attempt": {"queue": "enhancements"},
    "apps.legislation.tasks.recover_stale_bill_enhancement_attempts": {
        "queue": "enhancements"
    },
}
# A worker process can disappear after receiving a downstream document, vote,
# or contract task. Acknowledge only after completion and return that delivery
# to the broker when the child process is lost so the pipeline is at-least-once.
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True

# The immutable 2.1 legal-NLP writer stays off until compatible readers ship.
LEGAL_NLP_V21_WRITE_ENABLED = env.bool("LEGAL_NLP_V21_WRITE_ENABLED", default=False)

# Optional user-owned LLM bill enhancements. The feature is off by default and
# configuration is validated before any credential or provider operation.
LLM_ENHANCEMENTS_ENABLED = env.bool("LLM_ENHANCEMENTS_ENABLED", default=False)
LLM_CREDENTIAL_ENCRYPTION_KEYS = env(
    "LLM_CREDENTIAL_ENCRYPTION_KEYS",
    default="",
)
LLM_CREDENTIAL_ACTIVE_KEY_ID = env(
    "LLM_CREDENTIAL_ACTIVE_KEY_ID",
    default="",
)
LLM_ENHANCEMENT_PROVIDER = (
    env("LLM_ENHANCEMENT_PROVIDER", default="openai").strip().lower()
)
LLM_ENHANCEMENT_MODEL = env("LLM_ENHANCEMENT_MODEL", default="gpt-6-luna").strip()
LLM_ENHANCEMENT_REASONING_EFFORT = (
    env(
        "LLM_ENHANCEMENT_REASONING_EFFORT",
        default="none",
    )
    .strip()
    .lower()
)
LLM_ENHANCEMENT_MAX_REQUEST_BYTES = env.int(
    "LLM_ENHANCEMENT_MAX_REQUEST_BYTES",
    default=120000,
)
LLM_ENHANCEMENT_MAX_ESTIMATED_INPUT_TOKENS = env.int(
    "LLM_ENHANCEMENT_MAX_ESTIMATED_INPUT_TOKENS",
    default=100000,
)
LLM_ENHANCEMENT_MAX_OUTPUT_TOKENS = env.int(
    "LLM_ENHANCEMENT_MAX_OUTPUT_TOKENS",
    default=8000,
)
# Entire reader plan is confirmed before any calls; never silently truncate it.
LLM_READER_MAX_OUTPUT_TOKENS = env.int("LLM_READER_MAX_OUTPUT_TOKENS", default=24000)
LLM_READER_OWNED_TOKEN_TARGET = env.int("LLM_READER_OWNED_TOKEN_TARGET", default=0)
LLM_DIAGNOSTIC_RETENTION_DAYS = env.int("LLM_DIAGNOSTIC_RETENTION_DAYS", default=0)
LLM_MULTI_PROVIDER_WRITES_ENABLED = env.bool(
    "LLM_MULTI_PROVIDER_WRITES_ENABLED", default=False
)
LLM_OPENROUTER_EXCLUDED_MODELS = env.list("LLM_OPENROUTER_EXCLUDED_MODELS", default=[])
LLM_OPENROUTER_ADAPTER = env.str("LLM_OPENROUTER_ADAPTER", default="existing")
LLM_READER_MODEL_CAPACITIES = env.json("LLM_READER_MODEL_CAPACITIES", default={})
# Zero derives a finite, confirmable budget from the complete source inventory.
# A positive value remains an explicit operator spending ceiling.
LLM_READER_MAX_CALLS = env.int("LLM_READER_MAX_CALLS", default=0)
LLM_CLAIM_READER_ENABLED = env.bool("LLM_CLAIM_READER_ENABLED", default=True)
LLM_READER_CALLS_PER_DELIVERY = env.int("LLM_READER_CALLS_PER_DELIVERY", default=8)
LLM_ENHANCEMENT_PROVIDER_TIMEOUT_SECONDS = env.int(
    "LLM_ENHANCEMENT_PROVIDER_TIMEOUT_SECONDS",
    default=240,
)
LLM_ENHANCEMENT_RUN_LEASE_SECONDS = env.int(
    "LLM_ENHANCEMENT_RUN_LEASE_SECONDS",
    default=600,
)
LLM_ENHANCEMENT_CREATE_RATE = env(
    "LLM_ENHANCEMENT_CREATE_RATE",
    default="10/hour",
)
LLM_ENHANCEMENT_VALIDATION_RATE = env(
    "LLM_ENHANCEMENT_VALIDATION_RATE",
    default="5/hour",
)
LLM_ENHANCEMENT_ALLOW_INSECURE_HTTP_IN_DEBUG = env.bool(
    "LLM_ENHANCEMENT_ALLOW_INSECURE_HTTP_IN_DEBUG",
    default=False,
)
LLM_ENHANCEMENT_PRODUCTION_TLS_CONFIRMED = env.bool(
    "LLM_ENHANCEMENT_PRODUCTION_TLS_CONFIRMED",
    default=False,
)
LLM_ENHANCEMENT_SECRET_LOG_REDACTION_CONFIRMED = env.bool(
    "LLM_ENHANCEMENT_SECRET_LOG_REDACTION_CONFIRMED",
    default=False,
)
# Internal settings-module marker. Production overrides this to ensure runtime
# gates do not infer deployment mode from DEBUG (which test runners also alter).
LLM_ENHANCEMENT_PRODUCTION_SECURITY_REQUIRED = False
# Dedicated non-production key used only by the explicitly gated evaluation
# management command. It is never read by user request or worker paths.
LLM_ENHANCEMENT_EVALUATION_API_KEY = env(
    "LLM_ENHANCEMENT_EVALUATION_API_KEY",
    default="",
)
# Test-only adapter registration. Production configuration rejects this gate
# even if all transport and encryption settings are otherwise valid.
LLM_ENHANCEMENT_E2E_FAKE_PROVIDER_ENABLED = env.bool(
    "LLM_ENHANCEMENT_E2E_FAKE_PROVIDER_ENABLED",
    default=False,
)

# REST Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.accounts.authentication.CookieJWTAuthentication",
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "config.pagination.BoundedPageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_THROTTLE_RATES": {
        "auth_register": env("AUTH_REGISTER_RATE", default="5/hour"),
        "auth_login": env("AUTH_LOGIN_RATE", default="10/minute"),
        "auth_refresh": env("AUTH_REFRESH_RATE", default="30/hour"),
        "llm_enhancement": LLM_ENHANCEMENT_CREATE_RATE,
        "llm_validation": LLM_ENHANCEMENT_VALIDATION_RATE,
        "bill_search_anon": env("BILL_SEARCH_ANON_RATE", default="30/min"),
        "bill_search_user": env("BILL_SEARCH_USER_RATE", default="120/min"),
        "bill_comparison_anon": env("BILL_COMPARISON_ANON_RATE", default="60/min"),
        "bill_comparison_user": env("BILL_COMPARISON_USER_RATE", default="60/min"),
    },
}

# JWT (Simple JWT)
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=60),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
}

AUTH_ACCESS_COOKIE_NAME = "auth_access"
AUTH_REFRESH_COOKIE_NAME = "auth_refresh"
AUTH_REFRESH_COOKIE_PATH = "/api/auth/session/"
AUTH_COOKIE_SECURE = False
AUTH_COOKIE_SAMESITE = env("AUTH_COOKIE_SAMESITE", default="Lax")
if AUTH_COOKIE_SAMESITE not in {"Lax", "Strict", "None"}:
    raise ValueError("AUTH_COOKIE_SAMESITE must be Lax, Strict, or None")

# Congress.gov API (ingestion)
CONGRESS_API_KEY = env("CONGRESS_API_KEY", default="")
CURRENT_CONGRESS_OVERRIDE = env("CURRENT_CONGRESS_OVERRIDE", default="").strip()
LEGISLATOR_WIKIPEDIA_ENABLED = env.bool("LEGISLATOR_WIKIPEDIA_ENABLED", default=False)

# Official current-Congress committee roster sources. Both are deliberately
# configurable: their publishers occasionally move feeds and an operator must
# be able to redirect a source without a code deployment. Historical roster
# sync is intentionally unsupported because these feeds publish current data.
HOUSE_COMMITTEE_ROSTER_URL = env(
    "HOUSE_COMMITTEE_ROSTER_URL",
    default="https://clerk.house.gov/xml/lists/MemberData.xml",
)
SENATE_COMMITTEE_ROSTER_URL = env(
    "SENATE_COMMITTEE_ROSTER_URL",
    default="https://www.senate.gov/legislative/LIS_MEMBER/cvc_member_data.xml",
)
COMMITTEE_ROSTER_TIMEOUT_SECONDS = env.int(
    "COMMITTEE_ROSTER_TIMEOUT_SECONDS", default=30
)
COMMITTEE_ROSTER_MAX_BYTES = env.int(
    "COMMITTEE_ROSTER_MAX_BYTES", default=2 * 1024 * 1024
)
COMMITTEE_ROSTER_MAX_AGE_DAYS = env.int("COMMITTEE_ROSTER_MAX_AGE_DAYS", default=90)
COMMITTEE_ROSTER_MIN_MEMBER_FRACTION = env.float(
    "COMMITTEE_ROSTER_MIN_MEMBER_FRACTION", default=0.65
)
COMMITTEE_ROSTER_MAX_UNKNOWN_MEMBER_RATIO = env.float(
    "COMMITTEE_ROSTER_MAX_UNKNOWN_MEMBER_RATIO", default=0.0
)
SENATE_ROLL_CALL_MAX_BYTES = env.int(
    "SENATE_ROLL_CALL_MAX_BYTES", default=2 * 1024 * 1024
)

# Document storage — MinIO (S3-compatible, local) or AWS S3; see README
# When USE_LOCAL_DOCUMENT_STORAGE=True, files go to local_media/ (no MinIO/S3 needed).
DOCUMENT_DOWNLOAD_TIMEOUT_SECONDS = env.int(
    "DOCUMENT_DOWNLOAD_TIMEOUT_SECONDS",
    default=120,
)
DOCUMENT_DOWNLOAD_MAX_BYTES = env.int(
    "DOCUMENT_DOWNLOAD_MAX_BYTES",
    default=50 * 1024 * 1024,
)
DOCUMENT_DOWNLOAD_SPOOL_MAX_BYTES = env.int(
    "DOCUMENT_DOWNLOAD_SPOOL_MAX_BYTES",
    default=5 * 1024 * 1024,
)
DOCUMENT_PDF_MAX_PAGES = env.int("DOCUMENT_PDF_MAX_PAGES", default=1000)
DOCUMENT_EXTRACTED_TEXT_MAX_CHARS = env.int(
    "DOCUMENT_EXTRACTED_TEXT_MAX_CHARS",
    default=5_000_000,
)
USE_LOCAL_DOCUMENT_STORAGE = env.bool("USE_LOCAL_DOCUMENT_STORAGE", default=False)
AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID", default="")
AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY", default="")
AWS_STORAGE_BUCKET_NAME = env(
    "AWS_STORAGE_BUCKET_NAME", default="legislation-tracker-documents"
)
AWS_S3_ENDPOINT_URL = env("AWS_S3_ENDPOINT_URL", default="")
AWS_S3_REGION_NAME = env("AWS_S3_REGION_NAME", default="us-east-1")
AWS_DEFAULT_ACL = None
AWS_S3_ADDRESSING_STYLE = env("AWS_S3_ADDRESSING_STYLE", default="path")
AWS_S3_FILE_OVERWRITE = False

if USE_LOCAL_DOCUMENT_STORAGE:
    MEDIA_ROOT = BASE_DIR / "local_media"
    MEDIA_URL = "/media/"
    STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(BASE_DIR / "local_media")},
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }
else:
    STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3boto3.S3Boto3Storage",
        },
        "staticfiles": {
            "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
        },
    }

# CORS: allow explicit deployed app and extension origins only. A blanket
# chrome-extension regex would allow every installed extension to call the API.
CORS_ALLOWED_ORIGINS = env.list(
    "CORS_ALLOWED_ORIGINS",
    default=["http://localhost:3000", "http://127.0.0.1:3000"],
)
CORS_ALLOWED_ORIGIN_REGEXES = env.list("CORS_ALLOWED_ORIGIN_REGEXES", default=[])
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = env.list(
    "CSRF_TRUSTED_ORIGINS",
    default=["http://localhost:3000", "http://127.0.0.1:3000"],
)
CSRF_COOKIE_HTTPONLY = False
CSRF_COOKIE_SAMESITE = AUTH_COOKIE_SAMESITE

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Custom user (must be before first migration that touches auth)
AUTH_USER_MODEL = "accounts.User"
LLM_SOURCE_FIRST_ENABLED = env.bool("LLM_SOURCE_FIRST_ENABLED", default=False)
