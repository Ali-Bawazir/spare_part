"""Workstream B — upload acceptance rules.

Production bugs this module guards:

1. **Voice notes stopped uploading in every browser.** The recorder sends
   the MIME *with parameters* (``audio/webm;codecs=opus``); the central
   allow-list only knew the bare ``audio/webm``, so every recording was
   rejected with "Unsupported file type". The MIME strings below are the
   ones real browsers produce:

   * Chrome (desktop + Android): ``audio/webm;codecs=opus``
     (captured from Chrome 158 via MediaRecorder on a real stream)
   * Safari (iOS 17): ``audio/mp4;codecs=mp4a.40.2``
   * Firefox: ``audio/ogg;codecs=opus``

2. **HEIC photos were refused.** iPhone/Android camera files arrive as
   ``image/heic``; MMS now accepts them and converts them to JPEG so
   browsers can display them.

3. **Modern phone photos were too big.** ``MAX_IMAGE_SIZE`` was 10 MB;
   it is now 25 MB.

4. **Clients that send no usable type** (``application/octet-stream``,
   empty) are resolved from the file extension — a renamed ``.exe`` is
   still rejected.
"""
from __future__ import annotations

import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings

from mms.utils.uploads import (
    UploadPreparationError,
    canonical_content_type,
    prepare_upload,
    validate_uploaded_file,
)


def _make_png_bytes(width: int = 10, height: int = 10, color: str = "red") -> bytes:
    from PIL import Image

    img = Image.new("RGB", (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 10, height: int = 10, color: str = "blue") -> bytes:
    from PIL import Image

    img = Image.new("RGB", (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _make_webm_audio_bytes() -> bytes:
    """EBML/WebM header — the container Chrome's MediaRecorder writes."""
    ebml = b"\x1a\x45\xdf\xa3"
    ebml += b"\x42\x82\x84" + b"webm"
    return ebml + b"\x00" * 64


def _make_mp4_audio_bytes() -> bytes:
    """ISO BMFF (mp4/m4a) header — what iOS Safari MediaRecorder writes."""
    ftyp_box = b"\x00\x00\x00\x20"
    ftyp_box += b"ftyp"
    ftyp_box += b"iso5"
    ftyp_box += b"\x00\x00\x00\x01"
    ftyp_box += b"isom"
    return ftyp_box + b"\x00" * 64


def _make_ogg_audio_bytes() -> bytes:
    """Ogg container header — what Firefox MediaRecorder writes."""
    return b"OggS" + b"\x00" * 100


def _heif_available() -> bool:
    """True when ``pillow-heif`` (the HEIC decoder) is installed."""
    try:
        from pillow_heif import register_heif_opener  # noqa: F401

        return True
    except Exception:
        return False


def _make_heic_bytes(width: int = 8, height: int = 8, color: str = "green") -> bytes:
    """Encode a real HEIC file (Pillow's HEIF plugin writes 'HEIF')."""
    import pillow_heif
    from PIL import Image

    pillow_heif.register_heif_opener()
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=color).save(buf, format="HEIF")
    return buf.getvalue()


def _make_pdf_bytes() -> bytes:
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"


class CanonicalContentTypeTests(SimpleTestCase):
    """MIME normalisation — the fix for the voice-note regression."""

    def test_parameters_are_stripped(self):
        self.assertEqual(
            canonical_content_type("audio/webm;codecs=opus"), "audio/webm",
        )
        self.assertEqual(
            canonical_content_type("audio/mp4;codecs=mp4a.40.2"), "audio/mp4",
        )
        self.assertEqual(
            canonical_content_type("audio/ogg;codecs=opus"), "audio/ogg",
        )
        self.assertEqual(
            canonical_content_type("image/jpeg; charset=utf-8"), "image/jpeg",
        )

    def test_case_and_whitespace(self):
        self.assertEqual(canonical_content_type("  AUDIO/WEBM  "), "audio/webm")

    def test_vendor_aliases(self):
        self.assertEqual(canonical_content_type("audio/x-m4a"), "audio/mp4")
        self.assertEqual(canonical_content_type("audio/m4a"), "audio/mp4")
        self.assertEqual(canonical_content_type("audio/mp3"), "audio/mpeg")
        self.assertEqual(canonical_content_type("image/heif"), "image/heic")
        self.assertEqual(canonical_content_type("image/jpg"), "image/jpeg")

    def test_extension_fallback_when_client_sends_nothing_usable(self):
        self.assertEqual(
            canonical_content_type("application/octet-stream", "photo.PNG"), "image/png",
        )
        self.assertEqual(
            canonical_content_type("", "voice-note.m4a"), "audio/mp4",
        )
        self.assertEqual(
            canonical_content_type("", "invoice.pdf"), "application/pdf",
        )


class VoiceRecordingAcceptanceTests(SimpleTestCase):
    """Every real browser recording must be accepted."""

    def test_chrome_desktop_android_recording_accepted(self):
        """Chrome sends 'audio/webm;codecs=opus' (captured from Chrome 158)."""
        f = SimpleUploadedFile(
            "voice-note.webm", _make_webm_audio_bytes(),
            content_type="audio/webm;codecs=opus",
        )
        ok, msg = validate_uploaded_file(f, content_type="audio/webm;codecs=opus")
        self.assertTrue(ok, msg)

    def test_ios_safari_recording_accepted(self):
        """iOS Safari sends 'audio/mp4;codecs=mp4a.40.2'."""
        f = SimpleUploadedFile(
            "voice-note.m4a", _make_mp4_audio_bytes(),
            content_type="audio/mp4;codecs=mp4a.40.2",
        )
        ok, msg = validate_uploaded_file(f, content_type="audio/mp4;codecs=mp4a.40.2")
        self.assertTrue(ok, msg)

    def test_firefox_recording_accepted(self):
        """Firefox sends 'audio/ogg;codecs=opus'."""
        f = SimpleUploadedFile(
            "voice-note.ogg", _make_ogg_audio_bytes(),
            content_type="audio/ogg;codecs=opus",
        )
        ok, msg = validate_uploaded_file(f, content_type="audio/ogg;codecs=opus")
        self.assertTrue(ok, msg)

    def test_bare_types_still_accepted(self):
        for ct, body in (
            ("audio/webm", _make_webm_audio_bytes()),
            ("audio/mp4", _make_mp4_audio_bytes()),
            ("audio/ogg", _make_ogg_audio_bytes()),
        ):
            f = SimpleUploadedFile("voice", body, content_type=ct)
            ok, msg = validate_uploaded_file(f, content_type=ct)
            self.assertTrue(ok, f"{ct}: {msg}")

    def test_x_m4a_alias_accepted(self):
        f = SimpleUploadedFile(
            "voice-note.m4a", _make_mp4_audio_bytes(), content_type="audio/x-m4a",
        )
        ok, msg = validate_uploaded_file(f, content_type="audio/x-m4a")
        self.assertTrue(ok, msg)


class ImageAcceptanceTests(SimpleTestCase):
    def test_png_and_jpeg_accepted(self):
        for ct, body in (("image/png", _make_png_bytes()), ("image/jpeg", _make_jpeg_bytes())):
            f = SimpleUploadedFile("photo", body, content_type=ct)
            ok, msg = validate_uploaded_file(f, content_type=ct)
            self.assertTrue(ok, msg)

    def test_heic_accepted_when_decoder_available(self):
        """A real HEIC photo is accepted (and converted) by the server."""
        if not _heif_available():
            f = SimpleUploadedFile("photo.heic", b"\x00" * 32, content_type="image/heic")
            ok, msg = validate_uploaded_file(f, content_type="image/heic")
            self.assertFalse(ok)
            self.assertIn("HEIC", msg)
            return

        f = SimpleUploadedFile(
            "photo.heic", _make_heic_bytes(), content_type="image/heic",
        )
        ok, msg = validate_uploaded_file(f, content_type="image/heic")
        self.assertTrue(ok, msg)

    def test_image_limit_raised_to_25mb(self):
        from django.conf import settings

        self.assertEqual(settings.MAX_IMAGE_SIZE, 25 * 1024 * 1024)

    def test_oversized_image_rejected(self):
        with override_settings(MAX_IMAGE_SIZE=1024):
            f = SimpleUploadedFile(
                "big.png", b"\x00" * 2048, content_type="image/png",
            )
            ok, msg = validate_uploaded_file(f, content_type="image/png")
        self.assertFalse(ok)
        self.assertIn("exceeds", msg)


class UnsupportedTypeTests(SimpleTestCase):
    def test_zip_rejected(self):
        f = SimpleUploadedFile("a.zip", b"PK\x03\x04", content_type="application/zip")
        ok, msg = validate_uploaded_file(f, content_type="application/zip")
        self.assertFalse(ok)
        self.assertIn("Unsupported file type", msg)

    def test_renamed_executable_rejected(self):
        """A .exe sent as image/png must still fail the magic-byte check."""
        f = SimpleUploadedFile("evil.png", b"MZ\x90\x00" + b"\x00" * 32, content_type="image/png")
        ok, msg = validate_uploaded_file(f, content_type="image/png")
        self.assertFalse(ok)

    def test_executable_with_octet_stream_type_rejected(self):
        f = SimpleUploadedFile("evil.exe", b"MZ\x90\x00" + b"\x00" * 32,
                               content_type="application/octet-stream")
        ok, msg = validate_uploaded_file(f, content_type="application/octet-stream")
        self.assertFalse(ok)
        self.assertIn("Unsupported file type", msg)

    def test_fake_pdf_rejected(self):
        f = SimpleUploadedFile("fake.pdf", b"not a pdf at all", content_type="application/pdf")
        ok, msg = validate_uploaded_file(f, content_type="application/pdf")
        self.assertFalse(ok)

    def test_real_pdf_accepted(self):
        f = SimpleUploadedFile("invoice.pdf", _make_pdf_bytes(), content_type="application/pdf")
        ok, msg = validate_uploaded_file(f, content_type="application/pdf")
        self.assertTrue(ok, msg)


class PrepareUploadTests(SimpleTestCase):
    def test_non_heic_passed_through(self):
        f = SimpleUploadedFile("photo.png", _make_png_bytes(), content_type="image/png")
        out, mime = prepare_upload(f, content_type="image/png")
        self.assertIs(out, f)
        self.assertEqual(mime, "image/png")

    def test_heic_converted_to_jpeg(self):
        if not _heif_available():
            self.skipTest("pillow-heif is not installed in this environment")

        from PIL import Image

        f = SimpleUploadedFile(
            "photo.heic", _make_heic_bytes(), content_type="image/heic",
        )
        out, mime = prepare_upload(f, content_type="image/heic")
        self.assertEqual(mime, "image/jpeg")
        self.assertTrue(out.name.endswith(".jpg"))
        img = Image.open(out)
        self.assertEqual(img.format, "JPEG")

    def test_heic_without_decoder_raises_clear_error(self):
        if _heif_available():
            self.skipTest("pillow-heif is installed — the fallback path cannot run")
        f = SimpleUploadedFile("photo.heic", b"\x00" * 32, content_type="image/heic")
        with self.assertRaises(UploadPreparationError) as ctx:
            prepare_upload(f, content_type="image/heic")
        self.assertIn("HEIC", str(ctx.exception))
