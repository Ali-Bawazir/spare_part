"""Django settings shim for MMS verification runs.

Import this instead of ``mms.settings`` so a verification run never touches
the repository's tracked ``db.sqlite3`` or ``media/`` directory:

    DJANGO_SETTINGS_MODULE=verify_settings \\
    PYTHONPATH=<this directory>:<repo root> \\
    python3 manage.py migrate

It forces DEBUG on (the demo seed refuses to run otherwise and static/media
are served by the dev server), points the database at
``$MMS_VERIFY_DIR/db.sqlite3`` and media at ``$MMS_VERIFY_DIR/media``.

Required environment:
    MMS_VERIFY_DIR   absolute path of the disposable run directory
"""

import os
from pathlib import Path

RUN_DIR = Path(os.environ["MMS_VERIFY_DIR"]).resolve()
RUN_DIR.mkdir(parents=True, exist_ok=True)

# Must be set before importing mms.settings: it reads them at import time.
os.environ.setdefault("DEBUG", "1")
os.environ.setdefault("SECRET_KEY", "mms-verify-only-not-a-real-secret")
os.environ.setdefault("ALLOWED_HOSTS", "127.0.0.1,localhost")
os.environ.setdefault("MMS_USE_SQLITE", "1")

from mms.settings import *  # noqa: F401,F403  (Django settings modules are star-imported)

# mms.settings resolved DATABASES to BASE_DIR/db.sqlite3 because of
# MMS_USE_SQLITE=1. Redirect it to the disposable run directory so the
# repository's tracked database file is never opened.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(RUN_DIR / "db.sqlite3"),
    }
}

MEDIA_ROOT = str(RUN_DIR / "media")
MEDIA_URL = "/media/"

# Django logs every SQL statement when DEBUG is on, which drowns the
# harness output. Keep the django logger at WARNING for the run.
LOGGING["loggers"]["django"]["level"] = "WARNING"
