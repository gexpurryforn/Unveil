# M9 S-4 (R2): production-grade image — pinned base tag, non-root
# runtime, gunicorn WSGI server, liveness probe. Digest pinning of the
# base image is a follow-up (needs registry access at audit time; the
# tag is Dependabot-monitored via .github/dependabot.yml).
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Explicit whitelist copy — never `COPY . .` (would bake .env/db.sqlite3
# into image layers; see .dockerignore as second line of defence).
COPY manage.py .
COPY core ./core
COPY unveil ./unveil
COPY data ./data

# M9 S-4: never run as root. The instance dir is the sqlite volume mount
# point in docker-compose.yml; named volumes inherit this ownership on
# first use.
RUN useradd --create-home --uid 10001 unveil \
    && mkdir -p /app/instance \
    && chown -R unveil:unveil /app/instance
USER unveil

EXPOSE 8000

# Liveness probe: /healthz is rate-limit-exempt and returns "ok".
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status==200 else 1)"

# M9 S-4 (R2): gunicorn — Django's runserver is documented
# not-for-production. Migrations + the idempotent seed run at entrypoint;
# the compose scheduler service (same image, tick command) shares the
# database. UNVEIL_WEB_WORKERS tunes concurrency (default 2): multi-
# worker is safe by design — rate-limit counters are database-backed
# (M7) and job claims are atomic conditional UPDATEs (M5).
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py import_seed && exec gunicorn unveil.wsgi:application --bind 0.0.0.0:8000 --workers ${UNVEIL_WEB_WORKERS:-2} --timeout 60 --access-logfile - --error-logfile -"]