"""The company's mark and name.

One place decides what the logo is: the file the manager uploaded
through the app, or the one that came with the project. Everything
that shows the mark — the printed documents, the sidebar, the login
page, the favicon — asks here, so a change shows up everywhere at
once.

The uploaded file wins over the one in the project; the vector mark in
``maintenance.pdf_utils`` is the last resort, for a plant whose
documents are printed before anybody uploads anything.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from io import BytesIO

logger = logging.getLogger(__name__)

# The mark that came with the project, cut out of the artwork by
# scripts/make_logo_assets.py.
PROJECT_MARK = "img/bawazir-mark.png"
PROJECT_WORDMARK = "img/bawazir-wordmark.png"
PROJECT_LOCKUP = "img/bawazir-lockup.png"
PROJECT_MARK_PRINT = "img/bawazir-mark-print.png"

LOGO_ENTITY_TYPE = "company_profile"
LOGO_ENTITY_ID = 1


@dataclass
class Logo:
    """Where the mark is and what it looks like."""

    url: str = ""          # for the browser
    path: str = ""         # on disk, for the PDF
    data: bytes | None = None   # in memory, for the PDF
    width: int = 0
    height: int = 0
    source: str = "none"   # "uploaded" | "project" | "none"

    @property
    def is_empty(self) -> bool:
        return not (self.data or self.path)


def uploaded_logo() -> Logo | None:
    """The logo the manager uploaded, if there is one."""
    from maintenance.models import Attachment

    attachment = (
        Attachment.objects
        .filter(
            entity_type=LOGO_ENTITY_TYPE,
            entity_id=LOGO_ENTITY_ID,
        )
        .order_by("-uploaded_at")
        .first()
    )
    if attachment is None:
        return None
    try:
        with attachment.file.open("rb") as handle:
            data = handle.read()
    except Exception as exc:
        logger.warning("The uploaded logo could not be read: %s", exc)
        return None
    size = _image_size(data)
    return Logo(
        url=attachment.file.url,
        path=getattr(attachment.file, "path", "") or "",
        data=data,
        width=size[0],
        height=size[1],
        source="uploaded",
    )


def _image_size(data: bytes) -> tuple[int, int]:
    try:
        from PIL import Image

        with Image.open(BytesIO(data)) as image:
            return image.size
    except Exception:
        return (0, 0)


def _static_url(name: str) -> str:
    """The address of a static file.

    The static tag knows about the manifest and falls back to the plain
    path when there is none, which is the case on a machine that has
    not run collectstatic.
    """
    try:
        from django.templatetags.static import static

        return static(name)
    except Exception:
        return f"/static/{name}"


def project_logo(kind: str = "mark") -> Logo:
    """The mark that came with the project."""
    names = {
        "mark": PROJECT_MARK,
        "print": PROJECT_MARK_PRINT,
        "wordmark": PROJECT_WORDMARK,
        "lockup": PROJECT_LOCKUP,
    }
    name = names.get(kind, PROJECT_MARK)
    data = None
    path = ""
    # The source tree first: the collected copy only exists after a
    # collectstatic, and the documents are printed from a machine that
    # has the project files anyway.
    try:
        from django.conf import settings
        source = settings.BASE_DIR / "static" / name
        if source.exists():
            path = str(source)
            with open(path, "rb") as handle:
                data = handle.read()
    except Exception as exc:
        logger.warning("The project logo %s could not be read: %s", name, exc)
    if data is None:
        try:
            path = staticfiles_storage.path(name)
            with open(path, "rb") as handle:
                data = handle.read()
        except Exception as exc:
            logger.warning("The project logo %s could not be read: %s", name, exc)
            return Logo(source="none")
    size = _image_size(data)
    return Logo(
        url=_static_url(name),
        path=path,
        data=data,
        width=size[0],
        height=size[1],
        source="project",
    )


def logo(kind: str = "mark") -> Logo:
    """The mark to use: the uploaded one, or the one in the project.

    A logo that cannot be read is no logo: the pages fall back to the
    text, and the documents to the drawn mark.
    """
    try:
        if kind in ("mark", "print"):
            uploaded = uploaded_logo()
            if uploaded is not None and not uploaded.is_empty:
                return uploaded
        return project_logo(kind)
    except Exception as exc:
        logger.warning("The company logo could not be resolved: %s", exc)
        return Logo(source="none")


def print_logo() -> Logo:
    """The mark as the documents use it.

    The uploaded one whatever its size; otherwise the small print
    variant that came with the project — a PDF embeds the bitmap as it
    is, so a big file makes a big document.
    """
    uploaded = uploaded_logo()
    if uploaded is not None and not uploaded.is_empty:
        return uploaded
    return project_logo("print")


def logo_url(kind: str = "mark") -> str:
    """The mark's address, for the browser."""
    return logo(kind).url


def company_name() -> str:
    from django.conf import settings
    return getattr(settings, "MMS_COMPANY_NAME", "Bawazir Maintenance")


def company_tagline() -> str:
    from django.conf import settings
    return getattr(settings, "MMS_COMPANY_TAGLINE", "Maintenance & Spare Parts Management")
