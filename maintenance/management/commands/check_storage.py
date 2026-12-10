"""Storage self-check — can the app actually write to its media store?

The upload path failed for weeks in production because the access key on
the app had been revoked at the storage provider: every request came back
401, every upload came back 500, and nothing in the application said so.
The bucket was reachable the whole time — only the credential was dead.

This command proves the whole path in one call: it writes a small object
through the app's own storage backend, reads it back, and deletes it
again. It works against the object store in production and against the
local disk in development.

    python manage.py check_storage

Exit code 0 when the round-trip succeeds, 1 when it fails.
"""
from __future__ import annotations

import uuid

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.conf import settings
from django.utils import timezone


class Command(BaseCommand):
    help = "Check that the app can write, read and delete in its media storage."

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep",
            action="store_true",
            help="Keep the test object instead of deleting it.",
        )

    def handle(self, *args, **options):
        backend = default_storage.__class__.__name__
        bucket = getattr(settings, "AWS_STORAGE_BUCKET_NAME", "") or "—"
        endpoint = getattr(settings, "AWS_S3_ENDPOINT_URL", "") or "local filesystem"
        domain = getattr(settings, "AWS_S3_CUSTOM_DOMAIN", "") or "—"

        self.stdout.write(f"storage backend : {backend}")
        self.stdout.write(f"bucket          : {bucket}")
        self.stdout.write(f"endpoint        : {endpoint}")
        self.stdout.write(f"public domain   : {domain}")
        self.stdout.write(f"site time       : {timezone.localtime(timezone.now()).strftime('%b %d, %Y %I:%M %p')}")

        key = f"_selftest/storage-check-{uuid.uuid4().hex}.txt"
        payload = b"MMS storage self-check"

        try:
            name = default_storage.save(key, ContentFile(payload))
        except Exception as exc:  # noqa: BLE001 — the command reports every failure
            self.stdout.write(self.style.ERROR(f"write           : FAILED — {type(exc).__name__}: {exc}"))
            raise SystemExit(1)

        try:
            with default_storage.open(name, "rb") as fh:
                read_back = fh.read()
            if read_back != payload:
                self.stdout.write(self.style.ERROR("read            : FAILED — the content does not match"))
                raise SystemExit(1)
            self.stdout.write(self.style.SUCCESS(f"write/read      : OK ({name}, {len(read_back)} bytes)"))
        except SystemExit:
            raise
        except Exception as exc:  # noqa: BLE001
            self.stdout.write(self.style.ERROR(f"read            : FAILED — {type(exc).__name__}: {exc}"))
            raise SystemExit(1)
        finally:
            if not options["keep"]:
                try:
                    default_storage.delete(name)
                    self.stdout.write("delete          : OK")
                except Exception as exc:  # noqa: BLE001
                    self.stdout.write(self.style.WARNING(f"delete          : FAILED — {type(exc).__name__}: {exc}"))

        try:
            url = default_storage.url(name)
            self.stdout.write(f"public url      : {url}")
        except Exception:  # noqa: BLE001
            self.stdout.write("public url      : (not resolvable for this backend)")

        self.stdout.write(self.style.SUCCESS("storage self-check passed"))
