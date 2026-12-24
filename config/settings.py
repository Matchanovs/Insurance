"""All settings come from environment variables; see .env.example."""
import os
from pathlib import Path

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    value = os.environ.get(name, "")
    if value != "":
        return value
    if default is None:
        raise ImproperlyConfigured(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return default


def env_bool(name, default=False):
    return env(name, "1" if default else "0").lower() in ("1", "true", "yes", "on")


def env_list(name, default=""):
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


DEBUG = env_bool("DEBUG")
LOCAL_SECRETS = Path("/secrets/dev.env")  # made by docker/entrypoint.sh on a local computer, never on a server
if DEBUG and not os.environ.get("SECRET_KEY") and LOCAL_SECRETS.exists():
    for line in LOCAL_SECRETS.read_text().splitlines():
        name, value = line.split("=", 1)
        os.environ[name] = os.environ.get(name) or value
SECRET_KEY = env("SECRET_KEY")
FIELD_ENCRYPTION_KEYS = env_list("FIELD_ENCRYPTION_KEY")  # first key encrypts, all keys decrypt (rotation)
if not FIELD_ENCRYPTION_KEYS:
    raise ImproperlyConfigured("FIELD_ENCRYPTION_KEY is not set. Run: python scripts/make_env.py")
SITE_URL = env("SITE_URL", "http://localhost:8000").rstrip("/")
# A public demo with invented data (docker/demo.sh): allows seed_demo and shows a warning on every page.
DEMO = env_bool("DEMO")
DEMO_PASSWORD = env("DEMO_PASSWORD", " ").strip()
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost") + ["127.0.0.1"]  # the container's own health check
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "django.contrib.humanize",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "apps.core",
    "apps.tenants",
    "apps.accounts",
    "apps.audit",
    "apps.events",
    "apps.configuration",
    "apps.policies",
    "apps.claims",
    "apps.documents",
    "apps.intake",
    "apps.telegram_bot",
    "apps.checks",
    "apps.protocols",
    "apps.committee",
    "apps.finance",
    "apps.mcp_server",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.audit.middleware.RequestContextMiddleware",
    "apps.accounts.middleware.AccessMiddleware",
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
                "apps.accounts.context.navigation",
                "apps.core.context.demo",
            ],
            "builtins": ["apps.core.templatetags.ui"],
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", "claimsos"),
        "USER": env("POSTGRES_USER", "claimsos"),
        "PASSWORD": env("POSTGRES_PASSWORD"),
        "HOST": env("POSTGRES_HOST", "db"),
        "PORT": env("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REDIS_URL = env("REDIS_URL", "redis://redis:6379/0")
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}
CELERY_BROKER_URL = REDIS_URL
CELERY_TASK_IGNORE_RESULT = True
CELERY_TASK_TIME_LIMIT = 600
CELERY_TASK_SOFT_TIME_LIMIT = 540
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TIMEZONE = "Asia/Tashkent"
EMAIL_POLL_SECONDS = int(env("EMAIL_POLL_SECONDS", "120"))
CELERY_BEAT_SCHEDULE = {
    "outbox": {"task": "apps.events.tasks.dispatch_outbox", "schedule": 15, "options": {"expires": 15}},
    "mail": {"task": "apps.intake.tasks.poll_mailboxes", "schedule": EMAIL_POLL_SECONDS,
             "options": {"expires": EMAIL_POLL_SECONDS}},
    "reminders": {"task": "apps.telegram_bot.tasks.send_due_reminders", "schedule": crontab(minute=10)},
}

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{n}"}
    for n in ("UserAttributeSimilarityValidator", "CommonPasswordValidator", "NumericPasswordValidator")
] + [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    }
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_AGE = 60 * int(env("SESSION_MINUTES", "30"))
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True
# Two-step login for administrators. Off by default for local use, on in production.
REQUIRE_ADMIN_2FA = env_bool("REQUIRE_ADMIN_2FA", not DEBUG)
OTP_TOTP_ISSUER = "ClaimsOS"

LANGUAGE_CODE = "uz"
TIME_ZONE = "Asia/Tashkent"
USE_I18N = True
USE_TZ = True
FORMAT_MODULE_PATH = ["config.formats"]

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}
# Uploaded documents. Never served directly: only through permission-checked views with short-lived signed links.
MEDIA_ROOT = Path(env("MEDIA_ROOT", str(BASE_DIR / "media")))
MAX_UPLOAD_MB = int(env("MAX_UPLOAD_MB", "20"))
DATA_UPLOAD_MAX_MEMORY_SIZE = MAX_UPLOAD_MB * 1024 * 1024
FILE_URL_SECONDS = 600

ALLOW_PRIVATE_MAIL_HOSTS = env_bool("ALLOW_PRIVATE_MAIL_HOSTS", DEBUG)  # an IMAP server inside your own network
TELEGRAM_API = env("TELEGRAM_API", "https://api.telegram.org").rstrip("/")
TELEGRAM_MODE = env("TELEGRAM_MODE", "polling")  # polling (bot service) or webhook (needs a public https address)

TRUST_PROXY = env_bool("TRUST_PROXY")  # only behind our own Caddy, which overwrites X-Forwarded-For
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "SAMEORIGIN"
if TRUST_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if SITE_URL.startswith("https://"):
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_SSL_REDIRECT = True
    SECURE_REDIRECT_EXEMPT = [r"^healthz$"]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    # these log full URLs, which contain the Telegram bot token
    "loggers": {"httpx": {"level": "WARNING"}, "aiogram.event": {"level": "WARNING"}},
}

SENTRY_DSN = env("SENTRY_DSN", " ").strip()
if SENTRY_DSN:
    import sentry_sdk

    sentry_sdk.init(dsn=SENTRY_DSN, send_default_pii=False, include_local_variables=False,
                    max_request_body_size="never", traces_sample_rate=0)
