#!/usr/bin/env bash
# MMS entrypoint — runs once per container start.
# Responsibilities:
#   1. Wait for PostgreSQL to be reachable (with bounded retry).
#   2. Run `migrate` to bring the schema up to date.
#   3. Run `collectstatic` to refresh /app/staticfiles.
#   4. Optionally create the first superuser (idempotent).
#   5. `exec` the CMD passed by docker (default: gunicorn).
#
# Note: Demo data is NOT auto-seeded. After first boot, run:
#     docker compose exec web python manage.py seed_demo --full

set -euo pipefail

DB_HOST="${DB_HOST:-db}"
DB_PORT="${DB_PORT:-5432}"
DB_USER="${DB_USER:-mms_user}"
DB_NAME="${DB_NAME:-mms_db}"

# ─── 1. Wait for DB ──────────────────────────────────────────────────────────
# Resolve host/port/user/password/dbname from either DB_* vars (compose/local)
# or DATABASE_URL (CranL auto-injects when DB is connected to the app).
# This matches settings.py _get_db_config().
if [ -n "${DATABASE_URL:-}" ]; then
    _DB_HOST="${DATABASE_URL#*@}"
    _DB_HOST="${_DB_HOST%%/*}"
    _DB_HOST="${_DB_HOST%%:*}"
    _DB_PORT="${DATABASE_URL#*@}"
    _DB_PORT="${_DB_PORT#*:}"
    _DB_PORT="${_DB_PORT%%/*}"
    _DB_USER="${DATABASE_URL#*://}"
    _DB_USER="${_DB_USER%%:*}"
    _DB_PASS="${DATABASE_URL#*://}"
    _DB_PASS="${_DB_PASS#*:}"
    _DB_PASS="${_DB_PASS%%@*}"
    _DB_NAME="${DATABASE_URL##*/}"
    _DB_NAME="${_DB_NAME%%\?*}"
else
    _DB_HOST="${DB_HOST:-db}"
    _DB_PORT="${DB_PORT:-5432}"
    _DB_USER="${DB_USER:-mms_user}"
    _DB_PASS="${DB_PASSWORD:-}"
    _DB_NAME="${DB_NAME:-mms_db}"
fi
echo "[entrypoint] Waiting for PostgreSQL at ${_DB_HOST}:${_DB_PORT} (db=${_DB_NAME}, user=${_DB_USER})..."

WAITED=0
MAX_WAIT=30
until python - <<PY 2>/dev/null
import os, sys
try:
    import psycopg2
except ImportError:
    sys.exit("psycopg2 is required in the image")
psycopg2.connect(
    host="${_DB_HOST}",
    port=int("${_DB_PORT}"),
    user="${_DB_USER}",
    password="${_DB_PASS}",
    dbname="${_DB_NAME}",
    connect_timeout=2,
).close()
PY
do
    WAITED=$((WAITED + 1))
    if [ "$WAITED" -ge "$MAX_WAIT" ]; then
        echo "[entrypoint] ERROR: PostgreSQL not reachable after ${MAX_WAIT}s." >&2
        exit 1
    fi
    sleep 1
done
echo "[entrypoint] PostgreSQL is up (waited ${WAITED}s)."

# ─── 2. Migrations ──────────────────────────────────────────────────────────
# The migration runs while holding a PostgreSQL advisory lock, so when
# several instances boot at the same time (a deploy with more than one
# worker/instance) exactly one of them migrates and the others wait for
# it instead of racing each other.
echo "[entrypoint] Running database migrations (serialised by advisory lock)..."
python - <<'PY'
import os
import sys
import time

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mms.settings")

import django

django.setup()

from django.core.management import call_command
from django.db import connection

# Any stable 63-bit integer works; it only has to be the same for every
# MMS instance.
LOCK_ID = 7263140217
WAIT_SECONDS = 300

deadline = time.time() + WAIT_SECONDS
with connection.cursor() as cur:
    while True:
        cur.execute("SELECT pg_try_advisory_lock(%s)", [LOCK_ID])
        if cur.fetchone()[0]:
            print("[entrypoint] migration lock acquired.")
            break
        if time.time() > deadline:
            print(
                "[entrypoint] ERROR: timed out waiting for the migration lock.",
                file=sys.stderr,
            )
            sys.exit(1)
        print("[entrypoint] another instance is migrating — waiting...")
        time.sleep(2)
    call_command("migrate", interactive=False, verbosity=1)
PY

# ─── 3. Static files ────────────────────────────────────────────────────────
echo "[entrypoint] Collecting static files..."
python manage.py collectstatic --noinput

# ─── 4. Optional superuser ───────────────────────────────────────────────────
if [ "${MMS_CREATE_SUPERUSER:-0}" = "1" ]; then
    echo "[entrypoint] MMS_CREATE_SUPERUSER=1 — checking for existing superuser..."
    python - <<'PY'
import os
import django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mms.settings")
django.setup()
from django.contrib.auth import get_user_model
User = get_user_model()
if User.objects.filter(is_superuser=True).exists():
    print("[entrypoint] A superuser already exists; skipping creation.")
else:
    username = os.environ.get("DJANGO_SUPERUSER_USERNAME", "admin")
    email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "")
    password = os.environ.get("DJANGO_SUPERUSER_PASSWORD", "")
    if not password:
        print("[entrypoint] ERROR: MMS_CREATE_SUPERUSER=1 but DJANGO_SUPERUSER_PASSWORD is empty.", flush=True)
        raise SystemExit(1)
    User.objects.create_superuser(username=username, email=email, password=password)
    print(f"[entrypoint] Created superuser '{username}' (email={email!r}). Change the password on first login.")
PY
else
    echo "[entrypoint] MMS_CREATE_SUPERUSER != 1 — skipping superuser creation."
fi

# ─── 5. Hand off to CMD ─────────────────────────────────────────────────────
# If the first arg is `gunicorn`, rebuild the arg list to substitute
# `--workers <literal>` with the value of $GUNICORN_WORKERS (default 3).
# The input is the CMD array from compose; output is the same array with
# the workers count replaced. If the operator never passed `--workers`,
# the value still gets appended so gunicorn picks it up.
if [ "${1:-}" = "gunicorn" ]; then
    WORKERS="${GUNICORN_WORKERS:-3}"
    new_args=(gunicorn)
    i=1
    found_workers=0
    while [ $i -lt $# ]; do
        i=$((i + 1))
        arg="${!i}"
        if [ "$arg" = "--workers" ]; then
            new_args+=("--workers" "$WORKERS")
            i=$((i + 1))  # skip the literal value
            found_workers=1
        else
            new_args+=("$arg")
        fi
    done
    if [ "$found_workers" = "0" ]; then
        new_args+=("--workers" "$WORKERS")
    fi
    set -- "${new_args[@]}"
fi

echo "[entrypoint] Handing off to: $*"
exec "$@"
