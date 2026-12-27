import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

# Fail-closed: an unset or unknown environment is production. Dev
# conveniences (DEBUG, known fallback secrets, any-host) require an
# explicit UNVEIL_ENV=dev.
ENV = os.environ.get("UNVEIL_ENV", "prod").strip().lower()
if ENV not in ("dev", "prod"):
    raise RuntimeError("UNVEIL_ENV must be 'dev' or 'prod'")
IS_PROD = ENV != "dev"

SECRET_KEY = os.environ.get("UNVEIL_SECRET_KEY", "")
if IS_PROD:
    if len(SECRET_KEY) < 32:
        raise RuntimeError(
            "UNVEIL_SECRET_KEY must be set (min. 32 chars) when UNVEIL_ENV=prod"
        )
    if SECRET_KEY == "dev-only-insecure-key-change-me" or len(set(SECRET_KEY)) < 16:
        raise RuntimeError("UNVEIL_SECRET_KEY is too weak in prod")
else:
    SECRET_KEY = SECRET_KEY or "dev-only-insecure-key-change-me"

if IS_PROD:
    from core.crypto import VaultError, ensure_key_configured

    try:
        ensure_key_configured()
    except VaultError as exc:
        raise RuntimeError(f"UNVEIL_MASTER_KEY: {exc}") from exc

DEBUG = not IS_PROD

_raw_hosts = os.environ.get("UNVEIL_ALLOWED_HOSTS", "")
ALLOWED_HOSTS = [h.strip() for h in _raw_hosts.split(",") if h.strip()]
if IS_PROD:
    if not ALLOWED_HOSTS:
        ALLOWED_HOSTS = ["localhost"]
    if "*" in ALLOWED_HOSTS:
        raise RuntimeError("UNVEIL_ALLOWED_HOSTS must not contain '*' in prod")
elif not ALLOWED_HOSTS:
    ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    # Project app first so its registration templates override the admin's.
    "core",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "unveil.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "unveil.wsgi.application"
ASGI_APPLICATION = "unveil.asgi.application"

DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
LANGUAGES = [
    ("en", "English"),
]
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/accounts/login/"

SESSION_COOKIE_SECURE = IS_PROD
CSRF_COOKIE_SECURE = IS_PROD
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SECURE_HSTS_SECONDS = 63072000 if IS_PROD else 0

# Outbound mail (password reset etc.): SMTP when UNVEIL_EMAIL_HOST is set
# (or in prod), console backend otherwise. Without SMTP configured,
# password-reset mail is NOT delivered — see docs/security/threat-model.md.
if os.environ.get("UNVEIL_EMAIL_BACKEND"):
    EMAIL_BACKEND = os.environ["UNVEIL_EMAIL_BACKEND"]
elif os.environ.get("UNVEIL_EMAIL_HOST") or IS_PROD:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
EMAIL_HOST = os.environ.get("UNVEIL_EMAIL_HOST", "localhost")
try:
    EMAIL_PORT = int(os.environ.get("UNVEIL_EMAIL_PORT", "25"))
except ValueError as exc:
    raise RuntimeError("UNVEIL_EMAIL_PORT must be an integer") from exc
EMAIL_HOST_USER = os.environ.get("UNVEIL_EMAIL_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("UNVEIL_EMAIL_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("UNVEIL_EMAIL_USE_TLS", "0") == "1"
DEFAULT_FROM_EMAIL = os.environ.get("UNVEIL_EMAIL_FROM", "webmaster@localhost")
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Optional Have I Been Pwned k-anonymity breach lookup (M4). Not required;
# the breach adapter skips gracefully when unset. Never send raw email to
# HIBP — only the first 6 hex chars of the SHA-1 hash (k-anonymity).
UNVEIL_HIBP_API_KEY = os.environ.get("UNVEIL_HIBP_API_KEY", "")
