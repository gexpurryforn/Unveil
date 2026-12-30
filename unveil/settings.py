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
    # Slow-request observability wraps everything so timing includes the
    # full request lifecycle. It only logs; it never blocks a view.
    "core.middleware.SlowRequestLogMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    # Global per-IP rate limit + request-size enforcement. Placed before
    # CSRF so flood traffic is rejected before heavier processing. Per-user
    # endpoint limits live at the view layer (they need request.user).
    "core.middleware.RateLimitMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

# Trust X-Forwarded-For only when explicitly enabled AND running behind a
# reverse proxy that overwrites client-supplied XFF headers. Default off so
# a direct deployment cannot have its rate-limit identity spoofed.
USE_X_FORWARDED_FOR = os.environ.get("UNVEIL_USE_X_FORWARDED_FOR", "0") == "1"

# Test runner resets in-memory rate-limit state between tests so counters
# never leak across the session (shared test-client IP, repeated pks).
TEST_RUNNER = "unveil.test_runner.UnveilTestRunner"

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

# M9 (A-4 ruling): built-in HTTPS enforcement is OPT-IN and requires the
# reverse proxy to set X-Forwarded-Proto. Enabling SECURE_SSL_REDIRECT
# without the proxy header would redirect-loop behind a TLS-terminating
# proxy (Django sees the request as plain http). Unset = the historical
# behavior: HSTS only, TLS termination is the proxy's responsibility
# (documented in .env.example + docs/production-readiness.md).
if os.environ.get("UNVEIL_TRUST_PROXY_SSL", "0") == "1":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True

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
# M9 S-5: prod defaults to TLS-on + the 587 submission port — outbound
# identity letters must not traverse plaintext SMTP unless the operator
# explicitly opts out. Dev defaults are unchanged (port 25, no TLS:
# localhost relays). Both remain env-overridable.
_DEFAULT_EMAIL_PORT = "587" if IS_PROD else "25"
_DEFAULT_EMAIL_TLS = "1" if IS_PROD else "0"
try:
    EMAIL_PORT = int(os.environ.get("UNVEIL_EMAIL_PORT", _DEFAULT_EMAIL_PORT))
except ValueError as exc:
    raise RuntimeError("UNVEIL_EMAIL_PORT must be an integer") from exc
EMAIL_HOST_USER = os.environ.get("UNVEIL_EMAIL_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("UNVEIL_EMAIL_PASSWORD", "")
EMAIL_USE_TLS = os.environ.get("UNVEIL_EMAIL_USE_TLS", _DEFAULT_EMAIL_TLS) == "1"
DEFAULT_FROM_EMAIL = os.environ.get("UNVEIL_EMAIL_FROM", "webmaster@localhost")
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Optional Have I Been Pwned k-anonymity breach lookup (M4). Not required;
# the breach adapter skips gracefully when unset. Never send raw email to
# HIBP — only the first 5 hex chars of the SHA-1 hash (k-anonymity; M9
# S-11 doc correction — the code has always used 5).
UNVEIL_HIBP_API_KEY = os.environ.get("UNVEIL_HIBP_API_KEY", "")

# ---------------------------------------------------------------------------
# Rate limiting & abuse prevention (see docs/security/rate-limiting-threat-model.md)
#
# All limits are read from the environment by core/rate_limit.py at request
# time, so self-hosters configure them without touching source code. Values
# below are the built-in defaults; unset means "use the default".
#
#   UNVEIL_RATE_LIMIT_SIGNUP_PER_HOUR                 (default 5)    signups / IP / hour
#   UNVEIL_RATE_LIMIT_LOGIN_PER_HOUR                  (default 20)   login attempts / IP / hour
#   UNVEIL_RATE_LIMIT_LOGIN_ACCOUNT_PER_HOUR          (default 10)   FAILED logins / account / hour
#   UNVEIL_RATE_LIMIT_PASSWORD_RESET_PER_HOUR         (default 3)    reset emails / IP / hour
#   UNVEIL_RATE_LIMIT_PASSWORD_RESET_CONFIRM_PER_HOUR (default 5)    reset confirm POSTs / IP / hour
#   UNVEIL_RATE_LIMIT_PASSWORD_CHANGE_PER_HOUR        (default 10)   password change POSTs / user / hour
#   UNVEIL_RATE_LIMIT_ACCOUNT_DELETE_PER_HOUR         (default 5)    account deletion POSTs / user / hour
#   UNVEIL_RATE_LIMIT_SCAN_PER_HOUR                   (default 10)   discovery scans / user / hour
#   UNVEIL_RATE_LIMIT_REMOVAL_REQUEST_PER_HOUR        (default 10)   removal requests / user / hour
#   UNVEIL_RATE_LIMIT_SUBMISSION_PER_HOUR             (default 20)   approvals+confirms / user / hour
#   UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR        (default 10)   mailbox connect + OAuth / user / hour
#   UNVEIL_RATE_LIMIT_MAILBOX_POLL_PER_HOUR           (default 24)   mailbox polls / user / hour
#   UNVEIL_RATE_LIMIT_EMAIL_PER_USER_PER_HOUR         (default 20)   outbound emails / user / hour
#   UNVEIL_RATE_LIMIT_EMAIL_GLOBAL_PER_HOUR           (default 100)  outbound emails / ALL users / hour
#   UNVEIL_RATE_LIMIT_GLOBAL_PER_MINUTE               (default 200)  all requests / IP / minute
#   UNVEIL_MAX_REQUEST_SIZE                           (default 1048576)  request body bytes
#   UNVEIL_MAX_PENDING_JOBS                           (default 100)  pending jobs / user
#   UNVEIL_SLOW_REQUEST_SECONDS                       (default 10)   log threshold
#   UNVEIL_USE_X_FORWARDED_FOR                        (default 0)    trust XFF header
#
# Enforcement is DATABASE-BACKED by default (M7): counters live in the
# RateLimitEntry table — SQLite in development, PostgreSQL in production —
# so every worker and process enforces the same limits. There is no
# in-memory-only default that silently fails across workers. The in-memory
# RateLimiter stays available as an explicit single-instance opt-in via
# core.rate_limit.set_rate_limiter(). If the rate-limit table is
# unreachable, enforcement FAILS CLOSED (requests are blocked), never
# silently disabled. No paid infrastructure, Redis, or third-party API is
# required.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Mailbox integration (M8 — see docs/research/m8-imap-research.md and
# docs/superpowers/specs/2026-12-28-imap-mailbox-integration-design.md)
#
# All optional. Read from the environment at request/poll time.
#
#   UNVEIL_OAUTH_GOOGLE_CLIENT_ID / _SECRET       enable Gmail OAuth2
#                                                 connections (hidden in UI
#                                                 when unset)
#   UNVEIL_OAUTH_MICROSOFT_CLIENT_ID / _SECRET    enable Outlook OAuth2
#                                                 connections (Outlook has
#                                                 NO app-password path:
#                                                 Microsoft requires OAuth2
#                                                 for IMAP since 2024-09-16)
#   UNVEIL_MAIL_POLL_INTERVAL_MINUTES (default 15)  per-connection reschedule
#   UNVEIL_IMAP_TIMEOUT_SECONDS     (default 30)   socket timeout for polls
#   UNVEIL_RATE_LIMIT_MAILBOX_CONNECT_PER_HOUR (default 10)
#
# Registering the OAuth clients: create OAuth client IDs in the Google
# Cloud / Microsoft Entra portals with redirect URI
# <public-base>/mailbox/oauth/<provider>/callback/ — see the design doc.
# OAuth tokens and app passwords are stored encrypted (AES-256-GCM,
# AAD-bound per user+connection); key rotation behaves like profile
# ciphertext rotation (not implemented project-wide yet).
#
# Honesty label: OAuth2 + app-password paths are implemented and
# synthetically tested, NOT live-verified (live testing requires a
# dedicated test mailbox + owner authorization).
# ---------------------------------------------------------------------------
