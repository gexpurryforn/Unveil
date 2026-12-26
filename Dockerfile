FROM python:3.11-slim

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

EXPOSE 8000

# Dev-grade server for the M1 scaffold; production hardening (gunicorn,
# static handling, TLS termination) is tracked for M7 in docs/roadmap.md.
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py import_seed && python manage.py runserver 0.0.0.0:8000"]
