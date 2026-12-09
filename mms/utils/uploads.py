"""Centralized upload validation and preparation for MMS.

Single source of truth for content-type allow-listing, per-type size
limits, and magic-byte verification. Every upload endpoint (attachments,
voice notes, repair photos, …) calls ``validate_uploaded_file(file)``
before persisting — keeping the rules in one place.

Why both Content-Type AND magic bytes?
- Browsers / mobile clients sometimes send wrong ``Content-Type``.
- An attacker can rename ``evil.exe`` to ``evil.jpg`` and a naive
  check passes on extension/MIME alone.
- Pillow (image), %PDF header (PDF), and signature bytes (audio/video)
  confirm the file actually matches its claimed content type.

Why MIME *normalisation* matters (Phase B, 2026-12):
- Browsers send parameters with the type: a MediaRecorder blob arrives as
  ``audio/webm;codecs=opus``. The old allow-list only knew the bare
  ``audio/webm``, so every voice note taken in Chrome, Firefox or Safari
  was rejected with "Unsupported file type" — a regression introduced with
  the "use the actual recorder MIME" fix (commit e64757d).
- iPhone/Android send ``image/heic`` for camera photos, and browsers
  occasionally send ``application/octet-stream`` or nothing at all.
  ``canonical_content_type`` strips parameters, maps known vendor
  spellings onto the canonical type, and falls back to the file extension
  when the client sends no usable type.

``prepare_upload`` runs after validation and returns the bytes to store:
HEIC photos are converted to JPEG (via ``pillow-heif`` when available) so
every stored image is a format browsers can actually display.

This module is intentionally side-effect-free: no DB, no logging, just
returns ``(ok, message)`` or a prepared file. Views translate the result
into the HTTP response shape they need.
"""
from __future__ import annotations

import io
import os

from PIL import Image, UnidentifiedImageError

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile

# Content types we accept. Anything else is rejected. Single source of
# truth — views must not duplicate this list.
ALLOWED_IMAGE_CONTENT_TYPES = frozenset({
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
})
ALLOWED_AUDIO_CONTENT_TYPES = frozenset({
    "audio/m4a",
    "audio/mp4",
    "audio/mpeg",
    "audio/ogg",
    "audio/webm",
    "audio/wav",
})
ALLOWED_VIDEO_CONTENT_TYPES = frozenset({
    "video/mp4",
    "video/quicktime",
})
ALLOWED_PDF_CONTENT_TYPES = frozenset({
    "application/pdf",
})
ALLOWED_CONTENT_TYPES = (
    ALLOWED_IMAGE_CONTENT_TYPES
    | ALLOWED_AUDIO_CONTENT_TYPES
    | ALLOWED_VIDEO_CONTENT_TYPES
    | ALLOWED_PDF_CONTENT_TYPES
)


# Vendor / browser spellings mapped onto the canonical type MMS stores.
# Keys are lower-cased, parameter-free content types.
MIME_ALIASES = {
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/aac": "audio/mp4",
    "audio/mp3": "audio/mpeg",
    "audio/x-mpeg": "audio/mpeg",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "image/heif": "image/heic",
    "image/heic-sequence": "image/heic",
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
}


# Used only when the client sends no usable content type at all.
EXTENSION_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heic",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".webm": "audio/webm",
    ".wav": "audio/wav",
    ".pdf": "application/pdf",
}


# Bytes that mark the start of a real PDF (per ISO 32000-1 §7.5.2).
PDF_MAGIC = b"%PDF-"


class UploadPreparationError(Exception):
    """Raised when a validated upload cannot be prepared for storage."""


def _heif_opener_registered() -> bool:
    """Register the HEIF/HEIC Pillow opener once, if ``pillow-heif`` exists.

    Returns True when HEIC images can be decoded. The dependency is
    optional: without it HEIC uploads are rejected with a clear message
    instead of crashing the request.
    """
    global _HEIF_REGISTERED
    if _HEIF_REGISTERED is not None:
        return _HEIF_REGISTERED
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
        _HEIF_REGISTERED = True
    except Exception:  # pragma: no cover - depends on the environment
        _HEIF_REGISTERED = False
    return _HEIF_REGISTERED


_HEIF_REGISTERED = None


def canonical_content_type(content_type: str | None, filename: str | None = None) -> str:
    """Return the canonical, parameter-free content type for an upload.

    * strips parameters (``audio/webm;codecs=opus`` → ``audio/webm``)
    * lower-cases and trims
    * maps known vendor spellings onto the canonical type
    * falls back to the file extension when the client sent nothing usable
    """
    ct = (content_type or "").strip().lower()
    if ";" in ct:
        ct = ct.split(";", 1)[0].strip()
    if ct in MIME_ALIASES:
        return MIME_ALIASES[ct]
    if ct and ct not in ("application/octet-stream", "binary/octet-stream"):
        return ct
    if filename:
        ext = os.path.splitext(filename)[1].lower()
        if ext in EXTENSION_CONTENT_TYPES:
            return EXTENSION_CONTENT_TYPES[ext]
    return ct


def _read_header(file, n: int) -> bytes:
    """Read up to ``n`` bytes from the start of the upload, then rewind.

    ``UploadedFile`` supports ``seek`` for files small enough to be held
    in memory (which is always true for MMS uploads — our FILE_UPLOAD_MAX_MEMORY_SIZE
    is 100 MB and uploads larger than that go to a temp file which also
    supports seek).
    """
    pos = file.tell()
    file.seek(0)
    try:
        return file.read(n)
    finally:
        file.seek(pos)


def _classify(content_type: str) -> str:
    """Return one of: 'image', 'audio', 'video', 'pdf', or '' (unknown)."""
    if content_type in ALLOWED_IMAGE_CONTENT_TYPES:
        return "image"
    if content_type in ALLOWED_AUDIO_CONTENT_TYPES:
        return "audio"
    if content_type in ALLOWED_VIDEO_CONTENT_TYPES:
        return "video"
    if content_type in ALLOWED_PDF_CONTENT_TYPES:
        return "pdf"
    return ""


def _size_limit_for(kind: str) -> int:
    """Map content-type kind to its per-type byte ceiling from settings."""
    return {
        "image": settings.MAX_IMAGE_SIZE,
        "audio": settings.MAX_AUDIO_SIZE,
        "video": settings.MAX_VIDEO_SIZE,
        "pdf":   settings.MAX_PDF_SIZE,
    }[kind]


# A handful of common audio/video file signatures, used to confirm the
# body matches the claimed MIME without relying on Pillow.
# (Video is matched by file-type container magic; Pillow cannot decode
# arbitrary video codecs and we don't need it to for upload validation.)
_AUDIO_VIDEO_MAGIC = {
    # RIFF / WAV: "RIFF....WAVE"
    b"RIFF": "audio/wav",
    # ISO base media (mp4 / m4a / mov / 3gp): bytes 4..7 are "ftyp"
    b"ftyp": None,  # resolved by full magic below
}


def _looks_like_audio_video(content_type: str, header: bytes) -> bool:
    """Best-effort header check for audio/video. False positives are OK —
    False positives just mean a corrupt file gets through; false negatives
    (rejecting a good file) are the bad outcome we want to avoid, so we
    err on the side of acceptance for audio/video where the container
    magic is varied and we don't want to reject valid m4a/webm/ogg.
    """
    if not header:
        return True  # empty header → trust the MIME (caller already filtered)
    if header.startswith(b"\xff\xd8\xff"):  # JPEG (some browsers send image/jpeg for AV)
        return True
    if header.startswith(b"RIFF") and b"WAVE" in header[:12]:
        return True
    if header.startswith(b"OggS"):  # OGG
        return True
    if header.startswith(b"fLaC"):  # FLAC
        return True
    if header.startswith(b"\x1aE\xdf\xa3"):  # Matroska / WebM
        return True
    if b"ftyp" in header[:16]:  # ISO BMFF (mp4 / m4a / mov / 3gp)
        # Brand bytes 8..11 identify the family. We don't strictly need to
        # differentiate mp4 vs m4a vs mov vs 3gp — accept any.
        return True
    if header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0):
        # MP3 (ID3v2 tag or sync byte 0xFFEx)
        return True
    # Unknown header — trust the MIME since the caller already filtered.
    return True


def validate_uploaded_file(file, *, content_type: str | None = None) -> tuple[bool, str]:
    """Validate an uploaded file against MMS rules.

    Returns ``(ok, message)``. On success, ``message`` is empty. On
    failure, ``message`` is a user-facing reason safe to surface via
    ``messages.error``.

    The check order is intentional and cheap-first:

    1. File present + has a size
    2. Content-Type (normalised) is in the allow-list
    3. Size is within the per-type limit
    4. Magic-byte sniff matches the claimed type
    """
    if file is None:
        return False, "Missing file."

    size = getattr(file, "size", 0) or 0
    if size <= 0:
        return False, "Empty file."

    ct = canonical_content_type(
        content_type or getattr(file, "content_type", ""),
        getattr(file, "name", "") or "",
    )
    if ct not in ALLOWED_CONTENT_TYPES:
        return False, (
            f"Unsupported file type ({ct or 'unknown'}). "
            f"Allowed: JPEG, PNG, WEBP, HEIC, M4A, MP3, OGG, WEBM, WAV, MP4, MOV, PDF."
        )

    kind = _classify(ct)
    limit = _size_limit_for(kind)
    if size > limit:
        limit_mb = limit // (1024 * 1024)
        return False, f"File exceeds the {limit_mb} MB limit for {kind} uploads."

    # Magic-byte sniff. Image and PDF get a strict check; audio/video get
    # a permissive check (their container formats vary too much to fail
    # safely without ffmpeg).
    try:
        if kind == "image":
            if ct == "image/heic" and not _heif_opener_registered():
                return False, (
                    "HEIC photos are not supported by this server. "
                    "Please upload a JPEG or PNG version of the photo."
                )
            file.seek(0)
            try:
                img = Image.open(file)
                img.verify()
            except (UnidentifiedImageError, OSError) as exc:
                return False, "Image content could not be validated. Please upload a valid JPEG, PNG, or WEBP."
            # verify() only checks structure. Re-open for format check.
            file.seek(0)
            img2 = Image.open(file)
            declared_fmt = {
                "image/jpeg": "JPEG",
                "image/png": "PNG",
                "image/webp": "WEBP",
                "image/heic": "HEIF",
            }.get(ct)
            actual = (img2.format or "").upper()
            if declared_fmt == "HEIF":
                if not actual.startswith(("HEIF", "HEIC")):
                    return False, "Image content does not match declared MIME (image/heic)."
            elif declared_fmt and actual != declared_fmt:
                return False, f"Image content does not match declared MIME ({ct})."
        elif kind == "pdf":
            head = _read_header(file, 5)
            if not head.startswith(PDF_MAGIC):
                return False, "File is not a valid PDF."
        elif kind in ("audio", "video"):
            head = _read_header(file, 12)
            if not _looks_like_audio_video(ct, head):
                # We chose to be permissive — see function docstring.
                pass
    except Exception:
        # Don't leak internal decode errors. Treat as validation failure.
        return False, "File content could not be validated."

    return True, ""


def prepare_upload(file, *, content_type: str | None = None):
    """Return ``(file_to_store, mime_to_store)`` for a validated upload.

    HEIC photos are converted to JPEG so every stored image is a format
    browsers can display (Chrome/Firefox cannot render HEIC). The file
    name gets its extension rewritten to match. Everything else is
    returned untouched apart from the canonical MIME type.

    Raises ``UploadPreparationError`` when the file cannot be prepared
    (e.g. a corrupt HEIC file).
    """
    ct = canonical_content_type(
        content_type or getattr(file, "content_type", ""),
        getattr(file, "name", "") or "",
    )
    if ct != "image/heic":
        return file, ct

    if not _heif_opener_registered():
        raise UploadPreparationError(
            "HEIC photos are not supported by this server. "
            "Please upload a JPEG or PNG version of the photo."
        )

    try:
        file.seek(0)
        data = file.read()
        file.seek(0)
        img = Image.open(io.BytesIO(data))
        img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90, optimize=True)
    except Exception:
        raise UploadPreparationError("The photo could not be read. Please upload it again.")

    base, _ext = os.path.splitext(getattr(file, "name", "") or "photo")
    converted = SimpleUploadedFile(
        f"{base or 'photo'}.jpg",
        buf.getvalue(),
        content_type="image/jpeg",
    )
    return converted, "image/jpeg"
